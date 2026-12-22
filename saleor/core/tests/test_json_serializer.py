import json
from datetime import UTC, datetime
from decimal import Decimal

import meteorjson
import pydantic_core
import pytest
from django.core.exceptions import ImproperlyConfigured
from prices import Money

from ...tests.utils import dummy_editorjs
from ..utils.json_serializer import CustomJsonEncoder, json_decode, json_encode


@pytest.fixture(params=("builtin", "meteorjson", "jiter"))
def json_backend(request, settings):
    encoder = decoder = request.param

    # Saleor doesn't support jiter as an encoding backend
    if encoder == "jiter":
        encoder = "pydantic_core"

    settings.JSON_ENCODER = encoder
    settings.JSON_DECODER = decoder

    return encoder, decoder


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
    money = Money(Decimal("10.23"), "USD")

    # when
    encoded = json_encode(
        {"int": 123, "money": money}, default=CustomJsonEncoder().default
    )

    # then
    assert json.loads(encoded) == {
        "int": 123,
        "money": {
            "_type": "Money",
            "amount": "10.23",
            "currency": "USD",
        },
    }


def test_encode_unsupported_value(json_backend):
    expected_err_cls = TypeError

    if json_backend[0] == "pydantic_core":
        expected_err_cls = pydantic_core.PydanticSerializationError

    with pytest.raises(expected_err_cls):
        json_encode(object())


@pytest.mark.parametrize(
    ("_case", "body"),
    [
        ("malformed_text", '{"items":'),
        ("malformed_bytes", b'{"items":'),
    ],
)
def test_decode_invalid_json(_case, body, json_backend):
    expected_err_cls = json.JSONDecodeError

    if json_backend[1] == "jiter":
        expected_err_cls = ValueError

    with pytest.raises(expected_err_cls):
        json_decode(body)


@pytest.mark.parametrize(
    ("_case", "backend", "options", "expected"),
    [
        ("meteorjson: default OPT_UTC_Z", "meteorjson", {}, "2026-01-02T03:04:05Z"),
        (
            "meteorjson: explicit no options",
            "meteorjson",
            {"option": 0},
            "2026-01-02T03:04:05+00:00",
        ),
        (
            "meteorjson: explicit OPT_UTC_Z",
            "meteorjson",
            {"option": meteorjson.OPT_UTC_Z},
            "2026-01-02T03:04:05Z",
        ),
        ("pydantic_core: default options", "pydantic_core", {}, "2026-01-02T03:04:05Z"),
    ],
)
def test_non_builtin_backends_datetime(
    _case, backend: str, options: dict, expected: str, settings
):
    # given
    settings.JSON_ENCODER = backend
    timestamp = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)

    # when
    encoded = json_encode({"timestamp": timestamp}, **options)

    # then
    assert json.loads(encoded) == {"timestamp": expected}


@pytest.mark.parametrize("backend", ["meteorjson", "jiter"])
@pytest.mark.parametrize(
    ("_case", "body"),
    [
        ("nan", "NaN"),
        ("positive_infinity", "Infinity"),
        ("negative_infinity", "-Infinity"),
    ],
)
def test_non_builtin_backends_reject_non_finite_numbers(_case, backend, body, settings):
    # given
    settings.JSON_DECODER = backend

    expected_err_cls = json.JSONDecodeError

    if backend == "jiter":
        expected_err_cls = ValueError

    # when / then
    with pytest.raises(expected_err_cls):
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
