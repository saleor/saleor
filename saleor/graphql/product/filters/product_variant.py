import django_filters
import graphene
from django.db.models import Exists, OuterRef, Q
from django.db.models.query import QuerySet

from ....attribute.models import (
    AssignedVariantAttribute,
    AssignedVariantAttributeValue,
    AttributeValue,
)
from ....product.models import Product, ProductVariant
from ...attribute.shared_filters import (
    AssignedAttributeWhereInput,
    filter_objects_by_attributes,
    validate_attribute_value_input,
)
from ...channel.filters import get_channel_slug_from_filter_data
from ...core.descriptions import (
    ADDED_IN_322,
    ADDED_IN_323,
    ADDED_IN_324,
)
from ...core.doc_category import DOC_CATEGORY_PRODUCTS
from ...core.filters import (
    BooleanWhereFilter,
    EnumWhereFilter,
    FilterInputObjectType,
    GlobalIDMultipleChoiceWhereFilter,
    ListObjectTypeFilter,
    ListObjectTypeWhereFilter,
    MetadataFilterBase,
    MetadataWhereFilterBase,
    ObjectTypeFilter,
    ObjectTypeWhereFilter,
)
from ...core.filters.where_input import StringFilterInput, WhereInputObjectType
from ...core.types import DateTimeRangeInput
from ...utils.filters import (
    filter_by_ids,
    filter_where_by_range_field,
    filter_where_by_value_field,
)
from ..enums import StockAvailability
from .product_helpers import (
    where_filter_variant_is_available_in_channel,
    where_filter_variant_stock_availability,
    where_filter_variant_stocks,
)
from .shared import ProductStockFilterInput, filter_updated_at_range


def filter_sku_list(qs, _, value):
    return qs.filter(sku__in=value)


def _get_assigned_variant_attribute_for_attribute_value_qs(
    attribute_values: QuerySet[AttributeValue],
    db_connection_name: str,
):
    assigned_attr_value = AssignedVariantAttributeValue.objects.using(
        db_connection_name
    ).filter(
        value__in=attribute_values,
        assignment_id=OuterRef("id"),
    )
    return Q(
        Exists(
            AssignedVariantAttribute.objects.using(db_connection_name).filter(
                Exists(assigned_attr_value), variant_id=OuterRef("pk")
            )
        )
    )


def filter_variants_by_attributes(
    qs: QuerySet[ProductVariant], value: list[dict]
) -> QuerySet[ProductVariant]:
    return filter_objects_by_attributes(
        qs,
        value,
        _get_assigned_variant_attribute_for_attribute_value_qs,
    )


class ProductVariantFilter(MetadataFilterBase):
    search = django_filters.CharFilter(method="product_variant_filter_search")
    sku = ListObjectTypeFilter(input_class=graphene.String, method=filter_sku_list)
    updated_at = ObjectTypeFilter(
        input_class=DateTimeRangeInput, method=filter_updated_at_range
    )

    class Meta:
        model = ProductVariant
        fields = ["search", "sku"]

    def product_variant_filter_search(self, queryset, _name, value):
        if not value:
            return queryset
        qs = Q(name__ilike=value) | Q(sku__ilike=value)
        products = (
            Product.objects.using(queryset.db).filter(name__ilike=value).values("pk")
        )
        qs |= Q(Exists(products.filter(variants=OuterRef("pk"))))
        return queryset.filter(qs)


class ProductVariantWhere(MetadataWhereFilterBase):
    ids = GlobalIDMultipleChoiceWhereFilter(method=filter_by_ids("ProductVariant"))
    sku = ObjectTypeWhereFilter(
        input_class=StringFilterInput,
        method="filter_product_sku",
        help_text="Filter by product SKU.",
    )
    external_reference = ObjectTypeWhereFilter(
        input_class=StringFilterInput,
        method="filter_external_reference",
        help_text="Filter by external reference." + ADDED_IN_323,
    )
    updated_at = ObjectTypeWhereFilter(
        input_class=DateTimeRangeInput,
        method="filter_updated_at",
        help_text="Filter by when was the most recent update.",
    )
    attributes = ListObjectTypeWhereFilter(
        input_class=AssignedAttributeWhereInput,
        method="filter_attributes",
        help_text="Filter by attributes associated with the variant." + ADDED_IN_322,
    )
    stock_availability = EnumWhereFilter(
        input_class=StockAvailability,
        method="filter_stock_availability",
        help_text=(
            "Filter by variants having a specific stock status in the given channel."
            + ADDED_IN_324
        ),
    )
    stocks = ObjectTypeWhereFilter(
        input_class=ProductStockFilterInput,
        method="filter_stocks",
        help_text="Filter by stock of the variant." + ADDED_IN_324,
    )
    is_available_in_channel = BooleanWhereFilter(
        method="filter_is_available_in_channel",
        help_text=(
            "Filter by variants that have a price in the given channel. "
            "Requires the `channel` argument; without it no variants are returned."
            + ADDED_IN_324
        ),
    )

    class Meta:
        model = ProductVariant
        fields = []

    @staticmethod
    def filter_product_sku(qs, _, value):
        return filter_where_by_value_field(qs, "sku", value)

    @staticmethod
    def filter_external_reference(qs, _, value):
        return filter_where_by_value_field(qs, "external_reference", value)

    @staticmethod
    def filter_updated_at(qs, _, value):
        return filter_where_by_range_field(qs, "updated_at", value)

    @staticmethod
    def filter_attributes(qs, _, value):
        if not value:
            return qs.none()
        return filter_variants_by_attributes(qs, value)

    def filter_stock_availability(self, qs, name, value):
        channel_slug = get_channel_slug_from_filter_data(self.data)
        return where_filter_variant_stock_availability(qs, name, value, channel_slug)

    @staticmethod
    def filter_stocks(qs, name, value):
        return where_filter_variant_stocks(qs, name, value)

    def filter_is_available_in_channel(self, qs, name, value):
        channel_slug = get_channel_slug_from_filter_data(self.data)
        return where_filter_variant_is_available_in_channel(
            qs, name, value, channel_slug
        )

    def is_valid(self):
        if attributes := self.data.get("attributes"):
            validate_attribute_value_input(attributes, self.queryset.db)
        return super().is_valid()


class ProductVariantFilterInput(FilterInputObjectType):
    class Meta:
        doc_category = DOC_CATEGORY_PRODUCTS
        filterset_class = ProductVariantFilter


class ProductVariantWhereInput(WhereInputObjectType):
    class Meta:
        doc_category = DOC_CATEGORY_PRODUCTS
        filterset_class = ProductVariantWhere
