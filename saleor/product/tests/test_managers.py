import datetime

import pytest

from ...product.models import ProductVariant, ProductVariantChannelListing


def test_available_quantity_with_no_allocations(variant, allocations):
    stocks = variant.stocks.first()
    stocks.allocations.all().delete()
    assert stocks.quantity == 15

    assert stocks.allocations.count() == 0
    # No allocations have been made, so available_quantity should be equal to quantity
    instance = ProductVariant.objects.annotate_quantities().get(pk=variant.pk)
    assert instance.available_quantity == 15


def test_available_quantity_with_allocations(variant, allocations):
    stocks = variant.stocks.first()

    allocation_quantity = sum(
        allocation.quantity_allocated for allocation in stocks.allocations.all()
    )
    assert stocks.allocations.count() == 3
    assert stocks.quantity == 15
    assert allocation_quantity == 7

    #  Available quantity should be quantity - quantity_allocated
    instance = ProductVariant.objects.annotate_quantities().get(pk=variant.pk)
    assert instance.available_quantity == 15 - 7


def test_available_quantity_with_allocations_quantity_zero(variant, allocations):
    stocks = variant.stocks.first()
    stocks.allocations.update(quantity_allocated=0)

    assert stocks.allocations.count() == 3
    assert stocks.quantity == 15

    # Allocations have been cleared, so available_quantity should be equal to quantity
    instance = ProductVariant.objects.annotate_quantities().get(pk=variant.pk)
    assert instance.available_quantity == 15


def test_available_quantity_with_insufficient_stock(variant, allocations):
    stocks = variant.stocks.first()
    stocks.allocations.update(quantity_allocated=100)

    assert stocks.allocations.count() == 3
    assert stocks.quantity == 15

    # Allocations are greater than available quantity, so available_quantity should
    # be negative.
    instance = ProductVariant.objects.annotate_quantities().get(pk=variant.pk)
    assert instance.available_quantity == 15 - 300


def test_available_quantity_with_no_stock(variant):
    # Delete the stocks to simulate a product variant with no available stock
    variant.stocks.all().delete()

    instance = ProductVariant.objects.annotate_quantities().get(pk=variant.pk)
    assert instance.available_quantity == 0


@pytest.mark.parametrize(
    ("_case", "published_at_days", "unpublished_at_days", "is_published"),
    [
        ("no window", None, None, True),
        ("start in the past", -1, None, True),
        ("start in the future", 1, None, False),
        ("end in the future", None, 1, True),
        ("end in the past", None, -1, False),
        ("open window", -1, 1, True),
        ("closed window", -2, -1, False),
    ],
)
def test_variant_listing_publication_window(
    _case, published_at_days, unpublished_at_days, is_published, variant, channel_USD
):
    # given
    now = datetime.datetime.now(tz=datetime.UTC)
    listing = variant.channel_listings.get(channel=channel_USD)
    assert listing.price_amount is not None
    assert listing.is_available_for_purchase is True
    listing.published_at = (
        now + datetime.timedelta(days=published_at_days)
        if published_at_days is not None
        else None
    )
    listing.unpublished_at = (
        now + datetime.timedelta(days=unpublished_at_days)
        if unpublished_at_days is not None
        else None
    )
    listing.save(update_fields=("published_at", "unpublished_at"))

    # when
    is_sellable_in_python = listing.is_sellable
    is_sellable_in_sql = (
        ProductVariantChannelListing.objects.sellable().filter(pk=listing.pk).exists()
    )
    is_visible_to_customer = (
        ProductVariant.objects.visible_to_user(None, channel_USD, False)
        .filter(pk=variant.pk)
        .exists()
    )

    # then
    assert listing.is_published is is_published
    assert is_sellable_in_python is is_published
    assert is_sellable_in_sql is is_published
    assert is_visible_to_customer is is_published
