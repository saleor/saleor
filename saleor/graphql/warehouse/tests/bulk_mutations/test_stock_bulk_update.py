import json
from unittest.mock import patch

import graphene
import pytest

from .....core.models import EventDelivery
from .....warehouse.error_codes import StockBulkUpdateErrorCode
from .....warehouse.models import Stock
from .....warehouse.webhooks.stock_events import (
    trigger_product_variant_out_of_stock_for_stocks,
)
from .....webhook.event_types import WebhookEventAsyncType
from .....webhook.models import Webhook
from ....core.enums import ErrorPolicyEnum
from ....tests.utils import get_graphql_content

SEND_WEBHOOK_REQUEST_ASYNC_PATH = (
    "saleor.webhook.transport.asynchronous.transport."
    "send_webhook_request_async.apply_async"
)

STOCKS_BULK_UPDATE_MUTATION = """
    mutation StockBulkUpdate($stocks: [StockBulkUpdateInput!]!){
        stockBulkUpdate(stocks: $stocks){
            results{
                errors {
                    field
                    message
                    code
                }
                stock{
                    id
                    quantity
                }
            }
            count
        }
    }
"""


def test_stocks_bulk_update_using_ids(
    staff_api_client,
    variant_with_many_stocks,
    permission_manage_products,
):
    # given
    variant = variant_with_many_stocks
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.pk)
    stocks = variant.stocks.all()
    stock_1 = stocks[0]
    stock_2 = stocks[1]
    new_quantity_1 = 999
    new_quantity_2 = 12

    assert stock_1.quantity != new_quantity_1
    assert stock_2.quantity != new_quantity_2

    warehouse_1_id = graphene.Node.to_global_id("Warehouse", stock_1.warehouse_id)
    warehouse_2_id = graphene.Node.to_global_id("Warehouse", stock_2.warehouse_id)

    stocks_input = [
        {
            "variantId": variant_id,
            "warehouseId": warehouse_1_id,
            "quantity": new_quantity_1,
        },
        {
            "variantId": variant_id,
            "warehouseId": warehouse_2_id,
            "quantity": new_quantity_2,
        },
    ]

    variables = {"stocks": stocks_input}

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(STOCKS_BULK_UPDATE_MUTATION, variables)
    content = get_graphql_content(response)
    data = content["data"]["stockBulkUpdate"]

    # then
    stock_1.refresh_from_db()
    stock_2.refresh_from_db()
    assert not data["results"][0]["errors"]
    assert not data["results"][1]["errors"]
    assert data["count"] == 2
    assert stock_1.quantity == new_quantity_1
    assert stock_2.quantity == new_quantity_2


@patch("saleor.warehouse.webhooks.stock_events.get_webhooks_for_event")
@patch("saleor.warehouse.webhooks.stock_events.trigger_product_variant_stocks_updated")
def test_stocks_bulk_update_send_stock_updated_event(
    product_variant_stocks_update_webhook,
    mocked_get_webhooks_for_event,
    staff_api_client,
    variant_with_many_stocks,
    permission_manage_products,
    any_webhook,
    settings,
):
    # given
    mocked_get_webhooks_for_event.return_value = [any_webhook]
    settings.PLUGINS = ["saleor.plugins.webhook.plugin.WebhookPlugin"]
    variant = variant_with_many_stocks
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.pk)
    stocks = variant.stocks.all()
    stock = stocks[0]
    new_quantity = 999

    assert stock.quantity != new_quantity

    warehouse_id = graphene.Node.to_global_id("Warehouse", stock.warehouse_id)

    stocks_input = [
        {"variantId": variant_id, "warehouseId": warehouse_id, "quantity": new_quantity}
    ]

    variables = {"stocks": stocks_input}

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(STOCKS_BULK_UPDATE_MUTATION, variables)
    content = get_graphql_content(response)
    data = content["data"]["stockBulkUpdate"]

    # then
    assert not data["results"][0]["errors"]
    assert data["count"] == 1
    product_variant_stocks_update_webhook.assert_called_once_with(
        [stock], webhooks=[any_webhook], requestor=staff_api_client.user
    )


@patch("saleor.warehouse.webhooks.stock_events.get_webhooks_for_event")
@patch("saleor.warehouse.webhooks.stock_events.trigger_product_variant_stocks_updated")
def test_stocks_bulk_update_send_stock_updated_event_only_for_changed_stocks(
    product_variant_stocks_update_webhook,
    mocked_get_webhooks_for_event,
    staff_api_client,
    variant_with_many_stocks,
    permission_manage_products,
    any_webhook,
    settings,
):
    # given
    mocked_get_webhooks_for_event.return_value = [any_webhook]
    settings.PLUGINS = ["saleor.plugins.webhook.plugin.WebhookPlugin"]
    variant = variant_with_many_stocks
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.pk)
    stocks = variant.stocks.all()

    modified_stock = stocks[0]
    non_modified_stock = stocks[1]

    first_warehouse_id = graphene.Node.to_global_id(
        "Warehouse", modified_stock.warehouse_id
    )
    seconf_warehouse_id = graphene.Node.to_global_id(
        "Warehouse", non_modified_stock.warehouse_id
    )

    stocks_input = [
        {
            "variantId": variant_id,
            "warehouseId": first_warehouse_id,
            "quantity": modified_stock.quantity + 1,
        },
        {
            "variantId": variant_id,
            "warehouseId": seconf_warehouse_id,
            "quantity": non_modified_stock.quantity,
        },
    ]

    variables = {"stocks": stocks_input}

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(STOCKS_BULK_UPDATE_MUTATION, variables)
    content = get_graphql_content(response)
    data = content["data"]["stockBulkUpdate"]

    # then
    assert not data["results"][0]["errors"]
    assert data["count"] == 2
    product_variant_stocks_update_webhook.assert_called_once_with(
        [modified_stock], webhooks=[any_webhook], requestor=staff_api_client.user
    )


def test_stocks_bulk_update_using_external_refs(
    staff_api_client,
    variant_with_many_stocks,
    permission_manage_products,
):
    # given
    variant = variant_with_many_stocks
    variant_external_reference = variant.external_reference
    stocks = variant.stocks.all()
    stock_1 = stocks[0]
    stock_2 = stocks[1]
    new_quantity_1 = 999
    new_quantity_2 = 12

    assert stock_1.quantity != new_quantity_1
    assert stock_2.quantity != new_quantity_2

    warehouse_1_external_reference = stock_1.warehouse.external_reference
    warehouse_2_external_reference = stock_2.warehouse.external_reference

    stocks_input = [
        {
            "variantExternalReference": variant_external_reference,
            "warehouseExternalReference": warehouse_1_external_reference,
            "quantity": new_quantity_1,
        },
        {
            "variantExternalReference": variant_external_reference,
            "warehouseExternalReference": warehouse_2_external_reference,
            "quantity": new_quantity_2,
        },
    ]

    variables = {"stocks": stocks_input}

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(STOCKS_BULK_UPDATE_MUTATION, variables)
    content = get_graphql_content(response)
    data = content["data"]["stockBulkUpdate"]

    # then
    stock_1.refresh_from_db()
    stock_2.refresh_from_db()
    assert not data["results"][0]["errors"]
    assert not data["results"][1]["errors"]
    assert data["count"] == 2
    assert stock_1.quantity == new_quantity_1
    assert stock_2.quantity == new_quantity_2


def test_stocks_bulk_update_using_variant_id_and_warehouse_external_ref(
    staff_api_client,
    variant_with_many_stocks,
    permission_manage_products,
):
    # given
    variant = variant_with_many_stocks
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.pk)
    stocks = variant.stocks.all()
    stock_1 = stocks[0]
    stock_2 = stocks[1]
    new_quantity_1 = 999
    new_quantity_2 = 12

    assert stock_1.quantity != new_quantity_1
    assert stock_2.quantity != new_quantity_2

    warehouse_1_external_reference = stock_1.warehouse.external_reference
    warehouse_2_external_reference = stock_2.warehouse.external_reference

    stocks_input = [
        {
            "variantId": variant_id,
            "warehouseExternalReference": warehouse_1_external_reference,
            "quantity": new_quantity_1,
        },
        {
            "variantId": variant_id,
            "warehouseExternalReference": warehouse_2_external_reference,
            "quantity": new_quantity_2,
        },
    ]

    variables = {"stocks": stocks_input}

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(STOCKS_BULK_UPDATE_MUTATION, variables)
    content = get_graphql_content(response)
    data = content["data"]["stockBulkUpdate"]

    # then
    stock_1.refresh_from_db()
    stock_2.refresh_from_db()
    assert not data["results"][0]["errors"]
    assert not data["results"][1]["errors"]
    assert data["count"] == 2
    assert stock_1.quantity == new_quantity_1
    assert stock_2.quantity == new_quantity_2


def test_stocks_bulk_update_using_variant_external_ref_and_warehouse_id(
    staff_api_client,
    variant_with_many_stocks,
    permission_manage_products,
):
    # given
    variant = variant_with_many_stocks
    variant_external_reference = variant.external_reference

    stocks = variant.stocks.all()
    stock_1 = stocks[0]
    stock_2 = stocks[1]
    new_quantity_1 = 999
    new_quantity_2 = 12

    assert stock_1.quantity != new_quantity_1
    assert stock_2.quantity != new_quantity_2

    warehouse_1_id = graphene.Node.to_global_id("Warehouse", stock_1.warehouse_id)
    warehouse_2_id = graphene.Node.to_global_id("Warehouse", stock_2.warehouse_id)

    stocks_input = [
        {
            "variantExternalReference": variant_external_reference,
            "warehouseId": warehouse_1_id,
            "quantity": new_quantity_1,
        },
        {
            "variantExternalReference": variant_external_reference,
            "warehouseId": warehouse_2_id,
            "quantity": new_quantity_2,
        },
    ]

    variables = {"stocks": stocks_input}

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(STOCKS_BULK_UPDATE_MUTATION, variables)
    content = get_graphql_content(response)
    data = content["data"]["stockBulkUpdate"]

    # then
    stock_1.refresh_from_db()
    stock_2.refresh_from_db()
    assert not data["results"][0]["errors"]
    assert not data["results"][1]["errors"]
    assert data["count"] == 2
    assert stock_1.quantity == new_quantity_1
    assert stock_2.quantity == new_quantity_2


def test_stocks_bulk_update_when_no_variant_args_provided(
    staff_api_client,
    variant_with_many_stocks,
    permission_manage_products,
):
    # given
    variant = variant_with_many_stocks
    stock = variant.stocks.first()

    warehouse_id = graphene.Node.to_global_id("Warehouse", stock.warehouse_id)

    stocks_input = [
        {"warehouseId": warehouse_id, "quantity": 10},
    ]

    variables = {"stocks": stocks_input}

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(STOCKS_BULK_UPDATE_MUTATION, variables)
    content = get_graphql_content(response)
    data = content["data"]["stockBulkUpdate"]

    # then
    assert data["count"] == 0
    assert data["results"][0]["errors"]
    error = data["results"][0]["errors"][0]
    assert error["message"] == (
        "At least one of arguments is required: 'variantId', "
        "'variantExternalReference'."
    )


def test_stocks_bulk_update_when_invalid_variant_id_provided(
    staff_api_client,
    variant_with_many_stocks,
    permission_manage_products,
):
    # given
    variant = variant_with_many_stocks
    stock = variant.stocks.first()

    warehouse_id = graphene.Node.to_global_id("Warehouse", stock.warehouse_id)

    stocks_input = [
        {"variantId": "abcd", "warehouseId": warehouse_id, "quantity": 10},
    ]

    variables = {"stocks": stocks_input}

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(STOCKS_BULK_UPDATE_MUTATION, variables)
    content = get_graphql_content(response)
    data = content["data"]["stockBulkUpdate"]

    # then
    assert data["count"] == 0
    assert data["results"][0]["errors"]
    error = data["results"][0]["errors"][0]
    assert error["message"] == "Invalid variantId."


def test_stocks_bulk_update_when_no_warehouse_args_provided(
    staff_api_client,
    variant_with_many_stocks,
    permission_manage_products,
):
    # given
    variant = variant_with_many_stocks
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.pk)

    stocks_input = [
        {"variantId": variant_id, "quantity": 10},
    ]

    variables = {"stocks": stocks_input}

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(STOCKS_BULK_UPDATE_MUTATION, variables)
    content = get_graphql_content(response)
    data = content["data"]["stockBulkUpdate"]

    # then
    assert data["count"] == 0
    assert data["results"][0]["errors"]
    error = data["results"][0]["errors"][0]
    assert error["message"] == (
        "At least one of arguments is required: 'warehouseId', "
        "'warehouseExternalReference'."
    )


def test_stocks_bulk_update_when_invalid_warehouse_id_provided(
    staff_api_client,
    variant_with_many_stocks,
    permission_manage_products,
):
    # given
    variant = variant_with_many_stocks
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.id)

    stocks_input = [
        {"variantId": variant_id, "warehouseId": "abcd", "quantity": 10},
    ]

    variables = {"stocks": stocks_input}

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(STOCKS_BULK_UPDATE_MUTATION, variables)
    content = get_graphql_content(response)
    data = content["data"]["stockBulkUpdate"]

    # then
    assert data["count"] == 0
    assert data["results"][0]["errors"]
    error = data["results"][0]["errors"][0]
    assert error["message"] == "Invalid warehouseId."


def test_stocks_bulk_update_when_stock_not_exists(
    staff_api_client, variant_with_many_stocks, permission_manage_products, warehouse
):
    # given
    variant = variant_with_many_stocks
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.pk)
    assert not variant.stocks.filter(warehouse=warehouse).exists()

    warehouse_id = graphene.Node.to_global_id("Warehouse", warehouse.id)

    stocks_input = [
        {"variantId": variant_id, "warehouseId": warehouse_id, "quantity": 10},
    ]

    variables = {"stocks": stocks_input}

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(STOCKS_BULK_UPDATE_MUTATION, variables)
    content = get_graphql_content(response)
    data = content["data"]["stockBulkUpdate"]

    # then
    assert data["count"] == 0
    assert data["results"][0]["errors"]
    error = data["results"][0]["errors"][0]
    assert error["code"] == StockBulkUpdateErrorCode.NOT_FOUND.name
    assert error["message"] == "Stock was not found."


STOCKS_BULK_UPDATE_WITH_EXTERNAL_REFERENCES_MUTATION = """
    mutation StockBulkUpdate(
        $stocks: [StockBulkUpdateInput!]!, $errorPolicy: ErrorPolicyEnum
    ){
        stockBulkUpdate(stocks: $stocks, errorPolicy: $errorPolicy){
            results{
                errors {
                    field
                    message
                    code
                }
                stock{
                    id
                }
                variantExternalReference
                warehouseExternalReference
            }
            count
        }
    }
"""


def test_stocks_bulk_update_results_echo_external_references(
    staff_api_client, variant_with_many_stocks, permission_manage_products
):
    # given
    variant = variant_with_many_stocks
    stock_1, stock_2 = variant.stocks.order_by("pk")
    variant_external_reference = variant.external_reference
    warehouse_1_external_reference = stock_1.warehouse.external_reference
    warehouse_2_external_reference = stock_2.warehouse.external_reference

    variables = {
        "stocks": [
            {
                "variantExternalReference": variant_external_reference,
                "warehouseExternalReference": warehouse_1_external_reference,
                "quantity": 10,
            },
            {
                "variantExternalReference": variant_external_reference,
                "warehouseExternalReference": warehouse_2_external_reference,
                "quantity": 20,
            },
        ]
    }
    staff_api_client.user.user_permissions.add(permission_manage_products)

    # when
    response = staff_api_client.post_graphql(
        STOCKS_BULK_UPDATE_WITH_EXTERNAL_REFERENCES_MUTATION, variables
    )

    # then
    data = get_graphql_content(response)["data"]["stockBulkUpdate"]
    assert data["count"] == 2
    assert data["results"] == [
        {
            "errors": [],
            "stock": {"id": graphene.Node.to_global_id("Stock", stock_1.pk)},
            "variantExternalReference": variant_external_reference,
            "warehouseExternalReference": warehouse_1_external_reference,
        },
        {
            "errors": [],
            "stock": {"id": graphene.Node.to_global_id("Stock", stock_2.pk)},
            "variantExternalReference": variant_external_reference,
            "warehouseExternalReference": warehouse_2_external_reference,
        },
    ]


@pytest.mark.parametrize(
    ("_case", "error_policy", "expected_count", "is_valid_row_saved"),
    [
        ("reject_everything", ErrorPolicyEnum.REJECT_EVERYTHING, 0, False),
        ("reject_failed_rows", ErrorPolicyEnum.REJECT_FAILED_ROWS, 1, True),
    ],
)
def test_stocks_bulk_update_results_echo_external_references_for_failed_rows(
    _case,
    error_policy,
    expected_count,
    is_valid_row_saved,
    staff_api_client,
    variant_with_many_stocks,
    permission_manage_products,
):
    # given
    variant = variant_with_many_stocks
    stock = variant.stocks.order_by("pk").first()
    initial_quantity = stock.quantity
    new_quantity = initial_quantity + 10
    variant_external_reference = variant.external_reference
    warehouse_external_reference = stock.warehouse.external_reference
    missing_warehouse_external_reference = "non-existing-warehouse"

    variables = {
        "errorPolicy": error_policy.name,
        "stocks": [
            {
                "variantExternalReference": variant_external_reference,
                "warehouseExternalReference": warehouse_external_reference,
                "quantity": new_quantity,
            },
            {
                "variantExternalReference": variant_external_reference,
                "warehouseExternalReference": missing_warehouse_external_reference,
                "quantity": new_quantity,
            },
        ],
    }
    staff_api_client.user.user_permissions.add(permission_manage_products)

    # when
    response = staff_api_client.post_graphql(
        STOCKS_BULK_UPDATE_WITH_EXTERNAL_REFERENCES_MUTATION, variables
    )

    # then
    data = get_graphql_content(response)["data"]["stockBulkUpdate"]
    assert data["count"] == expected_count
    valid_result, failed_result = data["results"]
    assert valid_result["variantExternalReference"] == variant_external_reference
    assert valid_result["warehouseExternalReference"] == warehouse_external_reference
    assert failed_result["stock"] is None
    assert failed_result["variantExternalReference"] == variant_external_reference
    assert (
        failed_result["warehouseExternalReference"]
        == missing_warehouse_external_reference
    )
    assert len(failed_result["errors"]) == 1
    assert failed_result["errors"][0]["code"] == StockBulkUpdateErrorCode.NOT_FOUND.name
    assert failed_result["errors"][0]["message"] == "Stock was not found."
    stock.refresh_from_db(fields=["quantity"])
    if is_valid_row_saved:
        assert valid_result["stock"] == {
            "id": graphene.Node.to_global_id("Stock", stock.pk)
        }
        assert stock.quantity == new_quantity
    else:
        assert valid_result["stock"] is None
        assert stock.quantity == initial_quantity


def test_stocks_bulk_update_results_without_external_references_in_input(
    staff_api_client, variant_with_many_stocks, permission_manage_products
):
    # given
    variant = variant_with_many_stocks
    stock = variant.stocks.order_by("pk").first()
    assert variant.external_reference is not None
    assert stock.warehouse.external_reference is not None

    variables = {
        "stocks": [
            {
                "variantId": graphene.Node.to_global_id("ProductVariant", variant.pk),
                "warehouseId": graphene.Node.to_global_id(
                    "Warehouse", stock.warehouse_id
                ),
                "quantity": 10,
            },
        ]
    }
    staff_api_client.user.user_permissions.add(permission_manage_products)

    # when
    response = staff_api_client.post_graphql(
        STOCKS_BULK_UPDATE_WITH_EXTERNAL_REFERENCES_MUTATION, variables
    )

    # then
    data = get_graphql_content(response)["data"]["stockBulkUpdate"]
    assert data["count"] == 1
    assert data["results"] == [
        {
            "errors": [],
            "stock": {"id": graphene.Node.to_global_id("Stock", stock.pk)},
            "variantExternalReference": None,
            "warehouseExternalReference": None,
        }
    ]


STOCK_EVENT_TYPES = [
    WebhookEventAsyncType.PRODUCT_VARIANT_STOCK_UPDATED,
    WebhookEventAsyncType.PRODUCT_VARIANT_BACK_IN_STOCK,
    WebhookEventAsyncType.PRODUCT_VARIANT_OUT_OF_STOCK,
    WebhookEventAsyncType.PRODUCT_VARIANT_BACK_IN_STOCK_IN_CHANNEL,
    WebhookEventAsyncType.PRODUCT_VARIANT_OUT_OF_STOCK_IN_CHANNEL,
    WebhookEventAsyncType.PRODUCT_VARIANT_BACK_IN_STOCK_FOR_CLICK_AND_COLLECT,
    WebhookEventAsyncType.PRODUCT_VARIANT_OUT_OF_STOCK_FOR_CLICK_AND_COLLECT,
]
CHANNEL_STOCK_EVENT_TYPES = STOCK_EVENT_TYPES[3:]


@pytest.fixture
def stock_event_webhooks(webhook_app):
    """Return one webhook per stock event type, each subscribed to that event only."""
    webhooks = {}
    for event_type in STOCK_EVENT_TYPES:
        webhook = Webhook.objects.create(
            name=event_type,
            app=webhook_app,
            target_url=f"http://www.example.com/{event_type}",
        )
        webhook.events.create(event_type=event_type)
        webhooks[event_type] = webhook
    return webhooks


def get_delivered_events(stock_event_webhooks):
    """Return `{event_type: sorted delivery targets}` for every stock event.

    A delivery target is `(variant_id, warehouse_id)` for stock-level events and
    `(variant_id, channel_slug)` for channel-level events.
    """
    delivered_events = {}
    for event_type, webhook in stock_event_webhooks.items():
        targets = []
        for delivery in EventDelivery.objects.filter(webhook=webhook):
            payload = json.loads(delivery.payload.get_payload())
            if event_type in CHANNEL_STOCK_EVENT_TYPES:
                targets.append(
                    (payload["product_variant_id"], payload["channel"]["slug"])
                )
            else:
                [stock_payload] = payload
                targets.append(
                    (
                        stock_payload["product_variant_id"],
                        stock_payload["warehouse_id"],
                    )
                )
        delivered_events[event_type] = sorted(targets)
    return delivered_events


def stock_target(stock):
    return (
        graphene.Node.to_global_id("ProductVariant", stock.product_variant_id),
        graphene.Node.to_global_id("Warehouse", stock.warehouse_id),
    )


def channel_target(variant, channel):
    return (graphene.Node.to_global_id("ProductVariant", variant.pk), channel.slug)


def build_stocks_input(stocks_with_quantities):
    return [
        {
            "variantId": graphene.Node.to_global_id(
                "ProductVariant", stock.product_variant_id
            ),
            "warehouseId": graphene.Node.to_global_id("Warehouse", stock.warehouse_id),
            "quantity": quantity,
        }
        for stock, quantity in stocks_with_quantities
    ]


@pytest.mark.parametrize(
    (
        "_case",
        "initial_quantity",
        "quantity_allocated",
        "new_quantity",
        "is_out_of_stock",
        "is_back_in_stock",
    ),
    [
        ("out_of_stock", 4, 0, 0, True, False),
        ("out_of_stock_with_allocations", 4, 1, 1, True, False),
        ("back_in_stock", 0, 0, 5, False, True),
        ("back_in_stock_with_allocations", 2, 2, 3, False, True),
        ("still_in_stock", 4, 0, 2, False, False),
        ("still_out_of_stock_with_allocations", 1, 1, 0, False, False),
    ],
)
@patch(SEND_WEBHOOK_REQUEST_ASYNC_PATH)
def test_stocks_bulk_update_send_stock_availability_events(
    _mocked_send_webhook_request_async,
    _case,
    initial_quantity,
    quantity_allocated,
    new_quantity,
    is_out_of_stock,
    is_back_in_stock,
    staff_api_client,
    variant,
    warehouse,
    channel_USD,
    permission_manage_products,
    stock_event_webhooks,
    site_settings,
):
    # given
    site_settings.use_legacy_shipping_zone_stock_availability = False
    site_settings.save(update_fields=["use_legacy_shipping_zone_stock_availability"])
    stock = Stock.objects.create(
        product_variant=variant,
        warehouse=warehouse,
        quantity=initial_quantity,
        quantity_allocated=quantity_allocated,
    )
    staff_api_client.user.user_permissions.add(permission_manage_products)

    # when
    response = staff_api_client.post_graphql(
        STOCKS_BULK_UPDATE_MUTATION,
        {"stocks": build_stocks_input([(stock, new_quantity)])},
    )

    # then
    content = get_graphql_content(response)
    assert content["data"]["stockBulkUpdate"]["count"] == 1
    out_of_stock = [stock_target(stock)] if is_out_of_stock else []
    back_in_stock = [stock_target(stock)] if is_back_in_stock else []
    out_of_stock_in_channel = (
        [channel_target(variant, channel_USD)] if is_out_of_stock else []
    )
    back_in_stock_in_channel = (
        [channel_target(variant, channel_USD)] if is_back_in_stock else []
    )
    assert get_delivered_events(stock_event_webhooks) == {
        WebhookEventAsyncType.PRODUCT_VARIANT_STOCK_UPDATED: [stock_target(stock)],
        WebhookEventAsyncType.PRODUCT_VARIANT_BACK_IN_STOCK: back_in_stock,
        WebhookEventAsyncType.PRODUCT_VARIANT_OUT_OF_STOCK: out_of_stock,
        WebhookEventAsyncType.PRODUCT_VARIANT_BACK_IN_STOCK_IN_CHANNEL: (
            back_in_stock_in_channel
        ),
        WebhookEventAsyncType.PRODUCT_VARIANT_OUT_OF_STOCK_IN_CHANNEL: (
            out_of_stock_in_channel
        ),
        WebhookEventAsyncType.PRODUCT_VARIANT_BACK_IN_STOCK_FOR_CLICK_AND_COLLECT: [],
        WebhookEventAsyncType.PRODUCT_VARIANT_OUT_OF_STOCK_FOR_CLICK_AND_COLLECT: [],
    }


@patch(SEND_WEBHOOK_REQUEST_ASYNC_PATH)
def test_stocks_bulk_update_skips_channel_events_for_legacy_stock_availability(
    _mocked_send_webhook_request_async,
    staff_api_client,
    variant,
    warehouse,
    permission_manage_products,
    stock_event_webhooks,
    site_settings,
):
    # given
    assert site_settings.use_legacy_shipping_zone_stock_availability is True
    stock = Stock.objects.create(
        product_variant=variant, warehouse=warehouse, quantity=4
    )
    staff_api_client.user.user_permissions.add(permission_manage_products)

    # when
    response = staff_api_client.post_graphql(
        STOCKS_BULK_UPDATE_MUTATION, {"stocks": build_stocks_input([(stock, 0)])}
    )

    # then
    content = get_graphql_content(response)
    assert content["data"]["stockBulkUpdate"]["count"] == 1
    assert get_delivered_events(stock_event_webhooks) == {
        WebhookEventAsyncType.PRODUCT_VARIANT_STOCK_UPDATED: [stock_target(stock)],
        WebhookEventAsyncType.PRODUCT_VARIANT_BACK_IN_STOCK: [],
        WebhookEventAsyncType.PRODUCT_VARIANT_OUT_OF_STOCK: [stock_target(stock)],
        **dict.fromkeys(CHANNEL_STOCK_EVENT_TYPES, []),
    }


@pytest.mark.parametrize(
    ("_case", "warehouses_fixture", "warehouse_indexes"),
    [
        ("regular_warehouses", "warehouses", (0, 1)),
        ("click_and_collect_warehouses", "warehouses_for_cc", (2, 3)),
    ],
)
@patch(SEND_WEBHOOK_REQUEST_ASYNC_PATH)
def test_stocks_bulk_update_transfer_between_warehouses_of_channel(
    _mocked_send_webhook_request_async,
    _case,
    warehouses_fixture,
    warehouse_indexes,
    request,
    staff_api_client,
    variant,
    permission_manage_products,
    stock_event_webhooks,
    site_settings,
):
    # given
    site_settings.use_legacy_shipping_zone_stock_availability = False
    site_settings.save(update_fields=["use_legacy_shipping_zone_stock_availability"])
    warehouses = request.getfixturevalue(warehouses_fixture)
    source_warehouse, target_warehouse = (
        warehouses[index] for index in warehouse_indexes
    )
    quantity = 4
    source_stock = Stock.objects.create(
        product_variant=variant, warehouse=source_warehouse, quantity=quantity
    )
    target_stock = Stock.objects.create(
        product_variant=variant, warehouse=target_warehouse, quantity=0
    )
    staff_api_client.user.user_permissions.add(permission_manage_products)

    # when
    response = staff_api_client.post_graphql(
        STOCKS_BULK_UPDATE_MUTATION,
        {"stocks": build_stocks_input([(source_stock, 0), (target_stock, quantity)])},
    )

    # then
    content = get_graphql_content(response)
    assert content["data"]["stockBulkUpdate"]["count"] == 2
    assert get_delivered_events(stock_event_webhooks) == {
        WebhookEventAsyncType.PRODUCT_VARIANT_STOCK_UPDATED: sorted(
            [stock_target(source_stock), stock_target(target_stock)]
        ),
        WebhookEventAsyncType.PRODUCT_VARIANT_BACK_IN_STOCK: [
            stock_target(target_stock)
        ],
        WebhookEventAsyncType.PRODUCT_VARIANT_OUT_OF_STOCK: [
            stock_target(source_stock)
        ],
        **dict.fromkeys(CHANNEL_STOCK_EVENT_TYPES, []),
    }


@pytest.mark.parametrize(
    ("_case", "warehouses_fixture", "warehouse_indexes", "channel_event"),
    [
        (
            "regular_warehouses",
            "warehouses",
            (0, 1),
            WebhookEventAsyncType.PRODUCT_VARIANT_OUT_OF_STOCK_IN_CHANNEL,
        ),
        (
            "click_and_collect_warehouses",
            "warehouses_for_cc",
            (2, 3),
            WebhookEventAsyncType.PRODUCT_VARIANT_OUT_OF_STOCK_FOR_CLICK_AND_COLLECT,
        ),
    ],
)
@patch(
    "saleor.warehouse.webhooks.stock_events."
    "trigger_product_variant_out_of_stock_for_stocks",
    wraps=trigger_product_variant_out_of_stock_for_stocks,
)
@patch(SEND_WEBHOOK_REQUEST_ASYNC_PATH)
def test_stocks_bulk_update_drain_all_warehouses_of_channel(
    _mocked_send_webhook_request_async,
    spied_out_of_stock_for_stocks,
    _case,
    warehouses_fixture,
    warehouse_indexes,
    channel_event,
    request,
    staff_api_client,
    variant,
    channel_USD,
    permission_manage_products,
    stock_event_webhooks,
    site_settings,
):
    # given
    site_settings.use_legacy_shipping_zone_stock_availability = False
    site_settings.save(update_fields=["use_legacy_shipping_zone_stock_availability"])
    warehouses = request.getfixturevalue(warehouses_fixture)
    stocks = [
        Stock.objects.create(
            product_variant=variant, warehouse=warehouses[index], quantity=3
        )
        for index in warehouse_indexes
    ]
    staff_api_client.user.user_permissions.add(permission_manage_products)

    # when
    response = staff_api_client.post_graphql(
        STOCKS_BULK_UPDATE_MUTATION,
        {"stocks": build_stocks_input([(stock, 0) for stock in stocks])},
    )

    # then
    content = get_graphql_content(response)
    assert content["data"]["stockBulkUpdate"]["count"] == len(stocks)
    stock_targets = sorted(stock_target(stock) for stock in stocks)
    assert get_delivered_events(stock_event_webhooks) == {
        WebhookEventAsyncType.PRODUCT_VARIANT_STOCK_UPDATED: stock_targets,
        WebhookEventAsyncType.PRODUCT_VARIANT_BACK_IN_STOCK: [],
        WebhookEventAsyncType.PRODUCT_VARIANT_OUT_OF_STOCK: stock_targets,
        **dict.fromkeys(CHANNEL_STOCK_EVENT_TYPES, []),
        channel_event: [channel_target(variant, channel_USD)],
    }
    # one batch for all stocks that went out of stock
    spied_out_of_stock_for_stocks.assert_called_once()


@pytest.mark.parametrize(
    (
        "_case",
        "initial_quantity",
        "input_quantities",
        "is_stock_updated",
        "is_out_of_stock",
        "is_back_in_stock",
    ),
    [
        ("net_unchanged_through_zero", 4, [0, 4], False, False, False),
        ("net_unchanged_from_zero", 0, [5, 0], False, False, False),
        ("in_stock_to_more_through_zero", 4, [0, 5], True, False, False),
        ("in_stock_to_zero", 4, [5, 0], True, True, False),
        ("zero_to_in_stock", 0, [0, 3, 2], True, False, True),
    ],
)
@patch(SEND_WEBHOOK_REQUEST_ASYNC_PATH)
def test_stocks_bulk_update_same_stock_in_many_inputs_compares_original_quantity(
    _mocked_send_webhook_request_async,
    _case,
    initial_quantity,
    input_quantities,
    is_stock_updated,
    is_out_of_stock,
    is_back_in_stock,
    staff_api_client,
    variant,
    warehouse,
    permission_manage_products,
    stock_event_webhooks,
):
    # given
    stock = Stock.objects.create(
        product_variant=variant, warehouse=warehouse, quantity=initial_quantity
    )
    staff_api_client.user.user_permissions.add(permission_manage_products)

    # when
    response = staff_api_client.post_graphql(
        STOCKS_BULK_UPDATE_MUTATION,
        {
            "stocks": build_stocks_input(
                [(stock, quantity) for quantity in input_quantities]
            )
        },
    )

    # then
    content = get_graphql_content(response)
    assert content["data"]["stockBulkUpdate"]["count"] == len(input_quantities)
    stock.refresh_from_db(fields=["quantity"])
    assert stock.quantity == input_quantities[-1]
    delivered_events = get_delivered_events(stock_event_webhooks)
    assert delivered_events[WebhookEventAsyncType.PRODUCT_VARIANT_STOCK_UPDATED] == (
        [stock_target(stock)] if is_stock_updated else []
    )
    assert delivered_events[WebhookEventAsyncType.PRODUCT_VARIANT_OUT_OF_STOCK] == (
        [stock_target(stock)] if is_out_of_stock else []
    )
    assert delivered_events[WebhookEventAsyncType.PRODUCT_VARIANT_BACK_IN_STOCK] == (
        [stock_target(stock)] if is_back_in_stock else []
    )
