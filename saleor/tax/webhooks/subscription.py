from graphql.language.ast import Document, Field, OperationDefinition

TAX_SUBSCRIPTION_FIELDS = frozenset({"checkoutCalculateTaxes", "orderCalculateTaxes"})


def get_tax_subscription_field(document: Document) -> Field | None:
    """Return the `checkoutCalculateTaxes` / `orderCalculateTaxes` root field.

    These fields accept tax webhook requirements and send the same payload as the
    `event` field. Subscriptions using `event` return `None`.
    """
    for definition in document.definitions:
        if not (
            isinstance(definition, OperationDefinition)
            and definition.operation == "subscription"
        ):
            continue
        for selection in definition.selection_set.selections:
            if (
                isinstance(selection, Field)
                and selection.name.value in TAX_SUBSCRIPTION_FIELDS
            ):
                return selection
    return None
