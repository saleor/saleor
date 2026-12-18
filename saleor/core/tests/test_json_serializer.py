import json
from datetime import UTC, datetime
from decimal import Decimal

import meteorjson
import pytest
from django.core.exceptions import ImproperlyConfigured

from ...tests.utils import dummy_editorjs
from ..utils.json_serializer import json_decode, json_encode


@pytest.fixture(params=("builtin", "meteorjson"))
def json_backend(request, settings):
    settings.JSON_ENCODER = request.param
    settings.JSON_DECODER = request.param


@pytest.mark.parametrize(
    ("_case", "payload", "expected"),
    [
        ("null", None, "null"),
        ("boolean", True, "true"),
        ("integer", 42, "42"),
        ("float", 1.25, "1.25"),
        (
            "unicode",
            "Za\u017c\u00f3\u0142\u0107 \U0001f6d2",
            '"Za\u017c\u00f3\u0142\u0107 \U0001f6d2"',
        ),
        ("nested", {"items": [None, False, 3]}, '{"items": [null, false, 3]}'),
    ],
)
def test_encode_json_values(_case, payload, expected, json_backend):
    # when
    encoded = json_encode(payload)

    # then
    assert isinstance(encoded, str)
    assert json.loads(encoded) == json.loads(expected)


@pytest.mark.parametrize(
    ("_case", "body", "expected"),
    [
        ("null", "null", None),
        ("boolean", "true", True),
        ("integer", "42", 42),
        ("float", "1.25", 1.25),
        (
            "unicode_text",
            '"Za\u017c\u00f3\u0142\u0107 \U0001f6d2"',
            "Za\u017c\u00f3\u0142\u0107 \U0001f6d2",
        ),
        (
            "unicode_bytes",
            '"Za\u017c\u00f3\u0142\u0107 \U0001f6d2"'.encode(),
            "Za\u017c\u00f3\u0142\u0107 \U0001f6d2",
        ),
        ("nested", '{"items": [null, false, 3]}', {"items": [None, False, 3]}),
    ],
)
def test_decode_json_values(_case, body, expected, json_backend):
    # when
    decoded = json_decode(body)

    # then
    assert decoded == expected


def test_encode_custom_default(json_backend):
    # given
    amount = Decimal("12.34")

    # when
    encoded = json_encode({"amount": amount}, default=str)

    # then
    assert json.loads(encoded) == {"amount": str(amount)}


def test_encode_unsupported_value(json_backend):
    with pytest.raises(TypeError):
        json_encode(object())


@pytest.mark.parametrize(
    ("_case", "body"),
    [
        ("malformed_text", '{"items":'),
        ("malformed_bytes", b'{"items":'),
    ],
)
def test_decode_invalid_json(_case, body, json_backend):
    with pytest.raises(json.JSONDecodeError):
        json_decode(body)


def test_decode_invalid_utf8(json_backend):
    with pytest.raises(UnicodeDecodeError, match="invalid start byte"):
        json_decode(b"\xff")


@pytest.mark.parametrize(
    ("_case", "options", "expected"),
    [
        ("default_utc_z", {}, "2026-01-02T03:04:05Z"),
        ("explicit_no_options", {"option": 0}, "2026-01-02T03:04:05+00:00"),
        (
            "explicit_utc_z",
            {"option": meteorjson.OPT_UTC_Z},
            "2026-01-02T03:04:05Z",
        ),
    ],
)
def test_meteorjson_datetime_options(_case, options, expected, settings):
    # given
    settings.JSON_ENCODER = "meteorjson"
    timestamp = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)

    # when
    encoded = json_encode({"timestamp": timestamp}, **options)

    # then
    assert json.loads(encoded) == {"timestamp": expected}


@pytest.mark.parametrize(
    ("_case", "body"),
    [
        ("nan", "NaN"),
        ("positive_infinity", "Infinity"),
        ("negative_infinity", "-Infinity"),
    ],
)
def test_meteorjson_rejects_non_finite_numbers(_case, body, settings):
    # given
    settings.JSON_DECODER = "meteorjson"

    # when / then
    with pytest.raises(json.JSONDecodeError):
        json_decode(body)


@pytest.mark.parametrize(
    ("_case", "setting", "operation", "message"),
    [
        (
            "encoder",
            "JSON_ENCODER",
            json_encode,
            "Unknown JSON encoding mode",
        ),
        (
            "decoder",
            "JSON_DECODER",
            json_decode,
            "Unknown JSON decoding mode",
        ),
    ],
)
def test_unknown_backend(_case, setting, operation, message, settings):
    # given
    backend = "unknown"
    setattr(settings, setting, backend)

    # when
    with pytest.raises(ImproperlyConfigured) as exc:
        operation("null")

    # then
    assert exc.value.args == (message, backend)


def test_sanitized_json_field_persists_cleaned_content(json_backend, category):
    # given
    text = "Za\u017c\u00f3\u0142\u0107 \U0001f6d2"
    category.description = dummy_editorjs(f'<a href="javascript:alert(1)">{text}</a>')

    # when
    category.save(update_fields=("description",))

    # then
    category.refresh_from_db(fields=("description",))
    assert category.description == dummy_editorjs(f"<a>{text}</a>")
