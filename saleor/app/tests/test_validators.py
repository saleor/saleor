import pytest
from django.core.exceptions import ValidationError

from ... import __version__
from ...app.validators import (
    AppURLValidator,
)
from ..error_codes import AppErrorCode
from ..manifest_validations import (
    _clean_extension_url,
    _clean_required_saleor_version,
    _parse_version,
)


def test_validate_url():
    url_validator = AppURLValidator()
    url = "http://otherapp:3000"
    assert url_validator(url) is None


def test_validate_invalid_url():
    url_validator = AppURLValidator()
    url = "otherapp:3000"
    with pytest.raises(ValidationError):
        url_validator(url)


@pytest.mark.parametrize(
    ("_case", "hostname"),
    [
        ("standard", "sqs.us-east-1.amazonaws.com"),
        ("dual_stack", "sqs.eu-west-1.api.aws"),
        ("govcloud", "sqs.us-gov-west-1.amazonaws.com"),
        ("govcloud_dual_stack", "sqs.us-gov-east-1.api.aws"),
        ("china", "sqs.cn-north-1.amazonaws.com.cn"),
        ("china_dual_stack", "sqs.cn-northwest-1.api.amazonwebservices.com.cn"),
        ("sovereign_cloud", "sqs.eusc-de-east-1.amazonaws.eu"),
        ("sovereign_cloud_dual_stack", "sqs.eusc-de-east-1.api.amazonwebservices.eu"),
        ("fips", "sqs-fips.us-east-1.amazonaws.com"),
        ("fips_dual_stack", "sqs-fips.ca-west-1.api.aws"),
        ("legacy_global", "queue.amazonaws.com"),
        ("legacy_regional", "eu-west-1.queue.amazonaws.com"),
        ("legacy_china", "cn-north-1.queue.amazonaws.com"),
    ],
)
def test_sqs_endpoints(_case, hostname):
    # given
    validator = AppURLValidator(schemes=["awssqs"])
    url = f"awssqs://{hostname}/123456789012/queue_name"

    # when & then
    assert validator(url) is None


@pytest.mark.parametrize(
    ("_case", "authority"),
    [
        ("no_credentials", "sqs.us-east-1.amazonaws.com"),
        ("credentials", "key:secret@sqs.us-east-1.amazonaws.com"),
        ("encoded_credentials", "key:secret%2B%2Fvalue@sqs.us-east-1.amazonaws.com"),
    ],
)
def test_sqs_credentials(_case, authority):
    # given
    validator = AppURLValidator(schemes=["awssqs"])

    # when & then
    assert validator(f"awssqs://{authority}/123456789012/queue") is None


@pytest.mark.parametrize(
    ("_case", "queue_name", "is_valid"),
    [
        ("minimum", "a", True),
        ("maximum", "a" * 80, True),
        ("allowed_characters", "Az09_-", True),
        ("fifo", "queue.fifo", True),
        ("minimum_fifo", "a.fifo", True),
        ("maximum_fifo", "a" * 75 + ".fifo", True),
        ("empty", "", False),
        ("too_long", "a" * 81, False),
        ("fifo_too_long", "a" * 76 + ".fifo", False),
        ("fifo_no_name", ".fifo", False),
        ("fifo_uppercase_suffix", "queue.FIFO", False),
        ("period", "queue.name", False),
        ("encoded_slash", "queue%2Fname", False),
        ("unicode", "kolejkaą", False),
    ],
)
def test_sqs_queue_names(_case, queue_name, is_valid):
    # given
    validator = AppURLValidator(schemes=["awssqs"])
    url = f"awssqs://sqs.us-east-1.amazonaws.com/123456789012/{queue_name}"

    # when & then
    if is_valid:
        assert validator(url) is None
    else:
        with pytest.raises(ValidationError) as error:
            validator(url)
        assert error.value.code == validator.code


@pytest.mark.parametrize(
    ("_case", "target"),
    [
        ("arbitrary_host", "example.com/123456789012/queue"),
        ("localhost", "localhost/123456789012/queue"),
        ("ip_address", "127.0.0.1/123456789012/queue"),
        ("other_service", "sns.us-east-1.amazonaws.com/123456789012/queue"),
        ("host_suffix", "sqs.us-east-1.amazonaws.com.example.com/123456789012/queue"),
        (
            "userinfo_host",
            "sqs.us-east-1.amazonaws.com:secret@example.com/123456789012/queue",
        ),
        ("port", "sqs.us-east-1.amazonaws.com:443/123456789012/queue"),
        ("china_wrong_suffix", "sqs.cn-north-1.amazonaws.com/123456789012/queue"),
        ("standard_wrong_suffix", "sqs.eu-west-1.amazonaws.com.cn/123456789012/queue"),
        (
            "sovereign_wrong_suffix",
            "sqs.eusc-de-east-1.amazonaws.com/123456789012/queue",
        ),
        ("fips_wrong_region", "sqs-fips.eu-west-1.amazonaws.com/123456789012/queue"),
        ("malformed_region", "sqs.us-east.amazonaws.com/123456789012/queue"),
        ("unknown_legacy_region", "eu-west-4.queue.amazonaws.com/123456789012/queue"),
        ("missing_account", "sqs.us-east-1.amazonaws.com/queue"),
        ("short_account", "sqs.us-east-1.amazonaws.com/12345678901/queue"),
        ("long_account", "sqs.us-east-1.amazonaws.com/1234567890123/queue"),
        ("non_numeric_account", "sqs.us-east-1.amazonaws.com/12345678901a/queue"),
        ("trailing_slash", "sqs.us-east-1.amazonaws.com/123456789012/queue/"),
        ("extra_path", "sqs.us-east-1.amazonaws.com/123456789012/queue/extra"),
        ("query", "sqs.us-east-1.amazonaws.com/123456789012/queue?region=us-east-1"),
        ("empty_query", "sqs.us-east-1.amazonaws.com/123456789012/queue?"),
        ("fragment", "sqs.us-east-1.amazonaws.com/123456789012/queue#fragment"),
        ("empty_fragment", "sqs.us-east-1.amazonaws.com/123456789012/queue#"),
        ("path_parameters", "sqs.us-east-1.amazonaws.com/123456789012/queue;params"),
    ],
)
@pytest.mark.parametrize("scheme", ["awssqs", "AWSSQS"])
def test_invalid_sqs_urls(_case, target, scheme):
    # given
    message = "Invalid webhook URL."
    code = AppErrorCode.INVALID_URL_FORMAT.value
    validator = AppURLValidator(schemes=["awssqs"], message=message, code=code)
    url = f"{scheme}://{target}"

    # when
    with pytest.raises(ValidationError) as error:
        validator(url)

    # then
    assert error.value.messages == ["Invalid AWS SQS URL format"]
    assert error.value.code == code
    assert error.value.params == {"value": url}


@pytest.mark.parametrize(
    ("_case", "project", "topic", "is_valid"),
    [
        ("existing_format", "saleor", "test", True),
        ("project_id", "saleor-project-1", "orders", True),
        ("project_number", "123456789012", "orders", True),
        ("longest_project", "a" * 30, "orders", True),
        ("shortest_topic", "saleor", "abc", True),
        ("longest_topic", "saleor", "a" * 255, True),
        ("topic_characters", "saleor", "Topic09-_.~+%", True),
        ("empty_project", "", "orders", False),
        ("short_project", "short", "orders", False),
        ("long_project", "a" * 31, "orders", False),
        ("uppercase_project", "Saleor", "orders", False),
        ("project_leading_digit", "1saleor", "orders", False),
        ("project_trailing_hyphen", "saleor-", "orders", False),
        ("project_underscore", "saleor_project", "orders", False),
        ("empty_topic", "saleor", "", False),
        ("short_topic", "saleor", "ab", False),
        ("long_topic", "saleor", "a" * 256, False),
        ("reserved_topic", "saleor", "goog-orders", False),
        ("topic_leading_digit", "saleor", "1orders", False),
        ("topic_leading_underscore", "saleor", "_orders", False),
        ("topic_slash", "saleor", "orders/extra", False),
        ("topic_unicode", "saleor", "zamówienia", False),
    ],
)
def test_pubsub_resource_names(_case, project, topic, is_valid):
    # given
    validator = AppURLValidator(schemes=["gcpubsub"])
    url = f"gcpubsub://cloud.google.com/projects/{project}/topics/{topic}"

    # when & then
    if is_valid:
        assert validator(url) is None
    else:
        with pytest.raises(ValidationError) as error:
            validator(url)
        assert error.value.code == validator.code


@pytest.mark.parametrize(
    ("_case", "target"),
    [
        ("arbitrary_host", "example.com/projects/saleor/topics/orders"),
        ("host_suffix", "cloud.google.com.example.com/projects/saleor/topics/orders"),
        ("credentials", "key:secret@cloud.google.com/projects/saleor/topics/orders"),
        ("port", "cloud.google.com:443/projects/saleor/topics/orders"),
        ("missing_project", "cloud.google.com/topics/orders"),
        ("subscription", "cloud.google.com/projects/saleor/subscriptions/orders"),
        ("trailing_slash", "cloud.google.com/projects/saleor/topics/orders/"),
        ("query", "cloud.google.com/projects/saleor/topics/orders?key=value"),
        ("empty_query", "cloud.google.com/projects/saleor/topics/orders?"),
        ("fragment", "cloud.google.com/projects/saleor/topics/orders#fragment"),
        ("empty_fragment", "cloud.google.com/projects/saleor/topics/orders#"),
        ("path_parameters", "cloud.google.com/projects/saleor/topics/orders;params"),
    ],
)
@pytest.mark.parametrize("scheme", ["gcpubsub", "GCPUBSUB"])
def test_invalid_pubsub_urls(_case, target, scheme):
    # given
    message = "Invalid webhook URL."
    code = AppErrorCode.INVALID_URL_FORMAT.value
    validator = AppURLValidator(schemes=["gcpubsub"], message=message, code=code)
    url = f"{scheme}://{target}"

    # when
    with pytest.raises(ValidationError) as error:
        validator(url)

    # then
    assert error.value.messages == ["Invalid GCP Pub/Sub format"]
    assert error.value.code == code
    assert error.value.params == {"value": url}


def test_parse_version():
    assert str(_parse_version(__version__)) == __version__


@pytest.mark.parametrize(
    ("required_version", "version", "satisfied"),
    [
        ("*", "3.12.1", True),
        ("3.8 - 3.9 || ~3.10.2 || 3.11.* || 3.12.x", "3.12.1", True),
        ("^3.12.0-0 <=3.14", "3.12.0-a", True),
        ("^3.12", "4.0.0", False),
        ("^3.12", "3.12.0-a", False),
        ("^3.12", "3.13.0-a", True),
    ],
)
def test_clean_required_saleor_version(required_version, version, satisfied):
    cleaned = _clean_required_saleor_version(required_version, False, version)
    assert cleaned == {"constraint": required_version, "satisfied": satisfied}


def test_clean_required_saleor_version_optional():
    assert _clean_required_saleor_version(None, False) is None


@pytest.mark.parametrize(
    "required_version", ["3.8-3.9", "^3w.11", {"wrong", "data type"}, 3, 3.12]
)
def test_clean_required_saleor_version_with_invalid_range(required_version):
    with pytest.raises(ValidationError) as error:
        _clean_required_saleor_version(required_version, False, "3.12.1")
    assert error.value.code == AppErrorCode.INVALID.value


def test_clean_required_saleor_version_raise_for_saleor_version():
    with pytest.raises(ValidationError) as error:
        _clean_required_saleor_version("^3.13", True, "3.12.1")
    assert error.value.code == AppErrorCode.UNSUPPORTED_SALEOR_VERSION.value


def test_new_tab_relative_url_without_app_url(app_manifest):
    # given
    app_manifest["appUrl"] = None

    extension = {
        "url": "/relative/path",
        "target": "new_tab",
    }

    app_manifest["extensions"] = [extension]

    # when & then
    with pytest.raises(ValidationError):
        _clean_extension_url(extension, manifest_data=app_manifest)
