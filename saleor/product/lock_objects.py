from django.db.models import QuerySet

from ..core.db.locks import AdvisoryLock, acquire_advisory_xact_lock
from .models import Category, Product, ProductVariantChannelListing


def product_qs_select_for_update() -> QuerySet[Product]:
    return Product.objects.order_by("pk").select_for_update(of=(["self"]))


def product_variant_channel_listing_qs_select_for_update() -> QuerySet[
    ProductVariantChannelListing
]:
    return ProductVariantChannelListing.objects.order_by("pk").select_for_update(
        of=["self"]
    )


def product_variant_channel_listing_qs_select_for_update_skip_locked() -> QuerySet[
    ProductVariantChannelListing
]:
    """Lock listings, skipping rows already locked by another transaction.

    No ordering is needed: a transaction that skips locked rows never waits for
    a lock, so it cannot deadlock.
    """
    return ProductVariantChannelListing.objects.select_for_update(
        of=["self"], skip_locked=True
    )


def category_qs_select_for_update() -> QuerySet[Category]:
    return Category.objects.order_by("pk").select_for_update(of=["self"])


def acquire_category_tree_lock() -> None:
    """Serialize structural writes to the Category MPTT tree.

    Acquire inside an atomic block before any insert, delete, or rebuild -
    mptt's lft/rght renumbering races under concurrency.
    """
    acquire_advisory_xact_lock(AdvisoryLock.CATEGORY_TREE)
