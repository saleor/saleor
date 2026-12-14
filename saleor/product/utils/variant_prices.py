from collections import defaultdict
from decimal import Decimal
from typing import cast
from uuid import UUID

from django.conf import settings
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from prices import Money

from ...channel.models import Channel
from ...core.taxes import zero_money
from ...discount import PromotionRuleInfo
from ...discount.models import PromotionRule
from ...discount.utils.promotion import (
    calculate_discounted_price_for_promotions,
    get_variants_to_promotion_rules_map,
)
from ..interface import VariantDiscountedPriceChange
from ..managers import ProductsQueryset, ProductVariantQueryset
from ..models import (
    ProductChannelListing,
    ProductVariant,
    ProductVariantChannelListing,
    VariantChannelListingPromotionRule,
)

PRICE_LISTING_BATCH_SIZE = 100


def update_discounted_prices_for_promotion(
    products: ProductsQueryset,
    only_dirty_products: bool = False,
    *,
    listing_ids: set[int] | None = None,
) -> list[VariantDiscountedPriceChange]:
    """Update Products and ProductVariants discounted prices.

    The discounted price is the minimal price of the product/variant based on active
    promotions that are applied to a given product.
    If there is no applied promotion rule, the discounted price for the product
    is equal to the cheapest variant price, in the case of the variant it's equal
    to the variant price.

    When only_dirty_products set to True, the prices will be recalculated only for the
    listings marked as dirty.

    Returns a list of VariantDiscountedPriceChange for variants whose discounted price
    changed.
    """
    changed_variant_prices: list[VariantDiscountedPriceChange] = []
    product_channel_listings = (
        ProductChannelListing.objects.using(settings.DATABASE_CONNECTION_REPLICA_NAME)
        .filter(Exists(products.filter(id=OuterRef("product_id"))))
        .select_related("channel")
    )
    if only_dirty_products:
        product_channel_listings = product_channel_listings.filter(
            discounted_price_dirty=True
        )

    if listing_ids is not None:
        product_channel_listings = product_channel_listings.filter(pk__in=listing_ids)

    # Bound the number of product/channel pairs loaded at once, even when a
    # product has thousands of channel listings.
    batch: list[ProductChannelListing] = []
    for listing in product_channel_listings.order_by("channel_id", "pk").iterator(
        chunk_size=PRICE_LISTING_BATCH_SIZE
    ):
        if len(batch) >= PRICE_LISTING_BATCH_SIZE:
            changed_variant_prices.extend(
                _update_discounted_prices_batch(products, batch)
            )
            batch = []
        batch.append(listing)
    if batch:
        changed_variant_prices.extend(_update_discounted_prices_batch(products, batch))
    return changed_variant_prices


def _update_discounted_prices_batch(
    products: ProductsQueryset, product_channel_listings: list[ProductChannelListing]
) -> list[VariantDiscountedPriceChange]:
    product_ids = {listing.product_id for listing in product_channel_listings}
    channel_ids = {listing.channel_id for listing in product_channel_listings}

    channels_by_product: dict[int, list[int]] = defaultdict(list)
    for listing in product_channel_listings:
        channels_by_product[listing.product_id].append(listing.channel_id)

    products_by_channels: dict[tuple[int, ...], list[int]] = defaultdict(list)
    for product_id, selected_channels in channels_by_product.items():
        products_by_channels[tuple(sorted(selected_channels))].append(product_id)

    selected_pairs = Q()
    for selected_channels, selected_products in products_by_channels.items():
        selected_pairs |= Q(
            variant__product_id__in=selected_products,
            channel_id__in=selected_channels,
        )
    variant_qs = ProductVariant.objects.using(
        settings.DATABASE_CONNECTION_REPLICA_NAME
    ).filter(
        Exists(products.filter(id=OuterRef("product_id"))), product_id__in=product_ids
    )
    rules_info_per_variant = get_variants_to_promotion_rules_map(
        variant_qs, channel_ids=channel_ids
    )
    product_to_variant_listings_per_channel_map = (
        _get_product_to_variant_channel_listings_per_channel_map(
            variant_qs, selected_pairs=selected_pairs
        )
    )
    variant_listing_to_listing_rule_per_rule_map = (
        _get_variant_listings_to_listing_rule_per_rule_id_map(
            [
                listing.id
                for channels in product_to_variant_listings_per_channel_map.values()
                for listings in channels.values()
                for listing in listings
            ]
        )
    )

    changed_products_listings_to_update = []
    changed_variants_listings_to_update = []

    changed_variant_listing_promotion_rule_to_create = []
    changed_variant_listing_promotion_rule_to_update = []

    changed_variant_prices: list[VariantDiscountedPriceChange] = []

    for product_channel_listing in product_channel_listings:
        product_id = product_channel_listing.product_id
        channel_id = product_channel_listing.channel_id
        variant_listings = product_to_variant_listings_per_channel_map[product_id][
            channel_id
        ]
        if not variant_listings:
            continue
        (
            discounted_variants_price,
            variant_listings_to_update,
            variant_listing_promotion_rule_to_create,
            variant_listing_promotion_rule_to_update,
            variant_price_changes,
        ) = _get_discounted_variants_prices_for_promotions(
            variant_listings,
            rules_info_per_variant,
            product_channel_listing.channel,
            variant_listing_to_listing_rule_per_rule_map,
        )

        product_discounted_price = min(discounted_variants_price)
        changed_variants_listings_to_update.extend(variant_listings_to_update)
        changed_variant_listing_promotion_rule_to_create.extend(
            variant_listing_promotion_rule_to_create
        )
        changed_variant_listing_promotion_rule_to_update.extend(
            variant_listing_promotion_rule_to_update
        )

        changed_variant_prices.extend(variant_price_changes)

        # check if the product discounted_price has changed
        if product_channel_listing.discounted_price != product_discounted_price:
            product_channel_listing.discounted_price_amount = (
                product_discounted_price.amount
            )
            changed_products_listings_to_update.append(product_channel_listing)

    _update_or_create_listings(
        changed_products_listings_to_update,
        changed_variants_listings_to_update,
        changed_variant_listing_promotion_rule_to_create,
        changed_variant_listing_promotion_rule_to_update,
    )

    return changed_variant_prices


def _update_or_create_listings(
    changed_products_listings_to_update: list[ProductChannelListing],
    changed_variants_listings_to_update: list[ProductVariantChannelListing],
    changed_variant_listing_promotion_rule_to_create: list[
        VariantChannelListingPromotionRule
    ],
    changed_variant_listing_promotion_rule_to_update: list[
        VariantChannelListingPromotionRule
    ],
):
    if changed_products_listings_to_update:
        ProductChannelListing.objects.bulk_update(
            sorted(changed_products_listings_to_update, key=lambda listing: listing.id),
            ["discounted_price_amount"],
        )
    if changed_variants_listings_to_update:
        ProductVariantChannelListing.objects.bulk_update(
            sorted(changed_variants_listings_to_update, key=lambda listing: listing.id),
            ["discounted_price_amount"],
        )
    if changed_variant_listing_promotion_rule_to_create:
        _create_variant_listing_promotion_rule(
            changed_variant_listing_promotion_rule_to_create
        )
    if changed_variant_listing_promotion_rule_to_update:
        VariantChannelListingPromotionRule.objects.bulk_update(
            sorted(
                changed_variant_listing_promotion_rule_to_update,
                key=lambda listing: listing.id,
            ),
            ["discount_amount"],
        )


def _create_variant_listing_promotion_rule(variant_listing_promotion_rule_to_create):
    with transaction.atomic():
        rule_ids = [
            listing.promotion_rule_id
            for listing in variant_listing_promotion_rule_to_create
        ]
        listing_ids = [
            listing.variant_channel_listing_id
            for listing in variant_listing_promotion_rule_to_create
        ]
        # Lock PromotionRule and ProductVariantChannelListing before bulk_create
        rules = (
            PromotionRule.objects.filter(id__in=rule_ids)
            .select_for_update()
            .order_by("pk")
        )
        variant_listings = (
            ProductVariantChannelListing.objects.filter(id__in=listing_ids)
            .select_for_update()
            .order_by("pk")
        )
        # Do not create VariantChannelListingPromotionRule for rules that were deleted.
        if len(rules) < len(rule_ids):
            variant_listing_promotion_rule_to_create = [
                listing
                for listing in variant_listing_promotion_rule_to_create
                if listing.promotion_rule_id in {rule.id for rule in rules}
            ]
        if len(variant_listings) < len(listing_ids):
            variant_listing_promotion_rule_to_create = [
                listing
                for listing in variant_listing_promotion_rule_to_create
                if listing.variant_channel_listing_id
                in {listing.id for listing in variant_listings}
            ]
        # After migrating to Django 4.0 we should use `update_conflicts` instead
        # of `ignore_conflicts`
        # https://docs.djangoproject.com/en/4.1/ref/models/querysets/#bulk-create
        VariantChannelListingPromotionRule.objects.bulk_create(
            variant_listing_promotion_rule_to_create, ignore_conflicts=True
        )


def _get_product_to_variant_channel_listings_per_channel_map(
    variants: ProductVariantQueryset,
    channel_id: int | None = None,
    *,
    selected_pairs: Q | None = None,
):
    variant_channel_listings = ProductVariantChannelListing.objects.sellable().filter(
        Exists(variants.filter(id=OuterRef("variant_id")))
    )
    if channel_id is not None:
        variant_channel_listings = variant_channel_listings.filter(
            channel_id=channel_id
        )
    if selected_pairs is not None:
        variant_channel_listings = variant_channel_listings.filter(selected_pairs)

    variant_to_product_id = dict(
        variants.values_list("id", "product_id").iterator(chunk_size=1000)
    )

    price_data: dict[int, dict[int, list[ProductVariantChannelListing]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for variant_channel_listing in variant_channel_listings.iterator(chunk_size=1000):
        try:
            product_id = variant_to_product_id[variant_channel_listing.variant_id]
        except KeyError:
            continue
        price_data[product_id][variant_channel_listing.channel_id].append(
            variant_channel_listing
        )
    return price_data


def _get_variant_listings_to_listing_rule_per_rule_id_map(
    listing_ids: list[int],
):
    """Fetch promotion associations for the selected variant listings."""
    variant_listing_rule_data: dict[
        int, dict[UUID, VariantChannelListingPromotionRule]
    ] = defaultdict(dict)

    rules = VariantChannelListingPromotionRule.objects.filter(
        variant_channel_listing_id__in=listing_ids
    )

    for rule in rules.iterator(chunk_size=1000):
        variant_listing_rule_data[rule.variant_channel_listing_id][
            rule.promotion_rule_id
        ] = rule

    return variant_listing_rule_data


def _get_discounted_variants_prices_for_promotions(
    variant_listings: list[ProductVariantChannelListing],
    rules_info_per_variant: dict[int, list[PromotionRuleInfo]],
    channel: Channel,
    variant_listing_to_listing_rule_per_rule_map: dict,
) -> tuple[
    list[Money],
    list[ProductVariantChannelListing],
    list[VariantChannelListingPromotionRule],
    list[VariantChannelListingPromotionRule],
    list[VariantDiscountedPriceChange],
]:
    variants_listings_to_update: list[ProductVariantChannelListing] = []
    discounted_variants_price: list[Money] = []
    variant_listing_promotion_rule_to_create: list[
        VariantChannelListingPromotionRule
    ] = []
    variant_listing_promotion_rule_to_update: list[
        VariantChannelListingPromotionRule
    ] = []
    variant_price_changes: list[VariantDiscountedPriceChange] = []

    stale_rule_listing_ids: dict[UUID | None, list[int]] = defaultdict(list)

    for variant_listing in variant_listings:
        applied_discount = calculate_discounted_price_for_promotions(
            price=variant_listing.price,
            rules_info_per_variant=rules_info_per_variant,
            channel=channel,
            variant_id=variant_listing.variant_id,
        )
        discounted_variant_price = variant_listing.price

        rule_id = None
        if applied_discount:
            rule_id, discount = applied_discount
            discounted_variant_price -= discount
            discounted_variant_price = max(
                discounted_variant_price, zero_money(discounted_variant_price.currency)
            )

            _handle_discount_rule_id(
                variant_listing,
                rule_id,
                variant_listing_to_listing_rule_per_rule_map,
                discount.amount,
                channel.currency_code,
                variant_listing_promotion_rule_to_update,
                variant_listing_promotion_rule_to_create,
            )

        if variant_listing.discounted_price != discounted_variant_price:
            previous_price_amount = cast(
                Decimal,
                variant_listing.discounted_price_amount
                if variant_listing.discounted_price_amount is not None
                else variant_listing.price_amount,
            )
            variant_price_changes.append(
                VariantDiscountedPriceChange(
                    variant_id=variant_listing.variant_id,
                    channel_slug=channel.slug,
                    previous_price_amount=previous_price_amount,
                    new_price_amount=discounted_variant_price.amount,
                    currency=channel.currency_code,
                )
            )

            variant_listing.discounted_price_amount = discounted_variant_price.amount
            variants_listings_to_update.append(variant_listing)

            # delete variant listing - promotion rules relations that are not valid
            # anymore
            stale_rule_listing_ids[rule_id].append(variant_listing.id)

        discounted_variants_price.append(discounted_variant_price)

    for rule_id, listing_ids in stale_rule_listing_ids.items():
        VariantChannelListingPromotionRule.objects.filter(
            variant_channel_listing_id__in=listing_ids
        ).exclude(promotion_rule_id=rule_id).delete()

    return (
        discounted_variants_price,
        variants_listings_to_update,
        variant_listing_promotion_rule_to_create,
        variant_listing_promotion_rule_to_update,
        variant_price_changes,
    )


def _handle_discount_rule_id(
    variant_listing: ProductVariantChannelListing,
    rule_id: UUID,
    variant_listing_to_listing_rule_per_rule_map: dict,
    discount_amount: Decimal,
    currency: str,
    variant_listing_promotion_rule_to_update: list[VariantChannelListingPromotionRule],
    variant_listing_promotion_rule_to_create: list[VariantChannelListingPromotionRule],
):
    listing_promotion_rule = variant_listing_to_listing_rule_per_rule_map[
        variant_listing.id
    ].get(rule_id)
    if listing_promotion_rule:
        listing_promotion_rule.discount_amount = discount_amount
        variant_listing_promotion_rule_to_update.append(listing_promotion_rule)
    else:
        variant_listing_promotion_rule_to_create.append(
            VariantChannelListingPromotionRule(
                variant_channel_listing=variant_listing,
                promotion_rule_id=rule_id,
                discount_amount=discount_amount,
                currency=currency,
            )
        )
