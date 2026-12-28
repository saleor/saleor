import graphene
from django.core.exceptions import ValidationError

from .....core.editorjs import editorjs_to_text
from .....core.tracing import traced_atomic_transaction
from .....permission.enums import ProductPermissions
from .....product import models
from .....product.error_codes import ProductErrorCode
from .....product.lock_objects import acquire_category_tree_lock
from ....core import ResolveInfo
from ....core.descriptions import ADDED_IN_323, RICH_CONTENT
from ....core.doc_category import DOC_CATEGORY_PRODUCTS
from ....core.fields import JSONString
from ....core.mutations import DeprecatedModelMutation
from ....core.types import (
    BaseInputObjectType,
    NonNullList,
    ProductError,
    SeoInput,
    Upload,
)
from ....core.utils import ext_ref_to_global_id_or_error
from ....core.validators import (
    clean_editorjs_field,
    clean_seo_fields,
    validate_slug_and_generate_if_needed,
)
from ....core.validators.file import clean_image_file
from ....meta.inputs import MetadataInput, MetadataInputDescription
from ....plugins.dataloaders import get_plugin_manager_promise
from ...types import Category


class CategoryInput(BaseInputObjectType):
    description = JSONString(description="Category description." + RICH_CONTENT)
    name = graphene.String(description="Category name.")
    slug = graphene.String(description="Category slug.")
    external_reference = graphene.String(
        description=f"External ID of this category.{ADDED_IN_323}",
        required=False,
    )
    seo = SeoInput(description="Search engine optimization fields.")
    full_description = JSONString(
        description="Full description of the category. Pass null to clear it. "
        "Omit to preserve the current value on update." + RICH_CONTENT + ADDED_IN_323
    )
    background_image = Upload(description="Background image file.")
    background_image_alt = graphene.String(description="Alt text for a product media.")
    metadata = NonNullList(
        MetadataInput,
        description="Fields required to update the category metadata. "
        f"{MetadataInputDescription.PUBLIC_METADATA_INPUT}",
        required=False,
    )
    private_metadata = NonNullList(
        MetadataInput,
        description="Fields required to update the category private metadata. "
        f"{MetadataInputDescription.PRIVATE_METADATA_INPUT}",
        required=False,
    )

    class Meta:
        doc_category = DOC_CATEGORY_PRODUCTS


class CategoryCreate(DeprecatedModelMutation):
    class Arguments:
        input = CategoryInput(
            required=True, description="Fields required to create a category."
        )
        parent_id = graphene.ID(
            description=(
                "ID of the parent category. If empty, category will be top level "
                "category."
            ),
            name="parent",
        )
        parent_external_reference = graphene.String(
            description=(
                "External reference of the parent category. Can't be combined with "
                "`parent`." + ADDED_IN_323
            ),
        )

    class Meta:
        description = "Creates a new category."
        model = models.Category
        object_type = Category
        permissions = (ProductPermissions.MANAGE_PRODUCTS,)
        error_type_class = ProductError
        error_type_field = "product_errors"
        support_meta_field = True
        support_private_meta_field = True

    @classmethod
    def clean_input(cls, info: ResolveInfo, instance, data, **kwargs):
        cleaned_input = super().clean_input(info, instance, data, **kwargs)
        if "full_description" in cleaned_input:
            cleaned_input["full_description"] = clean_editorjs_field(
                cleaned_input["full_description"], "full_description"
            )
        if "description" in cleaned_input:
            description = cleaned_input["description"]
            cleaned_input["description_plaintext"] = (
                editorjs_to_text(description) if description else ""
            )
        try:
            cleaned_input = validate_slug_and_generate_if_needed(
                instance, "name", cleaned_input
            )
        except ValidationError as e:
            e.code = ProductErrorCode.REQUIRED.value
            raise ValidationError({"slug": e}) from e
        parent_id = cls.get_parent_id(
            data["parent_id"], data["parent_external_reference"]
        )
        if parent_id:
            parent = cls.get_node_or_error(
                info, parent_id, field="parent", only_type=Category
            )
            cleaned_input["parent"] = parent
        if data.get("background_image"):
            clean_image_file(cleaned_input, "background_image", ProductErrorCode)
        clean_seo_fields(cleaned_input)
        return cleaned_input

    @staticmethod
    def get_parent_id(
        parent_id: str | None, parent_external_reference: str | None
    ) -> str | None:
        if not parent_external_reference:
            return parent_id
        if parent_id:
            raise ValidationError(
                {
                    "parent_external_reference": ValidationError(
                        "Argument 'parent' cannot be combined with "
                        "'parentExternalReference'",
                        code=ProductErrorCode.INVALID.value,
                    )
                }
            )
        return ext_ref_to_global_id_or_error(
            models.Category,
            parent_external_reference,
            field="parent_external_reference",
        )

    @classmethod
    def save(cls, info: ResolveInfo, instance, cleaned_input, /, instance_tracker=None):
        """Insert under the tree lock. Updates can't re-parent, so they skip it."""
        if instance.pk is not None:
            super().save(info, instance, cleaned_input, instance_tracker)
            return
        with traced_atomic_transaction():
            acquire_category_tree_lock()
            instance.save()

    @classmethod
    def perform_mutation(cls, root, info: ResolveInfo, /, **data):
        parent_id = data.pop("parent_id", None)
        data["input"]["parent_id"] = parent_id
        data["input"]["parent_external_reference"] = data.pop(
            "parent_external_reference", None
        )
        return super().perform_mutation(root, info, **data)

    @classmethod
    def post_save_action(cls, info: ResolveInfo, instance, _cleaned_input):
        manager = get_plugin_manager_promise(info.context).get()
        cls.call_event(manager.category_created, instance)
