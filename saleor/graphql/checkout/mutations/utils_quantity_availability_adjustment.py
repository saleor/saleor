from collections import defaultdict
from dataclasses import dataclass
from typing import Any, cast

import graphene
from django.core.exceptions import ValidationError

from ....checkout import models
from ....checkout.error_codes import CheckoutErrorCode
from ....checkout.fetch import CheckoutLineInfo
from ....product.models import ProductVariant
from ....warehouse.availability import (
    VariantQuantityAvailability,
    get_quantity_limit_error_message,
    get_stock_and_preorder_quantity_availability,
)
from .utils import CheckoutLineData


@dataclass
class CheckoutLineQuantityAdjustment:
    """Checkout line input whose quantity was reduced to the available quantity."""

    line_data: CheckoutLineData
    variant: ProductVariant
    channel_slug: str
    requested_quantity: int
    added_quantity: int
    available_quantity: int
    line: models.CheckoutLine | None = None


def get_lines_quantity_availability(
    variants,
    quantities,
    country,
    channel_slug,
    global_quantity_limit,
    *,
    calculate_stocks_with_shipping_zones: bool,
    delivery_method_info=None,
    allow_zero_quantity=False,
    existing_lines=None,
    replace=False,
    check_reservations=False,
) -> list[VariantQuantityAvailability]:
    """Clean quantities and return the availability of each checkout line variant.

    By default, zero quantity is not allowed,
    but if this validation is used for updating existing checkout lines,
    allow_zero_quantities can be set to True
    and checkout lines with this quantity can be later removed.
    """
    for quantity in quantities:
        if not allow_zero_quantity and quantity <= 0:
            raise ValidationError(
                {
                    "quantity": ValidationError(
                        "The quantity should be higher than zero.",
                        code=CheckoutErrorCode.ZERO_QUANTITY.value,
                    )
                }
            )

        if allow_zero_quantity and quantity < 0:
            raise ValidationError(
                {
                    "quantity": ValidationError(
                        "The quantity should be higher or equal zero.",
                        code=CheckoutErrorCode.ZERO_QUANTITY.value,
                    )
                }
            )
    return get_stock_and_preorder_quantity_availability(
        variants,
        country,
        quantities,
        channel_slug,
        global_quantity_limit,
        delivery_method_info=delivery_method_info,
        existing_lines=existing_lines,
        replace=replace,
        check_reservations=check_reservations,
        include_shipping_zones=calculate_stocks_with_shipping_zones,
    )


def check_lines_quantity(
    variants,
    quantities,
    country,
    channel_slug,
    global_quantity_limit,
    *,
    calculate_stocks_with_shipping_zones: bool,
    delivery_method_info=None,
    allow_zero_quantity=False,
    existing_lines=None,
    replace=False,
    check_reservations=False,
):
    """Clean quantities and check if stock is sufficient for each checkout line."""
    availability = get_lines_quantity_availability(
        variants,
        quantities,
        country,
        channel_slug,
        global_quantity_limit,
        calculate_stocks_with_shipping_zones=calculate_stocks_with_shipping_zones,
        delivery_method_info=delivery_method_info,
        allow_zero_quantity=allow_zero_quantity,
        existing_lines=existing_lines,
        replace=replace,
        check_reservations=check_reservations,
    )
    errors = get_quantity_availability_errors(availability, existing_lines)
    if errors:
        raise ValidationError({"quantity": errors})


def get_quantity_availability_errors(
    availability: list[VariantQuantityAvailability],
    existing_lines: list[CheckoutLineInfo] | None,
) -> list[ValidationError]:
    """Return one error for each variant that failed the quantity validation.

    Errors of stock-tracked variants come before the ones of preorder variants, and
    in each group quantity limit errors come before insufficient stock errors. This
    keeps the first error the same as when only the first failure was reported.
    """
    line_ids_by_variant_id: dict[int, list[str]] = defaultdict(list)
    for line_info in existing_lines or []:
        line_ids_by_variant_id[line_info.variant.pk].append(
            graphene.Node.to_global_id("CheckoutLine", line_info.line.pk)
        )

    errors: list[ValidationError] = []
    for is_preorder in (False, True):
        group = [item for item in availability if item.is_preorder is is_preorder]
        limit_errors = []
        stock_errors = []
        for item in group:
            params: dict[str, Any] = {
                "variants": [
                    graphene.Node.to_global_id("ProductVariant", item.variant.pk)
                ],
                "available_quantity": item.available_quantity,
            }
            if line_ids := line_ids_by_variant_id.get(item.variant.pk):
                params["lines"] = line_ids
            if item.exceeded_quantity_limit is not None:
                message = get_quantity_limit_error_message(
                    item.variant, item.exceeded_quantity_limit
                )
                limit_errors.append(
                    _quantity_validation_error(
                        message,
                        CheckoutErrorCode.QUANTITY_GREATER_THAN_LIMIT,
                        params,
                    )
                )
                continue
            for stock_data in item.insufficient_stock:
                message = (
                    f"Could not add items {stock_data.variant}. "
                    f"Only {max(stock_data.available_quantity, 0)} remaining in stock."
                )
                stock_errors.append(
                    _quantity_validation_error(
                        message, CheckoutErrorCode.INSUFFICIENT_STOCK, params
                    )
                )
        errors += limit_errors + stock_errors
    return errors


def _quantity_validation_error(
    message: str, code: CheckoutErrorCode, params: dict[str, Any]
) -> ValidationError:
    # ValidationError interpolates params into the message, so "%" from product
    # names has to be escaped.
    return ValidationError(message.replace("%", "%%"), code=code.value, params=params)


def clamp_lines_data_to_available_quantity(
    checkout_lines_data: list[CheckoutLineData],
    availability: list[VariantQuantityAvailability],
    channel_slug: str,
) -> list[CheckoutLineQuantityAdjustment]:
    """Reduce the quantities of lines data to what is available and return changes.

    The available quantity of a variant requested in many lines data is assigned to
    them in the order of `checkout_lines_data`. A line data reduced to zero adds
    nothing and keeps the quantity of an existing line.
    """
    remaining_by_variant_id: dict[str, int] = {}
    availability_by_variant_id: dict[str, VariantQuantityAvailability] = {}
    for item in availability:
        if item.is_valid or item.max_quantity is None:
            continue
        variant_id = str(item.variant.pk)
        remaining_by_variant_id[variant_id] = item.max_quantity
        availability_by_variant_id[variant_id] = item

    adjustments: list[CheckoutLineQuantityAdjustment] = []
    for line_data in checkout_lines_data:
        variant_id = str(line_data.variant_id)
        if variant_id not in remaining_by_variant_id:
            continue
        requested_quantity = line_data.quantity
        added_quantity = min(requested_quantity, remaining_by_variant_id[variant_id])
        remaining_by_variant_id[variant_id] -= added_quantity
        if added_quantity == requested_quantity:
            continue
        line_data.quantity = added_quantity
        if added_quantity == 0:
            line_data.quantity_to_update = False
        item = availability_by_variant_id[variant_id]
        adjustments.append(
            CheckoutLineQuantityAdjustment(
                line_data=line_data,
                variant=item.variant,
                channel_slug=channel_slug,
                requested_quantity=requested_quantity,
                added_quantity=added_quantity,
                available_quantity=cast(int, item.available_quantity),
            )
        )
    return adjustments


def lines_data_write_checkout(checkout_lines_data: list[CheckoutLineData]) -> bool:
    """Return whether adding the lines data writes anything to the checkout.

    Only a positive quantity creates or updates a line. A price override is written
    without one, but only to a line that already exists.
    """
    return any(
        (line_data.quantity_to_update and line_data.quantity > 0)
        or (
            line_data.line_id is not None
            and (
                line_data.custom_price_to_update
                or line_data.custom_price_reason_to_update
            )
        )
        for line_data in checkout_lines_data
    )
