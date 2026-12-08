import json
import os

import google.auth
import pytest
from google.auth.compute_engine import _metadata
from google.oauth2 import service_account

from ...core import EventDeliveryStatus
from ..event_types import WebhookEventAsyncType
from ..transport.utils import (
    InvalidWebhookConfigException,
    get_google_pubsub_client_and_retry_config,
    send_webhook_using_scheme_method,
)


@pytest.fixture
def global_google_credentials(google_service_account_file, monkeypatch, tmp_path):
    """Make valid environment and local ADC files available alongside webhooks."""
    global_credentials = google_service_account_file("storage")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(global_credentials))
    cloud_sdk_config = tmp_path / "gcloud"
    cloud_sdk_config.mkdir()
    (cloud_sdk_config / "application_default_credentials.json").write_text(
        google_service_account_file("local-adc").read_text()
    )
    monkeypatch.setenv("CLOUDSDK_CONFIG", str(cloud_sdk_config))
    return global_credentials


def test_client_uses_dedicated_credentials_without_adc(
    google_service_account_file, global_google_credentials, settings, mocker
):
    # given
    webhook_credentials = google_service_account_file()
    settings.GOOGLE_APPLICATION_CREDENTIALS_WEBHOOKS = str(webhook_credentials)
    expected_email = json.loads(webhook_credentials.read_text())["client_email"]
    default_credentials = mocker.patch("google.auth.default", wraps=google.auth.default)
    metadata_ping = mocker.patch.object(_metadata, "ping")

    # when
    client, retry = get_google_pubsub_client_and_retry_config()

    # then
    try:
        credentials = client.transport._credentials
        assert isinstance(credentials, service_account.Credentials)
        assert credentials.service_account_email == expected_email
        assert retry.timeout == settings.WEBHOOK_WAITING_FOR_RESPONSE_TIMEOUT
        default_credentials.assert_not_called()
        metadata_ping.assert_not_called()
    finally:
        client.stop()
        client.transport.close()

    # Other Google clients still discover the global storage credentials.
    assert os.environ["GOOGLE_APPLICATION_CREDENTIALS"] == str(
        global_google_credentials
    )
    storage_credentials, _ = google.auth.default()
    assert (
        storage_credentials.service_account_email
        == json.loads(global_google_credentials.read_text())["client_email"]
    )


@pytest.mark.parametrize(("_case", "credentials_file"), [("null", None), ("empty", "")])
def test_client_rejects_missing_webhook_credentials_without_adc(
    _case, credentials_file, global_google_credentials, settings, mocker
):
    # given
    settings.GOOGLE_APPLICATION_CREDENTIALS_WEBHOOKS = credentials_file
    default_credentials = mocker.patch("google.auth.default")
    metadata_ping = mocker.patch.object(_metadata, "ping")
    publisher = mocker.patch("saleor.webhook.transport.utils.pubsub_v1.PublisherClient")

    # when
    with pytest.raises(
        InvalidWebhookConfigException,
        match="^Missing GOOGLE_APPLICATION_CREDENTIALS_WEBHOOKS$",
    ):
        get_google_pubsub_client_and_retry_config()

    # then
    publisher.assert_not_called()
    default_credentials.assert_not_called()
    metadata_ping.assert_not_called()


@pytest.mark.parametrize(
    ("_case", "file_content", "cause_type"),
    [
        ("nonexistent", None, FileNotFoundError),
        ("directory", None, IsADirectoryError),
        ("invalid_json", "{", json.JSONDecodeError),
        (
            "missing_field",
            '{"token_uri": "https://oauth2.example.com/token"}',
            ValueError,
        ),
        (
            "invalid_private_key",
            json.dumps(
                {
                    "client_email": "webhooks@example.com",
                    "token_uri": "https://oauth2.example.com/token",
                    "private_key": "invalid-key",
                }
            ),
            ValueError,
        ),
    ],
)
def test_client_rejects_invalid_webhook_file_without_adc(
    _case,
    file_content,
    cause_type,
    global_google_credentials,
    tmp_path,
    settings,
    mocker,
):
    # given
    credentials_file = tmp_path / "invalid-webhooks.json"
    if _case == "directory":
        credentials_file.mkdir()
    elif file_content is not None:
        credentials_file.write_text(file_content)
    settings.GOOGLE_APPLICATION_CREDENTIALS_WEBHOOKS = str(credentials_file)
    default_credentials = mocker.patch("google.auth.default")
    metadata_ping = mocker.patch.object(_metadata, "ping")
    publisher = mocker.patch("saleor.webhook.transport.utils.pubsub_v1.PublisherClient")

    # when
    with pytest.raises(InvalidWebhookConfigException) as exc:
        get_google_pubsub_client_and_retry_config()

    # then
    assert isinstance(exc.value.__cause__, cause_type)
    assert str(exc.value) == str(exc.value.__cause__)
    publisher.assert_not_called()
    default_credentials.assert_not_called()
    metadata_ping.assert_not_called()


def test_client_rejects_unreadable_webhook_file_without_adc(
    google_service_account_file, global_google_credentials, settings, mocker
):
    # given
    settings.GOOGLE_APPLICATION_CREDENTIALS_WEBHOOKS = str(
        google_service_account_file()
    )
    error_message = "Permission denied for webhook credentials"
    mocker.patch(
        "google.auth._service_account_info.io.open",
        side_effect=PermissionError(error_message),
    )
    default_credentials = mocker.patch("google.auth.default")
    metadata_ping = mocker.patch.object(_metadata, "ping")
    publisher = mocker.patch("saleor.webhook.transport.utils.pubsub_v1.PublisherClient")

    # when
    with pytest.raises(InvalidWebhookConfigException, match=f"^{error_message}$"):
        get_google_pubsub_client_and_retry_config()

    # then
    publisher.assert_not_called()
    default_credentials.assert_not_called()
    metadata_ping.assert_not_called()


def test_send_webhook_returns_failure_when_credentials_are_missing(
    global_google_credentials, settings, mocker
):
    # given
    settings.GOOGLE_APPLICATION_CREDENTIALS_WEBHOOKS = None
    publisher = mocker.patch("saleor.webhook.transport.utils.pubsub_v1.PublisherClient")

    # when
    response = send_webhook_using_scheme_method(
        "gcpubsub://pubsub.example.com/projects/test/topics/webhooks",
        "example.com",
        None,
        WebhookEventAsyncType.ORDER_CREATED,
        b"{}",
    )

    # then
    assert response.status == EventDeliveryStatus.FAILED
    assert response.content == "Invalid configuration"
    publisher.assert_not_called()
