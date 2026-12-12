"""Request flow for tax apps subscribed with `requireLines` / `requireAddress`."""

import pytest
from django.utils import timezone

from ....checkout.models import Checkout
from ...core.utils import to_global_id_or_none
from ...tests.utils import get_graphql_content

EVENT_SUBSCRIPTION_QUERY = (
    "subscription { event { ... on CalculateTaxes "
    "{ taxBase { currency lines { quantity } } } } }"
)

PRICES_FRAGMENT = """
fragment CheckoutPrices on Checkout {
  totalPrice { net { amount } gross { amount } tax { amount } }
  subtotalPrice { net { amount } gross { amount } tax { amount } }
  shippingPrice { net { amount } gross { amount } tax { amount } }
  lines {
    id
    totalPrice { net { amount } gross { amount } tax { amount } }
  }
}
"""

CHECKOUT_QUERY = (
    """
query Checkout($id: ID) {
  checkout(id: $id) {
    ...CheckoutPrices
  }
}
"""
    + PRICES_FRAGMENT
)

CHECKOUT_CREATE_MUTATION = (
    """
mutation CheckoutCreate($input: CheckoutCreateInput!) {
  checkoutCreate(input: $input) {
    checkout {
      id
      ...CheckoutPrices
    }
    errors { field code message }
  }
}
"""
    + PRICES_FRAGMENT
)

CHECKOUT_LINES_DELETE_MUTATION = (
    """
mutation CheckoutLinesDelete($id: ID, $linesIds: [ID!]!) {
  checkoutLinesDelete(id: $id, linesIds: $linesIds) {
    checkout {
      ...CheckoutPrices
    }
    errors { field code message }
  }
}
"""
    + PRICES_FRAGMENT
)

CHECKOUT_SHIPPING_ADDRESS_UPDATE_MUTATION = (
    """
mutation CheckoutShippingAddressUpdate($id: ID, $shippingAddress: AddressInput!) {
  checkoutShippingAddressUpdate(id: $id, shippingAddress: $shippingAddress) {
    checkout {
      ...CheckoutPrices
    }
    errors { field code message }
  }
}
"""
    + PRICES_FRAGMENT
)


def _expire_prices(checkout: Checkout):
    checkout.price_expiration = timezone.now()
    checkout.save(update_fields=["price_expiration"])


def _assert_untaxed_prices(checkout_data: dict, stored_checkout: Checkout):
    """Assert response prices are untaxed and equal to the stored base prices."""
    for price_field, expected in [
        ("totalPrice", stored_checkout.total),
        ("subtotalPrice", stored_checkout.subtotal),
        ("shippingPrice", stored_checkout.shipping_price),
    ]:
        price = checkout_data[price_field]
        assert price["tax"]["amount"] == 0
        assert price["net"]["amount"] == float(expected.net.amount)
        assert price["gross"]["amount"] == float(expected.net.amount)
    stored_lines = list(stored_checkout.lines.order_by("created_at"))
    assert len(checkout_data["lines"]) == len(stored_lines)
    for line_data, stored_line in zip(
        checkout_data["lines"], stored_lines, strict=True
    ):
        price = line_data["totalPrice"]
        assert price["tax"]["amount"] == 0
        assert price["net"]["amount"] == float(stored_line.total_price.net.amount)
        assert price["gross"]["amount"] == float(stored_line.total_price.net.amount)
    assert stored_checkout.tax_error is None


def _assert_taxed_shipping(checkout_data: dict, tax_app_response: dict):
    shipping = checkout_data["shippingPrice"]
    assert shipping["net"]["amount"] == float(
        tax_app_response["shipping_price_net_amount"]
    )
    assert shipping["gross"]["amount"] == float(
        tax_app_response["shipping_price_gross_amount"]
    )


@pytest.mark.parametrize(
    ("_case", "require_lines", "require_address", "delete_lines", "remove_address"),
    [
        ("address_required_no_address", None, True, False, True),
        ("lines_required_no_lines", True, None, True, False),
        ("both_required_no_address", True, True, False, True),
        ("both_required_no_lines", True, True, True, False),
        ("both_required_nothing", True, True, True, True),
    ],
)
def test_checkout_query_skips_tax_app_when_requirements_not_met(
    mocked_send_tax_webhook,
    _case,
    require_lines,
    require_address,
    delete_lines,
    remove_address,
    api_client,
    checkout_with_items_and_shipping,
    tax_configuration_tax_app,
    remove_addresses,
    tax_app_with_requirements,
):
    # given
    checkout = checkout_with_items_and_shipping
    if delete_lines:
        checkout.lines.all().delete()
    if remove_address:
        remove_addresses(checkout)
    _expire_prices(checkout)
    tax_app_with_requirements(
        require_lines=require_lines, require_address=require_address
    )

    # when
    response = api_client.post_graphql(
        CHECKOUT_QUERY, {"id": to_global_id_or_none(checkout)}
    )

    # then
    content = get_graphql_content(response)
    mocked_send_tax_webhook.assert_not_called()
    stored_checkout = Checkout.objects.get(pk=checkout.pk)
    _assert_untaxed_prices(content["data"]["checkout"], stored_checkout)


@pytest.mark.parametrize(
    ("_case", "require_lines", "require_address"),
    [
        ("lines_required", True, None),
        ("address_required", None, True),
        ("both_required", True, True),
        ("not_required", None, None),
    ],
)
def test_checkout_query_calls_tax_app_when_requirements_met(
    mocked_send_tax_webhook,
    _case,
    require_lines,
    require_address,
    api_client,
    checkout_with_items_and_shipping,
    tax_configuration_tax_app,
    taxed_tax_data_response_factory,
    tax_app_with_requirements,
):
    # given
    checkout = checkout_with_items_and_shipping
    _expire_prices(checkout)
    tax_app_with_requirements(
        require_lines=require_lines, require_address=require_address
    )
    tax_app_response = taxed_tax_data_response_factory(checkout.lines.count())
    mocked_send_tax_webhook.return_value = tax_app_response

    # when
    response = api_client.post_graphql(
        CHECKOUT_QUERY, {"id": to_global_id_or_none(checkout)}
    )

    # then
    content = get_graphql_content(response)
    mocked_send_tax_webhook.assert_called_once()
    checkout_data = content["data"]["checkout"]
    _assert_taxed_shipping(checkout_data, tax_app_response)
    expected_line_prices = {
        to_global_id_or_none(line): (
            float(line_response["total_net_amount"]),
            float(line_response["total_gross_amount"]),
        )
        for line, line_response in zip(
            checkout.lines.all(), tax_app_response["lines"], strict=True
        )
    }
    assert {
        line_data["id"]: (
            line_data["totalPrice"]["net"]["amount"],
            line_data["totalPrice"]["gross"]["amount"],
        )
        for line_data in checkout_data["lines"]
    } == expected_line_prices


def test_checkout_query_with_event_subscription_calls_tax_app_without_address(
    mocked_send_tax_webhook,
    api_client,
    checkout_with_items_and_shipping,
    tax_configuration_tax_app,
    taxed_tax_data_response_factory,
    remove_addresses,
    tax_app,
):
    # given
    checkout = checkout_with_items_and_shipping
    remove_addresses(checkout)
    _expire_prices(checkout)
    webhook = tax_app.webhooks.get(name="tax-webhook-1")
    webhook.subscription_query = EVENT_SUBSCRIPTION_QUERY
    webhook.save(update_fields=["subscription_query"])
    tax_app_response = taxed_tax_data_response_factory(checkout.lines.count())
    mocked_send_tax_webhook.return_value = tax_app_response

    # when
    response = api_client.post_graphql(
        CHECKOUT_QUERY, {"id": to_global_id_or_none(checkout)}
    )

    # then
    content = get_graphql_content(response)
    mocked_send_tax_webhook.assert_called_once()
    _assert_taxed_shipping(content["data"]["checkout"], tax_app_response)


def test_checkout_create_without_address_skips_tax_app(
    mocked_send_tax_webhook,
    api_client,
    product,
    channel_USD,
    tax_configuration_tax_app,
    tax_app_with_requirements,
):
    # given
    variant = product.variants.get()
    tax_app_with_requirements(require_address=True)
    quantity = 2
    variables = {
        "input": {
            "channel": channel_USD.slug,
            "email": "customer@example.com",
            "lines": [
                {"variantId": to_global_id_or_none(variant), "quantity": quantity}
            ],
        }
    }

    # when
    response = api_client.post_graphql(CHECKOUT_CREATE_MUTATION, variables)

    # then
    content = get_graphql_content(response)
    data = content["data"]["checkoutCreate"]
    assert data["errors"] == []
    mocked_send_tax_webhook.assert_not_called()
    stored_checkout = Checkout.objects.get()
    assert stored_checkout.shipping_address_id is None
    assert stored_checkout.billing_address_id is None
    _assert_untaxed_prices(data["checkout"], stored_checkout)
    listing_price = variant.channel_listings.get(channel=channel_USD).price_amount
    assert data["checkout"]["subtotalPrice"]["gross"]["amount"] == float(
        listing_price * quantity
    )


def test_checkout_lines_delete_all_lines_skips_tax_app(
    mocked_send_tax_webhook,
    api_client,
    checkout_with_items_and_shipping,
    tax_configuration_tax_app,
    tax_app_with_requirements,
):
    # given
    checkout = checkout_with_items_and_shipping
    tax_app_with_requirements(require_lines=True)
    lines_ids = [to_global_id_or_none(line) for line in checkout.lines.all()]

    # when
    response = api_client.post_graphql(
        CHECKOUT_LINES_DELETE_MUTATION,
        {"id": to_global_id_or_none(checkout), "linesIds": lines_ids},
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["checkoutLinesDelete"]
    assert data["errors"] == []
    mocked_send_tax_webhook.assert_not_called()
    stored_checkout = Checkout.objects.get(pk=checkout.pk)
    assert stored_checkout.lines.exists() is False
    _assert_untaxed_prices(data["checkout"], stored_checkout)
    assert data["checkout"]["subtotalPrice"]["gross"]["amount"] == 0


def test_checkout_shipping_address_update_calls_tax_app_once_address_is_set(
    mocked_send_tax_webhook,
    api_client,
    checkout_with_items_and_shipping,
    tax_configuration_tax_app,
    taxed_tax_data_response_factory,
    remove_addresses,
    tax_app_with_requirements,
    graphql_address_data,
):
    # given
    checkout = checkout_with_items_and_shipping
    remove_addresses(checkout)
    _expire_prices(checkout)
    tax_app_with_requirements(require_address=True)
    checkout_id = to_global_id_or_none(checkout)
    tax_app_response = taxed_tax_data_response_factory(checkout.lines.count())
    mocked_send_tax_webhook.return_value = tax_app_response

    response = api_client.post_graphql(CHECKOUT_QUERY, {"id": checkout_id})
    content = get_graphql_content(response)
    mocked_send_tax_webhook.assert_not_called()
    _assert_untaxed_prices(
        content["data"]["checkout"], Checkout.objects.get(pk=checkout.pk)
    )

    # when
    response = api_client.post_graphql(
        CHECKOUT_SHIPPING_ADDRESS_UPDATE_MUTATION,
        {"id": checkout_id, "shippingAddress": graphql_address_data},
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["checkoutShippingAddressUpdate"]
    assert data["errors"] == []
    mocked_send_tax_webhook.assert_called_once()
    _assert_taxed_shipping(data["checkout"], tax_app_response)
    assert Checkout.objects.get(pk=checkout.pk).tax_error is None
