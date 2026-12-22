import re
from urllib.parse import urlparse

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator

from .error_codes import AppErrorCode

SQS_QUEUE_PATH = re.compile(
    r"/[0-9]{12}/(?:[A-Za-z0-9_-]{1,80}|[A-Za-z0-9_-]{1,75}\.fifo)"
)
SQS_LOCATION = r"[a-z]{1,32}-[0-9]{1,4}"
SQS_STANDARD_SUFFIXES = {"amazonaws.com", "api.aws"}
SQS_ENDPOINTS = (
    ("sqs", re.compile(rf"(?!cn-)[a-z]{{2}}-{SQS_LOCATION}"), SQS_STANDARD_SUFFIXES),
    ("sqs", re.compile(rf"us-gov-{SQS_LOCATION}"), SQS_STANDARD_SUFFIXES),
    (
        "sqs",
        re.compile(rf"cn-{SQS_LOCATION}"),
        {"amazonaws.com.cn", "api.amazonwebservices.com.cn"},
    ),
    (
        "sqs",
        re.compile(rf"eusc-[a-z]{{2}}-{SQS_LOCATION}"),
        {"amazonaws.eu", "api.amazonwebservices.eu"},
    ),
    (
        "sqs-fips",
        re.compile(r"us-(?:east|west)-[12]|ca-(?:central|west)-1"),
        SQS_STANDARD_SUFFIXES,
    ),
)
# Support for legacy endpoints from https://docs.aws.amazon.com/general/latest/gr/sqs-service.html
SQS_LEGACY_REGIONS = (
    "us-east-2",
    "us-west-1",
    "us-west-2",
    "ap-south-1",
    "ap-northeast-1",
    "ap-northeast-2",
    "ap-northeast-3",
    "ap-southeast-1",
    "ap-southeast-2",
    "ca-central-1",
    "cn-north-1",
    "cn-northwest-1",
    "eu-central-1",
    "eu-north-1",
    "eu-west-1",
    "eu-west-2",
    "eu-west-3",
    "sa-east-1",
)
SQS_LEGACY_HOSTS = {
    "queue.amazonaws.com",
    *(f"{region}.queue.amazonaws.com" for region in SQS_LEGACY_REGIONS),
}
PUBSUB_TOPIC_PATH = re.compile(
    r"/projects/(?:[a-z][a-z0-9-]{4,28}[a-z0-9]|[0-9]+)/topics/"
    r"(?!goog)[A-Za-z][A-Za-z0-9._~+%-]{2,254}"
)


def is_sqs_hostname(hostname: str) -> bool:
    """Match AWS SQS endpoints, including legacy and partition-specific hosts."""
    if hostname in SQS_LEGACY_HOSTS:
        return True
    service, _, remainder = hostname.partition(".")
    region, _, suffix = remainder.partition(".")
    return any(
        service == label
        and suffix in suffixes
        and region_pattern.fullmatch(region) is not None
        for label, region_pattern, suffixes in SQS_ENDPOINTS
    )


class AppURLValidator(URLValidator):
    validator = URLValidator
    host_re = "(" + validator.hostname_re + validator.domain_re + "|localhost)"
    regex = re.compile(
        r"^(?:[a-z0-9.+-]*)://"  # scheme is validated separately
        r"(?:[^\s:@/]+(?::[^\s:@/]*)?@)?"  # user:pass authentication
        r"(?:" + validator.ipv4_re + "|" + validator.ipv6_re + "|" + host_re + ")"
        r"(?::\d{2,5})?"  # port
        r"(?:[/?#][^\s]*)?"  # resource path
        r"\Z",
        re.IGNORECASE,
    )

    def validate_sqs_url(self, value: str) -> None:
        """Allow only AWS queue URLs, optionally carrying explicit credentials."""
        parts = urlparse(value)
        authority = parts.netloc.rsplit("@", 1)[-1]
        if (
            not is_sqs_hostname(authority)
            or SQS_QUEUE_PATH.fullmatch(parts.path) is None
            or "?" in value
            or "#" in value
            or parts.params
        ):
            raise ValidationError(
                "Invalid AWS SQS URL format", code=self.code, params={"value": value}
            )

    def validate_pubsub_url(self, value: str) -> None:
        """Validate Saleor's Pub/Sub URL convention and Google's topic resource name."""
        parts = urlparse(value)
        if (
            parts.netloc != "cloud.google.com"
            or PUBSUB_TOPIC_PATH.fullmatch(parts.path) is None
            or "?" in value
            or "#" in value
            or parts.params
        ):
            raise ValidationError(
                "Invalid GCP Pub/Sub format", code=self.code, params={"value": value}
            )

    def __call__(self, value):
        if not isinstance(value, str) or len(value) > self.max_length:
            raise ValidationError(self.message, code=self.code, params={"value": value})

        super().__call__(value)

        scheme = urlparse(value).scheme
        if scheme == "awssqs":
            self.validate_sqs_url(value)
        elif scheme == "gcpubsub":
            self.validate_pubsub_url(value)


image_url_validator = AppURLValidator(
    message="Incorrect value for field: logo.default.",
    code=AppErrorCode.INVALID_URL_FORMAT.value,
)
