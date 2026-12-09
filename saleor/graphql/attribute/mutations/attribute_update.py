import graphene
from django.core.exceptions import ValidationError

from ....attribute import models as models
from ....attribute.error_codes import AttributeErrorCode
from ....page.utils import mark_pages_search_vector_as_dirty_in_batches
from ....product.utils.search_helpers import (
    mark_products_search_vector_as_dirty_in_batches,
)
from ....webhook.event_types import WebhookEventAsyncType
from ...core import ResolveInfo
from ...core.context import ChannelContext
from ...core.descriptions import ADDED_IN_322, ADDED_IN_323, DEPRECATED_IN_3X_INPUT
from ...core.doc_category import DOC_CATEGORY_ATTRIBUTES
from ...core.enums import MeasurementUnitsEnum
from ...core.mutations import ModelWithExtRefMutation
from ...core.types import AttributeError, BaseInputObjectType, NonNullList
from ...core.utils import WebhookEventInfo
from ...meta.inputs import MetadataInput, MetadataInputDescription
from ...plugins.dataloaders import get_plugin_manager_promise
from ..descriptions import (
    DASHBOARD_FLAG_DEPRECATION_REASON,
    STOREFRONT_FLAG_DEPRECATION_REASON,
    AttributeDescriptions,
    AttributeValueDescriptions,
)
from ..types import Attribute
from .attribute_create import AttributeValueInput
from .mixins import REFERENCE_TYPES_LIMIT, AttributeMixin
from .permissions import (
    check_any_attribute_type_permission,
    check_attribute_type_permissions,
)
from .utils import (
    get_page_ids_to_search_index_update_for_attribute_values,
    get_product_ids_to_search_index_update_for_attribute_values,
)


class AttributeValueUpdateInput(AttributeValueInput):
    name = graphene.String(required=False, description=AttributeValueDescriptions.NAME)

    class Meta:
        doc_category = DOC_CATEGORY_ATTRIBUTES


class AttributeUpdateInput(BaseInputObjectType):
    name = graphene.String(description=AttributeDescriptions.NAME)
    slug = graphene.String(description=AttributeDescriptions.SLUG)
    unit = MeasurementUnitsEnum(description=AttributeDescriptions.UNIT, required=False)
    remove_values = NonNullList(
        graphene.ID,
        name="removeValues",
        description="IDs of values to be removed from this attribute.",
    )
    add_values = NonNullList(
        AttributeValueUpdateInput,
        name="addValues",
        description="New values to be created for this attribute.",
    )
    value_required = graphene.Boolean(description=AttributeDescriptions.VALUE_REQUIRED)
    is_variant_only = graphene.Boolean(
        required=False, description=AttributeDescriptions.IS_VARIANT_ONLY
    )
    visible_in_storefront = graphene.Boolean(
        description=AttributeDescriptions.VISIBLE_IN_STOREFRONT
    )
    filterable_in_storefront = graphene.Boolean(
        description=AttributeDescriptions.FILTERABLE_IN_STOREFRONT
        + DEPRECATED_IN_3X_INPUT
        + " "
        + STOREFRONT_FLAG_DEPRECATION_REASON
    )
    filterable_in_dashboard = graphene.Boolean(
        description=AttributeDescriptions.FILTERABLE_IN_DASHBOARD
        + DEPRECATED_IN_3X_INPUT
        + " "
        + DASHBOARD_FLAG_DEPRECATION_REASON
    )
    storefront_search_position = graphene.Int(
        required=False,
        description=AttributeDescriptions.STOREFRONT_SEARCH_POSITION
        + DEPRECATED_IN_3X_INPUT
        + " "
        + STOREFRONT_FLAG_DEPRECATION_REASON,
    )
    available_in_grid = graphene.Boolean(
        required=False,
        description=AttributeDescriptions.AVAILABLE_IN_GRID
        + DEPRECATED_IN_3X_INPUT
        + " "
        + STOREFRONT_FLAG_DEPRECATION_REASON,
    )
    external_reference = graphene.String(
        description="External ID of this product.", required=False
    )
    reference_types = NonNullList(
        graphene.ID,
        required=False,
        description=(
            "Specifies reference types to narrow down the choices of reference "
            "objects. Applicable only for `REFERENCE` and `SINGLE_REFERENCE` "
            "attributes with `PRODUCT`, `PRODUCT_VARIANT` and `PAGE` entity types. "
            "Accepts `ProductType` IDs for `PRODUCT` and `PRODUCT_VARIANT` "
            "entity types, and `PageType` IDs for `PAGE` entity type. "
            "If omitted, all objects of the selected entity type are available "
            "as attribute values.\n\n"
            f"A maximum of {REFERENCE_TYPES_LIMIT} reference types can be specified."
            + ADDED_IN_322
        ),
    )
    metadata = NonNullList(
        MetadataInput,
        description=(
            "Fields required to update the attribute metadata. "
            f"{MetadataInputDescription.PUBLIC_METADATA_INPUT}" + ADDED_IN_323
        ),
        required=False,
    )
    private_metadata = NonNullList(
        MetadataInput,
        description=(
            "Fields required to update the attribute private metadata. "
            f"{MetadataInputDescription.PRIVATE_METADATA_INPUT}" + ADDED_IN_323
        ),
        required=False,
    )

    class Meta:
        doc_category = DOC_CATEGORY_ATTRIBUTES
        description = (
            "Represents an input for update of attribute.\n\n"
            "NOTE: Deprecated fields `filterableInStorefront`, "
            "`storefrontSearchPosition` and `availableInGrid` are not supported in "
            "bulk mutations: `attributeBulkCreate`, `attributeBulkUpdate`."
        )


class AttributeUpdate(AttributeMixin, ModelWithExtRefMutation):
    # Needed by AttributeMixin,
    # represents the input name for the passed list of values
    ATTRIBUTE_VALUES_FIELD = "add_values"

    attribute = graphene.Field(Attribute, description="The updated attribute.")

    class Arguments:
        id = graphene.ID(required=False, description="ID of an attribute to update.")
        external_reference = graphene.String(
            required=False,
            description="External ID of an attribute to update.",
        )
        input = AttributeUpdateInput(
            required=True, description="Fields required to update an attribute."
        )

    class Meta:
        model = models.Attribute
        object_type = Attribute
        description = (
            "Updates attribute.\n\nRequires one of the following permissions, "
            "depending on the attribute type: "
            "MANAGE_PRODUCT_TYPES_AND_ATTRIBUTES for `PRODUCT_TYPE` attributes, "
            "MANAGE_PAGE_TYPES_AND_ATTRIBUTES for `PAGE_TYPE` attributes, "
            "MANAGE_CUSTOMER_TYPES_AND_ATTRIBUTES for `CUSTOMER_TYPE` attributes."
        )
        error_type_class = AttributeError
        error_type_field = "attribute_errors"
        support_meta_field = True
        support_private_meta_field = True
        webhook_events_info = [
            WebhookEventInfo(
                type=WebhookEventAsyncType.ATTRIBUTE_UPDATED,
                description="An attribute was updated.",
            ),
        ]

    @classmethod
    def clean_remove_values(cls, cleaned_input, instance):
        """Check if the values to be removed are assigned to the given attribute."""
        remove_values = cleaned_input.get("remove_values", [])
        for value in remove_values:
            if value.attribute != instance:
                msg = f"Value {value} does not belong to this attribute."
                raise ValidationError(
                    {
                        "remove_values": ValidationError(
                            msg, code=AttributeErrorCode.INVALID.value
                        )
                    }
                )
        return remove_values

    @classmethod
    def _save_m2m(cls, info: ResolveInfo, instance, cleaned_data):
        super()._save_m2m(info, instance, cleaned_data)
        for attribute_value in cleaned_data.get("remove_values", []):
            attribute_value.delete()

    @classmethod
    def perform_mutation(  # type: ignore[override]
        cls, _root, info: ResolveInfo, /, *, external_reference=None, id=None, input
    ):
        # Concrete permission is checked after instance is resolved.
        check_any_attribute_type_permission(cls, info.context)
        instance = cls.get_instance(info, external_reference=external_reference, id=id)
        check_attribute_type_permissions(cls, info.context, [instance.type])

        cls.validate_reference_types_limit(input)
        # Do cleaning and uniqueness checks
        cleaned_input = cls.clean_input(info, instance, input)
        cls.clean_attribute(instance, cleaned_input)
        cls.clean_values(cleaned_input, instance)
        remove_values = cls.clean_remove_values(cleaned_input, instance)
        metadata, private_metadata = cls.clean_metadata_input(cleaned_input)
        product_ids = get_product_ids_to_search_index_update_for_attribute_values(
            remove_values
        )
        page_ids = get_page_ids_to_search_index_update_for_attribute_values(
            remove_values
        )

        # Construct the attribute
        instance = cls.construct_instance(instance, cleaned_input)
        cls.validate_and_update_metadata(instance, metadata, private_metadata)
        cls.clean_instance(info, instance)

        # Commit it
        instance.save()
        cls._save_m2m(info, instance, cleaned_input)
        cls.post_save_action(info, instance, cleaned_input)
        if remove_values:
            mark_products_search_vector_as_dirty_in_batches(product_ids)
            mark_pages_search_vector_as_dirty_in_batches(page_ids)

        # Return the attribute that was created
        return AttributeUpdate(attribute=ChannelContext(instance, None))

    @classmethod
    def post_save_action(cls, info: ResolveInfo, instance, cleaned_input):
        manager = get_plugin_manager_promise(info.context).get()
        cls.call_event(manager.attribute_updated, instance)
