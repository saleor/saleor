"""Opt-in pricing benchmark; run the same file on base and candidate revisions."""

import gc
import json
import os
import tracemalloc
from contextlib import ExitStack
from decimal import Decimal
from time import perf_counter

import pytest
from django.db import connections

from ...channel.models import Channel
from ...discount import RewardValueType
from ...discount.models import Promotion
from ..models import (
    Product,
    ProductChannelListing,
    ProductVariant,
    ProductVariantChannelListing,
)
from ..utils.variant_prices import update_discounted_prices_for_promotion


@pytest.mark.slow
@pytest.mark.skipif(
    os.environ.get("SALEOR_PRICING_BENCHMARK") != "1",
    reason="Opt-in performance measurement",
)
@pytest.mark.parametrize(
    ("_case", "product_count", "variant_count", "channel_count"),
    [
        ("small", 10, 5, 10),
        ("many_products", 120, 10, 5),
        ("many_channels", 1, 50, 1400),
    ],
)
@pytest.mark.parametrize("apply_promotion", [False, True])
def test_pricing_memory_benchmark(
    _case, product_count, variant_count, channel_count, apply_promotion, product_type
):
    # given: deterministic catalogue, outside the measurement interval
    channels = Channel.objects.bulk_create(
        [
            Channel(
                name=f"Benchmark {i}",
                slug=f"pricing-benchmark-{i}",
                currency_code="USD",
                default_country="US",
                is_active=True,
            )
            for i in range(channel_count)
        ],
        batch_size=500,
    )
    products = Product.objects.bulk_create(
        [
            Product(
                name=f"Benchmark {i}",
                slug=f"pricing-benchmark-{i}",
                product_type=product_type,
            )
            for i in range(product_count)
        ],
        batch_size=500,
    )
    price = Decimal(100)
    discount = Decimal(2) if apply_promotion else Decimal(0)
    expected_price = price - discount
    variants = ProductVariant.objects.bulk_create(
        [
            ProductVariant(product=product, name=f"Variant {i}")
            for product in products
            for i in range(variant_count)
        ],
        batch_size=500,
    )
    for channel in channels:
        ProductChannelListing.objects.bulk_create(
            [
                ProductChannelListing(
                    product=product,
                    channel=channel,
                    currency="USD",
                    discounted_price_amount=price,
                    discounted_price_dirty=True,
                )
                for product in products
            ],
            batch_size=500,
        )
        ProductVariantChannelListing.objects.bulk_create(
            [
                ProductVariantChannelListing(
                    variant=variant,
                    channel=channel,
                    currency="USD",
                    price_amount=price,
                    discounted_price_amount=price,
                )
                for variant in variants
            ],
            batch_size=500,
        )
    if apply_promotion:
        promotion = Promotion.objects.create(name="Benchmark promotion")
        rule = promotion.rules.create(
            name="Fixed reward",
            reward_value_type=RewardValueType.FIXED,
            reward_value=discount,
        )
        rule.channels.set(channels)
        rule.variants.set(variants)

    query_counts = dict.fromkeys(connections, 0)
    query_seconds = dict.fromkeys(connections, 0.0)

    def count_query(execute, sql, params, many, context):
        alias = context["connection"].alias
        query_counts[alias] += 1
        started = perf_counter()
        try:
            return execute(sql, params, many, context)
        finally:
            query_seconds[alias] += perf_counter() - started

    product_ids = [product.pk for product in products]
    product_queryset = Product.objects.filter(pk__in=product_ids)
    gc.collect()
    # when: count SQL executions without keeping SQL strings in memory.
    # Python allocation peak excludes database/server/native driver memory.
    with ExitStack() as stack:
        for alias in connections:
            stack.enter_context(connections[alias].execute_wrapper(count_query))
        tracemalloc.start()
        started = perf_counter()
        try:
            changes = update_discounted_prices_for_promotion(
                product_queryset, only_dirty_products=True
            )
            elapsed = perf_counter() - started
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

    # then: compare correctness on both revisions before reporting performance
    product_listings = ProductChannelListing.objects.filter(product__in=products)
    variant_listings = ProductVariantChannelListing.objects.filter(variant__in=variants)
    assert product_listings.count() == product_count * channel_count
    assert variant_listings.count() == product_count * variant_count * channel_count
    assert (
        product_listings.exclude(discounted_price_amount=expected_price).exists()
        is False
    )
    assert (
        variant_listings.exclude(discounted_price_amount=expected_price).exists()
        is False
    )
    assert len(changes) == (
        product_count * variant_count * channel_count if apply_promotion else 0
    )
    print(  # noqa: T201
        "PRICING_BENCHMARK "
        + json.dumps(
            {
                "case": _case,
                "products": product_count,
                "variants_per_product": variant_count,
                "channels": channel_count,
                "promotion": apply_promotion,
                "elapsed_seconds": elapsed,
                "python_peak_bytes": peak,
                "sql_executions": query_counts,
                "sql_execute_seconds": query_seconds,
                "price_changes": len(changes),
            },
            sort_keys=True,
        )
    )
