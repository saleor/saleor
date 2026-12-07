from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db.models import QuerySet
from graphene.utils.str_converters import to_camel_case

from .....core.editorjs import editorjs_to_text
from .....core.models import ModelWithExternalReference
from .....product.error_codes import ProductErrorCode
from .....product.models import Category, Collection
from ....core.mutations import MISSING_NODE_ERROR_MESSAGE_PREFIX
from ....core.validators import validate_slug_and_generate_if_needed


def clean_weight(cleaned_input: dict):
    weight = cleaned_input.get("weight")
    if weight and weight.value < 0:
        raise ValidationError(
            {
                "weight": ValidationError(
                    "Product can't have negative weight.",
                    code=ProductErrorCode.INVALID.value,
                )
            }
        )


def clean_slug(cleaned_input: dict, instance):
    try:
        validate_slug_and_generate_if_needed(instance, "name", cleaned_input)
    except ValidationError as e:
        e.code = ProductErrorCode.REQUIRED.value
        raise ValidationError({"slug": e}) from e


def clean_description(cleaned_input: dict):
    if "description" in cleaned_input:
        description = cleaned_input["description"]
        cleaned_input["description_plaintext"] = (
            editorjs_to_text(description) if description else ""
        )


@dataclass(frozen=True)
class ProductReferences:
    """Categories and collections referenced by external reference in product inputs."""

    categories: dict[str, Category]
    collections: dict[str, Collection]


def _get_by_external_references[M: ModelWithExternalReference](
    qs: QuerySet[M], external_references: set[str]
) -> dict[str, M]:
    if not external_references:
        return {}
    return {
        instance.external_reference: instance
        for instance in qs.filter(external_reference__in=external_references)
        if instance.external_reference
    }


def fetch_product_references(inputs: Iterable[Mapping]) -> ProductReferences:
    """Fetch categories and collections referenced in the inputs, one query per type."""
    category_references: set[str] = set()
    collection_references: set[str] = set()
    for data in inputs:
        if category_reference := data.get("category_external_reference"):
            category_references.add(category_reference)
        collection_references.update(data.get("collection_external_references") or [])
    return ProductReferences(
        categories=_get_by_external_references(
            Category.objects.all(), category_references
        ),
        collections=_get_by_external_references(
            Collection.objects.all(), collection_references
        ),
    )


def _combined_error(id_field: str, external_reference_field: str) -> ValidationError:
    return ValidationError(
        f"Argument '{to_camel_case(id_field)}' cannot be combined with "
        f"'{to_camel_case(external_reference_field)}'",
        code=ProductErrorCode.INVALID.value,
    )


def _not_found_error(external_reference: str) -> ValidationError:
    return ValidationError(
        f"{MISSING_NODE_ERROR_MESSAGE_PREFIX} {external_reference}",
        code=ProductErrorCode.NOT_FOUND.value,
    )


def clean_product_references(cleaned_input: dict, references: ProductReferences):
    """Resolve `categoryExternalReference` and `collectionExternalReferences`.

    Each external reference field replaces its ID counterpart (`category`,
    `collections`), so giving both raises an error. Resolved instances are stored
    under the ID field, which the mutation saves as usual.
    """
    errors: defaultdict[str, list[ValidationError]] = defaultdict(list)

    category_reference = cleaned_input.pop("category_external_reference", None)
    if category_reference:
        if cleaned_input.get("category") is not None:
            errors["category_external_reference"].append(
                _combined_error("category", "category_external_reference")
            )
        elif category := references.categories.get(category_reference):
            cleaned_input["category"] = category
        else:
            errors["category_external_reference"].append(
                _not_found_error(category_reference)
            )

    collection_references = cleaned_input.pop("collection_external_references", None)
    if collection_references is not None:
        if cleaned_input.get("collections") is not None:
            errors["collection_external_references"].append(
                _combined_error("collections", "collection_external_references")
            )
        else:
            collections = []
            for collection_reference in dict.fromkeys(collection_references):
                if collection := references.collections.get(collection_reference):
                    collections.append(collection)
                else:
                    errors["collection_external_references"].append(
                        _not_found_error(collection_reference)
                    )
            cleaned_input["collections"] = collections

    if errors:
        raise ValidationError(errors)
