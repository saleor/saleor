from ...webhook.event_types import WebhookEventAsyncType
from ..core.utils import WebhookEventInfo

STOCK_QUANTITY_CHANGED_WEBHOOK_EVENTS_INFO = [
    WebhookEventInfo(
        type=WebhookEventAsyncType.PRODUCT_VARIANT_STOCK_UPDATED,
        description="A product variant stock is updated.",
    ),
    WebhookEventInfo(
        type=WebhookEventAsyncType.PRODUCT_VARIANT_BACK_IN_STOCK,
        description=(
            "A product variant stock transitioned from no availability "
            "to available quantity."
        ),
    ),
    WebhookEventInfo(
        type=WebhookEventAsyncType.PRODUCT_VARIANT_OUT_OF_STOCK,
        description=(
            "A product variant stock transitioned from available "
            "quantity to no availability."
        ),
    ),
    WebhookEventInfo(
        type=WebhookEventAsyncType.PRODUCT_VARIANT_BACK_IN_STOCK_IN_CHANNEL,
        description=(
            "A product variant is back in stock in a channel "
            "(non click-and-collect warehouses)."
            "\n\nNote: Triggered only when the "
            "`useLegacyShippingZoneStockAvailability` shop setting is "
            "disabled."
        ),
    ),
    WebhookEventInfo(
        type=WebhookEventAsyncType.PRODUCT_VARIANT_OUT_OF_STOCK_IN_CHANNEL,
        description=(
            "A product variant is out of stock in a channel "
            "(non click-and-collect warehouses)."
            "\n\nNote: Triggered only when the "
            "`useLegacyShippingZoneStockAvailability` shop setting is "
            "disabled."
        ),
    ),
    WebhookEventInfo(
        type=(
            WebhookEventAsyncType.PRODUCT_VARIANT_BACK_IN_STOCK_FOR_CLICK_AND_COLLECT
        ),
        description=(
            "A product variant is back in stock in a channel "
            "(click-and-collect warehouses)."
            "\n\nNote: Triggered only when the "
            "`useLegacyShippingZoneStockAvailability` shop setting is "
            "disabled."
        ),
    ),
    WebhookEventInfo(
        type=(WebhookEventAsyncType.PRODUCT_VARIANT_OUT_OF_STOCK_FOR_CLICK_AND_COLLECT),
        description=(
            "A product variant is out of stock in a channel "
            "(click-and-collect warehouses)."
            "\n\nNote: Triggered only when the "
            "`useLegacyShippingZoneStockAvailability` shop setting is "
            "disabled."
        ),
    ),
]
