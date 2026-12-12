import graphene
from django.core.exceptions import ValidationError

from ....checkout.actions import call_checkout_info_event
from ....checkout.error_codes import CheckoutErrorCode
from ....checkout.fetch import (
    fetch_checkout_info,
    fetch_checkout_lines,
)
from ....checkout.lock_objects import checkout_qs_select_for_update
from ....checkout.utils import add_variants_to_checkout, invalidate_checkout
from ....core.exceptions import NonExistingCheckout
from ....core.tracing import traced_atomic_transaction
from ....core.utils import metadata_manager
from ....warehouse.reservations import get_reservation_length, is_reservation_enabled
from ....webhook.event_types import WebhookEventAsyncType
from ...app.dataloaders import get_app_promise
from ...core import ResolveInfo
from ...core.context import SyncWebhookControlContext
from ...core.descriptions import ADDED_IN_323, DEPRECATED_IN_3X_INPUT
from ...core.doc_category import DOC_CATEGORY_CHECKOUT
from ...core.enums import MetadataErrorCode
from ...core.mutations import MISSING_NODE_ERROR_MESSAGE_PREFIX, BaseMutation
from ...core.scalars import UUID
from ...core.types import CheckoutError, NonNullList
from ...core.utils import WebhookEventInfo
from ...core.validators import validate_variants_available_in_channel
from ...plugins.dataloaders import get_plugin_manager_promise
from ...product.types import ProductVariant
from ...site.dataloaders import get_site_promise
from ..types import Checkout, CheckoutLineQuantityAdjustment
from .checkout_create import CheckoutLineInput
from .utils import (
    check_permissions_for_custom_prices,
    get_checkout,
    get_variants_and_total_quantities,
    group_lines_input_on_add,
    mark_checkout_deliveries_as_stale_if_needed,
    validate_price_override_reason,
    validate_variants_are_published,
    validate_variants_available_for_purchase,
)
from .utils_quantity_availability_adjustment import (
    CheckoutLineQuantityAdjustment as CheckoutLineQuantityAdjustmentData,
)
from .utils_quantity_availability_adjustment import (
    check_lines_quantity,
    clamp_lines_data_to_available_quantity,
    get_lines_quantity_availability,
    lines_data_write_checkout,
)


class CheckoutLinesAdd(BaseMutation):
    checkout = graphene.Field(Checkout, description="An updated checkout.")
    adjusted_lines = NonNullList(
        CheckoutLineQuantityAdjustment,
        description=(
            "Input lines whose quantity was reduced to fit the checkout.\n\n"
            "- An empty list when every line was added in full. This is always "
            "the case when `allowPartialQuantity` is `false`.\n"
            "- Null when the mutation returns errors." + ADDED_IN_323
        ),
    )

    class Arguments:
        id = graphene.ID(
            description="The checkout's ID.",
            required=False,
        )
        token = UUID(
            description=f"Checkout token.{DEPRECATED_IN_3X_INPUT} Use `id` instead.",
            required=False,
        )
        checkout_id = graphene.ID(
            required=False,
            description=(
                f"The ID of the checkout. {DEPRECATED_IN_3X_INPUT} Use `id` instead."
            ),
        )
        lines = NonNullList(
            CheckoutLineInput,
            required=True,
            description=(
                "A list of checkout lines, each containing information about "
                "an item in the checkout."
            ),
        )
        allow_partial_quantity = graphene.Boolean(
            required=False,
            default_value=False,
            description=(
                "Add as much of each line as fits instead of failing the mutation. "
                "Default `false`.\n\n"
                "When `true`:\n"
                "- A line exceeding the available stock, the preorder threshold or "
                "the quantity limit per checkout is added with the highest quantity "
                "that fits.\n"
                "- A line that does not fit at all is skipped; an existing line keeps "
                "its quantity.\n"
                "- Reduced and skipped lines are returned in `adjustedLines`.\n"
                "- When a variant is requested in many lines, the available quantity "
                "is assigned to them in input order, `forceNewLine` lines first.\n"
                "- Other errors, like an unpublished variant, still fail the "
                "mutation.\n"
                "- Quantities are checked without locking the stock, so they can "
                "change before the checkout is completed." + ADDED_IN_323
            ),
        )

    class Meta:
        description = (
            "Adds a checkout line to the existing checkout."
            "If line was already in checkout, its quantity will be increased."
        )
        doc_category = DOC_CATEGORY_CHECKOUT
        error_type_class = CheckoutError
        error_type_field = "checkout_errors"
        webhook_events_info = [
            WebhookEventInfo(
                type=WebhookEventAsyncType.CHECKOUT_UPDATED,
                description="A checkout was updated.",
            )
        ]

    @classmethod
    def validate_checkout_lines(
        cls,
        info,
        variants,
        checkout_lines_data,
        country,
        channel_slug,
        delivery_method_info,
        lines=None,
    ):
        variants, quantities = get_variants_and_total_quantities(
            variants, checkout_lines_data
        )
        site = get_site_promise(info.context).get()
        check_lines_quantity(
            variants,
            quantities,
            country,
            channel_slug,
            site.settings.limit_quantity_per_checkout,
            delivery_method_info=delivery_method_info,
            existing_lines=lines,
            check_reservations=is_reservation_enabled(site.settings),
            calculate_stocks_with_shipping_zones=site.settings.use_legacy_shipping_zone_stock_availability,
        )

    @classmethod
    def clamp_checkout_lines(
        cls,
        info,
        variants,
        checkout_lines_data,
        country,
        channel_slug,
        delivery_method_info,
        lines=None,
    ) -> list[CheckoutLineQuantityAdjustmentData]:
        variants, quantities = get_variants_and_total_quantities(
            variants, checkout_lines_data
        )
        site = get_site_promise(info.context).get()
        availability = get_lines_quantity_availability(
            variants,
            quantities,
            country,
            channel_slug,
            site.settings.limit_quantity_per_checkout,
            delivery_method_info=delivery_method_info,
            existing_lines=lines,
            check_reservations=is_reservation_enabled(site.settings),
            calculate_stocks_with_shipping_zones=site.settings.use_legacy_shipping_zone_stock_availability,
        )
        return clamp_lines_data_to_available_quantity(
            checkout_lines_data, availability, channel_slug
        )

    @classmethod
    def process_lines_input(
        cls,
        info,
        checkout,
        variants,
        checkout_lines_data,
        checkout_info,
        replace=False,
        raise_error_for_missing_lines=False,
    ):
        if variants and checkout_lines_data:
            site = get_site_promise(info.context).get()
            try:
                checkout = add_variants_to_checkout(
                    checkout,
                    variants,
                    checkout_lines_data,
                    checkout_info.channel,
                    replace=replace,
                    replace_reservations=True,
                    reservation_length=get_reservation_length(
                        site=site, user=info.context.user
                    ),
                    raise_error_for_missing_lines=raise_error_for_missing_lines,
                    calculate_stocks_with_shipping_zones=site.settings.use_legacy_shipping_zone_stock_availability,
                )
            except NonExistingCheckout as e:
                graphql_id = graphene.Node.to_global_id("Checkout", e.checkout_token)
                raise ValidationError(
                    {
                        "id": ValidationError(
                            f"{MISSING_NODE_ERROR_MESSAGE_PREFIX} {graphql_id}",
                            code=CheckoutErrorCode.NOT_FOUND.value,
                        )
                    }
                ) from e

        lines, _ = fetch_checkout_lines(checkout)
        checkout_info.lines = lines
        return lines

    @classmethod
    def clean_input(
        cls,
        info,
        checkout,
        variants,
        checkout_lines_data,
        checkout_info,
        lines,
        allow_partial_quantity=False,
    ) -> list[CheckoutLineQuantityAdjustmentData]:
        channel_slug = checkout_info.channel.slug
        # Collected before quantities are reduced, so a line reduced to zero is
        # still validated.
        variants_ids_to_validate = {
            variant.id
            for variant, line_data in zip(variants, checkout_lines_data, strict=False)
            if line_data.quantity_to_update and line_data.quantity != 0
        }

        adjustments = []
        if allow_partial_quantity:
            adjustments = cls.clamp_checkout_lines(
                info,
                variants,
                checkout_lines_data,
                checkout.get_country(),
                channel_slug,
                checkout_info.get_delivery_method_info(),
                lines=lines,
            )
        else:
            cls.validate_checkout_lines(
                info,
                variants,
                checkout_lines_data,
                checkout.get_country(),
                channel_slug,
                checkout_info.get_delivery_method_info(),
                lines=lines,
            )

        validate_price_override_reason(checkout_lines_data, lines)

        # validate variant only when line quantity is bigger than 0
        if variants_ids_to_validate:
            validate_variants_available_for_purchase(
                variants_ids_to_validate, checkout.channel_id
            )
            validate_variants_available_in_channel(
                variants_ids_to_validate,
                checkout.channel_id,
                CheckoutErrorCode.UNAVAILABLE_VARIANT_IN_CHANNEL.value,
            )
            validate_variants_are_published(
                variants_ids_to_validate, checkout.channel_id
            )
        return adjustments

    @classmethod
    def _validate_lines_metadata(cls, lines: list[CheckoutLineInput]):
        try:
            for line in lines:
                metadata_manager.create_from_graphql_input(line.metadata)
        except metadata_manager.MetadataEmptyKeyError:
            raise ValidationError(
                {
                    "metadata": ValidationError(
                        "Metadata key cannot be empty.",
                        code=MetadataErrorCode.REQUIRED.value,
                    )
                }
            ) from None

    @classmethod
    def perform_mutation(  # type: ignore[override]
        cls,
        _root,
        info: ResolveInfo,
        /,
        *,
        lines,
        checkout_id=None,
        token=None,
        id=None,
        allow_partial_quantity=False,
    ):
        app = get_app_promise(info.context).get()
        check_permissions_for_custom_prices(app, lines)

        # Validate lines early, before clean input. This class pass to clean_input already modified payload
        # Hence common logic for validation pure input doesn't work.
        # At this point lines are raw so validation like checking metadata can be performed early
        cls._validate_lines_metadata(lines)

        checkout = get_checkout(cls, info, checkout_id=checkout_id, token=token, id=id)
        manager = get_plugin_manager_promise(info.context).get()
        variants = cls._get_variants_from_lines_input(lines)
        checkout_info = fetch_checkout_info(checkout, [], manager)
        with traced_atomic_transaction():
            # Quantities are validated against the existing lines, so they are read
            # under the checkout lock that the write takes too. Otherwise a
            # concurrent add could change them between the validation and the write.
            _locked_checkout = list(
                checkout_qs_select_for_update()
                .filter(pk=checkout.pk)
                .values_list("pk", flat=True)
            )
            existing_lines_info, _ = fetch_checkout_lines(
                checkout, skip_lines_with_unavailable_variants=False
            )
            input_lines_data = cls._get_grouped_lines_data(lines, existing_lines_info)
            adjustments = cls.clean_input(
                info,
                checkout,
                variants,
                input_lines_data,
                checkout_info,
                existing_lines_info,
                allow_partial_quantity=allow_partial_quantity,
            )
            if allow_partial_quantity and not lines_data_write_checkout(
                input_lines_data
            ):
                return CheckoutLinesAdd(
                    checkout=SyncWebhookControlContext(node=checkout),
                    adjusted_lines=[
                        SyncWebhookControlContext(node=adjustment)
                        for adjustment in adjustments
                    ],
                )
            lines = cls.process_lines_input(
                info,
                checkout,
                variants,
                input_lines_data,
                checkout_info,
            )

        shipping_update_fields = mark_checkout_deliveries_as_stale_if_needed(
            checkout_info.checkout, lines
        )
        invalidate_update_fields = invalidate_checkout(
            checkout_info, lines, manager, save=False
        )
        update_fields = shipping_update_fields + invalidate_update_fields
        cls.mark_search_vectors_as_dirty(checkout, update_fields)
        checkout.save(update_fields=update_fields)
        call_checkout_info_event(
            manager,
            event_name=WebhookEventAsyncType.CHECKOUT_UPDATED,
            checkout_info=checkout_info,
            lines=lines,
        )

        lines_by_id = {str(line_info.line.pk): line_info.line for line_info in lines}
        for adjustment in adjustments:
            if adjustment.added_quantity and adjustment.line_data.line_id:
                adjustment.line = lines_by_id.get(adjustment.line_data.line_id)

        return CheckoutLinesAdd(
            checkout=SyncWebhookControlContext(node=checkout),
            adjusted_lines=[
                SyncWebhookControlContext(node=adjustment) for adjustment in adjustments
            ],
        )

    @classmethod
    def mark_search_vectors_as_dirty(cls, checkout, update_fields):
        checkout.search_index_dirty = True
        update_fields.append("search_index_dirty")

    @classmethod
    def _get_variants_from_lines_input(cls, lines: list[dict]) -> list[ProductVariant]:
        """Return list of ProductVariant objects.

        Uses variants ids provided in CheckoutLineInput to fetch ProductVariant objects.
        """
        variant_ids = [line.get("variant_id") for line in lines]
        return cls.get_nodes_or_error(variant_ids, "variant_id", ProductVariant)

    @classmethod
    def _get_grouped_lines_data(cls, lines, existing_lines_info):
        return group_lines_input_on_add(lines, existing_lines_info)
