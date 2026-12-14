from collections.abc import Iterable
from functools import partial
from typing import TYPE_CHECKING

from ...account.models import User
from ...app.models import App
from ...core.utils.events import call_event
from ...webhook.event_types import WebhookEventAsyncType
from ...webhook.transport.asynchronous.transport import (
    WebhookPayloadData,
    trigger_webhooks_async,
    trigger_webhooks_async_for_multiple_objects,
)
from ...webhook.utils import get_webhooks_for_event
from ..channel_stock_availability import trigger_channel_stock_availability_events
from .payloads import generate_product_variant_with_stock_payload

if TYPE_CHECKING:
    from django.db.models import QuerySet

    from ...site.models import SiteSettings
    from ...webhook.models import Webhook
    from ..models import Stock


T_REQUESTOR = User | App | None


def trigger_product_variant_out_of_stock(
    stock: "Stock",
    requestor: T_REQUESTOR,
    webhooks: "QuerySet[Webhook] | None" = None,
) -> None:
    event_type = WebhookEventAsyncType.PRODUCT_VARIANT_OUT_OF_STOCK
    if webhooks is None:
        webhooks = get_webhooks_for_event(event_type)
    if not webhooks:
        return
    legacy_data_generator = partial(
        generate_product_variant_with_stock_payload, [stock], requestor
    )
    trigger_webhooks_async(
        None,
        event_type,
        webhooks,
        subscribable_object=stock,
        requestor=requestor,
        legacy_data_generator=legacy_data_generator,
    )


def trigger_product_variant_back_in_stock(
    stock: "Stock",
    requestor: T_REQUESTOR,
    webhooks: "QuerySet[Webhook] | None" = None,
) -> None:
    event_type = WebhookEventAsyncType.PRODUCT_VARIANT_BACK_IN_STOCK
    if webhooks is None:
        webhooks = get_webhooks_for_event(event_type)
    if not webhooks:
        return
    legacy_data_generator = partial(
        generate_product_variant_with_stock_payload, [stock], requestor
    )
    trigger_webhooks_async(
        None,
        event_type,
        webhooks,
        subscribable_object=stock,
        requestor=requestor,
        legacy_data_generator=legacy_data_generator,
    )


def _trigger_for_stocks(
    event_type: str,
    stocks: Iterable["Stock"],
    requestor: T_REQUESTOR,
    webhooks: "QuerySet[Webhook] | None",
) -> None:
    """Trigger `event_type` with one delivery per stock, submitted as one batch."""
    if webhooks is None:
        webhooks = get_webhooks_for_event(event_type)
    if not webhooks:
        return
    webhook_payloads_data = [
        WebhookPayloadData(
            subscribable_object=stock,
            legacy_data_generator=partial(
                generate_product_variant_with_stock_payload, [stock], requestor
            ),
            data=None,
        )
        for stock in stocks
    ]
    trigger_webhooks_async_for_multiple_objects(
        event_type,
        webhooks,
        webhook_payloads_data=webhook_payloads_data,
        requestor=requestor,
    )


def trigger_product_variant_stocks_updated(
    stocks: Iterable["Stock"],
    requestor: T_REQUESTOR,
    webhooks: "QuerySet[Webhook] | None" = None,
) -> None:
    _trigger_for_stocks(
        WebhookEventAsyncType.PRODUCT_VARIANT_STOCK_UPDATED,
        stocks,
        requestor,
        webhooks,
    )


def trigger_product_variant_back_in_stock_for_stocks(
    stocks: Iterable["Stock"],
    requestor: T_REQUESTOR,
    webhooks: "QuerySet[Webhook] | None" = None,
) -> None:
    _trigger_for_stocks(
        WebhookEventAsyncType.PRODUCT_VARIANT_BACK_IN_STOCK,
        stocks,
        requestor,
        webhooks,
    )


def trigger_product_variant_out_of_stock_for_stocks(
    stocks: Iterable["Stock"],
    requestor: T_REQUESTOR,
    webhooks: "QuerySet[Webhook] | None" = None,
) -> None:
    _trigger_for_stocks(
        WebhookEventAsyncType.PRODUCT_VARIANT_OUT_OF_STOCK,
        stocks,
        requestor,
        webhooks,
    )


def trigger_stock_quantity_changed_events(
    stock_quantity_changes: list[tuple["Stock", int]],
    site_settings: "SiteSettings",
    requestor: T_REQUESTOR,
) -> None:
    """Fire webhook events for stocks whose quantity was set.

    `stock_quantity_changes` pairs each saved stock with its quantity from before
    the change, with each stock listed once. Fires PRODUCT_VARIANT_STOCK_UPDATED
    for every stock, back-in-stock / out-of-stock for stocks whose available
    quantity crossed zero, and the channel-scoped variants for channels whose
    availability crossed zero over the whole batch. Each event is submitted as
    one batch, on commit when called inside a transaction.
    """
    if not stock_quantity_changes:
        return

    stocks: list[Stock] = []
    back_in_stock_stocks: list[Stock] = []
    out_of_stock_stocks: list[Stock] = []
    for stock, previous_quantity in stock_quantity_changes:
        stocks.append(stock)
        previous_available = previous_quantity - stock.quantity_allocated
        available = stock.quantity - stock.quantity_allocated
        if previous_available <= 0 < available:
            back_in_stock_stocks.append(stock)
        elif previous_available > 0 >= available:
            out_of_stock_stocks.append(stock)

    call_event(
        trigger_product_variant_stocks_updated,
        stocks,
        webhooks=get_webhooks_for_event(
            WebhookEventAsyncType.PRODUCT_VARIANT_STOCK_UPDATED
        ),
        requestor=requestor,
    )
    if back_in_stock_stocks:
        call_event(
            trigger_product_variant_back_in_stock_for_stocks,
            back_in_stock_stocks,
            webhooks=get_webhooks_for_event(
                WebhookEventAsyncType.PRODUCT_VARIANT_BACK_IN_STOCK
            ),
            requestor=requestor,
        )
    if out_of_stock_stocks:
        call_event(
            trigger_product_variant_out_of_stock_for_stocks,
            out_of_stock_stocks,
            webhooks=get_webhooks_for_event(
                WebhookEventAsyncType.PRODUCT_VARIANT_OUT_OF_STOCK
            ),
            requestor=requestor,
        )

    # A channel's availability can only cross zero when some stock in it did.
    if back_in_stock_stocks or out_of_stock_stocks:
        call_event(
            trigger_channel_stock_availability_events,
            stock_quantity_changes,
            site_settings,
            requestor=requestor,
        )
