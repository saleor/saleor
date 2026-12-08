import logging
from functools import lru_cache
from typing import TYPE_CHECKING, Any, NamedTuple, Union

from django.conf import settings
from graphql import parse
from graphql.error import GraphQLSyntaxError
from graphql.language.ast import BooleanValue, OperationDefinition, Variable
from promise import Promise

from ...app.models import App
from ...core.taxes import TaxCalculationSkipped, TaxData, TaxDataError
from ...webhook.transport.synchronous.transport import (
    trigger_webhook_sync_promise,
)
from ...webhook.utils import get_webhooks_for_event
from ..utils import get_tax_app_address_id
from .parser import parse_tax_data
from .subscription import get_tax_subscription_field

if TYPE_CHECKING:
    from ...account.models import User
    from ...app.models import App
    from ...checkout.models import Checkout
    from ...order.models import Order
    from ...webhook.models import Webhook

logger = logging.getLogger(__name__)


class TaxWebhookRequirements(NamedTuple):
    """Conditions a taxable object must meet to be sent to a tax webhook."""

    require_lines: bool = False
    require_address: bool = False


@lru_cache(maxsize=256)
def get_tax_webhook_requirements(subscription_query: str) -> TaxWebhookRequirements:
    """Read `requireLines` / `requireAddress` arguments from a tax subscription.

    A variable argument resolves to its default value, because webhook subscriptions
    run without variables. Omitted or `null` arguments, variables without a default,
    and subscriptions using the `event` field keep the legacy behavior: the webhook is
    always called. The query is validated when the
    webhook is saved, and the result depends only on the query string, so caching it
    in the process is safe.
    """
    try:
        document = parse(subscription_query)
    except GraphQLSyntaxError:
        return TaxWebhookRequirements()
    field = get_tax_subscription_field(document)
    if field is None:
        return TaxWebhookRequirements()
    variable_defaults = {
        variable_definition.variable.name.value: variable_definition.default_value
        for definition in document.definitions
        if isinstance(definition, OperationDefinition)
        for variable_definition in definition.variable_definitions or []
    }
    arguments = {}
    for argument in field.arguments or []:
        value = argument.value
        if isinstance(value, Variable):
            value = variable_defaults.get(value.name.value)
        if isinstance(value, BooleanValue):
            arguments[argument.name.value] = value.value
    return TaxWebhookRequirements(
        require_lines=arguments.get("requireLines") is True,
        require_address=arguments.get("requireAddress") is True,
    )


def should_skip_tax_webhook(
    webhook: "Webhook", lines_count: int, has_address: bool
) -> bool:
    if not webhook.subscription_query:
        return False
    requirements = get_tax_webhook_requirements(webhook.subscription_query)
    skip = (requirements.require_lines and lines_count == 0) or (
        requirements.require_address and not has_address
    )
    if skip:
        logger.debug(
            "Tax webhook %s skipped: requirements of its subscription are not met.",
            webhook.pk,
        )
    return skip


def get_taxes(
    taxable_object: Union["Checkout", "Order"],
    event_type: str,
    app_identifier: str | None,
    static_payload: str,
    lines_count: int,
    requestor: Union["App", "User", None],
) -> Promise[TaxData | None]:
    has_address = get_tax_app_address_id(taxable_object) is not None
    if app_identifier:
        return get_taxes_for_app_identifier(
            event_type=event_type,
            app_identifier=app_identifier,
            expected_lines_count=lines_count,
            has_address=has_address,
            subscribable_object=taxable_object,
            requestor=requestor,
            static_payload=static_payload,
        )
    return get_taxes_from_all_webhooks(
        event_type=event_type,
        expected_lines_count=lines_count,
        has_address=has_address,
        static_payload=static_payload,
        subscribable_object=taxable_object,
        requestor=requestor,
    )


def get_taxes_for_app_identifier(
    event_type: str,
    app_identifier: str,
    static_payload: str,
    expected_lines_count: int,
    has_address: bool,
    subscribable_object: Union["Checkout", "Order"],
    requestor: Union["App", "User", None],
) -> Promise[TaxData | None]:
    app = (
        App.objects.using(settings.DATABASE_CONNECTION_REPLICA_NAME)
        .filter(
            identifier=app_identifier,
            is_active=True,
        )
        .order_by("-created_at")
        .first()
    )

    if app is None:
        msg = "Configured tax app doesn't exist."
        logger.warning(msg)
        return Promise.reject(TaxDataError(msg))

    webhook = get_webhooks_for_event(event_type, apps_ids=[app.id]).first()
    if webhook is None:
        msg = "Configured tax app's webhook for taxes calculation doesn't exists."
        logger.warning(msg)
        return Promise.reject(TaxDataError(msg))

    if should_skip_tax_webhook(webhook, expected_lines_count, has_address):
        return Promise.reject(TaxCalculationSkipped("Tax calculation skipped."))

    tax_webhook_promise = trigger_webhook_sync_promise(
        event_type=event_type,
        webhook=webhook,
        static_payload=static_payload,
        allow_replica=False,
        subscribable_object=subscribable_object,
        requestor=requestor,
    )

    def process_response(response_data):
        try:
            tax_data = parse_tax_data(event_type, response_data, expected_lines_count)
            return Promise.resolve(tax_data)
        except TaxDataError as e:
            return Promise.reject(e)

    return tax_webhook_promise.then(process_response)


def get_taxes_from_all_webhooks(
    event_type: str,
    static_payload: str,
    expected_lines_count: int,
    has_address: bool,
    subscribable_object: Union["Checkout", "Order"],
    requestor: Union["App", "User", None],
) -> Promise[TaxData | None]:
    webhooks = get_webhooks_for_event(event_type)

    logger.warning(
        "Missing tax configuration for channel: %s. All tax sync webhooks "
        "will be triggered. This will stop working in future releases. "
        "Make sure to configure tax webhooks for each channel.",
        subscribable_object.channel.slug,
    )

    tax_webhook_promises = []
    for webhook in webhooks:
        if should_skip_tax_webhook(webhook, expected_lines_count, has_address):
            continue
        tax_webhook_promises.append(
            trigger_webhook_sync_promise(
                event_type=event_type,
                webhook=webhook,
                static_payload=static_payload,
                allow_replica=False,
                subscribable_object=subscribable_object,
                requestor=requestor,
            )
        )

    def process_responses(response_data: list[Any]) -> TaxData | None:
        for response in response_data:
            try:
                parsed_response = parse_tax_data(
                    event_type, response, expected_lines_count
                )
                return parsed_response

            except TaxDataError:
                continue
        return None

    return Promise.all(tax_webhook_promises).then(process_responses)
