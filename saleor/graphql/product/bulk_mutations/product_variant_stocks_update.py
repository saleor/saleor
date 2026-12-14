from collections import defaultdict

import graphene
from django.core.exceptions import ValidationError

from ....core.tracing import traced_atomic_transaction
from ....permission.enums import ProductPermissions
from ....product import models
from ....warehouse import models as warehouse_models
from ....warehouse.management import stock_bulk_update
from ....warehouse.webhooks.stock_events import trigger_stock_quantity_changed_events
from ...core import ResolveInfo
from ...core.context import ChannelContext
from ...core.doc_category import DOC_CATEGORY_PRODUCTS
from ...core.types import BulkStockError, NonNullList
from ...core.validators import validate_one_of_args_is_in_mutation
from ...site.dataloaders import get_site_promise
from ...utils import get_user_or_app_from_context
from ...warehouse.dataloaders import StocksByProductVariantIdLoader
from ...warehouse.types import Warehouse
from ...warehouse.webhook_events_info import STOCK_QUANTITY_CHANGED_WEBHOOK_EVENTS_INFO
from ..mutations.product.product_create import StockInput
from ..types import ProductVariant
from .product_variant_stocks_create import ProductVariantStocksCreate


class ProductVariantStocksUpdate(ProductVariantStocksCreate):
    class Meta:
        description = "Updates stocks for product variant."
        doc_category = DOC_CATEGORY_PRODUCTS
        permissions = (ProductPermissions.MANAGE_PRODUCTS,)
        error_type_class = BulkStockError
        error_type_field = "bulk_stock_errors"
        webhook_events_info = STOCK_QUANTITY_CHANGED_WEBHOOK_EVENTS_INFO

    class Arguments:
        variant_id = graphene.ID(
            required=False,
            description="ID of a product variant for which stocks will be updated.",
        )
        sku = graphene.String(
            required=False,
            description="SKU of product variant for which stocks will be updated.",
        )
        stocks = NonNullList(
            StockInput,
            required=True,
            description="Input list of stocks to create or update.",
        )

    @classmethod
    def perform_mutation(cls, _root, info: ResolveInfo, /, **data):
        errors: defaultdict[str, list[ValidationError]] = defaultdict(list)
        stocks = data["stocks"]
        sku = data.get("sku")
        variant_id = data.get("variant_id")

        validate_one_of_args_is_in_mutation("sku", sku, "variant_id", variant_id)

        if variant_id:
            variant = cls.get_node_or_error(info, variant_id, only_type=ProductVariant)
        if sku:
            variant = models.ProductVariant.objects.filter(sku=sku).first()
            if not variant:
                raise ValidationError(
                    {
                        "sku": ValidationError(
                            f"Couldn't resolve to a node: {sku}", code="not_found"
                        )
                    }
                )

        if stocks:
            warehouse_ids = [stock["warehouse"] for stock in stocks]
            cls.check_for_duplicates(warehouse_ids, errors)
            if errors:
                raise ValidationError(errors)
            warehouses = cls.get_nodes_or_error(
                warehouse_ids, "warehouse", only_type=Warehouse
            )

            site_settings = get_site_promise(info.context).get().settings
            requestor = get_user_or_app_from_context(info.context)
            cls.update_or_create_variant_stocks(
                variant, stocks, warehouses, site_settings, requestor
            )

        StocksByProductVariantIdLoader(info.context).clear(variant.id)

        variant = ChannelContext(node=variant, channel_slug=None)
        return cls(product_variant=variant)

    @classmethod
    @traced_atomic_transaction()
    def update_or_create_variant_stocks(
        cls, variant, stocks_data, warehouses, site_settings, requestor
    ):
        stocks = []
        stock_quantity_changes = []
        for stock_data, warehouse in zip(stocks_data, warehouses, strict=False):
            stock, _ = warehouse_models.Stock.objects.get_or_create(
                product_variant=variant, warehouse=warehouse
            )
            stock_quantity_changes.append((stock, stock.quantity))
            stock.quantity = stock_data["quantity"]
            stocks.append(stock)

        stock_bulk_update(stocks, ["quantity"])
        trigger_stock_quantity_changed_events(
            stock_quantity_changes, site_settings, requestor
        )
