import ast
import json
import logging
from typing import TYPE_CHECKING, Optional

from django_countries import countries
from prices import Money

from ..checkout.models import Checkout, CheckoutDelivery
from ..core.db.connection import allow_writer
from ..shipping.interface import ExcludedShippingMethod
from ..tax.models import TaxClass
from .interface import ShippingMethodData

if TYPE_CHECKING:
    from .models import ShippingMethod, ShippingMethodChannelListing


logger = logging.getLogger(__name__)


def default_shipping_zone_exists(zone_pk=None):
    from .models import ShippingZone

    return ShippingZone.objects.exclude(pk=zone_pk).filter(default=True)


def get_countries_without_shipping_zone():
    """Return countries that are not assigned to any shipping zone."""
    from .models import ShippingZone

    covered_countries = set()
    for zone in ShippingZone.objects.all():
        covered_countries.update({c.code for c in zone.countries})
    return (country[0] for country in countries if country[0] not in covered_countries)


def convert_to_shipping_method_data(
    shipping_method: "ShippingMethod",
    listing: "ShippingMethodChannelListing",
    tax_class: Optional["TaxClass"] = None,
) -> "ShippingMethodData":
    price = listing.price
    minimum_order_price = listing.minimum_order_price
    maximum_order_price = listing.maximum_order_price

    if not tax_class:
        # Tax class should be passed as argument, this is a fallback.
        # TODO: load tax_class with data loader and pass as an argument
        with allow_writer():
            tax_class = shipping_method.tax_class
    return ShippingMethodData(
        id=str(shipping_method.id),
        name=shipping_method.name,
        description=shipping_method.description,
        type=shipping_method.type,
        minimum_order_weight=shipping_method.minimum_order_weight,
        maximum_order_weight=shipping_method.maximum_order_weight,
        maximum_delivery_days=shipping_method.maximum_delivery_days,
        minimum_delivery_days=shipping_method.minimum_delivery_days,
        metadata=shipping_method.metadata,
        private_metadata=shipping_method.private_metadata,
        price=price,
        tax_class=tax_class,
        minimum_order_price=minimum_order_price,
        maximum_order_price=maximum_order_price,
    )


def _decode_cached_rich_text(description: str) -> dict[str, object] | str:
    """Return the rich-text dict cached for a built-in method, or the text unchanged.

    Deliveries cached before descriptions were stored as JSON hold the Python repr
    of the dict, which `ast.literal_eval` reads without evaluating code.
    """
    for decode in (json.loads, ast.literal_eval):
        try:
            decoded = decode(description)
        except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
            continue
        if isinstance(decoded, dict):
            return decoded
    return description


def convert_checkout_delivery_to_shipping_method_data(
    checkout_delivery: CheckoutDelivery,
) -> "ShippingMethodData":
    description: dict[str, object] | str | None = checkout_delivery.description
    if not checkout_delivery.is_external and checkout_delivery.description:
        description = _decode_cached_rich_text(checkout_delivery.description)
    return ShippingMethodData(
        id=checkout_delivery.shipping_method_id,
        name=checkout_delivery.name,
        description=description,
        maximum_delivery_days=checkout_delivery.maximum_delivery_days,
        minimum_delivery_days=checkout_delivery.minimum_delivery_days,
        metadata=checkout_delivery.metadata,
        private_metadata=checkout_delivery.private_metadata,
        price=Money(checkout_delivery.price_amount, checkout_delivery.currency),
        active=all([checkout_delivery.active, checkout_delivery.is_valid]),
        message=checkout_delivery.message or "",
        tax_class=TaxClass(
            id=checkout_delivery.tax_class_id,
            name=checkout_delivery.tax_class_name or "",
            metadata=checkout_delivery.tax_class_metadata,
            private_metadata=checkout_delivery.tax_class_private_metadata,
        ),
    )


def convert_shipping_method_data_to_checkout_delivery(
    shipping_method_data: ShippingMethodData, checkout: Checkout
) -> CheckoutDelivery:
    tax_class_details = {}
    if shipping_method_data.tax_class:
        tax_class_details = {
            "tax_class_id": shipping_method_data.tax_class.id,
            "tax_class_name": shipping_method_data.tax_class.name,
            "tax_class_metadata": shipping_method_data.tax_class.metadata,
            "tax_class_private_metadata": shipping_method_data.tax_class.private_metadata,
        }
    shipping_method_is_external = shipping_method_data.is_external
    built_in_shipping_method_id = (
        int(shipping_method_data.id) if not shipping_method_is_external else None
    )
    external_shipping_method_id = (
        shipping_method_data.id if shipping_method_is_external else None
    )

    description = shipping_method_data.description
    # CheckoutDelivery stores the rich text in a TextField.
    stored_description = (
        json.dumps(description) if isinstance(description, dict) else description
    )
    return CheckoutDelivery(
        checkout=checkout,
        external_shipping_method_id=external_shipping_method_id,
        built_in_shipping_method_id=built_in_shipping_method_id,
        name=shipping_method_data.name or "",
        description=stored_description,
        price_amount=shipping_method_data.price.amount,
        currency=shipping_method_data.price.currency,
        maximum_delivery_days=shipping_method_data.maximum_delivery_days,
        minimum_delivery_days=shipping_method_data.minimum_delivery_days,
        metadata=shipping_method_data.metadata,
        private_metadata=shipping_method_data.private_metadata,
        active=shipping_method_data.active,
        message=shipping_method_data.message,
        is_valid=True,
        is_external=shipping_method_is_external,
        **tax_class_details,
    )


def initialize_shipping_method_active_status(
    shipping_methods: list["ShippingMethodData"],
    excluded_methods: list["ExcludedShippingMethod"],
):
    reason_map = {str(method.id): method.reason for method in excluded_methods}
    for instance in shipping_methods:
        instance.active = True
        instance.message = ""
        reason = reason_map.get(str(instance.id))
        if reason is not None:
            instance.active = False
            instance.message = reason
