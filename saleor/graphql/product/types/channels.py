from dataclasses import asdict
from decimal import Decimal

import graphene
from promise import Promise

from ....core.utils.country import get_active_country
from ....graphql.core.types import Money, MoneyRange
from ....permission.enums import ProductPermissions
from ....product import models
from ....product.utils.availability import get_product_availability
from ....product.utils.costs import (
    get_margin_for_variant_channel_listing,
    get_product_costs_data,
)
from ....tax.utils import (
    get_display_gross_prices,
    get_tax_calculation_strategy,
    get_tax_rate_for_country,
)
from ...account import types as account_types
from ...channel.dataloaders.by_self import ChannelByIdLoader
from ...channel.types import Channel
from ...core.descriptions import (
    ADDED_IN_323,
    DEPRECATED_PREORDER,
    DEPRECATED_PREORDER_TYPE_DESCRIPTION,
)
from ...core.doc_category import DOC_CATEGORY_PRODUCTS
from ...core.fields import PermissionsField
from ...core.scalars import Date, DateTime
from ...core.tracing import traced_resolver
from ...core.types import BaseObjectType, ModelObjectType
from ...tax.dataloaders import (
    TaxClassCountryRateByTaxClassIDLoader,
    TaxClassDefaultRateByCountryLoader,
    TaxClassIdByProductIdLoader,
    TaxConfigurationByChannelId,
    TaxConfigurationPerCountryByTaxConfigurationIDLoader,
)
from ..dataloaders.products import VariantChannelListingsByProductIdLoader


class Margin(BaseObjectType):
    start = graphene.Int(description="The starting value of the margin.")
    stop = graphene.Int(description="The ending value of the margin.")

    class Meta:
        doc_category = DOC_CATEGORY_PRODUCTS
        description = "Metadata for the Margin class."


class ProductChannelListing(ModelObjectType[models.ProductChannelListing]):
    id = graphene.GlobalID(
        required=True, description="The ID of the product channel listing."
    )
    publication_date = Date(
        deprecation_reason="Use the `publishedAt` field to fetch the publication date.",
    )
    published_at = DateTime(description="The product publication date time.")
    is_published = graphene.Boolean(
        required=True,
        description="Indicates if the product is published in the channel.",
    )
    channel = graphene.Field(
        Channel,
        required=True,
        description="The channel in which the product is listed.",
    )
    visible_in_listings = graphene.Boolean(
        required=True,
        description="Indicates product visibility in the channel listings.",
    )
    available_for_purchase = Date(
        deprecation_reason="Use the `availableForPurchaseAt` field to fetch the available for purchase date.",
    )
    available_for_purchase_at = DateTime(
        description="The product available for purchase date time."
    )
    discounted_price = graphene.Field(
        Money, description="The price of the cheapest variant (including discounts)."
    )
    purchase_cost = PermissionsField(
        MoneyRange,
        description="Purchase cost of product.",
        permissions=[ProductPermissions.MANAGE_PRODUCTS],
    )
    margin = PermissionsField(
        Margin,
        description="Range of margin percentage value.",
        permissions=[ProductPermissions.MANAGE_PRODUCTS],
    )
    is_available_for_purchase = graphene.Boolean(
        description=(
            "Refers to a state that can be set by admins to control whether a product "
            "is available for purchase in storefronts in this channel. This does not "
            "guarantee the availability of stock. When set to `False`, this product is "
            "still visible to customers, but it cannot be purchased."
        )
    )
    pricing = graphene.Field(
        "saleor.graphql.product.types.products.ProductPricingInfo",
        address=graphene.Argument(
            account_types.AddressInput,
            description=(
                "Destination address used to find warehouses where stock availability "
                "for this product is checked. If address is empty, uses "
                "`Shop.companyAddress` or fallbacks to server's "
                "`settings.DEFAULT_COUNTRY` configuration."
            ),
        ),
        description=(
            "Lists the storefront product's pricing, the current price and discounts, "
            "only meant for displaying."
        ),
    )

    class Meta:
        description = "Represents product channel listing."
        model = models.ProductChannelListing
        interfaces = [graphene.relay.Node]

    @staticmethod
    def resolve_publication_date(root: models.ProductChannelListing, _info):
        return root.published_at

    @staticmethod
    def resolve_available_for_purchase(root: models.ProductChannelListing, _info):
        return root.available_for_purchase_at

    @staticmethod
    def resolve_channel(root: models.ProductChannelListing, info):
        return ChannelByIdLoader(info.context).load(root.channel_id)

    @staticmethod
    @traced_resolver
    def resolve_purchase_cost(root: models.ProductChannelListing, info):
        def calculate_margin_with_channel_listings(
            variant_channel_listings: list[models.ProductVariantChannelListing | None],
        ):
            existing_listings: list[models.ProductVariantChannelListing] = []
            for listing in variant_channel_listings:
                if not listing:
                    continue
                if listing.channel_id == root.channel_id:
                    existing_listings.append(listing)

            if not existing_listings:
                return None

            purchase_cost, _margin = get_product_costs_data(
                existing_listings, root.currency
            )
            return purchase_cost

        return (
            VariantChannelListingsByProductIdLoader(info.context)
            .load(root.product_id)
            .then(calculate_margin_with_channel_listings)
        )

    @staticmethod
    @traced_resolver
    def resolve_margin(root: models.ProductChannelListing, info):
        def calculate_margin_with_channel_listings(
            variant_channel_listings: list[models.ProductVariantChannelListing | None],
        ):
            existing_listings: list[models.ProductVariantChannelListing] = []
            for listing in variant_channel_listings:
                if not listing:
                    continue
                if listing.channel_id == root.channel_id:
                    existing_listings.append(listing)

            if not existing_listings:
                return None

            _purchase_cost, margin = get_product_costs_data(
                existing_listings, root.currency
            )
            return Margin(margin[0], margin[1])

        return (
            VariantChannelListingsByProductIdLoader(info.context)
            .load(root.product_id)
            .then(calculate_margin_with_channel_listings)
        )

    @staticmethod
    def resolve_is_available_for_purchase(root: models.ProductChannelListing, _info):
        return root.is_available_for_purchase()

    @staticmethod
    def resolve_pricing(root: models.ProductChannelListing, info, *, address=None):
        context = info.context

        channel = ChannelByIdLoader(context).load(root.channel_id)
        tax_class_id_loader = TaxClassIdByProductIdLoader(context).load(root.product_id)

        def load_tax_configuration(data):
            channel, tax_class_id = data
            country_code = get_active_country(channel, address_data=address)

            def load_tax_country_exceptions(tax_config):
                def load_variant_channel_listings(data):
                    tax_configs_per_country = data

                    def load_default_tax_rate(
                        variants_channel_listings: list[
                            models.ProductVariantChannelListing
                        ],
                    ):
                        variants_channel_listing = []
                        for listing in variants_channel_listings:
                            if listing and listing.channel_id == channel.id:
                                variants_channel_listing.append(listing)

                        if not variants_channel_listing:
                            return None

                        def calculate_pricing_info(data):
                            country_rates, default_country_rate_obj = data

                            tax_config_country = next(
                                (
                                    tc
                                    for tc in tax_configs_per_country
                                    if tc.country.code == country_code
                                ),
                                None,
                            )
                            display_gross_prices = get_display_gross_prices(
                                tax_config,
                                tax_config_country,
                            )
                            tax_calculation_strategy = get_tax_calculation_strategy(
                                tax_config, tax_config_country
                            )
                            default_tax_rate = (
                                default_country_rate_obj.rate
                                if default_country_rate_obj
                                else Decimal(0)
                            )
                            tax_rate = get_tax_rate_for_country(
                                country_rates, default_tax_rate, country_code
                            )
                            prices_entered_with_tax = tax_config.prices_entered_with_tax

                            availability = get_product_availability(
                                product_channel_listing=root,
                                variants_channel_listing=variants_channel_listing,
                                prices_entered_with_tax=prices_entered_with_tax,
                                tax_calculation_strategy=tax_calculation_strategy,
                                tax_rate=tax_rate,
                            )
                            from .products import ProductPricingInfo

                            pricing_info = asdict(availability)
                            pricing_info["display_gross_prices"] = display_gross_prices
                            return ProductPricingInfo(**pricing_info)

                        country_rates = (
                            TaxClassCountryRateByTaxClassIDLoader(context).load(
                                tax_class_id
                            )
                            if tax_class_id
                            else Promise.resolve([])
                        )
                        default_country_rate = TaxClassDefaultRateByCountryLoader(
                            context
                        ).load(country_code)
                        return Promise.all([country_rates, default_country_rate]).then(
                            calculate_pricing_info
                        )

                    return (
                        VariantChannelListingsByProductIdLoader(context)
                        .load(root.product_id)
                        .then(load_default_tax_rate)
                    )

                return (
                    TaxConfigurationPerCountryByTaxConfigurationIDLoader(context).load(
                        tax_config.id
                    )
                ).then(load_variant_channel_listings)

            return (
                TaxConfigurationByChannelId(context)
                .load(channel.id)
                .then(load_tax_country_exceptions)
            )

        return Promise.all([channel, tax_class_id_loader]).then(load_tax_configuration)


class PreorderThreshold(BaseObjectType):
    quantity = graphene.Int(
        required=False,
        description="Preorder threshold for product variant in this channel.",
        deprecation_reason=DEPRECATED_PREORDER,
    )
    sold_units = graphene.Int(
        required=True,
        description="Number of sold product variant in this channel.",
        deprecation_reason=DEPRECATED_PREORDER,
    )

    class Meta:
        doc_category = DOC_CATEGORY_PRODUCTS
        description = (
            "Represents preorder variant data for channel."
            + DEPRECATED_PREORDER_TYPE_DESCRIPTION
        )


class ProductVariantChannelListing(
    ModelObjectType[models.ProductVariantChannelListing]
):
    id = graphene.GlobalID(
        required=True, description="The ID of the variant channel listing."
    )
    channel = graphene.Field(
        Channel,
        required=True,
        description="The channel to which the variant listing belongs.",
    )
    price = graphene.Field(Money, description="The price of the variant.")
    cost_price = graphene.Field(Money, description="Cost price of the variant.")
    prior_price = graphene.Field(
        Money,
        description="Previous price of the variant in channel. Useful for providing "
        "promotion information required by customer protection laws such as EU Omnibus "
        "directive.\n\n Warning: This field is not updated automatically. Use Channel Listings mutation to update it manually.",
    )
    is_available_for_purchase = graphene.Boolean(
        required=True,
        description="Determines whether the variant can be bought in this channel. "
        "When set to `false`, the variant behaves as if it had no listing in this "
        "channel: it is hidden from customers and cannot be added to a checkout or "
        "an order. Its prices are preserved." + ADDED_IN_323,
    )
    published_at = DateTime(
        description="Date and time from which the variant is visible to customers and "
        "can be bought in this channel. Before that, the variant behaves as if "
        "`isAvailableForPurchase` were `false`. When `null`, the variant isn't "
        "limited by a start date." + ADDED_IN_323,
    )
    unpublished_at = DateTime(
        description="Date and time from which the variant is no longer visible to "
        "customers and can no longer be bought in this channel. When `null`, the "
        "variant isn't limited by an end date." + ADDED_IN_323,
    )
    margin = PermissionsField(
        graphene.Int,
        description="Gross margin percentage value.",
        permissions=[ProductPermissions.MANAGE_PRODUCTS],
    )
    preorder_threshold = graphene.Field(
        PreorderThreshold,
        required=False,
        description="Preorder variant data.",
        deprecation_reason=DEPRECATED_PREORDER,
    )

    class Meta:
        description = "Represents product variant channel listing."
        model = models.ProductVariantChannelListing
        interfaces = [graphene.relay.Node]

    @staticmethod
    def resolve_channel(root: models.ProductVariantChannelListing, info):
        return ChannelByIdLoader(info.context).load(root.channel_id)

    @staticmethod
    def resolve_margin(root: models.ProductVariantChannelListing, _info):
        return get_margin_for_variant_channel_listing(root)

    @staticmethod
    def resolve_preorder_threshold(root: models.ProductVariantChannelListing, _info):
        # The preorder_quantity_allocated field is added through annotation
        # when using the `resolve_channel_listings` resolver.
        return PreorderThreshold(
            quantity=root.preorder_quantity_threshold,
            sold_units=getattr(root, "preorder_quantity_allocated", 0),
        )


class CollectionChannelListing(ModelObjectType[models.CollectionChannelListing]):
    id = graphene.GlobalID(
        required=True, description="The ID of the collection channel listing."
    )
    publication_date = Date(
        deprecation_reason="Use the `publishedAt` field to fetch the publication date."
    )
    published_at = DateTime(description="The collection publication date.")
    is_published = graphene.Boolean(
        required=True,
        description="Indicates if the collection is published in the channel.",
    )
    channel = graphene.Field(
        Channel,
        required=True,
        description="The channel to which the collection belongs.",
    )

    class Meta:
        description = "Represents collection channel listing."
        model = models.CollectionChannelListing
        interfaces = [graphene.relay.Node]

    @staticmethod
    def resolve_publication_date(root: models.ProductChannelListing, _info):
        return root.published_at

    @staticmethod
    def resolve_channel(root: models.ProductChannelListing, info):
        return ChannelByIdLoader(info.context).load(root.channel_id)
