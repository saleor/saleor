from asgiref.typing import (
    ASGI3Application,
    ASGIReceiveCallable,
    ASGISendCallable,
    ASGISendEvent,
    HTTPScope,
    Scope,
)
from django.conf import settings
from opentelemetry.semconv.attributes import http_attributes, url_attributes
from opentelemetry.trace import StatusCode

from ..core.telemetry import saleor_attributes, set_global_attributes, tracer


def get_hostname(scope: Scope) -> str:
    if scope["type"] == "http":
        for header, value in scope["headers"]:
            if header.lower() == b"host":
                return value.decode("ascii").strip().lower()
    return ""


def get_headers(scope: HTTPScope) -> dict[str, str]:
    """Return the request headers as a carrier for trace context extraction.

    Repeated headers are joined with a comma, as HTTP allows for list-valued headers
    such as `tracestate`.
    """
    headers: dict[str, str] = {}
    for header, value in scope["headers"]:
        name = header.decode("latin1").lower()
        decoded_value = value.decode("latin1")
        if name in headers:
            headers[name] = f"{headers[name]},{decoded_value}"
        else:
            headers[name] = decoded_value
    return headers


def telemetry_middleware(application: ASGI3Application) -> ASGI3Application:
    async def telemetry_wrapper(
        scope: Scope, receive: ASGIReceiveCallable, send: ASGISendCallable
    ) -> None:
        with set_global_attributes(
            {saleor_attributes.SALEOR_ENVIRONMENT_DOMAIN: get_hostname(scope)}
        ):
            if (
                scope["type"] == "http"
                and scope["path"] not in settings.TELEMETRY_UNTRACED_PATHS
            ):
                return await traced_request(application, scope, receive, send)
            return await application(scope, receive, send)

    return telemetry_wrapper


async def traced_request(
    application: ASGI3Application,
    scope: HTTPScope,
    receive: ASGIReceiveCallable,
    send: ASGISendCallable,
) -> None:
    """Run the request inside a span that covers all of its handling.

    Everything the request does before and outside of the GraphQL view, such as
    other ASGI middlewares, Django middlewares and other views, gets this span as
    its parent instead of starting a trace of its own. The span continues the trace
    context sent with the request, and the `/graphql/` span becomes its child.
    """
    method = scope["method"]
    with (
        tracer.extract_context(get_headers(scope)) as context,
        tracer.start_as_current_span(f"HTTP {method}", context=context) as span,
    ):
        span.set_attribute(saleor_attributes.COMPONENT, "http")
        span.set_attribute(http_attributes.HTTP_REQUEST_METHOD, method)
        span.set_attribute(url_attributes.URL_PATH, scope["path"])

        async def send_with_status(message: ASGISendEvent) -> None:
            if message["type"] == "http.response.start":
                status_code = message["status"]
                span.set_attribute(
                    http_attributes.HTTP_RESPONSE_STATUS_CODE, status_code
                )
                if status_code >= 500:
                    span.set_status(StatusCode.ERROR)
            await send(message)

        return await application(scope, receive, send_with_status)
