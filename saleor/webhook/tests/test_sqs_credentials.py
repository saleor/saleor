import os
from unittest.mock import Mock, patch
from urllib.parse import urlparse

import pytest
from botocore.utils import InstanceMetadataFetcher

from ..transport.utils import (
    EventDeliveryStatus,
    InvalidWebhookConfigException,
    _create_boto3_session,
    get_boto3_sqs_client,
    send_webhook_using_aws_sqs,
)


@pytest.fixture
def isolated_aws_credentials(monkeypatch, tmp_path):
    """Make the AWS credentials independent of the host's AWS configuration."""

    for name in os.environ:
        if name.startswith("AWS_"):
            # Crash if any env var were found, shouldn't occur. This could impact
            # the tests' behavior
            raise AssertionError("AWS credentials were found", name)

    (config_file := tmp_path / "config").write_text("")
    (credentials_file := tmp_path / "credentials").write_text("")

    monkeypatch.setenv("AWS_CONFIG_FILE", str(config_file))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(credentials_file))
    monkeypatch.setenv("BOTO_CONFIG", str(config_file))
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "false")
    return credentials_file


@pytest.mark.parametrize(
    "credential_source", ["imds", "environment", "credentials_file", "config_file"]
)
@pytest.mark.parametrize("disable_default_credentials", [True, False])
def test_session_default_credentials(
    mocker,
    credential_source,
    disable_default_credentials,
    isolated_aws_credentials,
    monkeypatch,
    settings,
):
    """Default credentials shouldn't be used when disabled.

    The following shouldn't work when disabled:

    - IMDS
    - Environment variables (AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY)
    - Credential files (~/.aws/credentials)
    - Config files (~/.aws/config)

    Any attempt to use these credentials by boto3 or botocore should result
    in a crash (InvalidWebhookConfigException)
    """
    # given
    settings.WEBHOOKS_AWS_SQS_DISABLE_DEFAULT_CREDENTIALS = disable_default_credentials

    access_key = "default_access_key"
    secret_key = "default_secret_key"
    token = "default_session_token"

    if credential_source == "environment":
        monkeypatch.setenv("AWS_ACCESS_KEY_ID", access_key)
        monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", secret_key)
        monkeypatch.setenv("AWS_SESSION_TOKEN", token)
    elif credential_source in {"credentials_file", "config_file"}:
        credentials_file = isolated_aws_credentials
        if credential_source == "config_file":
            credentials_file = credentials_file.with_name("config")
        credentials_file.write_text(
            f"[default]\naws_access_key_id = {access_key}\n"
            f"aws_secret_access_key = {secret_key}\naws_session_token = {token}\n"
        )

    fetch_imds_credentials = mocker.patch.object(
        InstanceMetadataFetcher,
        "retrieve_iam_role_credentials",
        return_value={
            "role_name": "webhook-role",
            "access_key": access_key,
            "secret_key": secret_key,
            "token": token,
            "expiry_time": "2099-01-01T00:00:00Z",
        },
    )

    # when
    session = _create_boto3_session()

    # then
    if disable_default_credentials:
        # Saleor should reject
        with pytest.raises(
            InvalidWebhookConfigException,
            match="^Refused to load default credentials$",
        ):
            session.get_credentials()
        fetch_imds_credentials.assert_not_called()
    else:
        # Saleor should accept when default credentials are enabled
        credentials = session.get_credentials().get_frozen_credentials()
        assert credentials.access_key == access_key
        assert credentials.secret_key == secret_key
        assert credentials.token == token
        if credential_source == "imds":
            fetch_imds_credentials.assert_called_once_with()
        else:
            fetch_imds_credentials.assert_not_called()


@pytest.mark.parametrize(
    ("_case", "username", "password", "should_reject"),
    [
        ("both_null", None, None, True),
        ("both_empty", "", "", True),
        ("null_username_empty_password", None, "", True),
        ("empty_username_null_password", "", None, True),
        ("null_username", None, "secret", True),
        ("empty_username", "", "secret", True),
        ("null_password", "access_key", None, True),
        ("empty_password", "access_key", "", True),
        ("valid", "access_key", "secret_key", False),
    ],
)
def test_client_rejects_missing_credentials(
    mocker,
    _case,
    username: str | None,
    password: str | None,
    settings,
    should_reject: bool,
):
    # given
    settings.WEBHOOKS_AWS_SQS_DISABLE_DEFAULT_CREDENTIALS = True
    parts = Mock(
        hostname="sqs.us-east-1.amazonaws.com", username=username, password=password
    )

    create_session = mocker.patch(
        "saleor.webhook.transport.utils._create_boto3_session"
    )

    if should_reject:
        with pytest.raises(
            InvalidWebhookConfigException, match="^Missing AWS SQS credentials$"
        ):
            get_boto3_sqs_client(parts)
        # Should never have had created a boto session (should have aborted early)
        create_session.assert_not_called()
    else:
        get_boto3_sqs_client(parts)
        create_session.assert_called_once_with()


def test_client_uses_session_with_default_credentials_disabled(
    isolated_aws_credentials, settings
):
    """The client returned by ``get_boto3_sqs_client`` should use a custom session."""
    # given
    settings.WEBHOOKS_AWS_SQS_DISABLE_DEFAULT_CREDENTIALS = True
    access_key = "webhook_access_key"
    secret_key = "webhook+/secret"
    region = "eu-west-1"
    parts = urlparse(
        f"awssqs://{access_key}:webhook%2B%2Fsecret@sqs.{region}.amazonaws.com/account/queue"
    )
    session = _create_boto3_session()

    with patch(
        "saleor.webhook.transport.utils._create_boto3_session", return_value=session
    ) as create_session:
        # when
        client = get_boto3_sqs_client(parts)

    # then
    try:
        # Client should have been configured properly
        create_session.assert_called_once_with()
        assert client.meta.service_model.service_name == "sqs"
        assert client.meta.region_name == region

        # Session should have used the user-provided credentials
        credentials = client._request_signer._credentials.get_frozen_credentials()
        assert credentials.access_key == access_key
        assert credentials.secret_key == secret_key
        assert credentials.token is None

        # Attempting to fetch credentials should fail (Saleor's custom logic)
        with pytest.raises(
            InvalidWebhookConfigException, match="^Refused to load default credentials$"
        ):
            session.get_credentials()
    finally:
        client.close()


def test_send_webhook_using_aws_sqs_without_credentials(settings):
    # given
    settings.WEBHOOKS_AWS_SQS_DISABLE_DEFAULT_CREDENTIALS = True
    target_url = "awssqs://sqs.us-east-1.amazonaws.com/account_id/queue_name"

    # when
    response = send_webhook_using_aws_sqs(
        target_url, b"{}", "example.com", "signature", "order_created"
    )

    # then
    assert response.status == EventDeliveryStatus.FAILED
    assert response.content == "Invalid configuration"
