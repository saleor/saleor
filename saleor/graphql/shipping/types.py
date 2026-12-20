import graphene
from django.db.models import QuerySet
from graphene import relay

from ...permission.auth_filters import AuthorizationFilters
from ...permission.enums import ShippingPermissions
from ...product import models as product_models
from ...shipping import models
from ...shipping.interface import ShippingMethodData
from ..account.enums import CountryCodeEnum
from ..channel.dataloaders.by_self import ChannelByIdLoader
from ..channel.types import Channel
from ..core.connection import CountableConnection, create_connection_slice
from ..core.context import (
    ChannelContext,
    ChannelQsContext,
    get_database_connection_name,
)
from ..core.descriptions import DEFAULT_DEPRECATION_REASON, RICH_CONTENT
from ..core.doc_category import DOC_CATEGORY_SHIPPING
from ..core.fields import ConnectionField, JSONString, PermissionsField
from ..core.tracing import traced_resolver
from ..core.types import (
    BaseObjectType,
    CountryDisplay,
    ModelObjectType,
    Money,
    MoneyRange,
    NonNullList,
    Weight,
)
from ..core.types.context import ChannelContextType
from ..meta.types import ObjectWithMetadata
from ..shipping.resolvers import resolve_price_range, resolve_shipping_translation
from ..site.dataloaders import convert_weight_to_default_weight_unit_promise
from ..tax.dataloaders import TaxClassByIdLoader
from ..tax.types import TaxClass
from ..translations.fields import TranslationField
from ..translations.types import ShippingMethodTranslation
from ..warehouse.dataloaders import WarehousesByShippingZoneIdLoader
from ..warehouse.types import Warehouse
from .dataloaders import (
    ChannelsByShippingZoneIdLoader,
    PostalCodeRulesByShippingMethodIdLoader,
    ShippingMethodChannelListingByShippingMethodIdAndChannelSlugLoader,
    ShippingMethodChannelListingByShippingMethodIdLoader,
    ShippingMethodsByShippingZoneIdAndChannelSlugLoader,
    ShippingMethodsByShippingZoneIdLoader,
)
from .enums import PostalCodeRuleInclusionTypeEnum, ShippingMethodTypeEnum


class ShippingMethodChannelListing(
    ModelObjectType[models.ShippingMethodChannelListing]
):
    id = graphene.GlobalID(
        required=True, description="The ID of shipping method channel listing."
    )
    channel = graphene.Field(
        Channel,
        required=True,
        description="The channel associated with the shipping method channel listing.",
    )
    maximum_order_price = graphene.Field(Money, description="Maximum order price.")
    minimum_order_price = graphene.Field(Money, description="Minimum order price.")
    price = graphene.Field(
        Money, description="Price of the shipping method in the associated channel."
    )

    class Meta:
        description = "Represents shipping method channel listing."
        model = models.ShippingMethodChannelListing
        interfaces = [relay.Node]

    @staticmethod
    def resolve_channel(root: models.ShippingMethodChannelListing, info):
        return ChannelByIdLoader(info.context).load(root.channel_id)

    @staticmethod
    def resolve_minimum_order_price(root: models.ShippingMethodChannelListing, info):
        if root.minimum_order_price_amount is None:
            return None
        return root.minimum_order_price


class ShippingMethodPostalCodeRule(
    ModelObjectType[models.ShippingMethodPostalCodeRule]
):
    start = graphene.String(description="Start address range.")
    end = graphene.String(description="End address range.")
    inclusion_type = PostalCodeRuleInclusionTypeEnum(
        description="Inclusion type of the postal code rule."
    )

    class Meta:
        description = "Represents shipping method postal code rule."
        interfaces = [relay.Node]
        model = models.ShippingMethodPostalCodeRule


class ShippingMethodType(ChannelContextType):
    """Represents internal shipping method managed within Saleor.

    Internal and external (fetched by sync webhooks) shipping methods are later
    represented by `ShippingMethod` objects as part of orders and checkouts.
    """

    id = graphene.ID(required=True, description="Shipping method ID.")
    name = graphene.String(required=True, description="Shipping method name.")
    description = JSONString(description="Shipping method description." + RICH_CONTENT)
    type = ShippingMethodTypeEnum(description="Type of the shipping method.")
    translation = TranslationField(
        ShippingMethodTranslation,
        type_name="shipping method",
        resolver=None,  # Disable default resolver
    )
    channel_listings = PermissionsField(
        NonNullList(ShippingMethodChannelListing),
        description="List of channels available for the method.",
        permissions=[
            ShippingPermissions.MANAGE_SHIPPING,
        ],
    )
    maximum_order_price = graphene.Field(
        Money, description="The price of the cheapest variant (including discounts)."
    )
    minimum_order_price = graphene.Field(
        Money, description="The price of the cheapest variant (including discounts)."
    )
    postal_code_rules = NonNullList(
        ShippingMethodPostalCodeRule,
        description=(
            "Postal code ranges rule of exclusion or inclusion of the shipping method."
        ),
    )
    excluded_products = ConnectionField(
        "saleor.graphql.product.types.products.ProductCountableConnection",
        description="List of excluded products for the shipping method.",
        permissions=[ShippingPermissions.MANAGE_SHIPPING],
    )
    minimum_order_weight = graphene.Field(
        Weight, description="Minimum order weight to use this shipping method."
    )
    maximum_order_weight = graphene.Field(
        Weight, description="Maximum order weight to use this shipping method."
    )
    maximum_delivery_days = graphene.Int(
        description="Maximum number of days for delivery."
    )
    minimum_delivery_days = graphene.Int(
        description="Minimal number of days for delivery."
    )
    tax_class = PermissionsField(
        TaxClass,
        description="Tax class assigned to this shipping method.",
        required=False,
        permissions=[
            AuthorizationFilters.AUTHENTICATED_STAFF_USER,
            AuthorizationFilters.AUTHENTICATED_APP,
        ],
    )

    class Meta:
        default_resolver = ChannelContextType.resolver_with_context
        description = (
            "Shipping method are the methods you'll use to get customer's orders to "
            "them. They are directly exposed to the customers."
        )
        interfaces = [relay.Node, ObjectWithMetadata]
        model = models.ShippingMethod

    @staticmethod
    def resolve_id(root: ChannelContext, _info):
        return graphene.Node.to_global_id("ShippingMethodType", root.node.id)

    @staticmethod
    def resolve_maximum_order_price(root: ChannelContext[models.ShippingMethod], info):
        maximum_order_price = getattr(root.node, "maximum_order_price", None)
        if maximum_order_price is not None:
            return maximum_order_price

        if not root.channel_slug:
            return None

        return (
            ShippingMethodChannelListingByShippingMethodIdAndChannelSlugLoader(
                info.context
            )
            .load((root.node.id, root.channel_slug))
            .then(lambda channel_listing: channel_listing.maximum_order_price)
        )

    @staticmethod
    def resolve_minimum_order_price(root: ChannelContext[models.ShippingMethod], info):
        minimum_order_price = getattr(root.node, "minimum_order_price", None)
        if minimum_order_price is not None:
            return minimum_order_price

        if not root.channel_slug:
            return None

        return (
            ShippingMethodChannelListingByShippingMethodIdAndChannelSlugLoader(
                info.context
            )
            .load((root.node.id, root.channel_slug))
            .then(lambda channel_listing: channel_listing.minimum_order_price)
        )

    @staticmethod
    def resolve_maximum_order_weight(root: ChannelContext[models.ShippingMethod], info):
        return convert_weight_to_default_weight_unit_promise(
            info.context, root.node.maximum_order_weight
        )

    @staticmethod
    def resolve_postal_code_rules(root: ChannelContext[models.ShippingMethod], info):
        return PostalCodeRulesByShippingMethodIdLoader(info.context).load(root.node.id)

    @staticmethod
    def resolve_minimum_order_weight(root: ChannelContext[models.ShippingMethod], info):
        return convert_weight_to_default_weight_unit_promise(
            info.context, root.node.minimum_order_weight
        )

    @staticmethod
    def resolve_channel_listings(root: ChannelContext[models.ShippingMethod], info):
        return ShippingMethodChannelListingByShippingMethodIdLoader(info.context).load(
            root.node.id
        )

    @staticmethod
    def resolve_excluded_products(
        root: ChannelContext[models.ShippingMethod], info, **kwargs
    ):
        from ..product.types import ProductCountableConnection

        qs: QuerySet[product_models.Product] | ChannelQsContext

        if not root.node.excluded_products:
            qs = product_models.Product.objects.none()
        else:
            qs = ChannelQsContext(
                qs=root.node.excluded_products.using(
                    get_database_connection_name(info.context)
                ).all(),
                channel_slug=None,
            )

        return create_connection_slice(qs, info, kwargs, ProductCountableConnection)

    @staticmethod
    def resolve_tax_class(root: ChannelContext[models.ShippingMethod], info):
        return (
            TaxClassByIdLoader(info.context).load(root.node.tax_class_id)
            if root.node.tax_class_id
            else None
        )


class ShippingZone(ChannelContextType[models.ShippingZone]):
    id = graphene.GlobalID(required=True, description="The ID of shipping zone.")
    name = graphene.String(required=True, description="Shipping zone name.")
    default = graphene.Boolean(
        required=True, description="Indicates if the shipping zone is default one."
    )
    price_range = graphene.Field(
        MoneyRange, description="Lowest and highest prices for the shipping."
    )
    countries = NonNullList(
        CountryDisplay,
        description="List of countries available for the method.",
        required=True,
    )
    shipping_methods = NonNullList(
        ShippingMethodType,
        description=(
            "List of shipping methods available for orders"
            " shipped to countries within this shipping zone."
        ),
    )
    warehouses = NonNullList(
        Warehouse,
        description="List of warehouses for shipping zone.",
        required=True,
    )
    channels = NonNullList(
        Channel,
        description="List of channels for shipping zone.",
        required=True,
    )
    description = graphene.String(description="Description of a shipping zone.")

    class Meta:
        default_resolver = ChannelContextType.resolver_with_context
        description = (
            "Represents a shipping zone in the shop. Zones are the concept used only "
            "for grouping shipping methods in the dashboard, and are never exposed to "
            "the customers directly."
        )
        model = models.ShippingZone
        interfaces = [relay.Node, ObjectWithMetadata]

    @staticmethod
    @traced_resolver
    def resolve_price_range(root: ChannelContext[models.ShippingZone], info):
        return resolve_price_range(info, root.channel_slug)

    @staticmethod
    def resolve_countries(root: ChannelContext[models.ShippingZone], _info):
        return [
            CountryDisplay(code=country.code, country=country.name)
            for country in root.node.countries
        ]

    @staticmethod
    def resolve_shipping_methods(root: ChannelContext[models.ShippingZone], info):
        def wrap_shipping_method_with_channel_context(shipping_methods):
            shipping_methods = [
                ChannelContext(node=shipping, channel_slug=root.channel_slug)
                for shipping in shipping_methods
            ]
            return shipping_methods

        channel_slug = root.channel_slug
        if channel_slug:
            return (
                ShippingMethodsByShippingZoneIdAndChannelSlugLoader(info.context)
                .load((root.node.id, channel_slug))
                .then(wrap_shipping_method_with_channel_context)
            )

        return (
            ShippingMethodsByShippingZoneIdLoader(info.context)
            .load(root.node.id)
            .then(wrap_shipping_method_with_channel_context)
        )

    @staticmethod
    def resolve_warehouses(root: ChannelContext[models.ShippingZone], info):
        return WarehousesByShippingZoneIdLoader(info.context).load(root.node.id)

    @staticmethod
    def resolve_channels(root: ChannelContext[models.ShippingZone], info):
        return ChannelsByShippingZoneIdLoader(info.context).load(root.node.id)


class ShippingMethod(BaseObjectType):
    id = graphene.ID(
        required=True, description="Unique ID of ShippingMethod available for Order."
    )
    type = ShippingMethodTypeEnum(
        description="Type of the shipping method.",
        deprecation_reason=DEFAULT_DEPRECATION_REASON,
    )
    name = graphene.String(required=True, description="Shipping method name.")
    description = JSONString(description="Shipping method description." + RICH_CONTENT)
    maximum_delivery_days = graphene.Int(
        description="Maximum delivery days for this shipping method."
    )
    minimum_delivery_days = graphene.Int(
        description="Minimum delivery days for this shipping method."
    )
    maximum_order_weight = graphene.Field(
        Weight,
        description="Maximum order weight for this shipping method.",
        deprecation_reason=DEFAULT_DEPRECATION_REASON,
    )
    minimum_order_weight = graphene.Field(
        Weight,
        description="Minimum order weight for this shipping method.",
        deprecation_reason=DEFAULT_DEPRECATION_REASON,
    )
    translation = TranslationField(
        ShippingMethodTranslation,
        type_name="shipping method",
        resolver=resolve_shipping_translation,
    )
    price = graphene.Field(
        Money, required=True, description="The price of selected shipping method."
    )
    maximum_order_price = graphene.Field(
        Money,
        description="Maximum order price for this shipping method.",
        deprecation_reason=DEFAULT_DEPRECATION_REASON,
    )
    minimum_order_price = graphene.Field(
        Money,
        description="Minimal order price for this shipping method.",
        deprecation_reason=DEFAULT_DEPRECATION_REASON,
    )
    active = graphene.Boolean(
        required=True,
        description="Describes if this shipping method is active and can be selected.",
    )
    message = graphene.String(description="Message connected to this shipping method.")

    class Meta:
        interfaces = [relay.Node, ObjectWithMetadata]
        doc_category = DOC_CATEGORY_SHIPPING
        description = (
            "Shipping methods that can be used as means of shipping "
            "for orders and checkouts."
        )

    @staticmethod
    def resolve_id(root: ShippingMethodData, _info):
        return root.graphql_id

    @staticmethod
    def resolve_maximum_order_weight(root: ShippingMethodData, info):
        return convert_weight_to_default_weight_unit_promise(
            info.context, root.maximum_order_weight
        )

    @staticmethod
    def resolve_minimum_order_weight(root: ShippingMethodData, info):
        return convert_weight_to_default_weight_unit_promise(
            info.context, root.minimum_order_weight
        )


class ShippingZoneCountableConnection(CountableConnection):
    class Meta:
        doc_category = DOC_CATEGORY_SHIPPING
        node = ShippingZone


class ShippingMethodsPerCountry(BaseObjectType):
    country_code = graphene.Field(
        CountryCodeEnum, required=True, description="The country code."
    )
    shipping_methods = NonNullList(
        ShippingMethod, description="List of available shipping methods."
    )

    class Meta:
        doc_category = DOC_CATEGORY_SHIPPING
        description = "List of shipping methods available for the country."
