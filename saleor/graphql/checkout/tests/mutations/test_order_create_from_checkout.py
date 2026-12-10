import datetime
from decimal import Decimal
from unittest.mock import ANY, patch

import graphene
import pytest
from django.db import transaction
from django.db.models.aggregates import Sum
from django.test import override_settings
from django.utils import timezone
from freezegun import freeze_time
from prices import Money, TaxedMoney
from promise import Promise

from .....channel import MarkAsPaidStrategy
from .....checkout import calculations
from .....checkout.delivery_context import (
    fetch_shipping_methods_for_checkout,
    get_or_fetch_checkout_deliveries,
)
from .....checkout.error_codes import OrderCreateFromCheckoutErrorCode
from .....checkout.fetch import (
    fetch_checkout_info,
    fetch_checkout_lines,
)
from .....checkout.models import Checkout, CheckoutDelivery, CheckoutLine
from .....checkout.payment_utils import update_checkout_payment_statuses
from .....core.taxes import TaxDataError, TaxError, zero_money, zero_taxed_money
from .....discount import DiscountType, DiscountValueType, RewardValueType
from .....discount.models import CheckoutLineDiscount, OrderLineDiscount
from .....giftcard import GiftCardEvents
from .....giftcard.models import GiftCard, GiftCardEvent
from .....order import OrderOrigin, OrderStatus
from .....order.delivery_context import PRIVATE_META_APP_SHIPPING_ID
from .....order.models import Fulfillment, Order
from .....payment.model_helpers import get_subtotal
from .....plugins.manager import PluginsManager, get_plugins_manager
from .....product.models import ProductChannelListing, ProductVariantChannelListing
from .....shipping.models import ShippingMethod
from .....tests import race_condition
from .....warehouse.models import Reservation, Stock, WarehouseClickAndCollectOption
from .....warehouse.tests.utils import get_available_quantity_for_stock
from ....tests.utils import assert_no_permission, get_graphql_content

MUTATION_ORDER_CREATE_FROM_CHECKOUT = """
mutation orderCreateFromCheckout(
        $id: ID!, $metadata: [MetadataInput!], $privateMetadata: [MetadataInput!]
    ){
    orderCreateFromCheckout(
            id: $id, metadata: $metadata, privateMetadata: $privateMetadata
        ){
        order{
            id
            status
            token
            original
            origin
            total {
                currency
                net {
                    amount
                }
                gross {
                    amount
                }
            }
            shippingMethod {
                id
                name
                metadata {
                    key
                    value
                }
            }
            deliveryMethod {
                ... on ShippingMethod {
                    id
                    name
                    metadata {
                        key
                        value
                    }
                }
            }
        }
        errors{
            field
            message
            code
            variants
        }
    }
}
"""


@pytest.mark.parametrize(
    ("_case", "metadata_is_supplied", "metadata"),
    [
        ("omitted public metadata", False, None),
        ("null public metadata", True, None),
        (
            "populated public metadata",
            True,
            [{"key": "key", "value": "value"}],
        ),
    ],
)
def test_order_from_checkout_rejects_empty_private_metadata_key(
    _case,
    metadata_is_supplied,
    metadata,
    app_api_client,
    checkout_with_item,
    permission_handle_checkouts,
    permission_manage_checkouts,
):
    # given
    checkout = checkout_with_item
    order_count = Order.objects.count()
    variables = {
        "id": graphene.Node.to_global_id("Checkout", checkout.pk),
        "privateMetadata": [{"key": "", "value": "example"}],
    }
    if metadata_is_supplied:
        variables["metadata"] = metadata

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts, permission_manage_checkouts],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert data["order"] is None
    assert len(data["errors"]) == 1
    assert data["errors"] == [
        {
            "field": "privateMetadata",
            "message": "Metadata key cannot be empty.",
            "code": OrderCreateFromCheckoutErrorCode.REQUIRED.name,
            "variants": None,
        }
    ]
    assert Order.objects.count() == order_count
    assert Checkout.objects.filter(pk=checkout.pk).exists() is True


def test_order_from_checkout_with_inactive_channel(
    app_api_client,
    permission_handle_checkouts,
    checkout_with_gift_card,
    gift_card,
    address,
    checkout_delivery,
):
    assert not gift_card.last_used_on

    checkout = checkout_with_gift_card
    channel = checkout.channel
    channel.is_active = False
    channel.save()
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.metadata_storage.store_value_in_metadata(items={"accepted": "true"})
    checkout.metadata_storage.store_value_in_private_metadata(
        items={"accepted": "false"}
    )
    checkout.save()
    checkout.metadata_storage.save()

    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert (
        data["errors"][0]["code"]
        == OrderCreateFromCheckoutErrorCode.CHANNEL_INACTIVE.name
    )
    assert data["errors"][0]["field"] == "channel"


@pytest.mark.integration
@patch("saleor.order.calculations._recalculate_with_plugins")
@patch("saleor.plugins.manager.PluginsManager.order_confirmed")
def test_order_from_checkout(
    order_confirmed_mock,
    recalculate_with_plugins_mock,
    app_api_client,
    permission_handle_checkouts,
    site_settings,
    checkout_with_gift_card,
    gift_card,
    address,
    address_usa,
    checkout_delivery,
    customer_user,
):
    assert not gift_card.last_used_on

    checkout = checkout_with_gift_card
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address_usa
    checkout.metadata_storage.store_value_in_metadata(items={"accepted": "true"})
    checkout.metadata_storage.store_value_in_private_metadata(
        items={"accepted": "false"}
    )
    checkout.user = customer_user
    checkout.save()
    checkout.metadata_storage.save()

    customer_user.addresses.clear()
    user_address_count = customer_user.addresses.count()

    checkout_line = checkout.lines.first()

    metadata_key = "md key"
    metadata_value = "md value"

    checkout_line.store_value_in_private_metadata({metadata_key: metadata_value})
    checkout_line.store_value_in_metadata({metadata_key: metadata_value})
    checkout_line.save()

    checkout_line_quantity = checkout_line.quantity
    checkout_line_variant = checkout_line.variant
    checkout_line_metadata = checkout_line.metadata
    checkout_line_private_metadata = checkout_line.private_metadata

    manager = get_plugins_manager(allow_replica=False)
    lines, _ = fetch_checkout_lines(checkout)
    checkout_info = fetch_checkout_info(checkout, lines, manager)
    total = calculations.calculate_checkout_total_with_gift_cards(
        manager, checkout_info, lines
    )
    channel = checkout.channel
    channel.automatically_confirm_all_new_orders = True
    channel.save()

    orders_count = Order.objects.count()
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order_token = data["order"]["token"]
    assert Order.objects.count() == orders_count + 1
    order = Order.objects.first()
    assert order.status == OrderStatus.UNCONFIRMED
    assert order.origin == OrderOrigin.CHECKOUT
    assert not order.original
    assert str(order.pk) == order_token
    assert order.total.gross == total.gross
    assert order.metadata == checkout.metadata_storage.metadata
    assert order.private_metadata == checkout.metadata_storage.private_metadata

    order_line = order.lines.first()
    line_tax_class = order_line.variant.product.tax_class

    assert checkout_line_quantity == order_line.quantity
    assert checkout_line_variant == order_line.variant
    assert checkout_line_metadata == order_line.metadata
    assert checkout_line_private_metadata == order_line.private_metadata

    assert order_line.tax_class == line_tax_class
    assert order_line.tax_class_name == line_tax_class.name
    assert order_line.tax_class_metadata == line_tax_class.metadata
    assert order_line.tax_class_private_metadata == line_tax_class.private_metadata

    assigned_delivery = checkout.assigned_delivery
    assert order.shipping_address == address
    assert order.shipping_method.id == int(assigned_delivery.shipping_method_id)
    assert order.shipping_tax_rate is not None
    assert order.shipping_tax_class.id == assigned_delivery.tax_class_id
    assert order.shipping_tax_class_name == assigned_delivery.tax_class_name
    assert order.shipping_tax_class_metadata == assigned_delivery.tax_class_metadata
    assert (
        order.shipping_tax_class_private_metadata
        == assigned_delivery.tax_class_private_metadata
    )
    assert order.search_vector

    gift_card.refresh_from_db()
    assert gift_card.current_balance == zero_money(gift_card.currency)
    assert gift_card.last_used_on
    assert GiftCardEvent.objects.filter(
        gift_card=gift_card, type=GiftCardEvents.USED_IN_ORDER
    )

    assert customer_user.addresses.count() == user_address_count + 2

    order_confirmed_mock.assert_called_once_with(order, webhooks=set())
    recalculate_with_plugins_mock.assert_not_called()


def test_order_from_checkout_with_transaction(
    app_api_client,
    site_settings,
    checkout_with_item_and_transaction_item,
    permission_handle_checkouts,
    permission_manage_checkouts,
    address,
    checkout_delivery,
):
    # given
    checkout = checkout_with_item_and_transaction_item
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.save()

    channel = checkout.channel
    channel.automatically_confirm_all_new_orders = True
    channel.save()

    variables = {
        "id": graphene.Node.to_global_id("Checkout", checkout.pk),
    }

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts, permission_manage_checkouts],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order = Order.objects.first()

    assert order.status == OrderStatus.UNFULFILLED
    assert order.origin == OrderOrigin.CHECKOUT
    assert not order.original


def test_order_from_checkout_saving_addresses_off(
    app_api_client,
    site_settings,
    checkout_with_item_and_transaction_item,
    permission_handle_checkouts,
    permission_manage_checkouts,
    address,
    checkout_delivery,
    customer_user,
):
    # given
    checkout = checkout_with_item_and_transaction_item
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.save_shipping_address = False
    checkout.save_billing_address = False
    checkout.user = customer_user
    checkout.save()

    channel = checkout.channel
    channel.automatically_confirm_all_new_orders = True
    channel.save()

    customer_user.addresses.clear()
    user_address_count = customer_user.addresses.count()

    variables = {
        "id": graphene.Node.to_global_id("Checkout", checkout.pk),
    }

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts, permission_manage_checkouts],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order = Order.objects.first()

    assert order.status == OrderStatus.UNFULFILLED
    assert order.origin == OrderOrigin.CHECKOUT
    assert not order.original

    assert order.billing_address
    assert order.shipping_address
    assert customer_user.addresses.count() == user_address_count


@pytest.mark.parametrize(
    ("auto_confirm", "order_status"),
    [(True, OrderStatus.UNFULFILLED), (False, OrderStatus.UNCONFIRMED)],
)
def test_order_from_checkout_auto_confirm_flag(
    auto_confirm,
    order_status,
    app_api_client,
    site_settings,
    checkout_with_item_and_transaction_item,
    permission_handle_checkouts,
    permission_manage_checkouts,
    address,
    checkout_delivery,
):
    # given
    checkout = checkout_with_item_and_transaction_item
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.save()

    channel = checkout.channel
    channel.automatically_confirm_all_new_orders = auto_confirm
    channel.save()

    variables = {
        "id": graphene.Node.to_global_id("Checkout", checkout.pk),
    }

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts, permission_manage_checkouts],
    )

    # then
    get_graphql_content(response)

    order = Order.objects.first()
    assert order.status == order_status


@pytest.mark.integration
@patch("saleor.plugins.manager.PluginsManager.order_confirmed")
def test_order_from_checkout_with_metadata(
    order_confirmed_mock,
    app_api_client,
    permission_handle_checkouts,
    permission_manage_checkouts,
    site_settings,
    checkout_with_gift_card,
    gift_card,
    address,
    checkout_delivery,
):
    # given
    checkout = checkout_with_gift_card
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.metadata_storage.store_value_in_metadata(items={"accepted": "true"})
    checkout.metadata_storage.store_value_in_private_metadata(
        items={"accepted": "false"}
    )
    checkout.save()
    checkout.metadata_storage.save()

    metadata_key = "md key"
    metadata_value = "md value"

    manager = get_plugins_manager(allow_replica=False)
    lines, _ = fetch_checkout_lines(checkout)
    checkout_info = fetch_checkout_info(checkout, lines, manager)
    total = calculations.calculate_checkout_total_with_gift_cards(
        manager, checkout_info, lines
    )
    channel = checkout.channel
    channel.automatically_confirm_all_new_orders = True
    channel.save()

    orders_count = Order.objects.count()
    variables = {
        "id": graphene.Node.to_global_id("Checkout", checkout.pk),
        "metadata": [{"key": metadata_key, "value": metadata_value}],
        "privateMetadata": [{"key": metadata_key, "value": metadata_value}],
    }

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts, permission_manage_checkouts],
    )

    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order_token = data["order"]["token"]
    assert Order.objects.count() == orders_count + 1
    order = Order.objects.first()
    assert order.status == OrderStatus.UNCONFIRMED
    assert order.origin == OrderOrigin.CHECKOUT
    assert not order.original
    assert str(order.pk) == order_token
    assert order.total.gross == total.gross
    assert order.metadata == {
        **checkout.metadata_storage.metadata,
        metadata_key: metadata_value,
    }
    assert order.private_metadata == {
        **checkout.metadata_storage.private_metadata,
        metadata_key: metadata_value,
    }
    order_confirmed_mock.assert_called_once_with(order, webhooks=set())


@pytest.mark.integration
@patch("saleor.plugins.manager.PluginsManager.order_confirmed")
def test_order_from_checkout_with_metadata_checkout_without_metadata(
    order_confirmed_mock,
    app_api_client,
    permission_handle_checkouts,
    permission_manage_checkouts,
    site_settings,
    checkout_with_gift_card,
    gift_card,
    address,
    checkout_delivery,
):
    # given
    checkout = checkout_with_gift_card
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.save()

    metadata_key = "md key"
    metadata_value = "md value"

    manager = get_plugins_manager(allow_replica=False)
    lines, _ = fetch_checkout_lines(checkout)
    checkout_info = fetch_checkout_info(checkout, lines, manager)
    total = calculations.calculate_checkout_total_with_gift_cards(
        manager, checkout_info, lines
    )
    channel = checkout.channel
    channel.automatically_confirm_all_new_orders = True
    channel.save()

    # delete the current metadata
    checkout.metadata_storage.delete()

    orders_count = Order.objects.count()
    variables = {
        "id": graphene.Node.to_global_id("Checkout", checkout.pk),
        "metadata": [{"key": metadata_key, "value": metadata_value}],
        "privateMetadata": [{"key": metadata_key, "value": metadata_value}],
    }

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts, permission_manage_checkouts],
    )

    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order_token = data["order"]["token"]
    assert Order.objects.count() == orders_count + 1
    order = Order.objects.first()
    assert order.status == OrderStatus.UNCONFIRMED
    assert order.origin == OrderOrigin.CHECKOUT
    assert not order.original
    assert str(order.pk) == order_token
    assert order.total.gross == total.gross
    assert order.metadata == {
        **checkout.metadata_storage.metadata,
        metadata_key: metadata_value,
    }
    assert order.private_metadata == {
        **checkout.metadata_storage.private_metadata,
        metadata_key: metadata_value,
    }
    order_confirmed_mock.assert_called_once_with(order, webhooks=set())


def test_order_from_checkout_by_app_with_missing_permission(
    app_api_client,
    checkout_with_item,
    customer_user,
    address,
    checkout_delivery,
):
    checkout = checkout_with_item
    checkout.user = customer_user
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)

    checkout.billing_address = address
    checkout.save()

    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}

    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
    )

    assert_no_permission(response)


@patch("saleor.giftcard.utils.send_gift_card_notification")
@patch("saleor.plugins.manager.PluginsManager.order_confirmed")
def test_order_from_checkout_gift_card_bought(
    order_confirmed_mock,
    send_notification_mock,
    site_settings,
    customer_user,
    app_api_client,
    app,
    permission_handle_checkouts,
    checkout_with_gift_card_items,
    address,
    checkout_delivery,
    payment_txn_captured,
):
    # given
    checkout = checkout_with_gift_card_items
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.metadata_storage.store_value_in_metadata(items={"accepted": "true"})
    checkout.metadata_storage.store_value_in_private_metadata(
        items={"accepted": "false"}
    )
    checkout.email = customer_user.email
    checkout.user = customer_user
    checkout.save()
    checkout.metadata_storage.save()

    manager = get_plugins_manager(allow_replica=False)
    lines, _ = fetch_checkout_lines(checkout)
    checkout_info = fetch_checkout_info(checkout, lines, manager)

    amount = calculations.calculate_checkout_total_with_gift_cards(
        manager, checkout_info, lines
    ).gross.amount

    payment_txn_captured.order = None
    payment_txn_captured.checkout = checkout
    payment_txn_captured.captured_amount = amount
    payment_txn_captured.total = amount
    payment_txn_captured.save(
        update_fields=["order", "checkout", "total", "captured_amount"]
    )

    txn = payment_txn_captured.transactions.first()
    txn.amount = amount
    txn.save(update_fields=["amount"])

    channel = checkout.channel
    channel.automatically_confirm_all_new_orders = True
    channel.automatically_fulfill_non_shippable_gift_card = True
    channel.save()

    orders_count = Order.objects.count()
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    assert Order.objects.count() == orders_count + 1
    order = Order.objects.first()
    assert order.status == OrderStatus.PARTIALLY_FULFILLED

    gift_card = GiftCard.objects.get()
    assert GiftCardEvent.objects.filter(gift_card=gift_card, type=GiftCardEvents.BOUGHT)
    send_notification_mock.assert_called_once_with(
        None,
        app,
        customer_user,
        customer_user.email,
        gift_card,
        ANY,
        checkout.channel.slug,
        resending=False,
    )
    order_confirmed_mock.assert_called_once_with(order, webhooks=set())
    assert Fulfillment.objects.count() == 1


def test_order_from_checkout_no_checkout_email(
    app_api_client,
    permission_handle_checkouts,
    checkout_with_gift_card,
    address,
    checkout_delivery,
):
    checkout = checkout_with_gift_card
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.metadata_storage.store_value_in_metadata(items={"accepted": "true"})
    checkout.metadata_storage.store_value_in_private_metadata(
        items={"accepted": "false"}
    )
    checkout.email = None
    checkout.save()
    checkout.metadata_storage.save()

    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert len(data["errors"]) == 1
    assert (
        data["errors"][0]["code"] == OrderCreateFromCheckoutErrorCode.EMAIL_NOT_SET.name
    )


def test_order_from_checkout_with_variant_without_sku(
    site_settings,
    app_api_client,
    checkout_with_item,
    gift_card,
    permission_handle_checkouts,
    address,
    checkout_delivery,
):
    checkout = checkout_with_item
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.save()

    checkout_line = checkout.lines.first()
    checkout_line_variant = checkout_line.variant
    checkout_line_variant.sku = None
    checkout_line_variant.save()

    channel = checkout.channel
    channel.automatically_confirm_all_new_orders = True
    channel.save()

    orders_count = Order.objects.count()
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order_token = data["order"]["token"]
    assert Order.objects.count() == orders_count + 1
    order = Order.objects.get(pk=order_token)
    assert order.status == OrderStatus.UNCONFIRMED
    assert order.origin == OrderOrigin.CHECKOUT

    order_line = order.lines.first()
    assert order_line.product_sku is None
    assert order_line.product_variant_id == order_line.variant.get_global_id()


def test_order_from_checkout_with_variant_without_price(
    site_settings,
    app_api_client,
    permission_handle_checkouts,
    checkout_with_item,
    gift_card,
    address,
    checkout_delivery,
):
    checkout = checkout_with_item
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.save()

    checkout_line = checkout.lines.first()
    checkout_line_variant = checkout_line.variant
    checkout_line_variant.channel_listings.filter(channel=checkout.channel).update(
        price_amount=None
    )

    variant_id = graphene.Node.to_global_id("ProductVariant", checkout_line_variant.pk)
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    content = get_graphql_content(response)
    errors = content["data"]["orderCreateFromCheckout"]["errors"]
    assert (
        errors[0]["code"]
        == OrderCreateFromCheckoutErrorCode.UNAVAILABLE_VARIANT_IN_CHANNEL.name
    )
    assert errors[0]["field"] == "lines"
    assert errors[0]["variants"] == [variant_id]


@patch("saleor.order.calculations._recalculate_with_plugins")
@patch("saleor.plugins.manager.PluginsManager.order_confirmed")
def test_order_from_checkout_requires_confirmation(
    order_confirmed_mock,
    recalculate_with_plugins_mock,
    app_api_client,
    permission_handle_checkouts,
    site_settings,
    checkout_ready_to_complete,
):
    channel = checkout_ready_to_complete.channel
    channel.automatically_confirm_all_new_orders = False
    channel.save()

    variables = {
        "id": graphene.Node.to_global_id("Checkout", checkout_ready_to_complete.pk),
    }
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )
    content = get_graphql_content(response)

    order_id = graphene.Node.from_global_id(
        content["data"]["orderCreateFromCheckout"]["order"]["id"]
    )[1]
    order = Order.objects.get(pk=order_id)
    assert order.is_unconfirmed()
    order_confirmed_mock.assert_not_called()
    recalculate_with_plugins_mock.assert_not_called()


@pytest.mark.integration
def test_order_from_checkout_with_voucher(
    app_api_client,
    permission_handle_checkouts,
    checkout_with_voucher_percentage,
    voucher_percentage,
    address,
    checkout_delivery,
):
    code = voucher_percentage.codes.first()
    voucher_used_count = code.used
    voucher_percentage.usage_limit = voucher_used_count + 1
    voucher_percentage.save(update_fields=["usage_limit"])

    checkout = checkout_with_voucher_percentage
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.metadata_storage.store_value_in_metadata(items={"accepted": "true"})
    checkout.metadata_storage.store_value_in_private_metadata(
        items={"accepted": "false"}
    )
    checkout.save()
    checkout.metadata_storage.save()

    checkout_line = checkout.lines.first()
    checkout_line_quantity = checkout_line.quantity
    checkout_line_variant = checkout_line.variant

    orders_count = Order.objects.count()
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order_token = data["order"]["token"]
    assert Order.objects.count() == orders_count + 1
    order = Order.objects.first()
    assert str(order.pk) == order_token
    assert order.metadata == checkout.metadata_storage.metadata
    assert order.private_metadata == checkout.metadata_storage.private_metadata
    assert order.total_gross_amount < order.undiscounted_total_gross_amount

    order_line = order.lines.first()
    assert checkout_line_quantity == order_line.quantity
    assert checkout_line_variant == order_line.variant
    assert order.shipping_address == address
    assert order.shipping_method.id == int(
        checkout.assigned_delivery.shipping_method_id
    )

    order_discount = order.discounts.filter(type=DiscountType.VOUCHER).first()
    assert order_discount
    assert (
        order_discount.amount_value
        == (order.undiscounted_total - order.total).gross.amount
    )
    assert order_discount.type == DiscountType.VOUCHER
    assert order_discount.voucher == voucher_percentage
    assert order_discount.voucher_code == code.code
    assert order.voucher_code == code.code

    code.refresh_from_db()
    assert code.used == voucher_used_count + 1


@pytest.mark.integration
def test_order_from_checkout_with_voucher_and_gift_card(
    app_api_client,
    permission_handle_checkouts,
    checkout_with_voucher_percentage,
    voucher_percentage,
    gift_card,
    address,
    shipping_method,
    checkout_delivery,
):
    # given
    checkout_with_voucher_percentage.gift_cards.add(gift_card)

    shipping_listing = shipping_method.channel_listings.get(
        channel_id=checkout_with_voucher_percentage.channel_id
    )
    shipping_listing.price_amount = Decimal(35)
    shipping_listing.save(update_fields=["price_amount"])

    code = voucher_percentage.codes.first()
    voucher_used_count = code.used
    voucher_percentage.usage_limit = voucher_used_count + 1
    voucher_percentage.save(update_fields=["usage_limit"])

    checkout = checkout_with_voucher_percentage
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout, shipping_method)
    checkout.billing_address = address
    checkout.metadata_storage.store_value_in_metadata(items={"accepted": "true"})
    checkout.metadata_storage.store_value_in_private_metadata(
        items={"accepted": "false"}
    )
    checkout.save()
    checkout.metadata_storage.save()

    checkout_line = checkout.lines.first()
    checkout_line_quantity = checkout_line.quantity
    checkout_line_variant = checkout_line.variant

    shipping_price = shipping_method.channel_listings.get(
        channel=checkout.channel
    ).price
    gift_card_initial_balance = gift_card.initial_balance_amount
    discount_amount = checkout.discount

    orders_count = Order.objects.count()
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order_token = data["order"]["token"]
    assert Order.objects.count() == orders_count + 1
    order = Order.objects.first()
    assert str(order.pk) == order_token
    assert order.metadata == checkout.metadata_storage.metadata
    assert order.private_metadata == checkout.metadata_storage.private_metadata
    subtotal = get_subtotal(order.lines.all(), order.currency)
    assert order.subtotal.gross == subtotal.gross
    assert order.total_gross_amount < order.undiscounted_total_gross_amount
    assert order.undiscounted_total == subtotal + shipping_price + discount_amount

    order_line = order.lines.first()
    assert checkout_line_quantity == order_line.quantity
    assert checkout_line_variant == order_line.variant
    assert order.shipping_address == address
    assert order.shipping_method.id == int(
        checkout.assigned_delivery.shipping_method_id
    )
    order_discount = order.discounts.filter(type=DiscountType.VOUCHER).first()
    assert order_discount
    assert (
        order_discount.amount_value
        == (order.undiscounted_total - order.total).gross.amount
        - gift_card_initial_balance
    )
    assert order_discount.type == DiscountType.VOUCHER
    assert order_discount.voucher == voucher_percentage
    assert order_discount.voucher_code == code.code

    code.refresh_from_db()
    assert code.used == voucher_used_count + 1

    gift_card.refresh_from_db()
    assert gift_card.current_balance == zero_money(gift_card.currency)
    assert gift_card.last_used_on
    assert GiftCardEvent.objects.filter(
        gift_card=gift_card, type=GiftCardEvents.USED_IN_ORDER
    )


@pytest.mark.integration
def test_order_from_checkout_with_voucher_apply_once_per_order(
    app_api_client,
    permission_handle_checkouts,
    checkout_with_voucher_percentage,
    voucher_percentage,
    address,
    checkout_delivery,
):
    code = voucher_percentage.codes.first()
    voucher_used_count = code.used
    voucher_percentage.usage_limit = voucher_used_count + 1
    voucher_percentage.apply_once_per_order = True
    voucher_percentage.save(update_fields=["apply_once_per_order", "usage_limit"])

    checkout = checkout_with_voucher_percentage

    checkout_line = checkout.lines.first()
    checkout_line_quantity = checkout_line.quantity
    checkout_line_variant = checkout_line.variant

    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.metadata_storage.store_value_in_metadata(items={"accepted": "true"})
    checkout.metadata_storage.store_value_in_private_metadata(
        items={"accepted": "false"}
    )
    discount_amount = checkout_line_variant.channel_listings.get(
        channel=checkout.channel
    ).price * (
        voucher_percentage.channel_listings.get(channel=checkout.channel).discount_value
        / 100
    )
    checkout.discount = discount_amount
    checkout.save()
    checkout.metadata_storage.save()

    checkout_line = checkout.lines.first()
    checkout_line_quantity = checkout_line.quantity
    checkout_line_variant = checkout_line.variant

    orders_count = Order.objects.count()
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order_token = data["order"]["token"]
    assert Order.objects.count() == orders_count + 1
    order = Order.objects.first()
    assert str(order.pk) == order_token
    assert order.metadata == checkout.metadata_storage.metadata
    assert order.private_metadata == checkout.metadata_storage.private_metadata

    order_line = order.lines.first()
    assert checkout_line_quantity == order_line.quantity
    assert checkout_line_variant == order_line.variant
    assert order.shipping_address == address
    assert order.shipping_method.id == int(
        checkout.assigned_delivery.shipping_method_id
    )
    order_line_discount = OrderLineDiscount.objects.get()
    assert order_line_discount
    assert (
        order_line_discount.amount_value
        == (order.undiscounted_total - order.total).gross.amount
    )
    assert order_line_discount.type == DiscountType.VOUCHER
    assert order_line_discount.voucher == voucher_percentage
    assert order_line_discount.voucher_code == code.code

    code.refresh_from_db()
    assert code.used == voucher_used_count + 1


@pytest.mark.integration
def test_order_from_checkout_with_specific_product_voucher(
    app_api_client,
    permission_handle_checkouts,
    checkout_with_item_and_voucher_specific_products,
    voucher_specific_product_type,
    address,
    checkout_delivery,
):
    code = voucher_specific_product_type.codes.first()
    voucher_used_count = code.used
    voucher_specific_product_type.usage_limit = voucher_used_count + 1
    voucher_specific_product_type.save(update_fields=["usage_limit"])

    checkout = checkout_with_item_and_voucher_specific_products
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.metadata_storage.store_value_in_metadata(items={"accepted": "true"})
    checkout.metadata_storage.store_value_in_private_metadata(
        items={"accepted": "false"}
    )
    checkout.save()
    checkout.metadata_storage.save()

    checkout_line = checkout.lines.first()
    checkout_line_quantity = checkout_line.quantity
    checkout_line_variant = checkout_line.variant

    orders_count = Order.objects.count()
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order_token = data["order"]["token"]
    assert Order.objects.count() == orders_count + 1
    order = Order.objects.first()
    assert str(order.pk) == order_token
    assert order.metadata == checkout.metadata_storage.metadata
    assert order.private_metadata == checkout.metadata_storage.private_metadata

    order_line = order.lines.first()
    assert checkout_line_quantity == order_line.quantity
    assert checkout_line_variant == order_line.variant
    assert order.shipping_address == address
    assert order.shipping_method.id == int(
        checkout.assigned_delivery.shipping_method_id
    )

    order_line_discount = OrderLineDiscount.objects.get()
    assert order_line_discount
    assert (
        order_line_discount.amount_value
        == (order.undiscounted_total - order.total).gross.amount
    )
    assert order_line_discount.type == DiscountType.VOUCHER
    assert order_line_discount.voucher == voucher_specific_product_type
    assert order_line_discount.voucher_code == code.code

    code.refresh_from_db()
    assert code.used == voucher_used_count + 1


@pytest.mark.integration
def test_order_from_checkout_with_free_shipping_voucher_and_gift_card(
    app_api_client,
    permission_handle_checkouts,
    checkout_with_voucher_free_shipping,
    voucher_percentage,
    gift_card,
    address,
    checkout_delivery,
    shipping_method,
):
    # given
    checkout = checkout_with_voucher_free_shipping
    checkout.gift_cards.add(gift_card)

    shipping_listing = shipping_method.channel_listings.get(
        channel_id=checkout.channel_id
    )
    shipping_amount = Decimal(35)
    shipping_listing.price_amount = shipping_amount
    shipping_listing.save(update_fields=["price_amount"])

    checkout.discount = shipping_listing.price

    code = voucher_percentage.codes.first()
    voucher_used_count = code.used
    voucher_percentage.usage_limit = voucher_used_count + 1
    voucher_percentage.save(update_fields=["usage_limit"])

    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout, shipping_method)
    checkout.billing_address = address
    checkout.metadata_storage.store_value_in_metadata(items={"accepted": "true"})
    checkout.metadata_storage.store_value_in_private_metadata(
        items={"accepted": "false"}
    )
    checkout.save()
    checkout.metadata_storage.save()

    checkout_line = checkout.lines.first()
    checkout_line_quantity = checkout_line.quantity
    checkout_line_variant = checkout_line.variant

    shipping_price = checkout.assigned_delivery.price

    orders_count = Order.objects.count()
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order_token = data["order"]["token"]
    assert Order.objects.count() == orders_count + 1
    order = Order.objects.first()
    assert str(order.pk) == order_token
    assert order.metadata == checkout.metadata_storage.metadata
    assert order.private_metadata == checkout.metadata_storage.private_metadata
    subtotal = get_subtotal(order.lines.all(), order.currency).gross
    assert order.subtotal.gross == subtotal
    assert order.total_gross_amount < order.undiscounted_total_gross_amount
    assert order.undiscounted_total == TaxedMoney(
        net=subtotal + shipping_price, gross=subtotal + shipping_price
    )

    order_line = order.lines.first()
    assert checkout_line_quantity == order_line.quantity
    assert checkout_line_variant == order_line.variant
    assert order.shipping_address == address
    assert order.shipping_method.id == int(
        checkout.assigned_delivery.shipping_method_id
    )
    order_discount = order.discounts.filter(type=DiscountType.VOUCHER).first()
    assert order_discount
    assert order_discount.amount_value == shipping_amount
    assert order_discount.type == DiscountType.VOUCHER
    assert order_discount.voucher == voucher_percentage
    assert order_discount.voucher_code == code.code

    code.refresh_from_db()
    assert code.used == voucher_used_count + 1

    gift_card.refresh_from_db()
    assert gift_card.current_balance == zero_money(gift_card.currency)
    assert gift_card.last_used_on
    assert GiftCardEvent.objects.filter(
        gift_card=gift_card, type=GiftCardEvents.USED_IN_ORDER
    )


@patch.object(PluginsManager, "preprocess_order_creation")
@pytest.mark.integration
def test_order_from_checkout_voucher_not_increase_uses_on_preprocess_creation_failure(
    mocked_preprocess_order_creation,
    app_api_client,
    permission_handle_checkouts,
    checkout_with_voucher_percentage,
    voucher_percentage,
    address,
    checkout_delivery,
):
    mocked_preprocess_order_creation.side_effect = TaxError("tax error!")
    code = voucher_percentage.codes.first()
    code.used = 0
    voucher_percentage.usage_limit = 1
    voucher_percentage.save(update_fields=["usage_limit"])
    code.save(update_fields=["used"])

    checkout = checkout_with_voucher_percentage
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.save()

    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]

    assert data["errors"][0]["code"] == OrderCreateFromCheckoutErrorCode.TAX_ERROR.name

    code.refresh_from_db()
    assert code.used == 0


MUTATION_ORDER_CREATE_FROM_CHECKOUT_PROMOTIONS = """
mutation orderCreateFromCheckout($id: ID!){
    orderCreateFromCheckout(id: $id){
        order{
            id
            total {
                currency
                net {
                    amount
                }
                gross {
                    amount
                }
            }
            lines {
                unitDiscount {
                  amount
                }
                unitDiscountType
                unitDiscountValue
                isGift
                quantity
            }
            discounts {
                amount {
                    amount
                }
                valueType
                type
            }
        }
        errors{
            field
            message
            code
            variants
        }
    }
}
"""


def test_order_from_checkout_on_catalogue_promotion(
    app_api_client,
    checkout_with_item_on_promotion,
    permission_handle_checkouts,
    permission_manage_checkouts,
    permission_manage_orders,
    address,
    checkout_delivery,
):
    # given
    checkout = checkout_with_item_on_promotion
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.save()

    variables = {
        "id": graphene.Node.to_global_id("Checkout", checkout.pk),
    }

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT_PROMOTIONS,
        variables,
        permissions=[
            permission_handle_checkouts,
            permission_manage_checkouts,
            permission_manage_orders,
        ],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order_db = Order.objects.first()
    assert order_db.status == OrderStatus.UNCONFIRMED
    assert order_db.origin == OrderOrigin.CHECKOUT
    assert not order_db.original

    assert order_db.lines.count() == 1
    line_db = order_db.lines.first()
    assert line_db.sale_id
    assert line_db.unit_discount_reason
    assert line_db.discounts.count() == 1
    discount = line_db.discounts.first()
    assert discount.promotion_rule
    assert (
        discount.amount_value
        == (order_db.undiscounted_total - order_db.total).gross.amount
    )
    assert not order_db.discounts.first()

    assert not data["order"]["discounts"]
    assert len(data["order"]["lines"]) == 1
    line = data["order"]["lines"][0]
    assert line["unitDiscount"]["amount"] == discount.amount_value / line["quantity"]
    assert line["unitDiscountType"] == RewardValueType.FIXED.upper()
    assert line["unitDiscountValue"] == discount.amount_value / line["quantity"]


def test_order_from_checkout_on_order_promotion(
    app_api_client,
    checkout_with_item_and_order_discount,
    permission_handle_checkouts,
    permission_manage_checkouts,
    permission_manage_orders,
    address,
    checkout_delivery,
):
    # given
    checkout = checkout_with_item_and_order_discount
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.save()

    variables = {
        "id": graphene.Node.to_global_id("Checkout", checkout.pk),
    }

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT_PROMOTIONS,
        variables,
        permissions=[
            permission_handle_checkouts,
            permission_manage_checkouts,
            permission_manage_orders,
        ],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order = Order.objects.first()
    assert order.status == OrderStatus.UNCONFIRMED
    assert order.origin == OrderOrigin.CHECKOUT
    assert not order.original

    order_discount = order.discounts.first()
    assert order_discount.promotion_rule
    assert (
        order_discount.amount_value
        == (order.undiscounted_total - order.total).gross.amount
    )
    assert order_discount.type == DiscountType.ORDER_PROMOTION

    discounts = data["order"]["discounts"]
    assert len(discounts) == 1
    assert discounts[0]["amount"]["amount"] == order_discount.amount_value
    assert discounts[0]["type"] == DiscountType.ORDER_PROMOTION.upper()
    assert discounts[0]["valueType"] == DiscountValueType.FIXED.upper()


def test_order_from_checkout_on_gift_promotion(
    app_api_client,
    checkout_with_item_and_gift_promotion,
    gift_promotion_rule,
    permission_handle_checkouts,
    permission_manage_checkouts,
    permission_manage_orders,
    address,
    checkout_delivery,
):
    # given
    checkout = checkout_with_item_and_gift_promotion
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.save()
    line_count = checkout.lines.count()

    variables = {
        "id": graphene.Node.to_global_id("Checkout", checkout.pk),
    }

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT_PROMOTIONS,
        variables,
        permissions=[
            permission_handle_checkouts,
            permission_manage_checkouts,
            permission_manage_orders,
        ],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order = Order.objects.first()
    assert order.status == OrderStatus.UNCONFIRMED
    assert order.origin == OrderOrigin.CHECKOUT
    assert not order.original

    assert not order.discounts.all()
    assert order.lines.count() == line_count
    gift_line = order.lines.get(is_gift=True)
    gift_price = gift_line.variant.channel_listings.get(
        channel=checkout.channel
    ).discounted_price_amount
    assert gift_line.discounts.count() == 1
    line_discount = gift_line.discounts.first()
    assert line_discount.promotion_rule == gift_promotion_rule
    assert line_discount.type == DiscountType.ORDER_PROMOTION
    assert line_discount.amount_value == gift_price
    assert line_discount.value == gift_price

    assert not data["order"]["discounts"]
    lines = data["order"]["lines"]
    assert len(lines) == 2
    gift_line_api = [line for line in lines if line["isGift"]][0]
    assert gift_line_api["unitDiscount"]["amount"] == gift_price
    assert gift_line_api["unitDiscountValue"] == gift_price
    assert gift_line_api["unitDiscountType"] == RewardValueType.FIXED.upper()


def test_order_from_checkout_on_catalogue_and_gift_promotion(
    app_api_client,
    checkout_with_item_on_promotion,
    gift_promotion_rule,
    permission_handle_checkouts,
    permission_manage_checkouts,
    address,
    checkout_delivery,
):
    # given
    checkout = checkout_with_item_on_promotion
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.save()

    gift_promotion_rule.order_predicate = {
        "discountedObjectPredicate": {"baseSubtotalPrice": {"range": {"gte": 10}}}
    }
    gift_promotion_rule.save(update_fields=["order_predicate"])

    variants = gift_promotion_rule.gifts.all()
    variant_listings = ProductVariantChannelListing.objects.filter(variant__in=variants)
    top_price, variant_id = max(
        variant_listings.values_list("discounted_price_amount", "variant")
    )
    variant_listing = [
        listing for listing in variant_listings if listing.variant_id == variant_id
    ][0]

    # add gift reward
    gift_line = CheckoutLine.objects.create(
        checkout=checkout,
        quantity=1,
        variant_id=variant_id,
        is_gift=True,
        currency="USD",
        undiscounted_unit_price_amount=variant_listing.price_amount,
    )
    CheckoutLineDiscount.objects.create(
        line=gift_line,
        promotion_rule=gift_promotion_rule,
        type=DiscountType.ORDER_PROMOTION,
        value_type=RewardValueType.FIXED,
        value=top_price,
        amount_value=top_price,
        currency=checkout.channel.currency_code,
    )

    line_count = checkout.lines.count()

    variables = {
        "id": graphene.Node.to_global_id("Checkout", checkout.pk),
    }

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts, permission_manage_checkouts],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order = Order.objects.first()
    assert order.status == OrderStatus.UNCONFIRMED
    assert order.origin == OrderOrigin.CHECKOUT
    assert not order.original

    assert not order.discounts.all()
    assert order.lines.count() == line_count
    gift_line = order.lines.get(is_gift=True)

    assert gift_line.discounts.count() == 1
    gift_line_discount = gift_line.discounts.first()
    assert gift_line_discount.promotion_rule == gift_promotion_rule
    assert gift_line_discount.type == DiscountType.ORDER_PROMOTION

    line = order.lines.get(is_gift=False)
    assert line.sale_id
    assert line.unit_discount_reason
    assert line.discounts.count() == 1
    line_discount = line.discounts.first()
    assert line_discount.promotion_rule
    assert line_discount.type == DiscountType.PROMOTION

    assert (
        order.undiscounted_total - order.total
    ).gross.amount == top_price + line_discount.amount_value


@pytest.mark.integration
def test_order_from_checkout_without_inventory_tracking(
    app_api_client,
    permission_handle_checkouts,
    checkout_with_variant_without_inventory_tracking,
    address,
):
    checkout = checkout_with_variant_without_inventory_tracking
    checkout.shipping_address = address
    checkout.billing_address = address
    checkout.metadata_storage.store_value_in_metadata(items={"accepted": "true"})
    checkout.metadata_storage.store_value_in_private_metadata(
        items={"accepted": "false"}
    )
    checkout.save()
    checkout.metadata_storage.save()

    checkout_line = checkout.lines.first()
    checkout_line_quantity = checkout_line.quantity
    checkout_line_variant = checkout_line.variant

    manager = get_plugins_manager(allow_replica=False)
    lines, _ = fetch_checkout_lines(checkout)
    checkout_info = fetch_checkout_info(checkout, lines, manager)
    total = calculations.calculate_checkout_total(
        manager=manager, checkout_info=checkout_info, lines=lines
    )

    orders_count = Order.objects.count()
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order_token = data["order"]["token"]
    assert Order.objects.count() == orders_count + 1
    order = Order.objects.first()
    assert str(order.pk) == order_token
    assert order.total.gross == total.gross
    assert order.metadata == checkout.metadata_storage.metadata
    assert order.private_metadata == checkout.metadata_storage.private_metadata

    order_line = order.lines.first()
    assert checkout_line_quantity == order_line.quantity
    assert checkout_line_variant == order_line.variant
    assert not order_line.allocations.all()
    assert order.shipping_address == address
    assert order.shipping_method.id == int(
        checkout.assigned_delivery.shipping_method_id
    )


def test_order_from_checkout_checkout_without_lines(
    site_settings,
    app_api_client,
    permission_handle_checkouts,
    checkout,
    address,
    checkout_delivery,
):
    checkout = checkout
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.metadata_storage.store_value_in_metadata(items={"accepted": "true"})
    checkout.metadata_storage.store_value_in_private_metadata(
        items={"accepted": "false"}
    )
    checkout.save()
    checkout.metadata_storage.save()

    lines, _ = fetch_checkout_lines(checkout)
    assert not lines

    channel = checkout.channel
    channel.automatically_confirm_all_new_orders = True
    channel.save()

    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    errors = data["errors"]
    assert len(errors) == 1
    assert errors[0]["field"] == "lines"
    assert errors[0]["code"] == OrderCreateFromCheckoutErrorCode.NO_LINES.name


def test_order_from_checkout_insufficient_stock(
    app,
    app_api_client,
    checkout_with_item,
    address,
    checkout_delivery,
    permission_handle_checkouts,
):
    checkout = checkout_with_item
    checkout_line = checkout.lines.first()
    stock = Stock.objects.get(product_variant=checkout_line.variant)
    quantity_available = get_available_quantity_for_stock(stock)
    checkout_line.quantity = quantity_available + 1
    checkout_line.save()
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.save()

    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}
    orders_count = Order.objects.count()
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert data["errors"][0]["message"] == "Insufficient product stock: 123"
    assert orders_count == Order.objects.count()


def test_order_from_checkout_insufficient_stock_reserved_by_other_user(
    site_settings_with_reservations,
    app_api_client,
    permission_handle_checkouts,
    checkout_with_item,
    address,
    checkout_delivery,
    channel_USD,
):
    checkout = checkout_with_item
    checkout_line = checkout.lines.first()
    stock = Stock.objects.get(product_variant=checkout_line.variant)
    quantity_available = get_available_quantity_for_stock(stock)

    other_checkout = Checkout.objects.create(channel=channel_USD, currency="USD")
    other_checkout_line = other_checkout.lines.create(
        variant=checkout_line.variant,
        quantity=quantity_available,
        undiscounted_unit_price_amount=checkout_line.variant.channel_listings.get(
            channel_id=channel_USD
        ).price_amount,
    )
    Reservation.objects.create(
        checkout_line=other_checkout_line,
        stock=stock,
        quantity_reserved=quantity_available,
        reserved_until=timezone.now() + datetime.timedelta(minutes=5),
    )

    checkout_line.quantity = 1
    checkout_line.save()
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.save()

    variables = {
        "id": graphene.Node.to_global_id("Checkout", checkout.pk),
    }
    orders_count = Order.objects.count()
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert data["errors"][0]["message"] == "Insufficient product stock: 123"
    assert orders_count == Order.objects.count()


def test_order_from_checkout_own_reservation(
    site_settings_with_reservations,
    app_api_client,
    permission_handle_checkouts,
    checkout_with_item,
    address,
    checkout_delivery,
    channel_USD,
):
    checkout = checkout_with_item
    checkout_line = checkout.lines.first()
    stock = Stock.objects.get(product_variant=checkout_line.variant)
    quantity_available = get_available_quantity_for_stock(stock)

    checkout_line.quantity = quantity_available
    checkout_line.save()
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.save()

    reservation = Reservation.objects.create(
        checkout_line=checkout_line,
        stock=stock,
        quantity_reserved=quantity_available,
        reserved_until=timezone.now() + datetime.timedelta(minutes=5),
    )

    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}

    orders_count = Order.objects.count()
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order_token = data["order"]["token"]
    assert Order.objects.count() == orders_count + 1
    order = Order.objects.first()
    assert str(order.pk) == order_token

    order_line = order.lines.first()
    assert order_line.quantity == quantity_available
    assert order_line.variant == checkout_line.variant

    # Reservation associated with checkout has been deleted
    with pytest.raises(Reservation.DoesNotExist):
        reservation.refresh_from_db()


def test_order_from_checkout_with_non_shippable_product(
    app_api_client,
    permission_handle_checkouts,
    checkout_without_shipping_required,
    address,
    customer_user,
):
    """Ensure we can complete checkout with a shipping address.

    Should work even if product isn't shippable.
    """

    checkout = checkout_without_shipping_required
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}

    # Set a billing address
    checkout.billing_address = address
    checkout.user = customer_user
    checkout.save(update_fields=["billing_address", "user"])

    # Send the creation request
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )
    content = get_graphql_content(response)["data"]["orderCreateFromCheckout"]
    assert not content["errors"]

    order = Order.objects.first()
    # Ensure the order was actually created
    assert order, "The order should have been created"

    assert not order.shipping_address
    assert order.billing_address


def test_order_from_checkout_with_non_shippable_product_and_shipping_address(
    app_api_client,
    permission_handle_checkouts,
    checkout_without_shipping_required,
    address,
    customer_user,
):
    """Ensure we can complete a non-shippable checkout without providing shipping."""
    checkout = checkout_without_shipping_required
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}

    # Set a billing address
    checkout.billing_address = address
    checkout.shipping_address = address
    checkout.user = customer_user
    checkout.save(update_fields=["billing_address", "shipping_address", "user"])

    # Send the creation request
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )
    content = get_graphql_content(response)["data"]["orderCreateFromCheckout"]
    assert not content["errors"]

    order = Order.objects.first()
    # Ensure the order was actually created
    assert order, "The order should have been created"

    assert order.shipping_address
    assert order.billing_address
    assert order.draft_save_billing_address is None
    assert order.draft_save_shipping_address is None


def test_order_from_checkout_with_non_shippable_product_saving_addresses_off(
    app_api_client,
    permission_handle_checkouts,
    checkout_without_shipping_required,
    address,
    customer_user,
):
    # given
    checkout = checkout_without_shipping_required
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}

    # Set a billing address
    checkout.billing_address = address
    checkout.shipping_address = address
    checkout.user = customer_user
    checkout.save_shipping_address = False
    checkout.save_billing_address = False
    checkout.save(
        update_fields=[
            "billing_address",
            "shipping_address",
            "user",
            "save_shipping_address",
            "save_billing_address",
        ]
    )

    customer_user.addresses.clear()
    user_address_count = customer_user.addresses.count()

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    # then
    content = get_graphql_content(response)["data"]["orderCreateFromCheckout"]
    assert not content["errors"]

    order = Order.objects.first()
    # Ensure the order was actually created
    assert order, "The order should have been created"

    assert order.shipping_address
    assert order.billing_address
    assert order.draft_save_billing_address is None
    assert order.draft_save_shipping_address is None
    assert customer_user.addresses.count() == user_address_count


@pytest.mark.integration
def test_order_from_checkout_0_total_value(
    app_api_client,
    checkout_with_item,
    gift_card,
    permission_handle_checkouts,
    address,
    checkout_delivery,
):
    assert not gift_card.last_used_on

    checkout = checkout_with_item
    checkout.billing_address = address
    checkout.metadata_storage.store_value_in_metadata(items={"accepted": "true"})
    checkout.metadata_storage.store_value_in_private_metadata(
        items={"accepted": "false"}
    )
    checkout.save()
    checkout.metadata_storage.save()

    checkout_line = checkout.lines.first()
    checkout_line_quantity = checkout_line.quantity
    checkout_line_variant = checkout_line.variant

    product_type = checkout_line_variant.product.product_type
    product_type.is_shipping_required = False
    product_type.save(update_fields=["is_shipping_required"])

    checkout_line_variant.cost_price_amount = Decimal(0)
    checkout_line_variant.price_amount = Decimal(0)
    checkout_line_variant.save()

    manager = get_plugins_manager(allow_replica=False)
    lines, _ = fetch_checkout_lines(checkout)
    checkout_info = fetch_checkout_info(checkout, lines, manager)
    total = calculations.calculate_checkout_total(
        manager=manager, checkout_info=checkout_info, lines=lines
    )

    orders_count = Order.objects.count()
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order_token = data["order"]["token"]
    assert Order.objects.count() == orders_count + 1
    order = Order.objects.first()
    assert str(order.pk) == order_token
    assert order.total.gross == total.gross
    assert order.metadata == checkout.metadata_storage.metadata
    assert order.private_metadata == checkout.metadata_storage.private_metadata

    order_line = order.lines.first()
    assert checkout_line_quantity == order_line.quantity
    assert checkout_line_variant == order_line.variant
    assert order.shipping_address is None
    assert order.shipping_method is None

    assert not Checkout.objects.filter(pk=checkout.pk).exists(), (
        "Checkout should have been deleted"
    )


def test_order_from_checkout_for_click_and_collect(
    app_api_client,
    checkout_with_item_for_cc,
    address,
    warehouse_for_cc,
    permission_handle_checkouts,
):
    order_count = Order.objects.count()
    checkout = checkout_with_item_for_cc
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}

    checkout.shipping_address = None
    checkout.billing_address = address
    checkout.collection_point = warehouse_for_cc

    checkout.save(
        update_fields=["shipping_address", "billing_address", "collection_point"]
    )

    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )
    content = get_graphql_content(response)["data"]["orderCreateFromCheckout"]

    assert not content["errors"]
    assert Order.objects.count() == order_count + 1

    order = Order.objects.first()

    assert order.collection_point == warehouse_for_cc
    assert order.shipping_method is None
    assert order.shipping_address == warehouse_for_cc.address
    assert order.shipping_price == zero_taxed_money(order.currency)


def test_order_from_checkout_raises_error_for_local_stock(
    app_api_client,
    permission_handle_checkouts,
    checkout_with_item_for_cc,
    address,
    warehouse_for_cc,
):
    initial_order_count = Order.objects.count()
    checkout = checkout_with_item_for_cc
    checkout_line = checkout.lines.first()
    stock = Stock.objects.get(product_variant=checkout_line.variant)
    quantity_available = get_available_quantity_for_stock(stock)
    checkout_line.quantity = quantity_available + 1
    checkout_line.save()

    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}

    checkout.collection_point = warehouse_for_cc
    checkout.billing_address = address
    checkout.save(
        update_fields=["collection_point", "shipping_address", "billing_address"]
    )

    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    content = get_graphql_content(response)["data"]["orderCreateFromCheckout"]
    assert (
        content["errors"][0]["code"]
        == OrderCreateFromCheckoutErrorCode.INSUFFICIENT_STOCK.name
    )
    assert Order.objects.count() == initial_order_count


def test_order_from_checkout_for_all_warehouse_even_if_not_available_locally(
    stocks_for_cc,
    warehouse_for_cc,
    checkout_with_item_for_cc,
    address,
    app_api_client,
    permission_handle_checkouts,
):
    initial_order_count = Order.objects.count()
    checkout = checkout_with_item_for_cc
    checkout_line = checkout.lines.first()
    stock = Stock.objects.get(
        product_variant=checkout_line.variant, warehouse=warehouse_for_cc
    )
    quantity_available = get_available_quantity_for_stock(stock)
    checkout_line.quantity = quantity_available + 1
    checkout_line.save()

    warehouse_for_cc.click_and_collect_option = (
        WarehouseClickAndCollectOption.ALL_WAREHOUSES
    )
    warehouse_for_cc.save()

    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}

    checkout.collection_point = warehouse_for_cc
    checkout.save(update_fields=["collection_point"])

    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )
    content = get_graphql_content(response)["data"]["orderCreateFromCheckout"]
    assert not content["errors"]
    assert Order.objects.count() == initial_order_count + 1


def test_checkout_from_order_raises_insufficient_stock_when_quantity_above_stock_sum(
    stocks_for_cc,
    warehouse_for_cc,
    checkout_with_item_for_cc,
    address,
    app_api_client,
    permission_handle_checkouts,
):
    initial_order_count = Order.objects.count()
    checkout = checkout_with_item_for_cc
    checkout_line = checkout.lines.first()
    overall_stock_quantity = (
        Stock.objects.filter(product_variant=checkout_line.variant).aggregate(
            Sum("quantity")
        )
    ).pop("quantity__sum")
    checkout_line.quantity = overall_stock_quantity + 1
    checkout_line.save()
    warehouse_for_cc.click_and_collect_option = (
        WarehouseClickAndCollectOption.ALL_WAREHOUSES
    )
    warehouse_for_cc.save()

    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}

    checkout.collection_point = warehouse_for_cc
    checkout.billing_address = address
    checkout.save(update_fields=["collection_point", "billing_address"])

    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )
    content = get_graphql_content(response)["data"]["orderCreateFromCheckout"]
    assert (
        content["errors"][0]["code"]
        == OrderCreateFromCheckoutErrorCode.INSUFFICIENT_STOCK.name
    )
    assert Order.objects.count() == initial_order_count


def test_order_from_checkout_raises_invalid_shipping_method_when_warehouse_disabled(
    warehouse_for_cc,
    checkout_with_item_for_cc,
    address,
    app_api_client,
    permission_handle_checkouts,
):
    initial_order_count = Order.objects.count()
    checkout = checkout_with_item_for_cc
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}

    checkout.billing_address = address
    checkout.collection_point = warehouse_for_cc

    checkout.save(
        update_fields=["shipping_address", "billing_address", "collection_point"]
    )

    warehouse_for_cc.click_and_collect_option = WarehouseClickAndCollectOption.DISABLED
    warehouse_for_cc.save()

    manager = get_plugins_manager(allow_replica=False)
    lines, _ = fetch_checkout_lines(checkout)
    checkout_info = fetch_checkout_info(checkout, lines, manager)

    assert not checkout_info.valid_pick_up_points
    assert not checkout_info.get_delivery_method_info().is_method_in_valid_methods(
        checkout_info
    )

    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )
    content = get_graphql_content(response)["data"]["orderCreateFromCheckout"]

    assert (
        content["errors"][0]["code"]
        == OrderCreateFromCheckoutErrorCode.INVALID_SHIPPING_METHOD.name
    )
    assert Order.objects.count() == initial_order_count


@pytest.mark.integration
@patch("saleor.plugins.manager.PluginsManager.order_confirmed")
def test_order_from_draft_create_with_preorder_variant(
    order_confirmed_mock,
    site_settings,
    app_api_client,
    permission_handle_checkouts,
    checkout_with_item_and_preorder_item,
    address,
    checkout_delivery,
):
    checkout = checkout_with_item_and_preorder_item
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.save()

    variants_and_quantities = {line.variant_id: line.quantity for line in checkout}

    manager = get_plugins_manager(allow_replica=False)
    lines, _ = fetch_checkout_lines(checkout)
    checkout_info = fetch_checkout_info(checkout, lines, manager)
    total = calculations.calculate_checkout_total_with_gift_cards(
        manager, checkout_info, lines
    )
    channel = checkout.channel
    channel.automatically_confirm_all_new_orders = True
    channel.save()

    orders_count = Order.objects.count()
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order_token = data["order"]["token"]
    assert Order.objects.count() == orders_count + 1
    order = Order.objects.first()
    assert order.status == OrderStatus.UNCONFIRMED
    assert order.origin == OrderOrigin.CHECKOUT
    assert not order.original
    assert str(order.pk) == order_token
    assert order.total.gross == total.gross

    assert order.lines.count() == len(variants_and_quantities)
    for variant_id, quantity in variants_and_quantities.items():
        assert order.lines.get(variant_id=variant_id).quantity == quantity
    assert order.shipping_address == address
    assert order.shipping_method.id == int(
        checkout.assigned_delivery.shipping_method_id
    )

    preorder_line = order.lines.filter(variant__is_preorder=True).first()
    assert not preorder_line.allocations.exists()
    preorder_allocation = preorder_line.preorder_allocations.get()
    assert preorder_allocation.quantity == quantity

    stock_line = order.lines.filter(variant__is_preorder=False).first()
    assert stock_line.allocations.exists()
    assert not stock_line.preorder_allocations.exists()

    assert not Checkout.objects.filter(pk=checkout.pk).exists(), (
        "Checkout should have been deleted"
    )
    order_confirmed_mock.assert_called_once_with(order, webhooks=set())


def test_order_from_draft_create_click_collect_preorder_fails_for_disabled_warehouse(
    warehouse_for_cc,
    checkout_with_items_for_cc,
    address,
    app_api_client,
    permission_handle_checkouts,
):
    initial_order_count = Order.objects.count()
    checkout = checkout_with_items_for_cc
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}

    checkout.billing_address = address
    checkout.collection_point = warehouse_for_cc

    checkout_line = checkout.lines.first()
    checkout_line.variant.is_preorder = True
    checkout_line.variant.preorder_global_threshold = 100
    checkout_line.variant.save()

    for line in checkout.lines.all():
        if line.variant.channel_listings.filter(channel=checkout.channel).exists():
            continue

        line.variant.channel_listings.create(
            channel=checkout.channel,
            price_amount=Decimal(15),
            currency=checkout.currency,
        )

    checkout.save(
        update_fields=["shipping_address", "billing_address", "collection_point"]
    )

    warehouse_for_cc.click_and_collect_option = WarehouseClickAndCollectOption.DISABLED
    warehouse_for_cc.save()

    manager = get_plugins_manager(allow_replica=False)
    lines, _ = fetch_checkout_lines(checkout)
    checkout_info = fetch_checkout_info(checkout, lines, manager)

    assert not checkout_info.valid_pick_up_points
    assert not checkout_info.get_delivery_method_info().is_method_in_valid_methods(
        checkout_info
    )

    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )
    content = get_graphql_content(response)["data"]["orderCreateFromCheckout"]

    assert (
        content["errors"][0]["code"]
        == OrderCreateFromCheckoutErrorCode.INVALID_SHIPPING_METHOD.name
    )
    assert Order.objects.count() == initial_order_count


@pytest.mark.parametrize(
    ("channel_listing_model", "listing_filter_field"),
    [
        (ProductVariantChannelListing, "variant_id"),
        (ProductChannelListing, "product__variants__id"),
    ],
)
def test_order_from_checkout_create_when_line_without_listing(
    channel_listing_model,
    listing_filter_field,
    checkout_with_items,
    address,
    checkout_delivery,
    app_api_client,
    permission_handle_checkouts,
):
    # given
    checkout = checkout_with_items
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.metadata_storage.store_value_in_metadata(items={"accepted": "true"})
    checkout.metadata_storage.store_value_in_private_metadata(
        items={"accepted": "false"}
    )
    checkout.save()
    checkout.metadata_storage.save()

    checkout_line = checkout.lines.first()
    checkout_line_variant = checkout_line.variant

    channel_listing_model.objects.filter(
        channel_id=checkout.channel_id,
        **{listing_filter_field: checkout_line_variant.id},
    ).delete()

    lines, _ = fetch_checkout_lines(checkout)

    orders_count = Order.objects.count()
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    errors = data["errors"]
    assert len(errors) == 1
    assert (
        errors[0]["code"]
        == OrderCreateFromCheckoutErrorCode.UNAVAILABLE_VARIANT_IN_CHANNEL.name
    )
    assert errors[0]["field"] == "lines"
    assert errors[0]["variants"] == [
        graphene.Node.to_global_id("ProductVariant", checkout_line_variant.pk)
    ]

    assert Order.objects.count() == orders_count
    assert Checkout.objects.filter(pk=checkout.pk).exists()


def test_order_from_draft_create_variant_channel_listing_no_price(
    app_api_client,
    permission_handle_checkouts,
    checkout_with_items,
    address,
    checkout_delivery,
):
    # given
    checkout = checkout_with_items
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.metadata_storage.store_value_in_metadata(items={"accepted": "true"})
    checkout.metadata_storage.store_value_in_private_metadata(
        items={"accepted": "false"}
    )
    checkout.save()
    checkout.metadata_storage.save()

    variants = []
    for line in checkout.lines.all()[:2]:
        checkout_line_variant = line.variant
        variants.append(checkout_line_variant)
        variant_channel_listing = checkout_line_variant.channel_listings.get(
            channel__id=checkout.channel_id
        )
        variant_channel_listing.price_amount = None
        variant_channel_listing.save(update_fields=["price_amount"])

    orders_count = Order.objects.count()
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    errors = data["errors"]
    assert len(errors) == 1
    assert (
        errors[0]["code"]
        == OrderCreateFromCheckoutErrorCode.UNAVAILABLE_VARIANT_IN_CHANNEL.name
    )
    assert errors[0]["field"] == "lines"
    assert set(errors[0]["variants"]) == {
        graphene.Node.to_global_id("ProductVariant", variant.pk) for variant in variants
    }

    assert Order.objects.count() == orders_count
    assert Checkout.objects.filter(pk=checkout.pk).exists()


def test_order_from_draft_create_product_channel_listing_does_not_exist(
    app_api_client,
    permission_handle_checkouts,
    checkout_with_items,
    address,
    checkout_delivery,
):
    # given
    checkout = checkout_with_items
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.metadata_storage.store_value_in_metadata(items={"accepted": "true"})
    checkout.metadata_storage.store_value_in_private_metadata(
        items={"accepted": "false"}
    )
    checkout.save()
    checkout.metadata_storage.save()

    checkout_line = checkout.lines.first()
    checkout_line_variant = checkout_line.variant
    checkout_line_variant.product.channel_listings.get(
        channel__id=checkout.channel_id
    ).delete()

    orders_count = Order.objects.count()
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    errors = data["errors"]
    assert len(errors) == 1
    assert (
        errors[0]["code"]
        == OrderCreateFromCheckoutErrorCode.UNAVAILABLE_VARIANT_IN_CHANNEL.name
    )
    assert errors[0]["field"] == "lines"
    assert errors[0]["variants"] == [
        graphene.Node.to_global_id("ProductVariant", checkout_line_variant.pk)
    ]

    assert Order.objects.count() == orders_count
    assert Checkout.objects.filter(pk=checkout.pk).exists()


@pytest.mark.parametrize(
    "available_for_purchase",
    [None, datetime.datetime.now(tz=datetime.UTC) + datetime.timedelta(days=1)],
)
def test_order_from_draft_create_product_channel_listing_not_available_for_purchase(
    app_api_client,
    permission_handle_checkouts,
    checkout_with_items,
    address,
    checkout_delivery,
    available_for_purchase,
):
    # given
    checkout = checkout_with_items
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.metadata_storage.store_value_in_metadata(items={"accepted": "true"})
    checkout.metadata_storage.store_value_in_private_metadata(
        items={"accepted": "false"}
    )
    checkout.save()
    checkout.metadata_storage.save()

    checkout_line = checkout.lines.first()
    checkout_line_variant = checkout_line.variant
    product_channel_listings = checkout_line_variant.product.channel_listings.get(
        channel__id=checkout.channel_id
    )
    product_channel_listings.available_for_purchase_at = available_for_purchase
    product_channel_listings.save(update_fields=["available_for_purchase_at"])

    orders_count = Order.objects.count()
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    errors = data["errors"]
    assert len(errors) == 1
    assert (
        errors[0]["code"]
        == OrderCreateFromCheckoutErrorCode.UNAVAILABLE_VARIANT_IN_CHANNEL.name
    )
    assert errors[0]["field"] == "lines"
    assert errors[0]["variants"] == [
        graphene.Node.to_global_id("ProductVariant", checkout_line_variant.pk)
    ]

    assert Order.objects.count() == orders_count
    assert Checkout.objects.filter(pk=checkout.pk).exists()


@pytest.mark.integration
def test_order_from_draft_create_0_total_value_from_voucher(
    app_api_client,
    permission_handle_checkouts,
    checkout_without_shipping_required,
    checkout_delivery,
    address,
    voucher,
):
    checkout = checkout_without_shipping_required
    checkout.billing_address = address
    checkout.metadata_storage.store_value_in_metadata(items={"accepted": "true"})
    checkout.metadata_storage.store_value_in_private_metadata(
        items={"accepted": "false"}
    )
    checkout.voucher_code = voucher.code
    checkout.discount = Money("10.00", "USD")

    checkout.save()
    checkout.metadata_storage.save()

    checkout_line = checkout.lines.first()
    checkout_line_quantity = checkout_line.quantity
    checkout_line_variant = checkout_line.variant

    manager = get_plugins_manager(allow_replica=False)
    lines, _ = fetch_checkout_lines(checkout)
    checkout_info = fetch_checkout_info(checkout, lines, manager)
    total = calculations.calculate_checkout_total_with_gift_cards(
        manager=manager, checkout_info=checkout_info, lines=lines
    )
    orders_count = Order.objects.count()
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order_token = data["order"]["token"]
    assert Order.objects.count() == orders_count + 1
    order = Order.objects.first()
    assert str(order.pk) == order_token
    assert order.total.gross == total.gross
    assert order.metadata == checkout.metadata_storage.metadata
    assert order.private_metadata == checkout.metadata_storage.private_metadata

    order_line = order.lines.first()
    assert checkout_line_quantity == order_line.quantity
    assert checkout_line_variant == order_line.variant
    assert order.shipping_address is None
    assert order.shipping_method is None

    assert not Checkout.objects.filter(pk=checkout.pk).exists(), (
        "Checkout should have been deleted"
    )


@pytest.mark.integration
def test_order_from_draft_create_0_total_value_from_giftcard(
    app_api_client,
    permission_handle_checkouts,
    checkout_without_shipping_required,
    address,
    gift_card,
):
    checkout = checkout_without_shipping_required
    checkout.billing_address = address
    checkout.metadata_storage.store_value_in_metadata(items={"accepted": "true"})
    checkout.metadata_storage.store_value_in_private_metadata(
        items={"accepted": "false"}
    )
    checkout.gift_cards.add(gift_card)
    checkout.save()
    checkout.metadata_storage.save()

    checkout_line = checkout.lines.first()
    checkout_line_quantity = checkout_line.quantity
    checkout_line_variant = checkout_line.variant

    manager = get_plugins_manager(allow_replica=False)
    lines, _ = fetch_checkout_lines(checkout)
    checkout_info = fetch_checkout_info(checkout, lines, manager)
    total = calculations.calculate_checkout_total_with_gift_cards(
        manager=manager, checkout_info=checkout_info, lines=lines
    )
    orders_count = Order.objects.count()
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order_token = data["order"]["token"]
    assert Order.objects.count() == orders_count + 1
    order = Order.objects.first()
    assert str(order.pk) == order_token
    assert order.total.gross == total.gross
    assert order.metadata == checkout.metadata_storage.metadata
    assert order.private_metadata == checkout.metadata_storage.private_metadata

    order_line = order.lines.first()
    assert checkout_line_quantity == order_line.quantity
    assert checkout_line_variant == order_line.variant
    assert order.shipping_address is None
    assert order.shipping_method is None

    assert not Checkout.objects.filter(pk=checkout.pk).exists(), (
        "Checkout should have been deleted"
    )


@patch(
    "saleor.checkout.calculations._get_promised_taxes_for_checkout",
    return_value=Promise.reject(TaxDataError("Invalid data")),
)
def test_order_from_checkout_tax_error(
    mocked_get_taxes_for_order,
    app_api_client,
    permission_handle_checkouts,
    checkout_with_items_and_shipping,
    caplog,
):
    # given
    checkout = checkout_with_items_and_shipping
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["orderCreateFromCheckout"]
    assert data["errors"][0]["code"] == OrderCreateFromCheckoutErrorCode.TAX_ERROR.name
    assert data["errors"][0]["field"] is None
    assert not Order.objects.exists()
    assert "Tax app error for checkout" in caplog.text


def test_order_from_checkout_with_transaction_empty_product_translation(
    app_api_client,
    site_settings,
    checkout_with_item,
    permission_handle_checkouts,
    permission_manage_checkouts,
    address,
    checkout_delivery,
):
    # given
    checkout = checkout_with_item
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.save()

    checkout_line = checkout.lines.first()
    checkout_line_variant = checkout_line.variant
    checkout_line_product = checkout_line_variant.product
    checkout_line_product.translations.create(language_code="en")
    checkout_line_variant.translations.create(language_code="en")

    variables = {
        "id": graphene.Node.to_global_id("Checkout", checkout.pk),
    }

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts, permission_manage_checkouts],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order = Order.objects.first()

    assert order.status == OrderStatus.UNCONFIRMED
    assert order.origin == OrderOrigin.CHECKOUT
    assert not order.original

    order_line = order.lines.first()
    assert order_line.translated_product_name == ""
    assert order_line.translated_variant_name == ""


def test_order_from_checkout_with_translation_equal_name(
    app_api_client,
    site_settings,
    checkout_with_item,
    permission_handle_checkouts,
    permission_manage_checkouts,
    address,
    checkout_delivery,
):
    # given
    checkout = checkout_with_item
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout)
    checkout.billing_address = address
    checkout.save()

    checkout_line = checkout.lines.first()
    checkout_line_variant = checkout_line.variant
    checkout_line_product = checkout_line_variant.product
    checkout_line_product.name = "Product name"
    checkout_line_product.save()
    checkout_line_variant.name = "Variant name"
    checkout_line_variant.save()
    product_translation = checkout_line_product.translations.create(
        language_code=checkout.language_code, name=checkout_line_product.name
    )
    variant_translation = checkout_line_variant.translations.create(
        language_code=checkout.language_code, name=checkout_line_variant.name
    )

    variables = {
        "id": graphene.Node.to_global_id("Checkout", checkout.pk),
    }

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts, permission_manage_checkouts],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order = Order.objects.first()
    order_line = order.lines.first()
    assert order_line.translated_product_name == product_translation.name
    assert order_line.translated_variant_name == variant_translation.name


def test_order_from_checkout_order_status_changed_after_creation(
    checkout_with_item_total_0,
    customer_user,
    app_api_client,
    permission_handle_checkouts,
):
    """Ensure order status is valid in the mutation response.

    In case that order is created with `UNCONFIRMED` and then changed into `UNFULFILLED`
    in post commit action, the returned order status should be upt-to-date.
    """
    # given
    checkout = checkout_with_item_total_0

    channel = checkout.channel
    channel.order_mark_as_paid_strategy = MarkAsPaidStrategy.TRANSACTION_FLOW
    channel.save(update_fields=["order_mark_as_paid_strategy"])

    checkout.billing_address = customer_user.default_billing_address
    checkout.save()

    update_checkout_payment_statuses(
        checkout, zero_money(checkout.currency), checkout_has_lines=True
    )

    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}

    def immediate_on_commit(func):
        func()

    # when
    with patch.object(transaction, "on_commit", side_effect=immediate_on_commit):
        response = app_api_client.post_graphql(
            MUTATION_ORDER_CREATE_FROM_CHECKOUT,
            variables,
            permissions=[permission_handle_checkouts],
        )

    # then
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    order = data["order"]
    assert order
    assert order["status"] == OrderStatus.UNFULFILLED.upper()


@patch(
    "saleor.graphql.checkout.mutations.order_create_from_checkout."
    "get_or_fetch_checkout_deliveries",
    wraps=get_or_fetch_checkout_deliveries,
)
def test_order_from_checkout_refreshes_shipping_methods_when_stale(
    mocked_get_or_fetch_checkout_deliveries,
    app_api_client,
    permission_handle_checkouts,
    site_settings,
    checkout_ready_to_complete,
    gift_card,
    address,
    address_usa,
    customer_user,
):
    # given
    checkout = checkout_ready_to_complete
    checkout.delivery_methods_stale_at = timezone.now()
    checkout.save(update_fields=["delivery_methods_stale_at"])

    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )
    # then
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]

    assert not data["errors"]
    assert mocked_get_or_fetch_checkout_deliveries.called


@freeze_time("2023-01-01 12:00:00")
@patch(
    "saleor.checkout.delivery_context.fetch_shipping_methods_for_checkout",
    wraps=fetch_shipping_methods_for_checkout,
)
def test_order_from_checkout_do_not_refresh_shipping_methods_when_not_stale(
    mocked_fetch_checkout_deliveries,
    app_api_client,
    permission_handle_checkouts,
    site_settings,
    checkout_ready_to_complete,
    gift_card,
    address,
    address_usa,
    customer_user,
):
    # given
    checkout = checkout_ready_to_complete
    checkout.delivery_methods_stale_at = timezone.now() + datetime.timedelta(hours=1)
    checkout.save(update_fields=["delivery_methods_stale_at"])

    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]

    assert not data["errors"]
    assert not mocked_fetch_checkout_deliveries.called


@freeze_time("2023-01-01 12:00:00")
@patch(
    "saleor.graphql.checkout.mutations.order_create_from_checkout."
    "get_or_fetch_checkout_deliveries",
    wraps=get_or_fetch_checkout_deliveries,
)
def test_order_from_checkout_refreshes_shipping_methods_when_stale_and_invalid(
    mocked_get_or_fetch_checkout_deliveries,
    app_api_client,
    permission_handle_checkouts,
    site_settings,
    checkout_ready_to_complete,
    gift_card,
    address,
    address_usa,
    customer_user,
):
    # given
    checkout = checkout_ready_to_complete
    checkout.delivery_methods_stale_at = timezone.now()
    checkout.save(update_fields=["delivery_methods_stale_at"])

    # Shipping is not available anymore
    ShippingMethod.objects.all().delete()

    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}
    new_now_time = timezone.now() + datetime.timedelta(hours=16)

    # when
    with freeze_time(new_now_time):
        response = app_api_client.post_graphql(
            MUTATION_ORDER_CREATE_FROM_CHECKOUT,
            variables,
            permissions=[permission_handle_checkouts],
        )

    # then
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert data["errors"]
    assert (
        data["errors"][0]["code"]
        == OrderCreateFromCheckoutErrorCode.INVALID_SHIPPING_METHOD.name
    )

    assert Order.objects.count() == 0
    assert mocked_get_or_fetch_checkout_deliveries.called


@pytest.mark.integration
@override_settings(
    PLUGINS=[
        "saleor.plugins.webhook.plugin.WebhookPlugin",
    ]
)
@patch("saleor.webhook.transport.synchronous.transport.send_webhook_request_sync")
def test_order_from_checkout_with_external_shipping(
    mocked_sync_webhook,
    app_api_client,
    permission_handle_checkouts,
    checkout_with_item,
    address,
    shipping_app,
):
    # given
    external_shipping_method_id = "ABC"
    external_shipping_name = "Provider - Economy"
    external_shipping_metadata_key = "external_metadata_key"
    external_shipping_metadata_value = "external_metadata_value"
    external_shipping_metadata = {
        external_shipping_metadata_key: external_shipping_metadata_value
    }
    graphql_external_method_id = graphene.Node.to_global_id(
        "app", f"{shipping_app.id}:{external_shipping_method_id}"
    )
    mock_json_response = [
        {
            "id": external_shipping_method_id,
            "name": external_shipping_name,
            "amount": "10",
            "currency": "USD",
            "maximum_delivery_days": "7",
            "metadata": external_shipping_metadata,
        }
    ]
    mocked_sync_webhook.return_value = mock_json_response

    checkout = checkout_with_item
    checkout.assigned_delivery = CheckoutDelivery.objects.create(
        checkout=checkout,
        external_shipping_method_id=graphql_external_method_id,
        name=external_shipping_name,
        price_amount="10.00",
        currency="USD",
        maximum_delivery_days=7,
        is_external=True,
    )
    checkout.shipping_address = address
    checkout.billing_address = address
    checkout.save()

    # when
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT,
        variables,
        permissions=[permission_handle_checkouts],
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]
    order = Order.objects.first()
    assert order.shipping_method_name == external_shipping_name
    assert (
        order.private_metadata[PRIVATE_META_APP_SHIPPING_ID]
        == graphql_external_method_id
    )
    assert data["order"]["shippingMethod"]["name"] == external_shipping_name
    assert order.shipping_method_metadata == external_shipping_metadata
    expected_metadata = [
        {
            "key": external_shipping_metadata_key,
            "value": external_shipping_metadata_value,
        }
    ]
    assert data["order"]["shippingMethod"]["metadata"] == expected_metadata
    assert data["order"]["deliveryMethod"]["metadata"] == expected_metadata


@pytest.mark.integration
@override_settings(
    PLUGINS=[
        "saleor.plugins.webhook.plugin.WebhookPlugin",
    ]
)
@patch("saleor.webhook.transport.synchronous.transport.send_webhook_request_sync")
def test_order_from_checkout_with_external_shipping_private_metadata(
    mocked_sync_webhook,
    app_api_client,
    permission_handle_checkouts,
    permission_manage_shipping,
    checkout_with_item,
    address,
    shipping_app,
):
    mutation_order_create_from_checkout_with_private_metadata = """
    mutation orderCreateFromCheckout(
            $id: ID!, $metadata: [MetadataInput!], $privateMetadata: [MetadataInput!]
        ){
        orderCreateFromCheckout(
                id: $id, metadata: $metadata, privateMetadata: $privateMetadata
            ){
            order{
                id
                shippingMethod {
                    id
                    name
                    privateMetadata {
                        key
                        value
                    }
                }
                deliveryMethod {
                    ... on ShippingMethod {
                        id
                        name
                        privateMetadata {
                            key
                            value
                        }
                    }
                }
            }
            errors{
                field
                message
                code
                variants
            }
        }
    }
    """

    # given
    external_shipping_method_id = "ABC"
    external_shipping_name = "External provider - Economy"
    external_shipping_private_metadata_key = "external_private_metadata_key"
    external_shipping_private_metadata_value = "external_private_metadata_value"
    external_shipping_private_metadata = {
        external_shipping_private_metadata_key: external_shipping_private_metadata_value
    }

    graphql_external_method_id = graphene.Node.to_global_id(
        "app", f"{shipping_app.id}:{external_shipping_method_id}"
    )
    mock_json_response = [
        {
            "id": external_shipping_method_id,
            "name": external_shipping_name,
            "amount": "10",
            "currency": "USD",
            "maximum_delivery_days": "7",
            "private_metadata": external_shipping_private_metadata,
        }
    ]
    mocked_sync_webhook.return_value = mock_json_response

    checkout = checkout_with_item
    checkout.assigned_delivery = CheckoutDelivery.objects.create(
        checkout=checkout,
        external_shipping_method_id=graphql_external_method_id,
        name=external_shipping_name,
        price_amount="10.00",
        currency="USD",
        maximum_delivery_days=7,
        is_external=True,
    )
    checkout.shipping_address = address
    checkout.billing_address = address
    checkout.save()

    # when
    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}
    response = app_api_client.post_graphql(
        mutation_order_create_from_checkout_with_private_metadata,
        variables,
        permissions=[permission_handle_checkouts, permission_manage_shipping],
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]
    order = Order.objects.first()
    assert data["order"]["shippingMethod"]["name"] == external_shipping_name
    expected_private_metadata = [
        {
            "key": external_shipping_private_metadata_key,
            "value": external_shipping_private_metadata_value,
        }
    ]
    assert order.shipping_method_private_metadata == external_shipping_private_metadata
    assert (
        data["order"]["shippingMethod"]["privateMetadata"] == expected_private_metadata
    )
    assert (
        data["order"]["deliveryMethod"]["privateMetadata"] == expected_private_metadata
    )


@freeze_time("2023-01-01 12:00:00")
@pytest.mark.integration
def test_order_from_checkout_builtin_shipping_method_metadata_denormalization(
    app_api_client,
    permission_handle_checkouts,
    checkout_with_item,
    shipping_method,
    address,
    checkout_delivery,
):
    # given
    checkout = checkout_with_item

    expected_metadata_key = "AnyKey"
    expected_metadata_value = "AnyValue"
    expected_shipping_metadata = {
        expected_metadata_key: expected_metadata_value,
    }
    assigned_delivery = checkout_delivery(checkout, shipping_method)
    assigned_delivery.metadata = expected_shipping_metadata
    assigned_delivery.save()

    checkout.shipping_address = address
    checkout.billing_address = address
    checkout.assigned_delivery = assigned_delivery
    checkout.delivery_methods_stale_at = timezone.now() + datetime.timedelta(minutes=5)
    checkout.save()

    variables = {"id": graphene.Node.to_global_id("Checkout", checkout.pk)}

    # when
    def clear_shipping_metadata(*args, **kwargs):
        # Clear shipping method metadata to ensure data is denormalized properly
        shipping_method.metadata = {}
        shipping_method.save()

    with race_condition.RunAfter(
        "saleor.graphql.checkout.mutations.order_create_from_checkout.create_order_from_checkout",
        clear_shipping_metadata,
    ):
        response = app_api_client.post_graphql(
            MUTATION_ORDER_CREATE_FROM_CHECKOUT,
            variables,
            permissions=[permission_handle_checkouts],
        )

    # then
    content = get_graphql_content(response)
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]
    order = Order.objects.first()
    assert order.shipping_method.pk == shipping_method.pk

    expected_metadata = [
        {
            "key": expected_metadata_key,
            "value": expected_metadata_value,
        }
    ]
    assert data["order"]["shippingMethod"]["metadata"] == expected_metadata
    assert data["order"]["deliveryMethod"]["metadata"] == expected_metadata

    # Ensure shipping metadata was denormalized properly
    assert order.shipping_method_metadata == expected_shipping_metadata

    # Ensure shipping method metadata in DB was cleared after denormalization
    shipping_method.refresh_from_db()
    assert shipping_method.metadata == {}


MUTATION_ORDER_CREATE_FROM_CHECKOUT_WITH_REMOVE_CHECKOUT_FLAG = """
mutation orderCreateFromCheckout(
        $id: ID!, $removeCheckout: Boolean
    ){
    orderCreateFromCheckout(
            id: $id, removeCheckout: $removeCheckout
        ){
        order{
            id
            status
            token
            original
            origin
            total {
                currency
                net {
                    amount
                }
                gross {
                    amount
                }
            }
            shippingAddress {
                id
            }
            billingAddress {
                id
            }
            deliveryMethod {
                ... on ShippingMethod {
                    id
                    name
                    metadata {
                        key
                        value
                    }
                }
            }
        }
        errors{
            field
            message
            code
            variants
        }
    }
}
"""


def test_order_from_checkout_do_not_remove_checkout(
    app_api_client,
    permission_handle_checkouts,
    checkout_with_item,
    address,
    shipping_method,
    checkout_delivery,
):
    # given
    checkout = checkout_with_item
    checkout.shipping_address = address
    checkout.assigned_delivery = checkout_delivery(checkout, shipping_method)
    checkout.billing_address = address
    checkout.save(
        update_fields=["assigned_delivery", "shipping_address", "billing_address"]
    )

    variables = {
        "id": graphene.Node.to_global_id("Checkout", checkout.pk),
        "removeCheckout": False,
    }

    # when
    response = app_api_client.post_graphql(
        MUTATION_ORDER_CREATE_FROM_CHECKOUT_WITH_REMOVE_CHECKOUT_FLAG,
        variables,
        permissions=[permission_handle_checkouts],
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["orderCreateFromCheckout"]
    assert not data["errors"]

    # Ensure the checkout still exists
    assert Checkout.objects.filter(pk=checkout.pk).exists()

    order = Order.objects.first()
    checkout.refresh_from_db()
    assert order
    assert order.status == OrderStatus.UNCONFIRMED
    assert order.origin == OrderOrigin.CHECKOUT
    assert order.shipping_address.id != checkout.shipping_address.id
    assert order.billing_address.id != checkout.billing_address.id
