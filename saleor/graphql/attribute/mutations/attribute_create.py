import graphene
from django.core.exceptions import ValidationError

from ....attribute import AttributeInputType
from ....attribute import models as models
from ....attribute.error_codes import AttributeErrorCode
from ....webhook.event_types import WebhookEventAsyncType
from ...core import ResolveInfo
from ...core.context import ChannelContext
from ...core.descriptions import ADDED_IN_322, ADDED_IN_323, DEPRECATED_IN_3X_INPUT
from ...core.doc_category import DOC_CATEGORY_ATTRIBUTES
from ...core.enums import MeasurementUnitsEnum
from ...core.fields import JSONString
from ...core.mutations import DeprecatedModelMutation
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
from ..enums import AttributeEntityTypeEnum, AttributeInputTypeEnum, AttributeTypeEnum
from ..types import Attribute
from .mixins import REFERENCE_TYPES_LIMIT, AttributeMixin
from .permissions import check_attribute_type_permissions


class AttributeValueInput(BaseInputObjectType):
    value = graphene.String(description=AttributeValueDescriptions.VALUE)
    rich_text = JSONString(
        description=AttributeValueDescriptions.RICH_TEXT
        + DEPRECATED_IN_3X_INPUT
        + "The rich text attribute hasn't got predefined value, so can be specified "
        "only from instance that supports the given attribute."
    )
    plain_text = graphene.String(
        description=AttributeValueDescriptions.PLAIN_TEXT
        + DEPRECATED_IN_3X_INPUT
        + "The plain text attribute hasn't got predefined value, so can be specified "
        "only from instance that supports the given attribute."
    )
    file_url = graphene.String(
        required=False,
        description="URL of the file attribute. Every time, a new value is created.",
    )
    content_type = graphene.String(required=False, description="File content type.")
    external_reference = graphene.String(
        description="External ID of this attribute value.",
        required=False,
    )

    class Meta:
        doc_category = DOC_CATEGORY_ATTRIBUTES


class AttributeValueCreateInput(AttributeValueInput):
    name = graphene.String(required=True, description=AttributeValueDescriptions.NAME)

    class Meta:
        doc_category = DOC_CATEGORY_ATTRIBUTES


class AttributeCreateInput(BaseInputObjectType):
    input_type = AttributeInputTypeEnum(description=AttributeDescriptions.INPUT_TYPE)
    entity_type = AttributeEntityTypeEnum(description=AttributeDescriptions.ENTITY_TYPE)
    name = graphene.String(required=True, description=AttributeDescriptions.NAME)
    slug = graphene.String(required=False, description=AttributeDescriptions.SLUG)
    type = AttributeTypeEnum(description=AttributeDescriptions.TYPE, required=True)
    unit = MeasurementUnitsEnum(description=AttributeDescriptions.UNIT, required=False)
    values = NonNullList(
        AttributeValueCreateInput, description=AttributeDescriptions.VALUES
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
        description="External ID of this attribute.", required=False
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

    class Meta:
        doc_category = DOC_CATEGORY_ATTRIBUTES
        description = (
            "Represents an input for create of attribute.\n\n"
            "NOTE: Deprecated fields `filterableInStorefront`, "
            "`storefrontSearchPosition` and `availableInGrid` are not supported in "
            "bulk mutations: `attributeBulkCreate`, `attributeBulkUpdate`."
        )


class AttributeCreate(AttributeMixin, DeprecatedModelMutation):
    # Needed by AttributeMixin,
    # represents the input name for the passed list of values
    ATTRIBUTE_VALUES_FIELD = "values"

    attribute = graphene.Field(Attribute, description="The created attribute.")

    class Arguments:
        input = AttributeCreateInput(
            required=True, description="Fields required to create an attribute."
        )

    class Meta:
        model = models.Attribute
        object_type = Attribute
        description = "Creates an attribute."
        error_type_class = AttributeError
        error_type_field = "attribute_errors"
        support_meta_field = True
        support_private_meta_field = True
        webhook_events_info = [
            WebhookEventInfo(
                type=WebhookEventAsyncType.ATTRIBUTE_CREATED,
                description="An attribute was created.",
            ),
        ]

    @classmethod
    def clean_input(cls, info: ResolveInfo, instance, data, **kwargs):
        cleaned_input = super().clean_input(info, instance, data, **kwargs)
        is_reference_type = cleaned_input.get("input_type") in [
            AttributeInputType.REFERENCE,
            AttributeInputType.SINGLE_REFERENCE,
        ]
        if is_reference_type and not cleaned_input.get("entity_type"):
            raise ValidationError(
                {
                    "entity_type": ValidationError(
                        "Entity type is required for reference input type.",
                        code=AttributeErrorCode.REQUIRED.value,
                    )
                }
            )
        return cleaned_input

    @classmethod
    def perform_mutation(  # type: ignore[override]
        cls, _root, info: ResolveInfo, /, *, input
    ):
        # check permissions based on attribute type
        check_attribute_type_permissions(cls, info.context, [input["type"]])

        cls.validate_reference_types_limit(input)
        instance = models.Attribute()

        # Do cleaning and uniqueness checks
        cleaned_input = cls.clean_input(info, instance, input)
        cls.clean_attribute(instance, cleaned_input)
        cls.clean_values(cleaned_input, instance)
        metadata, private_metadata = cls.clean_metadata_input(cleaned_input)

        # Construct the attribute
        instance = cls.construct_instance(instance, cleaned_input)
        cls.validate_and_update_metadata(instance, metadata, private_metadata)
        cls.clean_instance(info, instance)

        # Commit it
        instance.save()
        cls._save_m2m(info, instance, cleaned_input)
        cls.post_save_action(info, instance, cleaned_input)
        # Return the attribute that was created
        return AttributeCreate(attribute=ChannelContext(instance, None))

    @classmethod
    def post_save_action(cls, info: ResolveInfo, instance, cleaned_input):
        manager = get_plugin_manager_promise(info.context).get()
        cls.call_event(manager.attribute_created, instance)
