from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import (
    TYPE_CHECKING,
    Any,
    NamedTuple,
    Optional,
)

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db.models import F, QuerySet, Sum
from django.db.models.functions import Coalesce

from ..checkout.error_codes import CheckoutErrorCode
from ..checkout.fetch import DeliveryMethodBase
from ..core.exceptions import InsufficientStock, InsufficientStockData
from ..product.models import ProductVariantChannelListing
from .models import Reservation, Stock, StockQuerySet
from .reservations import get_listings_reservations

if TYPE_CHECKING:
    from ..checkout.fetch import CheckoutLineInfo
    from ..checkout.models import CheckoutLine
    from ..order.models import OrderLine
    from ..product.models import Product, ProductVariant


class ChannelListingPreorderAvailbilityInfo(NamedTuple):
    preorder_quantity: int
    preorder_quantity_threshold: int
    listing_id: int


class VariantsChannelAvailbilityInfo(NamedTuple):
    variants_channel_availability: dict[int, ChannelListingPreorderAvailbilityInfo]
    variants_global_allocations: dict[int, int]
    all_variants_channel_listings: QuerySet[ProductVariantChannelListing]
    variant_channels: dict[int, list[ProductVariantChannelListing]]


def _get_available_quantity(
    stocks: StockQuerySet,
    checkout_lines: list["CheckoutLine"] | None = None,
    check_reservations: bool = False,
) -> int:
    results = stocks.annotate_available_quantity().aggregate(
        total_available_quantity=Coalesce(Sum("available_quantity"), 0),
    )
    total_available_quantity = results["total_available_quantity"]

    if check_reservations:
        quantity_reserved = get_reserved_stock_quantity(stocks, checkout_lines)
    else:
        quantity_reserved = 0

    return max(total_available_quantity - quantity_reserved, 0)


def check_stock_and_preorder_quantity(
    variant: "ProductVariant",
    country_code: str,
    channel_slug: str,
    quantity: int,
    *,
    include_shipping_zones: bool,
    checkout_lines: list["CheckoutLine"] | None = None,
    check_reservations: bool = False,
    order_line: Optional["OrderLine"] = None,
    database_connection_name: str = settings.DATABASE_CONNECTION_DEFAULT_NAME,
):
    """Validate if there is stock/preorder available for given variant.

    :raises InsufficientStock: when there is not enough items in stock for a variant
    or there is not enough available preorder items for a variant.
    """
    if variant.is_preorder_active():
        check_preorder_threshold_in_orders(
            variant,
            quantity,
            channel_slug,
            checkout_lines,
            check_reservations,
            database_connection_name=database_connection_name,
        )
    else:
        check_stock_quantity(
            variant,
            country_code,
            channel_slug,
            quantity,
            include_shipping_zones=include_shipping_zones,
            checkout_lines=checkout_lines,
            check_reservations=check_reservations,
            order_line=order_line,
            database_connection_name=database_connection_name,
        )


def check_stock_quantity(
    variant: "ProductVariant",
    country_code: str,
    channel_slug: str,
    quantity: int,
    *,
    include_shipping_zones: bool,
    checkout_lines: list["CheckoutLine"] | None = None,
    check_reservations: bool = False,
    order_line: Optional["OrderLine"] = None,
    database_connection_name: str = settings.DATABASE_CONNECTION_DEFAULT_NAME,
):
    """Validate if there is stock available for given variant in given channel.

    If so - returns None. If there is less stock then required raise InsufficientStock
    exception.
    """
    if variant.track_inventory:
        stocks = Stock.objects.using(database_connection_name).get_variant_stocks(
            channel_slug,
            variant,
            country_code=country_code,
            include_shipping_zones=include_shipping_zones,
        )
        if not stocks:
            raise InsufficientStock(
                [
                    InsufficientStockData(
                        variant=variant, available_quantity=0, order_line=order_line
                    )
                ]
            )

        available_quantity = _get_available_quantity(
            stocks, checkout_lines, check_reservations
        )
        if quantity > available_quantity:
            raise InsufficientStock(
                [
                    InsufficientStockData(
                        variant=variant, available_quantity=0, order_line=order_line
                    )
                ]
            )


@dataclass(frozen=True)
class VariantQuantityAvailability:
    """Outcome of validating the requested quantity of a single variant.

    `quantity` is in the caller's units: the quantity added to the existing line,
    or the new line quantity when the caller replaces it.
    `available_quantity` is the highest total quantity of the variant that the
    checkout can hold, `max_quantity` is the highest `quantity` that passes the
    validation. Both are `None` when the variant has no stock tracking, no preorder
    threshold and no quantity limit.
    """

    variant: "ProductVariant"
    quantity: int
    available_quantity: int | None
    max_quantity: int | None
    is_preorder: bool
    exceeded_quantity_limit: int | None = None
    insufficient_stock: list[InsufficientStockData] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return self.exceeded_quantity_limit is None and not self.insufficient_stock


def _build_variant_quantity_availability(
    variant: "ProductVariant",
    quantity: int,
    existing_quantity: int,
    *,
    is_preorder: bool,
    caps: list[int],
    exceeded_quantity_limit: int | None,
    insufficient_stock: list[InsufficientStockData],
) -> VariantQuantityAvailability:
    available_quantity = min(caps) if caps else None
    max_quantity = (
        max(available_quantity - existing_quantity, 0)
        if available_quantity is not None
        else None
    )
    return VariantQuantityAvailability(
        variant=variant,
        quantity=quantity,
        available_quantity=available_quantity,
        max_quantity=max_quantity,
        is_preorder=is_preorder,
        exceeded_quantity_limit=exceeded_quantity_limit,
        insufficient_stock=insufficient_stock,
    )


def raise_for_unavailable_quantity(
    availability: Iterable[VariantQuantityAvailability],
) -> None:
    """Raise the error of the first failed check, as the bulk checks always did.

    :raises ValidationError: when a variant exceeds its quantity limit.
    :raises InsufficientStock: when there is not enough items for a variant.
    """
    availability = list(availability)
    for item in availability:
        if item.exceeded_quantity_limit is not None:
            raise _quantity_limit_validation_error(
                item.variant, item.exceeded_quantity_limit
            )
    insufficient_stocks = [
        stock_data for item in availability for stock_data in item.insufficient_stock
    ]
    if insufficient_stocks:
        raise InsufficientStock(insufficient_stocks)


def get_quantity_limit_error_message(
    variant: "ProductVariant", quantity_limit: int
) -> str:
    return f"Cannot add more than {quantity_limit} times this item: {variant}."


def _quantity_limit_validation_error(
    variant: "ProductVariant", quantity_limit: int
) -> ValidationError:
    return ValidationError(
        {
            "quantity": ValidationError(
                get_quantity_limit_error_message(variant, quantity_limit),
                code=CheckoutErrorCode.QUANTITY_GREATER_THAN_LIMIT.value,
            )
        }
    )


def get_stock_and_preorder_quantity_availability(
    variants: Iterable["ProductVariant"],
    country_code: str,
    quantities: Iterable[int],
    channel_slug: str,
    global_quantity_limit: int | None,
    *,
    include_shipping_zones: bool,
    delivery_method_info: Optional["DeliveryMethodBase"] = None,
    additional_filter_lookup: dict[str, Any] | None = None,
    existing_lines: list["CheckoutLineInfo"] | None = None,
    replace: bool = False,
    check_reservations: bool = False,
) -> list[VariantQuantityAvailability]:
    """Return the availability of each variant, stock-tracked variants first."""
    (
        stock_variants,
        stock_quantities,
        preorder_variants,
        preorder_quantities,
    ) = _split_lines_for_trackable_and_preorder(variants, quantities)
    availability: list[VariantQuantityAvailability] = []
    if stock_variants:
        availability += get_stock_quantity_availability(
            stock_variants,
            country_code,
            stock_quantities,
            channel_slug,
            global_quantity_limit,
            include_shipping_zones=include_shipping_zones,
            delivery_method_info=delivery_method_info,
            additional_filter_lookup=additional_filter_lookup,
            existing_lines=existing_lines,
            replace=replace,
            check_reservations=check_reservations,
        )
    if preorder_variants:
        availability += _get_preorder_quantity_availability(
            preorder_variants,
            preorder_quantities,
            channel_slug,
            global_quantity_limit,
            existing_lines,
            replace,
            check_reservations,
        )
    return availability


def check_stock_and_preorder_quantity_bulk(
    variants: Iterable["ProductVariant"],
    country_code: str,
    quantities: Iterable[int],
    channel_slug: str,
    global_quantity_limit: int | None,
    *,
    include_shipping_zones: bool,
    delivery_method_info: Optional["DeliveryMethodBase"] = None,
    additional_filter_lookup: dict[str, Any] | None = None,
    existing_lines: list["CheckoutLineInfo"] | None = None,
    replace: bool = False,
    check_reservations: bool = False,
):
    """Validate if products are available for stocks/preorder.

    :raises InsufficientStock: when there is not enough items in stock for a variant
    or there is not enough available preorder items for a variant.
    """
    availability = get_stock_and_preorder_quantity_availability(
        variants,
        country_code,
        quantities,
        channel_slug,
        global_quantity_limit,
        include_shipping_zones=include_shipping_zones,
        delivery_method_info=delivery_method_info,
        additional_filter_lookup=additional_filter_lookup,
        existing_lines=existing_lines,
        replace=replace,
        check_reservations=check_reservations,
    )
    raise_for_unavailable_quantity(
        item for item in availability if not item.is_preorder
    )
    raise_for_unavailable_quantity(item for item in availability if item.is_preorder)


def _split_lines_for_trackable_and_preorder(
    variants: Iterable["ProductVariant"], quantities: Iterable[int]
) -> tuple[
    Iterable["ProductVariant"], Iterable[int], Iterable["ProductVariant"], Iterable[int]
]:
    """Return variants and quantities splitted by "is_preorder_active"."""
    stock_variants, stock_quantities = [], []
    preorder_variants, preorder_quantities = [], []

    for variant, quantity in zip(variants, quantities, strict=False):
        if variant.is_preorder_active():
            preorder_variants.append(variant)
            preorder_quantities.append(quantity)
        else:
            stock_variants.append(variant)
            stock_quantities.append(quantity)
    return (
        stock_variants,
        stock_quantities,
        preorder_variants,
        preorder_quantities,
    )


def _get_existing_quantities_by_variant(
    existing_lines: list["CheckoutLineInfo"] | None,
) -> dict[int, int]:
    """Return the quantity of each variant summed over all its checkout lines."""
    quantities: dict[int, int] = defaultdict(int)
    for line_info in existing_lines or []:
        quantities[line_info.variant.pk] += line_info.line.quantity
    return quantities


def _get_quantity_limit(
    variant: "ProductVariant", global_quantity_limit: int | None
) -> int | None:
    return variant.quantity_limit_per_customer or global_quantity_limit


def get_stock_quantity_availability(
    variants: Iterable["ProductVariant"],
    country_code: str,
    quantities: Iterable[int],
    channel_slug: str,
    global_quantity_limit: int | None,
    *,
    include_shipping_zones: bool,
    delivery_method_info: Optional["DeliveryMethodBase"] = None,
    additional_filter_lookup: dict[str, Any] | None = None,
    existing_lines: list["CheckoutLineInfo"] | None = None,
    replace=False,
    check_reservations: bool = False,
    database_connection_name: str = settings.DATABASE_CONNECTION_DEFAULT_NAME,
) -> list[VariantQuantityAvailability]:
    """Return the stock availability of given variants in given country."""
    filter_lookup = {"product_variant__in": variants}
    if additional_filter_lookup is not None:
        filter_lookup.update(additional_filter_lookup)

    if include_shipping_zones:
        # in case when the delivery method is not set yet, we should check the stock
        # quantity in standard warehouses available in a given channel and country, and
        # in the collection point warehouses for the channel
        include_cc_warehouses = (
            not delivery_method_info.delivery_method if delivery_method_info else True
        )
        # in case of click and collect order, we need to check local or global stock
        # regardless of the country code
        collection_point = (
            delivery_method_info.warehouse_pk if delivery_method_info else None
        )
        stocks = (
            Stock.objects.using(
                database_connection_name
            ).for_channel_and_click_and_collect(channel_slug)
            if collection_point
            else Stock.objects.using(database_connection_name).for_channel_or_country(
                channel_slug,
                country_code,
                include_shipping_zones=True,
                include_cc_warehouses=include_cc_warehouses,
            )
        )
    else:
        stocks = Stock.objects.using(database_connection_name).for_channel_or_country(
            channel_slug,
            include_shipping_zones=include_shipping_zones,
        )

    all_variants_stocks = stocks.filter(**filter_lookup).annotate_available_quantity()

    variant_stocks: dict[int, list[Stock]] = defaultdict(list)
    for stock in all_variants_stocks:
        variant_stocks[stock.product_variant_id].append(stock)

    if check_reservations:
        variant_reservations = get_reserved_stock_quantity_bulk(
            all_variants_stocks,
            [line.line for line in existing_lines] if existing_lines else [],
        )
    else:
        variant_reservations = defaultdict(int)

    availability: list[VariantQuantityAvailability] = []
    variants_quantities = _get_existing_quantities_by_variant(existing_lines)
    for variant, quantity in zip(variants, quantities, strict=False):
        existing_quantity = 0 if replace else variants_quantities.get(variant.pk, 0)
        total_quantity = quantity + existing_quantity

        stocks = variant_stocks.get(variant.pk, [])
        available_quantity = sum([stock.available_quantity for stock in stocks])  # type: ignore[attr-defined]
        available_quantity = max(
            available_quantity - variant_reservations[variant.pk], 0
        )
        quantity_limit = _get_quantity_limit(variant, global_quantity_limit)

        caps = []
        if quantity_limit is not None:
            caps.append(quantity_limit)
        if variant.track_inventory:
            caps.append(available_quantity)

        exceeded_quantity_limit = None
        insufficient_stock = []
        if total_quantity > 0:
            if quantity_limit is not None and total_quantity > quantity_limit:
                exceeded_quantity_limit = quantity_limit
            if variant.track_inventory and total_quantity > available_quantity:
                insufficient_stock.append(
                    InsufficientStockData(
                        variant=variant, available_quantity=available_quantity
                    )
                )

        availability.append(
            _build_variant_quantity_availability(
                variant,
                quantity,
                existing_quantity,
                is_preorder=False,
                caps=caps,
                exceeded_quantity_limit=exceeded_quantity_limit,
                insufficient_stock=insufficient_stock,
            )
        )
    return availability


def check_stock_quantity_bulk(
    variants: Iterable["ProductVariant"],
    country_code: str,
    quantities: Iterable[int],
    channel_slug: str,
    global_quantity_limit: int | None,
    *,
    include_shipping_zones: bool,
    delivery_method_info: Optional["DeliveryMethodBase"] = None,
    additional_filter_lookup: dict[str, Any] | None = None,
    existing_lines: list["CheckoutLineInfo"] | None = None,
    replace=False,
    check_reservations: bool = False,
    database_connection_name: str = settings.DATABASE_CONNECTION_DEFAULT_NAME,
):
    """Validate if there is stock available for given variants in given country.

    :raises InsufficientStock: when there is not enough items in stock for a variant.
    """
    raise_for_unavailable_quantity(
        get_stock_quantity_availability(
            variants,
            country_code,
            quantities,
            channel_slug,
            global_quantity_limit,
            include_shipping_zones=include_shipping_zones,
            delivery_method_info=delivery_method_info,
            additional_filter_lookup=additional_filter_lookup,
            existing_lines=existing_lines,
            replace=replace,
            check_reservations=check_reservations,
            database_connection_name=database_connection_name,
        )
    )


def _get_variants_channel_availability_info(
    variants: Iterable["ProductVariant"],
    channel_slug: str,
    database_connection_name: str = settings.DATABASE_CONNECTION_DEFAULT_NAME,
) -> VariantsChannelAvailbilityInfo:
    all_variants_channel_listings = (
        ProductVariantChannelListing.objects.using(database_connection_name)
        .filter(variant__in=variants)
        .annotate_preorder_quantity_allocated()
        .annotate(
            available_preorder_quantity=F("preorder_quantity_threshold")
            - Coalesce(Sum("preorder_allocations__quantity"), 0),
        )
        .select_related("channel")
    )
    variants_channel_availability = {
        channel_listing.variant_id: ChannelListingPreorderAvailbilityInfo(
            channel_listing.available_preorder_quantity,
            channel_listing.preorder_quantity_threshold,
            channel_listing.id,
        )
        for channel_listing in all_variants_channel_listings
        if channel_listing.channel.slug == channel_slug
    }

    variant_channels: dict[int, list[ProductVariantChannelListing]] = defaultdict(list)
    for channel_listing in all_variants_channel_listings:
        variant_channels[channel_listing.variant_id].append(channel_listing)

    variants_global_allocations = {
        variant_id: sum(
            channel_listing.preorder_quantity_allocated  # type: ignore[attr-defined]
            for channel_listing in channel_listings
        )
        for variant_id, channel_listings in variant_channels.items()
    }
    return VariantsChannelAvailbilityInfo(
        variants_channel_availability,
        variants_global_allocations,
        all_variants_channel_listings,
        variant_channels,
    )


def check_preorder_threshold_in_orders(
    variant: "ProductVariant",
    quantity: int,
    channel_slug: str,
    checkout_lines: Iterable["CheckoutLine"] | None,
    check_reservations: bool,
    database_connection_name: str = settings.DATABASE_CONNECTION_DEFAULT_NAME,
):
    """Validate if there is preorder available for given variants in given country.

    It is used in orders, since it does not need additional logic related to limits.
    :raises InsufficientStock: when there is not enough items in stock for a variant.
    """
    (
        variants_channel_availability,
        variants_global_allocations,
        all_variants_channel_listings,
        variant_channels,
    ) = _get_variants_channel_availability_info(
        [variant], channel_slug, database_connection_name=database_connection_name
    )

    if check_reservations:
        listings_reservations = get_listings_reservations(
            checkout_lines,
            all_variants_channel_listings,
            database_connection_name=database_connection_name,
        )
    else:
        listings_reservations = defaultdict(int)

    insufficient_stocks: list[InsufficientStockData] = []

    if (
        variants_channel_availability[variant.id].preorder_quantity_threshold
        is not None
    ):
        channel_listing_id = variants_channel_availability[variant.id].listing_id
        available_channel_quantity = variants_channel_availability[
            variant.id
        ].preorder_quantity
        available_channel_quantity -= listings_reservations[channel_listing_id]
        available_channel_quantity = max(available_channel_quantity, 0)

        if quantity > available_channel_quantity:
            insufficient_stocks.append(
                InsufficientStockData(
                    variant=variant, available_quantity=available_channel_quantity
                )
            )

        if variant.preorder_global_threshold is not None:
            global_availability = variant.preorder_global_threshold
            global_availability -= variants_global_allocations[variant.id]

            for channel_listing in variant_channels[variant.id]:
                global_availability -= listings_reservations[channel_listing.id]

            global_availability = max(global_availability, 0)

            if quantity > global_availability:
                insufficient_stocks.append(
                    InsufficientStockData(
                        variant=variant,
                        available_quantity=global_availability,
                    )
                )

    if insufficient_stocks:
        raise InsufficientStock(insufficient_stocks)


def _get_preorder_quantity_availability(
    variants: Iterable["ProductVariant"],
    quantities: Iterable[int],
    channel_slug: str,
    global_quantity_limit: int | None,
    existing_lines: list["CheckoutLineInfo"] | None = None,
    replace: bool = False,
    check_reservations: bool = False,
) -> list[VariantQuantityAvailability]:
    """Return the availability of preordered variants according to thresholds.

    Thresholds and the quantity limit are compared with the total quantity of the
    variant in the checkout. The checkout's own quantity is never deducted from the
    thresholds: without reservations only orders allocate preorders, and the
    checkout's own reservations are excluded.
    """
    (
        variants_channel_availability,
        variants_global_allocations,
        all_variants_channel_listings,
        variant_channels,
    ) = _get_variants_channel_availability_info(variants, channel_slug)

    if check_reservations:
        listings_reservations = get_listings_reservations(
            [line.line for line in existing_lines or []], all_variants_channel_listings
        )
    else:
        listings_reservations = defaultdict(int)

    availability: list[VariantQuantityAvailability] = []
    variants_quantities = _get_existing_quantities_by_variant(existing_lines)
    for variant, quantity in zip(variants, quantities, strict=False):
        existing_quantity = 0 if replace else variants_quantities.get(variant.pk, 0)
        total_quantity = quantity + existing_quantity
        quantity_limit = _get_quantity_limit(variant, global_quantity_limit)

        caps = []
        exceeded_quantity_limit = None
        insufficient_stock = []
        if quantity_limit is not None:
            caps.append(quantity_limit)
            if quantity > 0 and total_quantity > quantity_limit:
                exceeded_quantity_limit = quantity_limit

        # A variant not listed in the channel is rejected by the channel validation.
        channel_availability = variants_channel_availability.get(variant.id)
        if (
            channel_availability is not None
            and channel_availability.preorder_quantity_threshold is not None
        ):
            available_channel_quantity = channel_availability.preorder_quantity
            available_channel_quantity -= listings_reservations[
                channel_availability.listing_id
            ]
            available_channel_quantity = max(available_channel_quantity, 0)
            caps.append(available_channel_quantity)
            if quantity > 0 and total_quantity > available_channel_quantity:
                insufficient_stock.append(
                    InsufficientStockData(
                        variant=variant,
                        available_quantity=available_channel_quantity,
                    )
                )

        if variant.preorder_global_threshold is not None:
            global_availability = variant.preorder_global_threshold
            global_availability -= variants_global_allocations[variant.id]

            for channel_listing in variant_channels[variant.id]:
                global_availability -= listings_reservations[channel_listing.id]

            global_availability = max(global_availability, 0)
            caps.append(global_availability)

            if quantity > 0 and total_quantity > global_availability:
                insufficient_stock.append(
                    InsufficientStockData(
                        variant=variant,
                        available_quantity=global_availability,
                    )
                )

        availability.append(
            _build_variant_quantity_availability(
                variant,
                quantity,
                existing_quantity,
                is_preorder=True,
                caps=caps,
                exceeded_quantity_limit=exceeded_quantity_limit,
                insufficient_stock=insufficient_stock,
            )
        )
    return availability


def check_preorder_threshold_bulk(
    variants: Iterable["ProductVariant"],
    quantities: Iterable[int],
    channel_slug: str,
    global_quantity_limit: int | None,
    existing_lines: list["CheckoutLineInfo"] | None = None,
    replace: bool = False,
    check_reservations: bool = False,
):
    """Validate if there is enough preordered variants according to thresholds.

    :raises InsufficientStock: when there is not enough available items for a variant.
    """
    raise_for_unavailable_quantity(
        _get_preorder_quantity_availability(
            variants,
            quantities,
            channel_slug,
            global_quantity_limit,
            existing_lines,
            replace,
            check_reservations,
        )
    )


def get_available_quantity(
    variant: "ProductVariant",
    country_code: str,
    channel_slug: str,
    *,
    calculate_stocks_with_shipping_zones: bool,
    checkout_lines: list["CheckoutLine"] | None = None,
    check_reservations: bool = False,
) -> int:
    """Return available quantity for given product in given channel."""
    stocks = Stock.objects.get_variant_stocks(
        channel_slug,
        variant,
        country_code=country_code,
        include_shipping_zones=calculate_stocks_with_shipping_zones,
    )
    if not stocks:
        return 0
    return _get_available_quantity(stocks, checkout_lines, check_reservations)


def is_product_in_stock(
    product: "Product",
    country_code: str,
    channel_slug: str,
    calculate_stocks_with_shipping_zones: bool,
) -> bool:
    """Check if there is any variant of given product available in given channel."""
    stocks = Stock.objects.get_product_stocks(
        channel_slug,
        product,
        country_code=country_code,
        include_shipping_zones=calculate_stocks_with_shipping_zones,
    ).annotate_available_quantity()
    return any(stocks.values_list("available_quantity", flat=True))


def get_reserved_stock_quantity(
    stocks: StockQuerySet, lines: list["CheckoutLine"] | None = None
) -> int:
    result = (
        Reservation.objects.filter(
            stock__in=stocks,
        )
        .not_expired()
        .exclude_checkout_lines(lines)
        .aggregate(
            quantity_reserved=Coalesce(Sum("quantity_reserved"), 0),
        )
    )

    return result["quantity_reserved"]


def get_reserved_stock_quantity_bulk(
    stocks: Iterable[Stock],
    checkout_lines: Iterable["CheckoutLine"],
) -> dict[int, int]:
    reservations: dict[int, int] = defaultdict(int)
    if not stocks:
        return reservations

    result = (
        Reservation.objects.filter(
            stock__in=stocks,
        )
        .not_expired()
        .exclude_checkout_lines(checkout_lines)
        .values("stock_id")
        .annotate(
            quantity_reserved=Coalesce(Sum("quantity_reserved"), 0),
        )
    )

    stocks_variants = {stock.id: stock.product_variant_id for stock in stocks}
    for stock_reservations in result:
        variant_id = stocks_variants.get(stock_reservations["stock_id"])
        if variant_id:
            reservations[variant_id] += stock_reservations["quantity_reserved"]

    return reservations
