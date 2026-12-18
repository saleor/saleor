import json
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal
from uuid import UUID

import graphene
import pytest
from django.core.exceptions import ImproperlyConfigured
from graphql.backend.core import GraphQLCoreBackend

from ..core.scalars import JSON
from ..views import GraphQLView, JsonResponse
from .utils import get_graphql_content

pytestmark = pytest.mark.parametrize(
    ("_case", "encoder", "decoder"),
    [
        ("builtin", "builtin", "builtin"),
        ("meteorjson", "meteorjson", "meteorjson"),
        ("builtin_to_meteorjson", "builtin", "meteorjson"),
        ("meteorjson_to_builtin", "meteorjson", "builtin"),
        ("pydantic_core_to_builtin", "pydantic_core", "builtin"),
        ("builtin_to_jiter", "builtin", "jiter"),
        ("meteorjson_to_jiter", "meteorjson", "jiter"),
        ("pydantic_core_to_meteorjson", "pydantic_core", "meteorjson"),
        ("pydantic_core_to_jiter", "pydantic_core", "jiter"),
    ],
)


@pytest.fixture(autouse=True)
def json_backends(settings, encoder, decoder):
    settings.JSON_ENCODER = encoder
    settings.JSON_DECODER = decoder


def test_graphql_request_and_response(_case, encoder, decoder, api_client):
    """Ensure request parsing and JSON responses are properly working."""

    # given
    type_name = "Product"
    query = """
        query TypeName($name: String!) {
            __type(name: $name) {
                name
            }
        }
    """

    # when
    response = api_client.post_graphql(query, {"name": type_name})

    # then
    assert response.status_code == 200
    content = get_graphql_content(response)
    assert content["data"] == {"__type": {"name": type_name}}


def test_response_serializes_decimal_and_unicode(_case, encoder, decoder):
    """Ensure the JsonResponse class properly handles decimal values."""

    # given
    amount = Decimal("12.34")
    name = "Za\u017c\u00f3\u0142\u0107 \U0001f6d2"

    # when
    response = JsonResponse({"amount": amount, "name": name})

    # then
    assert response["Content-Type"] == "application/json"
    assert json.loads(response.content) == {"amount": str(amount), "name": name}


@pytest.mark.parametrize(
    ("_value_case", "value", "expected"),
    [
        (
            "uuid",
            UUID("d79368c8-d47c-47e1-a072-08bca05e4d7b"),
            "d79368c8-d47c-47e1-a072-08bca05e4d7b",
        ),
        ("date", date(2026, 1, 2), "2026-01-02"),
        ("time", time(3, 4, 5), "03:04:05"),
        ("midnight", time(0, 0), "00:00:00"),
        ("time_with_microseconds", time(3, 4, 5, 123456), "03:04:05.123456"),
        (
            "naive_datetime",
            datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC).replace(tzinfo=None),
            "2026-01-02T03:04:05",
        ),
        (
            "utc_datetime",
            datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
            "2026-01-02T03:04:05Z",
        ),
        (
            "offset_datetime",
            datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone(timedelta(hours=2))),
            "2026-01-02T03:04:05+02:00",
        ),
    ],
)
def test_response_serializes_uuid_and_temporal_values(
    _case, encoder, decoder, _value_case, value, expected
):
    # when
    response = JsonResponse({"items": [{"value": value}]})

    # then
    assert response.status_code == 200
    assert json.loads(response.content) == {"items": [{"value": expected}]}


def test_response_datetime_precision(_case, encoder, decoder):
    # given
    timestamp = datetime(2026, 1, 2, 3, 4, 5, 123456, tzinfo=UTC)
    expected = "2026-01-02T03:04:05.123456Z"

    # when
    response = JsonResponse({"created": timestamp})

    # then
    assert json.loads(response.content) == {"created": expected}


class SerializationQuery(graphene.ObjectType):
    payload = JSON()


@pytest.mark.parametrize(
    ("_request_case", "batched"),
    [("single", False), ("batch", True)],
)
def test_graphql_response_serializes_uuid_and_datetime(
    _case, encoder, decoder, _request_case, batched, settings, rf, db
):
    # given
    settings.GRAPHQL_QUERY_MAX_COMPLEXITY = 0
    settings.GRAPHQL_BATCH_MAX_COUNT = 2
    identifier = UUID("d79368c8-d47c-47e1-a072-08bca05e4d7b")
    timestamp = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    payload = {"query": "{ payload }"}
    request = rf.post(
        "/graphql/",
        [payload, payload] if batched else payload,
        content_type="application/json",
    )
    view = GraphQLView(
        schema=graphene.Schema(query=SerializationQuery),
        backend=GraphQLCoreBackend(),
        root_value={"payload": {"items": [{"uuid": identifier, "created": timestamp}]}},
        middleware=[],
    )

    # when
    response = view._handle_query(request)

    # then
    expected = {
        "payload": {
            "items": [{"uuid": str(identifier), "created": "2026-01-02T03:04:05Z"}]
        }
    }
    assert response.status_code == 200
    if batched:
        content = json.loads(response.content)
        assert len(content) == 2
        assert [entry["data"] for entry in content] == [expected, expected]
        assert [entry.get("errors", []) for entry in content] == [[], []]
    else:
        content = get_graphql_content(response)
        assert content["data"] == expected


def test_unknown_encoder_reports_encoder_setting(_case, encoder, decoder, settings):
    # given
    unknown_encoder = "unknown"
    settings.JSON_ENCODER = unknown_encoder

    # when
    with pytest.raises(ImproperlyConfigured) as exc:
        JsonResponse({"value": "test"})

    # then
    assert exc.value.args == ("Unknown JSON encoding mode", unknown_encoder)


def test_parse_batched_request(_case, encoder, decoder, rf):
    """Ensure batch requests are properly decoded and response is properly encoded."""

    # given
    query = "{ __typename }"
    request = rf.post("/graphql/", [{"query": query}], content_type="application/json")

    # when
    body = GraphQLView.parse_body(request)

    # then
    assert body == [{"query": query}]


@pytest.mark.parametrize(
    ("_body_case", "body"),
    [("null", "null"), ("string", '"query"'), ("number", "1")],
)
def test_parse_request_rejects_non_object_or_list(
    _case, encoder, decoder, _body_case, body, rf
):
    """Invalid body types should be properly handled with both JSON backend."""

    # given
    request = rf.post("/graphql/", body, content_type="application/json")

    # when / then
    with pytest.raises(ValueError, match=r"^Invalid query\.$"):
        GraphQLView.parse_body(request)


def test_multipart_operations_and_file_map(_case, encoder, decoder, rf):
    """Multipart requests should be properly decoded."""

    # given
    query = "mutation Upload($file: Upload!) { upload(file: $file) }"
    file_key = "0"
    request = rf.post(
        "/graphql/",
        {
            "operations": json.dumps({"query": query, "variables": {"file": None}}),
            "map": json.dumps({file_key: ["variables.file"]}),
        },
    )

    # when
    data = GraphQLView.parse_body(request)
    params = GraphQLView.get_graphql_params(request, data)

    # then
    assert params == (query, {"file": file_key}, None)
