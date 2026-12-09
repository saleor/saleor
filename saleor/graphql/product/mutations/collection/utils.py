from django.core.exceptions import ValidationError

from .....product import models
from .....product.error_codes import CollectionErrorCode
from ....core.mutations import MISSING_NODE_ERROR_MESSAGE_PREFIX, BaseMutation
from ....core.validators import validate_one_of_args_is_in_mutation
from ...types import Product


def get_products_by_ids_or_external_references(
    products: list[str] | None, product_external_references: list[str] | None
) -> list[models.Product]:
    """Return the products given by exactly one of a list of IDs or external references.

    An argument counts as given when it is not null, so an empty list is accepted
    as the chosen argument. An empty `productExternalReferences` list is a no-op.
    """
    validate_one_of_args_is_in_mutation(
        "products",
        products is not None,
        "product_external_references",
        product_external_references is not None,
        use_camel_case=True,
    )
    if products is not None:
        return BaseMutation.get_nodes_or_error(
            products, "products", only_type=Product, qs=models.Product.objects.all()
        )

    references = list(dict.fromkeys(product_external_references or []))
    if not references:
        return []
    product_by_reference = {
        product.external_reference: product
        for product in models.Product.objects.filter(external_reference__in=references)
    }
    missing = [ref for ref in references if ref not in product_by_reference]
    if missing:
        raise ValidationError(
            {
                "product_external_references": [
                    ValidationError(
                        f"{MISSING_NODE_ERROR_MESSAGE_PREFIX} {ref}",
                        code=CollectionErrorCode.NOT_FOUND.value,
                    )
                    for ref in missing
                ]
            }
        )
    return [product_by_reference[ref] for ref in references]
