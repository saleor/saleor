from collections import defaultdict

import graphene
from django.core.exceptions import ValidationError

from ....core.tracing import traced_atomic_transaction
from ....core.utils.events import call_event
from ....permission.enums import ProductPermissions
from ....warehouse.channel_stock_availability import (
    trigger_back_in_stock_in_channel_events_for_stocks,
)
from ....warehouse.error_codes import StockErrorCode
from ....warehouse.webhooks.stock_events import (
    trigger_product_variant_back_in_stock,
)
from ....webhook.event_types import WebhookEventAsyncType
from ....webhook.utils import get_webhooks_for_event
from ...core import ResolveInfo
from ...core.context import ChannelContext
from ...core.descriptions import ADDED_IN_323
from ...core.doc_category import DOC_CATEGORY_PRODUCTS
from ...core.mutations import BaseMutation
from ...core.types import BulkStockError, NonNullList
from ...core.utils import WebhookEventInfo
from ...site.dataloaders import get_site_promise
from ...utils import get_user_or_app_from_context
from ...warehouse.dataloaders import StocksByProductVariantIdLoader
from ...warehouse.types import Warehouse
from ..mutations.product.product_create import StockInput
from ..types import ProductVariant
from ..utils import create_stocks


class ProductVariantStocksCreate(BaseMutation):
    product_variant = graphene.Field(
        ProductVariant, description="Updated product variant."
    )

    class Arguments:
        variant_id = graphene.ID(
            required=False,
            description="ID of a product variant for which stocks will be created.",
        )
        variant_external_reference = graphene.String(
            required=False,
            description=(
                "External ID of a product variant for which stocks will be created."
                + ADDED_IN_323
            ),
        )
        stocks = NonNullList(
            StockInput,
            required=True,
            description="Input list of stocks to create.",
        )

    class Meta:
        description = "Creates stocks for product variant."
        doc_category = DOC_CATEGORY_PRODUCTS
        permissions = (ProductPermissions.MANAGE_PRODUCTS,)
        error_type_class = BulkStockError
        error_type_field = "bulk_stock_errors"
        webhook_events_info = [
            WebhookEventInfo(
                type=WebhookEventAsyncType.PRODUCT_VARIANT_BACK_IN_STOCK,
                description=("A product variant stock is created in a warehouse."),
            ),
            WebhookEventInfo(
                type=WebhookEventAsyncType.PRODUCT_VARIANT_BACK_IN_STOCK_IN_CHANNEL,
                description=(
                    "A product variant is back in stock in a channel "
                    "(non click-and-collect warehouses)."
                    "\n\nNote: Triggered only when the "
                    "`useLegacyShippingZoneStockAvailability` shop setting is "
                    "disabled."
                ),
            ),
            WebhookEventInfo(
                type=(
                    WebhookEventAsyncType.PRODUCT_VARIANT_BACK_IN_STOCK_FOR_CLICK_AND_COLLECT
                ),
                description=(
                    "A product variant is back in stock in a channel "
                    "(click-and-collect warehouses)."
                    "\n\nNote: Triggered only when the "
                    "`useLegacyShippingZoneStockAvailability` shop setting is "
                    "disabled."
                ),
            ),
        ]

    @classmethod
    @traced_atomic_transaction()
    def perform_mutation(cls, _root, info: ResolveInfo, /, **data):
        errors: defaultdict[str, list[ValidationError]] = defaultdict(list)
        stocks = data["stocks"]
        variant = cls.get_node_by_id_or_external_reference(
            info,
            node_id=data.get("variant_id"),
            external_reference=data.get("variant_external_reference"),
            only_type=ProductVariant,
            id_field="variant_id",
            external_reference_field="variant_external_reference",
            legacy_id_error_field="id",
        )
        if stocks:
            warehouses = cls.clean_stocks_input(variant, stocks, errors)
            if errors:
                raise ValidationError(errors)
            new_stocks = create_stocks(variant, stocks, warehouses)

            webhooks = get_webhooks_for_event(
                WebhookEventAsyncType.PRODUCT_VARIANT_BACK_IN_STOCK
            )
            requestor = get_user_or_app_from_context(info.context)
            for stock in new_stocks:
                call_event(
                    trigger_product_variant_back_in_stock,
                    stock,
                    webhooks=webhooks,
                    requestor=requestor,
                )

            site_settings = get_site_promise(info.context).get().settings
            if not site_settings.use_legacy_shipping_zone_stock_availability:
                call_event(
                    trigger_back_in_stock_in_channel_events_for_stocks,
                    new_stocks,
                    site_settings,
                )

        StocksByProductVariantIdLoader(info.context).clear(variant.id)

        variant = ChannelContext(node=variant, channel_slug=None)
        return cls(product_variant=variant)

    @classmethod
    def clean_stocks_input(cls, variant, stocks_data, errors):
        warehouse_ids = [stock["warehouse"] for stock in stocks_data]
        cls.check_for_duplicates(warehouse_ids, errors)
        warehouses = cls.get_nodes_or_error(
            warehouse_ids, "warehouse", only_type=Warehouse
        )
        existing_stocks = variant.stocks.filter(warehouse__in=warehouses).values_list(
            "warehouse__pk", flat=True
        )
        error_msg = "Stock for this warehouse already exists for this product variant."
        indexes = []
        for warehouse_pk in existing_stocks:
            warehouse_id = graphene.Node.to_global_id("Warehouse", warehouse_pk)
            indexes.extend(
                [i for i, id in enumerate(warehouse_ids) if id == warehouse_id]
            )
        cls.update_errors(
            errors, error_msg, "warehouse", StockErrorCode.UNIQUE, indexes
        )

        return warehouses

    @classmethod
    def check_for_duplicates(
        cls, warehouse_ids, errors: defaultdict[str, list[ValidationError]]
    ):
        duplicates = {id for id in warehouse_ids if warehouse_ids.count(id) > 1}
        error_msg = "Duplicated warehouse ID."
        indexes = []
        for duplicated_id in duplicates:
            indexes.append(
                [i for i, id in enumerate(warehouse_ids) if id == duplicated_id][-1]
            )
        cls.update_errors(
            errors, error_msg, "warehouse", StockErrorCode.UNIQUE, indexes
        )

    @classmethod
    def update_errors(
        cls, errors: defaultdict[str, list[ValidationError]], msg, field, code, indexes
    ):
        for index in indexes:
            error = ValidationError(msg, code=code, params={"index": index})
            errors[field].append(error)
