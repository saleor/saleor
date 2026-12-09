import graphene

from .....core.tracing import traced_atomic_transaction
from .....discount.utils.promotion import mark_active_catalogue_promotion_rules_as_dirty
from .....permission.enums import ProductPermissions
from .....product import models
from ....core import ResolveInfo
from ....core.context import ChannelContext
from ....core.descriptions import ADDED_IN_323
from ....core.doc_category import DOC_CATEGORY_PRODUCTS
from ....core.mutations import BaseMutation
from ....core.types import CollectionError, NonNullList
from ....plugins.dataloaders import get_plugin_manager_promise
from ...types import Collection
from .utils import get_products_by_ids_or_external_references


class CollectionAddProducts(BaseMutation):
    collection = graphene.Field(
        Collection, description="Collection to which products will be added."
    )

    class Arguments:
        collection_id = graphene.Argument(
            graphene.ID, required=False, description="ID of a collection."
        )
        collection_external_reference = graphene.String(
            required=False, description=f"External ID of a collection.{ADDED_IN_323}"
        )
        products = NonNullList(
            graphene.ID,
            required=False,
            description=(
                "List of product IDs. Can't be combined with "
                "`productExternalReferences`."
            ),
        )
        product_external_references = NonNullList(
            graphene.String,
            required=False,
            description=(
                "List of product external references. Can't be combined with "
                "`products`." + ADDED_IN_323
            ),
        )

    class Meta:
        description = "Adds products to a collection."
        doc_category = DOC_CATEGORY_PRODUCTS
        permissions = (ProductPermissions.MANAGE_PRODUCTS,)
        error_type_class = CollectionError
        error_type_field = "collection_errors"

    @classmethod
    def perform_mutation(
        cls,
        _root,
        info: ResolveInfo,
        /,
        *,
        collection_id=None,
        collection_external_reference=None,
        products=None,
        product_external_references=None,
    ):
        collection = cls.get_node_by_id_or_external_reference(
            info,
            node_id=collection_id,
            external_reference=collection_external_reference,
            only_type=Collection,
            id_field="collection_id",
            external_reference_field="collection_external_reference",
        )
        products = get_products_by_ids_or_external_references(
            products, product_external_references
        )
        manager = get_plugin_manager_promise(info.context).get()
        with traced_atomic_transaction():
            collection.products.add(*products)
            for product in products:
                cls.call_event(manager.product_updated, product)

        if products:
            channel_ids = models.ProductChannelListing.objects.filter(
                product_id__in=[product.id for product in products]
            ).values_list("channel_id", flat=True)
            # This will finally recalculate discounted prices for products.
            cls.call_event(mark_active_catalogue_promotion_rules_as_dirty, channel_ids)

        return CollectionAddProducts(
            collection=ChannelContext(node=collection, channel_slug=None)
        )
