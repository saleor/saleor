import json
from unittest import mock

import graphene
import pytest
from promise import Promise

from saleor.core.taxes import TaxCalculationSkipped, TaxDataError

from ....core import EventDeliveryStatus
from ....core.models import EventDelivery
from ....graphql.webhook.subscription_query import SubscriptionQuery
from ....webhook.event_types import WebhookEventSyncType
from ....webhook.models import Webhook, WebhookEvent
from ...webhooks.parser import parse_tax_data
from ...webhooks.shared import (
    TaxWebhookRequirements,
    get_tax_webhook_requirements,
    get_taxes,
    get_taxes_for_app_identifier,
    get_taxes_from_all_webhooks,
    should_skip_tax_webhook,
)

TAX_SUBSCRIPTION_QUERY = """
    subscription {
      event {
        ... on CalculateTaxes {
          taxBase {
            sourceObject {
              ...on Order{
                id
                lines{
                  id
                }
              }
            }
          }
        }
      }
    }
"""


@pytest.fixture
def tax_webhooks(tax_app):
    webhooks = [
        Webhook(
            name=f"Tax order webhook no {i}",
            app=tax_app,
            target_url=f"https://127.0.0.1/tax-order-{i}",
        )
        for i in range(3)
    ]
    webhooks = Webhook.objects.bulk_create(webhooks)
    WebhookEvent.objects.bulk_create(
        WebhookEvent(
            event_type=WebhookEventSyncType.ORDER_CALCULATE_TAXES,
            webhook=webhook,
        )
        for webhook in webhooks
    )
    return webhooks


@mock.patch(
    "saleor.tax.webhooks.shared.get_taxes_from_all_webhooks",
    wraps=get_taxes_from_all_webhooks,
)
@mock.patch("saleor.webhook.transport.synchronous.transport.send_webhook_request_sync")
def test_get_taxes_from_all_webhooks(
    mocked_send_webhook_request_sync,
    mocked_get_taxes_from_all_webhooks,
    tax_app,
    tax_data_response,
    tax_configuration_tax_app,
    order_with_lines,
    customer_user,
):
    # given
    tax_configuration_tax_app.tax_app_id = None
    tax_configuration_tax_app.save(update_fields=["tax_app_id"])

    mocked_send_webhook_request_sync.return_value = tax_data_response

    event_type = WebhookEventSyncType.ORDER_CALCULATE_TAXES
    data = '{"key": "value"}'

    webhook = tax_app.webhooks.get(name="tax-webhook-1")
    webhook.subscription_query = TAX_SUBSCRIPTION_QUERY
    webhook.save(update_fields=["subscription_query"])

    lines_count = len(tax_data_response["lines"])

    # when
    tax_data = get_taxes(
        taxable_object=order_with_lines,
        event_type=event_type,
        app_identifier=None,
        static_payload=data,
        lines_count=lines_count,
        requestor=customer_user,
    ).get()

    # then
    mocked_send_webhook_request_sync.assert_called_once()
    mocked_get_taxes_from_all_webhooks.assert_called_once()

    assert not EventDelivery.objects.exists()
    delivery = mocked_send_webhook_request_sync.mock_calls[0].args[0]

    assert json.loads(delivery.payload.get_payload()) == {
        "taxBase": {
            "sourceObject": {
                "id": graphene.Node.to_global_id("Order", order_with_lines.pk),
                "lines": [
                    {"id": graphene.Node.to_global_id("OrderLine", line.pk)}
                    for line in order_with_lines.lines.all()
                ],
            }
        }
    }
    assert delivery.status == EventDeliveryStatus.PENDING
    assert delivery.event_type == event_type
    assert delivery.webhook == webhook
    assert tax_data == parse_tax_data(event_type, tax_data_response, lines_count)


@mock.patch(
    "saleor.tax.webhooks.shared.get_taxes_from_all_webhooks",
    wraps=get_taxes_from_all_webhooks,
)
@mock.patch("saleor.webhook.transport.synchronous.transport.send_webhook_request_sync")
def test_get_taxes_from_all_webhooks_multiple_webhooks(
    mocked_send_webhook_request_sync,
    mocked_get_taxes_from_all_webhooks,
    tax_app,
    tax_data_response,
    tax_configuration_tax_app,
    order_with_lines,
    customer_user,
    tax_webhooks,
):
    # given
    tax_configuration_tax_app.tax_app_id = None
    tax_configuration_tax_app.save(update_fields=["tax_app_id"])

    mocked_send_webhook_request_sync.side_effect = [None, {}, tax_data_response, None]

    event_type = WebhookEventSyncType.ORDER_CALCULATE_TAXES
    data = '{"key": "value"}'
    webhook = tax_app.webhooks.get(name="tax-webhook-1")
    webhook.subscription_query = TAX_SUBSCRIPTION_QUERY
    webhook.save(update_fields=["subscription_query"])
    lines_count = len(tax_data_response["lines"])

    # when
    tax_data = get_taxes(
        taxable_object=order_with_lines,
        event_type=event_type,
        app_identifier=None,
        static_payload=data,
        lines_count=lines_count,
        requestor=customer_user,
    ).get()

    # then
    assert mocked_send_webhook_request_sync.call_count == 4
    assert mocked_get_taxes_from_all_webhooks.call_count == 1

    assert not EventDelivery.objects.exists()
    delivery = mocked_send_webhook_request_sync.mock_calls[0].args[0]

    assert json.loads(delivery.payload.get_payload()) == {
        "taxBase": {
            "sourceObject": {
                "id": graphene.Node.to_global_id("Order", order_with_lines.pk),
                "lines": [
                    {"id": graphene.Node.to_global_id("OrderLine", line.pk)}
                    for line in order_with_lines.lines.all()
                ],
            }
        }
    }
    assert delivery.status == EventDeliveryStatus.PENDING
    assert delivery.event_type == event_type
    assert delivery.webhook == webhook
    assert tax_data == parse_tax_data(event_type, tax_data_response, lines_count)


@mock.patch(
    "saleor.tax.webhooks.shared.get_taxes_from_all_webhooks",
    wraps=get_taxes_from_all_webhooks,
)
@mock.patch("saleor.webhook.transport.synchronous.transport.send_webhook_request_sync")
def test_get_taxes_from_all_webhooks_multiple_invalid_webhooks(
    mocked_send_webhook_request_sync,
    mocked_get_taxes_from_all_webhooks,
    tax_app,
    tax_data_response,
    tax_configuration_tax_app,
    order_with_lines,
    customer_user,
    tax_webhooks,
):
    # given
    tax_configuration_tax_app.tax_app_id = None
    tax_configuration_tax_app.save(update_fields=["tax_app_id"])

    mocked_send_webhook_request_sync.side_effect = [None, {}, None, None]

    event_type = WebhookEventSyncType.ORDER_CALCULATE_TAXES
    data = '{"key": "value"}'
    webhook = tax_app.webhooks.get(name="tax-webhook-1")
    webhook.subscription_query = TAX_SUBSCRIPTION_QUERY
    webhook.save(update_fields=["subscription_query"])
    lines_count = len(tax_data_response["lines"])

    # when
    tax_data = get_taxes(
        taxable_object=order_with_lines,
        event_type=event_type,
        app_identifier=None,
        static_payload=data,
        lines_count=lines_count,
        requestor=customer_user,
    ).get()

    # then
    assert mocked_send_webhook_request_sync.call_count == 4
    assert mocked_get_taxes_from_all_webhooks.call_count == 1

    assert not EventDelivery.objects.exists()
    delivery = mocked_send_webhook_request_sync.mock_calls[0].args[0]

    assert json.loads(delivery.payload.get_payload()) == {
        "taxBase": {
            "sourceObject": {
                "id": graphene.Node.to_global_id("Order", order_with_lines.pk),
                "lines": [
                    {"id": graphene.Node.to_global_id("OrderLine", line.pk)}
                    for line in order_with_lines.lines.all()
                ],
            }
        }
    }
    assert delivery.status == EventDeliveryStatus.PENDING
    assert delivery.event_type == event_type
    assert delivery.webhook == webhook
    assert tax_data is None


@mock.patch(
    "saleor.tax.webhooks.shared.get_taxes_for_app_identifier",
    wraps=get_taxes_for_app_identifier,
)
@mock.patch("saleor.webhook.transport.synchronous.transport.send_webhook_request_sync")
def test_get_taxes_for_app_identifier(
    mocked_send_webhook_request_sync,
    mocked_get_taxes_for_app_identifier,
    tax_app,
    tax_data_response,
    tax_configuration_tax_app,
    order_with_lines,
    customer_user,
):
    # given
    tax_configuration_tax_app.tax_app_id = tax_app.identifier
    tax_configuration_tax_app.save(update_fields=["tax_app_id"])

    mocked_send_webhook_request_sync.return_value = tax_data_response

    event_type = WebhookEventSyncType.ORDER_CALCULATE_TAXES
    data = '{"key": "value"}'

    webhook = tax_app.webhooks.get(name="tax-webhook-1")
    webhook.subscription_query = TAX_SUBSCRIPTION_QUERY
    webhook.save(update_fields=["subscription_query"])

    lines_count = len(tax_data_response["lines"])

    # when
    tax_data = get_taxes(
        taxable_object=order_with_lines,
        event_type=event_type,
        app_identifier=tax_app.identifier,
        static_payload=data,
        lines_count=lines_count,
        requestor=customer_user,
    ).get()

    # then
    mocked_send_webhook_request_sync.assert_called_once()
    mocked_get_taxes_for_app_identifier.assert_called_once()

    assert not EventDelivery.objects.exists()
    delivery = mocked_send_webhook_request_sync.mock_calls[0].args[0]

    assert json.loads(delivery.payload.get_payload()) == {
        "taxBase": {
            "sourceObject": {
                "id": graphene.Node.to_global_id("Order", order_with_lines.pk),
                "lines": [
                    {"id": graphene.Node.to_global_id("OrderLine", line.pk)}
                    for line in order_with_lines.lines.all()
                ],
            }
        }
    }
    assert delivery.status == EventDeliveryStatus.PENDING
    assert delivery.event_type == event_type
    assert delivery.webhook == webhook
    assert tax_data == parse_tax_data(event_type, tax_data_response, lines_count)


@mock.patch(
    "saleor.tax.webhooks.shared.get_taxes_for_app_identifier",
    wraps=get_taxes_for_app_identifier,
)
@mock.patch("saleor.webhook.transport.synchronous.transport.send_webhook_request_sync")
def test_get_taxes_for_app_identifier_multiple_webhooks(
    mocked_send_webhook_request_sync,
    mocked_get_taxes_for_app_identifier,
    tax_app,
    tax_data_response,
    tax_configuration_tax_app,
    order_with_lines,
    customer_user,
    tax_webhooks,
):
    # given
    tax_configuration_tax_app.tax_app_id = tax_app.identifier
    tax_configuration_tax_app.save(update_fields=["tax_app_id"])

    mocked_send_webhook_request_sync.return_value = tax_data_response

    event_type = WebhookEventSyncType.ORDER_CALCULATE_TAXES
    data = '{"key": "value"}'
    webhook = tax_app.webhooks.get(name="tax-webhook-1")
    webhook.subscription_query = TAX_SUBSCRIPTION_QUERY
    webhook.save(update_fields=["subscription_query"])
    lines_count = len(tax_data_response["lines"])

    # when
    tax_data = get_taxes(
        taxable_object=order_with_lines,
        event_type=event_type,
        app_identifier=tax_app.identifier,
        static_payload=data,
        lines_count=lines_count,
        requestor=customer_user,
    ).get()

    # then
    mocked_send_webhook_request_sync.assert_called_once()
    mocked_get_taxes_for_app_identifier.assert_called_once()

    assert not EventDelivery.objects.exists()
    delivery = mocked_send_webhook_request_sync.mock_calls[0].args[0]

    assert json.loads(delivery.payload.get_payload()) == {
        "taxBase": {
            "sourceObject": {
                "id": graphene.Node.to_global_id("Order", order_with_lines.pk),
                "lines": [
                    {"id": graphene.Node.to_global_id("OrderLine", line.pk)}
                    for line in order_with_lines.lines.all()
                ],
            }
        }
    }
    assert delivery.status == EventDeliveryStatus.PENDING
    assert delivery.event_type == event_type
    assert delivery.webhook == webhook
    assert tax_data == parse_tax_data(event_type, tax_data_response, lines_count)


@mock.patch(
    "saleor.tax.webhooks.shared.get_taxes_for_app_identifier",
    wraps=get_taxes_for_app_identifier,
)
@mock.patch("saleor.webhook.transport.synchronous.transport.send_webhook_request_sync")
def test_get_taxes_for_app_identifier_invalid_response(
    mocked_send_webhook_request_sync,
    mocked_get_taxes_for_app_identifier,
    tax_app,
    tax_data_response,
    tax_configuration_tax_app,
    order_with_lines,
    customer_user,
    tax_webhooks,
):
    # given
    tax_configuration_tax_app.tax_app_id = None
    tax_configuration_tax_app.save(update_fields=["tax_app_id"])

    mocked_send_webhook_request_sync.return_value = None

    event_type = WebhookEventSyncType.ORDER_CALCULATE_TAXES
    data = '{"key": "value"}'
    webhook = tax_app.webhooks.get(name="tax-webhook-1")
    webhook.subscription_query = TAX_SUBSCRIPTION_QUERY
    webhook.save(update_fields=["subscription_query"])
    lines_count = len(tax_data_response["lines"])

    # when
    with pytest.raises(TaxDataError):
        get_taxes(
            taxable_object=order_with_lines,
            event_type=event_type,
            app_identifier=tax_app.identifier,
            static_payload=data,
            lines_count=lines_count,
            requestor=customer_user,
        ).get()

    # then
    assert mocked_send_webhook_request_sync.call_count == 1
    assert mocked_get_taxes_for_app_identifier.call_count == 1

    assert not EventDelivery.objects.exists()
    delivery = mocked_send_webhook_request_sync.mock_calls[0].args[0]

    assert json.loads(delivery.payload.get_payload()) == {
        "taxBase": {
            "sourceObject": {
                "id": graphene.Node.to_global_id("Order", order_with_lines.pk),
                "lines": [
                    {"id": graphene.Node.to_global_id("OrderLine", line.pk)}
                    for line in order_with_lines.lines.all()
                ],
            }
        }
    }
    assert delivery.status == EventDeliveryStatus.PENDING
    assert delivery.event_type == event_type
    assert delivery.webhook == webhook


EVENT_SUBSCRIPTION_QUERY = """
subscription {
  event {
    ... on CalculateTaxes {
      taxBase { currency }
    }
  }
}
"""


@pytest.mark.parametrize("field", ["checkoutCalculateTaxes", "orderCalculateTaxes"])
@pytest.mark.parametrize(
    ("_case", "arguments", "expected"),
    [
        ("omitted", "", TaxWebhookRequirements(False, False)),
        (
            "both_false",
            "(requireLines: false, requireAddress: false)",
            TaxWebhookRequirements(False, False),
        ),
        ("lines_only", "(requireLines: true)", TaxWebhookRequirements(True, False)),
        (
            "address_only",
            "(requireAddress: true)",
            TaxWebhookRequirements(False, True),
        ),
        (
            "both_true",
            "(requireLines: true, requireAddress: true)",
            TaxWebhookRequirements(True, True),
        ),
    ],
)
def test_get_tax_webhook_requirements(_case, field, arguments, expected):
    # given
    query = f"subscription {{ {field}{arguments} {{ taxBase {{ currency }} }} }}"

    # when
    requirements = get_tax_webhook_requirements(query)

    # then
    assert requirements == expected


def test_get_tax_webhook_requirements_for_event_subscription():
    # when
    requirements = get_tax_webhook_requirements(EVENT_SUBSCRIPTION_QUERY)

    # then
    assert requirements == TaxWebhookRequirements(False, False)


def test_get_tax_webhook_requirements_with_fragments_and_operation_name():
    # given
    query = """
    subscription CalculateTaxes {
      checkoutCalculateTaxes(requireLines: true, requireAddress: true) {
        ...CalculateTaxesEvent
      }
    }
    fragment CalculateTaxesEvent on CalculateTaxes {
      taxBase { currency }
    }
    """

    # when
    requirements = get_tax_webhook_requirements(query)

    # then
    assert requirements == TaxWebhookRequirements(True, True)


def test_get_tax_webhook_requirements_null_literal_is_rejected():
    """graphql-core 2 has no `null` literal, so null can only mean omitted.

    Such a query fails validation when the webhook is saved.
    """
    # given
    query = (
        "subscription { checkoutCalculateTaxes(requireLines: null) "
        "{ taxBase { currency } } }"
    )

    # when
    subscription_query = SubscriptionQuery(query)

    # then
    assert subscription_query.is_valid is False
    assert get_tax_webhook_requirements(query) == TaxWebhookRequirements(False, False)


@pytest.mark.parametrize(
    ("_case", "variable_definition", "expected"),
    [
        ("default_true", "$need: Boolean = true", TaxWebhookRequirements(True, False)),
        (
            "default_false",
            "$need: Boolean = false",
            TaxWebhookRequirements(False, False),
        ),
        ("no_default", "$need: Boolean", TaxWebhookRequirements(False, False)),
    ],
)
def test_get_tax_webhook_requirements_with_variable(
    _case, variable_definition, expected
):
    # given
    query = (
        f"subscription CalculateTaxes({variable_definition}) "
        "{ checkoutCalculateTaxes(requireLines: $need) { taxBase { currency } } }"
    )
    assert SubscriptionQuery(query).is_valid is True

    # when
    requirements = get_tax_webhook_requirements(query)

    # then
    assert requirements == expected


def test_get_tax_webhook_requirements_invalid_query():
    # when
    requirements = get_tax_webhook_requirements("subscription {")

    # then
    assert requirements == TaxWebhookRequirements(False, False)


@pytest.mark.parametrize(
    ("_case", "requirements", "lines_count", "has_address", "expected"),
    [
        ("no_requirements_empty", TaxWebhookRequirements(), 0, False, False),
        ("lines_required_no_lines", TaxWebhookRequirements(True, False), 0, True, True),
        (
            "lines_required_has_lines",
            TaxWebhookRequirements(True, False),
            2,
            False,
            False,
        ),
        (
            "address_required_no_address",
            TaxWebhookRequirements(False, True),
            2,
            False,
            True,
        ),
        (
            "address_required_has_address",
            TaxWebhookRequirements(False, True),
            0,
            True,
            False,
        ),
        ("both_required_all_met", TaxWebhookRequirements(True, True), 1, True, False),
        ("both_required_no_lines", TaxWebhookRequirements(True, True), 0, True, True),
        (
            "both_required_no_address",
            TaxWebhookRequirements(True, True),
            1,
            False,
            True,
        ),
    ],
)
def test_should_skip_tax_webhook(
    _case,
    requirements,
    lines_count,
    has_address,
    expected,
    tax_app,
    tax_app_with_requirements,
):
    # given
    webhook = tax_app_with_requirements(
        require_lines=requirements.require_lines,
        require_address=requirements.require_address,
    )

    # when
    result = should_skip_tax_webhook(webhook, lines_count, has_address)

    # then
    assert result is expected


def test_should_skip_tax_webhook_without_subscription_query(tax_app):
    # given
    webhook = tax_app.webhooks.get(name="tax-webhook-1")
    webhook.subscription_query = None

    # when
    result = should_skip_tax_webhook(webhook, lines_count=0, has_address=False)

    # then
    assert result is False


@pytest.mark.parametrize(
    ("field", "event_type"),
    [
        ("checkoutCalculateTaxes", WebhookEventSyncType.CHECKOUT_CALCULATE_TAXES),
        ("orderCalculateTaxes", WebhookEventSyncType.ORDER_CALCULATE_TAXES),
    ],
)
def test_subscription_query_events_for_tax_fields(
    field, event_type, tax_app_requirements_query_factory
):
    # given
    query = tax_app_requirements_query_factory(
        field, require_lines=True, require_address=True
    )

    # when
    subscription_query = SubscriptionQuery(query)

    # then
    assert subscription_query.is_valid is True
    assert subscription_query.events == [event_type]
    assert subscription_query.get_filterable_channel_slugs() == []


@mock.patch("saleor.tax.webhooks.shared.trigger_webhook_sync_promise")
def test_get_taxes_for_app_identifier_skipped_does_not_trigger_webhook(
    mocked_trigger_webhook_sync_promise,
    order,
    tax_app,
    tax_app_with_requirements,
):
    # given
    tax_app_with_requirements(field="orderCalculateTaxes", require_lines=True)

    # when
    promise = get_taxes(
        taxable_object=order,
        event_type=WebhookEventSyncType.ORDER_CALCULATE_TAXES,
        app_identifier=tax_app.identifier,
        static_payload="{}",
        lines_count=0,
        requestor=None,
    )

    # then
    with pytest.raises(TaxCalculationSkipped):
        promise.get()
    mocked_trigger_webhook_sync_promise.assert_not_called()


@mock.patch("saleor.tax.webhooks.shared.trigger_webhook_sync_promise")
def test_get_taxes_from_all_webhooks_triggers_only_webhooks_meeting_requirements(
    mocked_trigger_webhook_sync_promise,
    order,
    tax_app,
    tax_app_with_requirements,
    tax_data_response,
):
    # given
    order.shipping_address = None
    order.billing_address = None
    tax_app_with_requirements(field="orderCalculateTaxes", require_address=True)
    plain_webhook = Webhook.objects.create(
        name="plain-tax-webhook",
        app=tax_app,
        target_url="https://tax-app.example.com/plain/",
        subscription_query=EVENT_SUBSCRIPTION_QUERY,
    )
    plain_webhook.events.create(event_type=WebhookEventSyncType.ORDER_CALCULATE_TAXES)
    mocked_trigger_webhook_sync_promise.return_value = Promise.resolve(None)

    # when
    tax_data = get_taxes(
        taxable_object=order,
        event_type=WebhookEventSyncType.ORDER_CALCULATE_TAXES,
        app_identifier=None,
        static_payload="{}",
        lines_count=1,
        requestor=None,
    ).get()

    # then
    assert tax_data is None
    mocked_trigger_webhook_sync_promise.assert_called_once()
    assert mocked_trigger_webhook_sync_promise.call_args.kwargs["webhook"] == (
        plain_webhook
    )


def test_get_tax_webhook_requirements_reuses_result_for_same_query():
    # given
    get_tax_webhook_requirements.cache_clear()
    query = (
        "subscription { checkoutCalculateTaxes(requireLines: true) "
        "{ taxBase { currency } } }"
    )

    # when
    first = get_tax_webhook_requirements(query)
    second = get_tax_webhook_requirements(query)

    # then
    assert first == TaxWebhookRequirements(require_lines=True, require_address=False)
    assert second is first
    cache_info = get_tax_webhook_requirements.cache_info()
    assert (cache_info.hits, cache_info.misses) == (1, 1)


@pytest.mark.parametrize(
    ("_case", "require_lines", "require_address", "remove_lines", "remove_address"),
    [
        ("no_lines", True, None, True, False),
        ("no_address", None, True, False, True),
        ("no_lines_and_no_address", True, True, True, True),
    ],
)
@mock.patch("saleor.tax.webhooks.shared.trigger_webhook_sync_promise")
def test_get_taxes_for_app_identifier_skips_when_requirements_not_met(
    mocked_trigger_webhook_sync_promise,
    _case,
    require_lines,
    require_address,
    remove_lines,
    remove_address,
    order_with_lines,
    tax_app,
    tax_app_with_requirements,
    caplog,
):
    # given
    order = order_with_lines
    if remove_address:
        order.shipping_address = None
        order.billing_address = None
    webhook = tax_app_with_requirements(
        field="orderCalculateTaxes",
        require_lines=require_lines,
        require_address=require_address,
    )
    lines_count = 0 if remove_lines else order.lines.count()
    caplog.set_level("DEBUG", logger="saleor.tax.webhooks.shared")

    # when
    promise = get_taxes(
        taxable_object=order,
        event_type=WebhookEventSyncType.ORDER_CALCULATE_TAXES,
        app_identifier=tax_app.identifier,
        static_payload="{}",
        lines_count=lines_count,
        requestor=None,
    )

    # then
    with pytest.raises(TaxCalculationSkipped):
        promise.get()
    mocked_trigger_webhook_sync_promise.assert_not_called()
    assert [record.getMessage() for record in caplog.records] == [
        f"Tax webhook {webhook.pk} skipped: requirements of its subscription "
        "are not met."
    ]


@pytest.mark.parametrize(
    ("_case", "require_lines", "require_address", "keep_shipping_address"),
    [
        ("lines_required", True, None, True),
        ("address_required_shipping_address", None, True, True),
        ("address_required_billing_address_only", None, True, False),
        ("both_required", True, True, True),
    ],
)
@mock.patch("saleor.tax.webhooks.shared.trigger_webhook_sync_promise")
def test_get_taxes_for_app_identifier_calls_webhook_when_requirements_met(
    mocked_trigger_webhook_sync_promise,
    _case,
    require_lines,
    require_address,
    keep_shipping_address,
    order_with_lines,
    address,
    tax_app,
    tax_app_with_requirements,
    tax_data_response,
):
    # given
    order = order_with_lines
    order.billing_address = address
    if not keep_shipping_address:
        order.shipping_address = None
    webhook = tax_app_with_requirements(
        field="orderCalculateTaxes",
        require_lines=require_lines,
        require_address=require_address,
    )
    mocked_trigger_webhook_sync_promise.return_value = Promise.resolve(
        tax_data_response
    )
    event_type = WebhookEventSyncType.ORDER_CALCULATE_TAXES
    lines_count = len(tax_data_response["lines"])

    # when
    tax_data = get_taxes(
        taxable_object=order,
        event_type=event_type,
        app_identifier=tax_app.identifier,
        static_payload="{}",
        lines_count=lines_count,
        requestor=None,
    ).get()

    # then
    mocked_trigger_webhook_sync_promise.assert_called_once()
    assert mocked_trigger_webhook_sync_promise.call_args.kwargs["webhook"] == webhook
    assert tax_data == parse_tax_data(event_type, tax_data_response, lines_count)


@mock.patch("saleor.tax.webhooks.shared.trigger_webhook_sync_promise")
def test_get_taxes_from_all_webhooks_all_skipped_returns_none(
    mocked_trigger_webhook_sync_promise,
    order_with_lines,
    tax_app,
    tax_app_with_requirements,
):
    # given
    order = order_with_lines
    order.shipping_address = None
    order.billing_address = None
    tax_app_with_requirements(field="orderCalculateTaxes", require_address=True)
    second_webhook = Webhook.objects.create(
        name="second-tax-webhook",
        app=tax_app,
        target_url="https://tax-app.example.com/second/",
        subscription_query=(
            "subscription { orderCalculateTaxes(requireLines: true) "
            "{ taxBase { currency } } }"
        ),
    )
    second_webhook.events.create(event_type=WebhookEventSyncType.ORDER_CALCULATE_TAXES)

    # when
    tax_data = get_taxes(
        taxable_object=order,
        event_type=WebhookEventSyncType.ORDER_CALCULATE_TAXES,
        app_identifier=None,
        static_payload="{}",
        lines_count=0,
        requestor=None,
    ).get()

    # then
    assert tax_data is None
    mocked_trigger_webhook_sync_promise.assert_not_called()
