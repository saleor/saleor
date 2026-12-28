from django.db.models import Exists, OuterRef, QuerySet

from ...channel.models import Channel
from ...discount import models
from ..core.context import (
    ChannelContext,
    ChannelQsContext,
    get_database_connection_name,
)
from .filters import filter_sale_search, filter_voucher_search


def resolve_voucher(info, id, channel):
    sale = (
        models.Voucher.objects.using(get_database_connection_name(info.context))
        .filter(id=id)
        .first()
    )
    return ChannelContext(node=sale, channel_slug=channel) if sale else None


def resolve_voucher_by_external_reference(info, external_reference, channel):
    voucher = (
        models.Voucher.objects.using(get_database_connection_name(info.context))
        .filter(external_reference=external_reference)
        .first()
    )
    return ChannelContext(node=voucher, channel_slug=channel) if voucher else None


def resolve_vouchers(info, channel_slug, search=None, **kwargs) -> ChannelQsContext:
    connection_name = get_database_connection_name(info.context)
    qs = models.Voucher.objects.using(connection_name).all()
    if channel_slug:
        # Use subqueries instead of joins, as the `where` operators combine querysets,
        # which would return a voucher once per each of its channel listings.
        channels = Channel.objects.using(connection_name).filter(slug=channel_slug)
        channel_listings = models.VoucherChannelListing.objects.using(
            connection_name
        ).filter(Exists(channels.filter(pk=OuterRef("channel_id"))))
        qs = qs.filter(Exists(channel_listings.filter(voucher_id=OuterRef("pk"))))

    # DEPRECATED: remove filtering by `query` argument when it's removed from the schema
    if query := kwargs.get("query"):
        qs = filter_voucher_search(qs, None, query)

    if search:
        qs = filter_voucher_search(qs, None, search)

    return ChannelQsContext(qs=qs, channel_slug=channel_slug)


def resolve_sale(info, id, channel):
    promotion = (
        models.Promotion.objects.using(get_database_connection_name(info.context))
        .filter(old_sale_id=id)
        .first()
    )
    return ChannelContext(node=promotion, channel_slug=channel) if promotion else None


def resolve_sales(info, channel_slug, **kwargs) -> ChannelQsContext:
    connection_name = get_database_connection_name(info.context)
    qs = models.Promotion.objects.using(connection_name).filter(
        old_sale_id__isnull=False
    )
    if channel_slug:
        channel = Channel.objects.using(connection_name).filter(slug=channel_slug)
        rule_channel = models.PromotionRule.channels.through.objects.using(
            connection_name
        ).filter(channel__in=channel)
        rules = models.PromotionRule.objects.using(connection_name).filter(
            Exists(rule_channel.filter(promotionrule_id=OuterRef("id")))
        )
        qs = qs.filter(Exists(rules.filter(promotion_id=OuterRef("pk"))))

    # DEPRECATED: remove filtering by `query` argument when it's removed from the schema
    if query := kwargs.get("query"):
        qs = filter_sale_search(qs, None, query)

    return ChannelQsContext(qs=qs, channel_slug=channel_slug)


def resolve_promotion(info, id):
    return (
        models.Promotion.objects.using(get_database_connection_name(info.context))
        .filter(id=id)
        .first()
    )


def resolve_promotion_by_external_reference(info, external_reference):
    return (
        models.Promotion.objects.using(get_database_connection_name(info.context))
        .filter(external_reference=external_reference)
        .first()
    )


def resolve_promotions(info) -> QuerySet:
    return models.Promotion.objects.using(
        get_database_connection_name(info.context)
    ).all()
