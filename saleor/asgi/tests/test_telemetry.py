from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from asgiref.typing import ASGIReceiveCallable, ASGISendCallable
from opentelemetry.semconv.attributes import http_attributes, url_attributes
from opentelemetry.trace import SpanKind, StatusCode

from ...asgi.telemetry import get_headers, get_hostname, telemetry_middleware
from ...core.telemetry import tracer
from ...core.telemetry.saleor_attributes import SALEOR_ENVIRONMENT_DOMAIN
from ...tests.utils import get_span_by_name


@pytest.mark.parametrize(
    ("scope", "expected"),
    [
        ({"type": "http", "headers": [(b"host", b"example.com")]}, "example.com"),
        (
            {"type": "http", "headers": [(b"host", b"example.com:8000")]},
            "example.com:8000",
        ),
        ({"type": "http", "headers": [(b"HOST", b"EXAMPLE.COM")]}, "example.com"),
    ],
)
def test_get_hostname_with_http_request(scope, expected):
    # when
    result = get_hostname(scope)  # type: ignore[call-arg]

    # then
    assert result == expected


def test_get_hostname_with_non_http_request():
    # given
    scope = {
        "type": "websocket",
        "headers": [
            (b"host", b"example.com"),
        ],
    }

    # when
    result = get_hostname(scope)  # type: ignore[call-arg]

    # then
    assert result == ""


def test_get_hostname_with_no_host_header():
    # given
    scope = {
        "type": "http",
        "headers": [
            (b"content-type", b"application/json"),
        ],
    }

    # when
    result = get_hostname(scope)  # type: ignore[call-arg]

    # then
    assert result == ""


@pytest.mark.asyncio
@patch("saleor.asgi.telemetry.set_global_attributes")
async def test_telemetry_middleware(mock_set_global_attrs):
    # given
    mock_set_global_attrs.return_value = MagicMock()
    mock_app = AsyncMock(return_value=None)

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/graphql/",
        "headers": [
            (b"host", b"example.com"),
        ],
    }
    receive = MagicMock(spec=ASGIReceiveCallable)
    send = MagicMock(spec=ASGISendCallable)

    # when
    middleware = telemetry_middleware(mock_app)
    await middleware(scope, receive, send)  # type: ignore[call-arg]

    # then
    mock_set_global_attrs.assert_called_once()
    assert SALEOR_ENVIRONMENT_DOMAIN in mock_set_global_attrs.call_args[0][0]
    assert (
        mock_set_global_attrs.call_args[0][0][SALEOR_ENVIRONMENT_DOMAIN]
        == "example.com"
    )

    # verify that the wrapped application was called with the same scope and receive
    mock_app.assert_called_once()
    assert mock_app.call_args.args[:2] == (scope, receive)


UNTRACED_PATH = "/untraced/"


def build_http_scope(path="/graphql/", method="POST", headers=None):
    return {
        "type": "http",
        "method": method,
        "path": path,
        "headers": [(b"host", b"example.com"), *(headers or [])],
    }


def build_asgi_app(status=200, child_span_name=None, inner_headers=None):
    """Return an ASGI app that responds with the given status.

    When `child_span_name` is given, the app opens a span with that name the way the
    GraphQL view does: it first tries to extract the trace context from
    `inner_headers`.
    """

    async def app(scope, receive, send):
        if child_span_name:
            with (
                tracer.extract_context(inner_headers or {}) as context,
                tracer.start_as_current_span(child_span_name, context=context),
            ):
                pass
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [],
                "trailers": False,
            }
        )
        await send({"type": "http.response.body", "body": b"", "more_body": False})

    return app


def test_get_headers_joins_repeated_headers():
    # given
    scope = {
        "type": "http",
        "headers": [
            (b"Tracestate", b"a=1"),
            (b"tracestate", b"b=2"),
            (b"traceparent", b"value"),
        ],
    }

    # when
    result = get_headers(scope)  # type: ignore[arg-type]

    # then
    assert result == {"tracestate": "a=1,b=2", "traceparent": "value"}


async def test_telemetry_middleware_traces_request(get_test_spans):
    # given
    method = "POST"
    path = "/graphql/"
    status = 200
    send = AsyncMock()
    middleware = telemetry_middleware(build_asgi_app(status=status))

    # when
    await middleware(build_http_scope(path, method), MagicMock(), send)

    # then
    span = get_span_by_name(get_test_spans(), f"HTTP {method}")
    assert span.kind == SpanKind.INTERNAL
    assert span.parent is None
    assert span.status.status_code == StatusCode.UNSET
    assert span.attributes[http_attributes.HTTP_REQUEST_METHOD] == method
    assert span.attributes[url_attributes.URL_PATH] == path
    assert span.attributes[http_attributes.HTTP_RESPONSE_STATUS_CODE] == status
    assert span.attributes[SALEOR_ENVIRONMENT_DOMAIN] == "example.com"
    assert send.await_count == 2


@pytest.mark.parametrize(
    ("_case", "status", "expected_status_code"),
    [
        ("client error", 404, StatusCode.UNSET),
        ("server error", 500, StatusCode.ERROR),
        ("service unavailable", 503, StatusCode.ERROR),
    ],
)
async def test_telemetry_middleware_sets_span_status(
    _case, status, expected_status_code, get_test_spans
):
    # given
    middleware = telemetry_middleware(build_asgi_app(status=status))

    # when
    await middleware(build_http_scope(method="GET"), MagicMock(), AsyncMock())

    # then
    span = get_span_by_name(get_test_spans(), "HTTP GET")
    assert span.status.status_code == expected_status_code
    assert span.attributes[http_attributes.HTTP_RESPONSE_STATUS_CODE] == status


async def test_telemetry_middleware_continues_incoming_trace(get_test_spans):
    # given
    trace_id = "0af7651916cd43dd8448eb211c80319c"
    parent_span_id = "b7ad6b7169203331"
    traceparent = f"00-{trace_id}-{parent_span_id}-01"
    scope = build_http_scope(headers=[(b"traceparent", traceparent.encode())])
    middleware = telemetry_middleware(build_asgi_app())

    # when
    await middleware(scope, MagicMock(), AsyncMock())

    # then
    span = get_span_by_name(get_test_spans(), "HTTP POST")
    assert span.context.trace_id == int(trace_id, 16)
    assert span.parent.span_id == int(parent_span_id, 16)
    assert span.parent.is_remote is True


async def test_telemetry_middleware_is_parent_of_application_spans(get_test_spans):
    # given
    child_span_name = "/graphql/"
    traceparent = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"
    scope = build_http_scope(headers=[(b"traceparent", traceparent.encode())])
    # The view sees the same header, but must not continue it a second time.
    app = build_asgi_app(
        child_span_name=child_span_name, inner_headers={"traceparent": traceparent}
    )
    middleware = telemetry_middleware(app)

    # when
    await middleware(scope, MagicMock(), AsyncMock())

    # then
    spans = get_test_spans()
    request_span = get_span_by_name(spans, "HTTP POST")
    child_span = get_span_by_name(spans, child_span_name)
    assert child_span.parent.span_id == request_span.context.span_id
    assert child_span.context.trace_id == request_span.context.trace_id


@pytest.mark.parametrize(
    ("_case", "scope"),
    [
        ("untraced path", build_http_scope(path=UNTRACED_PATH, method="GET")),
        ("lifespan", {"type": "lifespan"}),
        ("websocket", {"type": "websocket", "path": "/graphql/", "headers": []}),
    ],
)
async def test_telemetry_middleware_skips_span(_case, scope, get_test_spans, settings):
    # given
    settings.TELEMETRY_UNTRACED_PATHS = [UNTRACED_PATH]
    app = AsyncMock(return_value=None)
    receive = MagicMock()
    send = MagicMock()
    middleware = telemetry_middleware(app)

    # when
    await middleware(scope, receive, send)

    # then
    assert get_test_spans() == ()
    app.assert_awaited_once_with(scope, receive, send)
