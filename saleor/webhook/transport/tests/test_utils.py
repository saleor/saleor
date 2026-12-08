import base64
import datetime
import json
from unittest.mock import ANY, MagicMock, patch

import pytest
from celery import Task
from celery.app.trace import build_tracer
from celery.exceptions import Retry
from celery.utils.threads import LocalStack

from ....core import EventDeliveryStatus
from ....core.models import EventDelivery, EventDeliveryAttempt
from ....core.utils import get_domain
from ...event_types import WebhookEventAsyncType
from ..asynchronous.transport import send_webhook_request_async
from ..utils import (
    WebhookResponse,
    attempt_update,
    create_attempt,
    get_delivery_for_webhook,
    get_multiple_deliveries_for_webhooks,
    get_sqs_message_group_id,
    handle_webhook_retry,
    send_webhook_using_aws_sqs,
)


@pytest.fixture
def mocked_boto3_client_constructor():
    with patch(
        "saleor.webhook.transport.utils.boto3.session.Session.client"
    ) as mocked_constructor:
        yield mocked_constructor


@pytest.fixture
def sqs_response():
    return {
        "MD5OfMessageBody": "message-body-hash",
        "MD5OfMessageAttributes": "message-attributes-hash",
        "MD5OfMessageSystemAttributes": "message-system-attributes-hash",
        "MessageId": "message-id",
        "SequenceNumber": "sequence-number",
    }


@pytest.fixture
def mocked_boto3_client(mocked_boto3_client_constructor, sqs_response):
    mocked_client = MagicMock()
    mocked_client.send_message.return_value = sqs_response
    mocked_boto3_client_constructor.return_value = mocked_client
    return mocked_client


class DummyTask(Task):
    retry_backoff = 10
    retry_kwargs = {"max_retries": 2}
    request_stack = LocalStack()


def test_webhook_retry(webhook, event_delivery):
    # given
    attempt = EventDeliveryAttempt(
        id=1,
        created_at=datetime.datetime.now(tz=datetime.UTC),
        delivery=event_delivery,
        request_headers="",
        task_id="123",
    )
    task = DummyTask()
    # when
    task.push_request(retries=1)
    response = WebhookResponse(
        content="Error!", response_status_code=500, status=EventDeliveryStatus.FAILED
    )
    # then
    with pytest.raises(Retry):
        handle_webhook_retry(task, webhook, response, event_delivery, attempt)


@patch(
    "saleor.webhook.transport.asynchronous.transport.send_webhook_using_scheme_method"
)
def test_webhook_retry_keeps_message_group_id(
    mocked_send_webhook_using_scheme_method,
    sqs_broker_client,
    event_delivery,
    webhook_response_failed,
):
    # given
    mocked_send_webhook_using_scheme_method.return_value = webhook_response_failed
    message_group_id = get_sqs_message_group_id(
        get_domain(), event_delivery.webhook.app
    )
    task_id = "task-id"
    # run the task the way a Celery worker does, so the retry is really published
    trace_task = build_tracer(
        send_webhook_request_async.name,
        send_webhook_request_async,
        app=send_webhook_request_async.app,
    )

    # when
    trace_task(
        task_id,
        (),
        {"event_delivery_id": event_delivery.pk, "telemetry_context": {}},
        request={
            "id": task_id,
            "retries": 0,
            "properties": {"MessageGroupId": message_group_id},
        },
    )

    # then
    sqs_broker_client.send_message.assert_called_once()
    send_message_kwargs = sqs_broker_client.send_message.call_args.kwargs
    assert send_message_kwargs["MessageGroupId"] == message_group_id
    retried_message = json.loads(base64.b64decode(send_message_kwargs["MessageBody"]))
    assert retried_message["headers"]["id"] == task_id
    assert retried_message["headers"]["retries"] == 1
    # the worker reads the properties from the body, so the next retry needs it there
    assert retried_message["properties"]["MessageGroupId"] == message_group_id


def test_webhook_retry_404(webhook, event_delivery):
    # given
    attempt = EventDeliveryAttempt(
        id=1,
        created_at=datetime.datetime.now(tz=datetime.UTC),
        delivery=event_delivery,
        request_headers="",
        task_id="123",
    )
    task = DummyTask()
    # when
    task.push_request(retries=1)
    response = WebhookResponse(
        content="Error!", response_status_code=404, status=EventDeliveryStatus.FAILED
    )
    # then
    retry = handle_webhook_retry(task, webhook, response, event_delivery, attempt)
    assert retry is False


def test_webhook_retry_redirect(webhook, event_delivery):
    # given
    attempt = EventDeliveryAttempt(
        id=1,
        created_at=datetime.datetime.now(tz=datetime.UTC),
        delivery=event_delivery,
        request_headers="",
        task_id="123",
    )
    task = DummyTask()
    # when
    task.push_request(retries=1)
    response = WebhookResponse(
        content="Error!", response_status_code=302, status=EventDeliveryStatus.FAILED
    )
    # then
    retry = handle_webhook_retry(task, webhook, response, event_delivery, attempt)
    assert retry is False


@pytest.mark.parametrize(
    (
        "target_url",
        "expected_access_key_id",
        "expected_secret_access_key",
        "expected_region",
        "expected_queue_url",
    ),
    [
        (
            "awssqs://key_id:secret%2B%2Faccess@sqs.eu-west-1.amazonaws.com/account_id/queue_name",
            "key_id",
            "secret+/access",
            "eu-west-1",
            "https://sqs.eu-west-1.amazonaws.com/account_id/queue_name",
        ),
        (
            "awssqs://key_id:secret@sqs.example.com/account_id/queue_name",
            "key_id",
            "secret",
            "us-east-1",
            "https://sqs.example.com/account_id/queue_name",
        ),
    ],
)
def test_send_webhook_using_aws_sqs(
    mocked_boto3_client_constructor,
    mocked_boto3_client,
    sqs_response,
    target_url,
    expected_access_key_id,
    expected_secret_access_key,
    expected_region,
    expected_queue_url,
):
    # given
    message, signature, domain = "payload", "signature", "example.com"
    event_type = WebhookEventAsyncType.ORDER_CREATED

    # when
    webhook_response = send_webhook_using_aws_sqs(
        target_url, message.encode("utf-8"), domain, signature, event_type
    )

    # then
    mocked_boto3_client_constructor.assert_called_once_with(
        "sqs",
        region_name=expected_region,
        aws_access_key_id=expected_access_key_id,
        aws_secret_access_key=expected_secret_access_key,
        config=ANY,
    )
    expected_call_args = {
        "QueueUrl": expected_queue_url,
        "MessageAttributes": {
            "SaleorDomain": {"DataType": "String", "StringValue": domain},
            "SaleorApiUrl": {
                "DataType": "String",
                "StringValue": f"https://{domain}/graphql/",
            },
            "EventType": {"DataType": "String", "StringValue": event_type},
            "Signature": {"DataType": "String", "StringValue": signature},
        },
        "MessageBody": message,
    }
    mocked_boto3_client.send_message.assert_called_once_with(**expected_call_args)
    assert webhook_response.status == EventDeliveryStatus.SUCCESS
    assert webhook_response.content == json.dumps(sqs_response)


def test_send_webhook_using_aws_sqs_with_fifo_queue(mocked_boto3_client):
    # given
    domain = "example.com"
    event_type = WebhookEventAsyncType.ORDER_CREATED
    target_url = (
        "awssqs://key_id:secret@sqs.us-east-1.amazonaws.com/account_id/queue_name.fifo"
    )

    # when
    send_webhook_using_aws_sqs(target_url, b"payload", domain, "signature", event_type)

    # then
    _, send_message_kwargs = mocked_boto3_client.send_message.call_args
    assert send_message_kwargs["MessageGroupId"] == domain


def test_get_delivery_for_webhook(event_delivery):
    # when
    delivery, not_found = get_delivery_for_webhook(event_delivery.pk)

    # then
    assert delivery == event_delivery
    assert not_found is False


def test_get_delivery_for_webhook_invalid_id(caplog):
    # when
    invalid_pk = 99999
    delivery, not_found = get_delivery_for_webhook(invalid_pk)

    # then
    assert delivery is None
    assert caplog.records[0].message == (f"Event delivery id: {invalid_pk} not found")
    assert not_found is True


def test_get_delivery_for_webhook_inactive_webhook(event_delivery, caplog):
    # given
    event_delivery.webhook.is_active = False
    event_delivery.webhook.save(update_fields=["is_active"])

    # when
    delivery, not_found = get_delivery_for_webhook(event_delivery.pk)

    # then
    assert delivery is None
    event_delivery.refresh_from_db()
    assert event_delivery.status == EventDeliveryStatus.FAILED
    assert caplog.records[0].message == (
        f"Event delivery id: {event_delivery.pk} app/webhook is disabled."
    )
    assert not_found is False


def test_get_delivery_for_webhook_inactive_app(event_delivery, caplog):
    # given
    event_delivery.webhook.app.is_active = False
    event_delivery.webhook.app.save(update_fields=["is_active"])

    # when
    delivery, not_found = get_delivery_for_webhook(event_delivery.pk)

    # then
    assert delivery is None
    event_delivery.refresh_from_db()
    assert event_delivery.status == EventDeliveryStatus.FAILED
    assert caplog.records[0].message == (
        f"Event delivery id: {event_delivery.pk} app/webhook is disabled."
    )
    assert not_found is False


@pytest.mark.parametrize(
    "event_type",
    [
        WebhookEventAsyncType.APP_DELETED,
        WebhookEventAsyncType.APP_STATUS_CHANGED,
    ],
)
def test_get_delivery_for_webhook_inactive_app_self_lifecycle_event(
    event_delivery, event_type
):
    # given
    event_delivery.webhook.app.is_active = False
    event_delivery.webhook.app.save(update_fields=["is_active"])
    event_delivery.event_type = event_type
    event_delivery.save(update_fields=["event_type"])

    # when
    delivery, not_found = get_delivery_for_webhook(event_delivery.pk)

    # then
    assert delivery == event_delivery
    event_delivery.refresh_from_db()
    assert event_delivery.status == EventDeliveryStatus.PENDING
    assert not_found is False


def test_get_delivery_for_webhook_inactive_webhook_self_lifecycle_event(
    event_delivery, caplog
):
    # given
    event_delivery.webhook.is_active = False
    event_delivery.webhook.save(update_fields=["is_active"])
    event_delivery.event_type = WebhookEventAsyncType.APP_DELETED
    event_delivery.save(update_fields=["event_type"])

    # when
    delivery, not_found = get_delivery_for_webhook(event_delivery.pk)

    # then
    assert delivery is None
    event_delivery.refresh_from_db()
    assert event_delivery.status == EventDeliveryStatus.FAILED
    assert not_found is False


def test_get_multiple_deliveries_for_webhooks(event_deliveries):
    # given
    all_deliveries = EventDelivery.objects.all()
    ids = [event_delivery.pk for event_delivery in all_deliveries]

    # when
    deliveries, _ = get_multiple_deliveries_for_webhooks(ids)

    # then
    assert len(all_deliveries) == len(deliveries)
    assert set(deliveries.keys()) == set(ids)


def test_get_multiple_deliveries_for_webhooks_with_inactive_webhook(
    any_webhook, event_deliveries
):
    # given
    all_deliveries = EventDelivery.objects.all()
    ids = [event_delivery.pk for event_delivery in all_deliveries]
    inactive_delivery = all_deliveries[0]

    any_webhook.is_active = False
    any_webhook.save(update_fields=["is_active"])
    inactive_delivery.webhook = any_webhook
    inactive_delivery.save(update_fields=["webhook"])

    # when
    deliveries, _ = get_multiple_deliveries_for_webhooks(ids)

    # then
    assert len(deliveries) == len(all_deliveries) - 1
    assert set(deliveries.keys()) == set(ids) - {inactive_delivery.pk}

    inactive_delivery.refresh_from_db()
    assert inactive_delivery.status == EventDeliveryStatus.FAILED


def test_get_multiple_deliveries_for_webhooks_with_inactive_app(
    any_webhook, event_deliveries, external_app
):
    # given
    all_deliveries = EventDelivery.objects.all()
    assert len(all_deliveries) == 3

    ids = [event_delivery.pk for event_delivery in all_deliveries]
    inactive_delivery = all_deliveries[0]

    # Assign inactive app to single delivery
    external_app.is_active = False
    external_app.save(update_fields=["is_active"])
    any_webhook.app = external_app
    any_webhook.save()
    inactive_delivery.webhook = any_webhook
    inactive_delivery.save()

    assert any_webhook.is_active
    assert all_deliveries[1].webhook.app != any_webhook.app
    assert all_deliveries[2].webhook.app != any_webhook.app

    inactive_delivery.webhook = any_webhook
    inactive_delivery.save(update_fields=["webhook"])

    # when
    deliveries, _ = get_multiple_deliveries_for_webhooks(ids)

    # then
    assert len(deliveries) == len(all_deliveries) - 1
    assert set(deliveries.keys()) == set(ids) - {inactive_delivery.pk}

    inactive_delivery.refresh_from_db()
    assert inactive_delivery.status == EventDeliveryStatus.FAILED


@pytest.mark.parametrize(
    ("content", "expected_attempt_response"),
    [
        ("", ""),
        ("error", "error"),
        ("errorerrorerrore", "errorerrorerrore"),
        (100 * "error", "errorerrorerrore..."),
        (None, None),
    ],
)
def test_truncate_attempt_response(
    content, expected_attempt_response, event_delivery, settings
):
    settings.EVENT_DELIVERY_ATTEMPT_RESPONSE_SIZE_LIMIT = 16

    # given
    attempt = create_attempt(event_delivery)
    response = WebhookResponse(
        content=content,
        response_status_code=500,
        status=EventDeliveryStatus.FAILED,
    )

    # when
    attempt_update(attempt, response)

    # then
    attempt.refresh_from_db(fields=["response"])
    assert attempt.response == expected_attempt_response


@pytest.mark.parametrize(
    ("app_identifier", "expected_slug"),
    [
        ("", None),
        ("a" * 200, "a" * 116),  # 128 - 12 (length of `example.com:`)
        ("App with spaces", "app-with-spaces"),
        ("App@With#Special$Chars!", "appwithspecialchars"),
    ],
)
def test_get_sqs_message_group_id(app, app_identifier, expected_slug):
    app.identifier = app_identifier
    app.save(update_fields=["identifier"])

    message_group_id = get_sqs_message_group_id("example.com", app)

    assert message_group_id == f"example.com:{expected_slug or app.id}"


def test_get_sqs_message_group_id_no_app():
    message_group_id = get_sqs_message_group_id("example.com", None)

    assert message_group_id == "example.com"
