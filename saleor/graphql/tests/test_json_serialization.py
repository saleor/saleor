import json
from decimal import Decimal

import pytest

from ..views import GraphQLView, JsonResponse
from .utils import get_graphql_content

pytestmark = pytest.mark.parametrize(
    ("_case", "encoder", "decoder"),
    [
        ("builtin", "builtin", "builtin"),
        ("meteorjson", "meteorjson", "meteorjson"),
        ("builtin_to_meteorjson", "builtin", "meteorjson"),
        ("meteorjson_to_builtin", "meteorjson", "builtin"),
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
