"""Request flow for tax apps subscribed with `requireLines` / `requireAddress`."""

import pytest

from ....order.models import Order
from ...core.utils import to_global_id_or_none
from ...tests.utils import get_graphql_content

PRICES_FRAGMENT = """
fragment OrderPrices on Order {
  total { net { amount } gross { amount } tax { amount } }
  subtotal { net { amount } gross { amount } tax { amount } }
  shippingPrice { net { amount } gross { amount } tax { amount } }
  lines {
    id
    totalPrice { net { amount } gross { amount } tax { amount } }
  }
}
"""

ORDER_QUERY = (
    """
query Order($id: ID!) {
  order(id: $id) {
    ...OrderPrices
  }
}
"""
    + PRICES_FRAGMENT
)

DRAFT_ORDER_UPDATE_MUTATION = (
    """
mutation DraftOrderUpdate($id: ID!, $input: DraftOrderInput!) {
  draftOrderUpdate(id: $id, input: $input) {
    order {
      ...OrderPrices
    }
    errors { field code message }
  }
}
"""
    + PRICES_FRAGMENT
)


def _prepare_draft_order(order: Order, delete_lines: bool, remove_address: bool):
    if delete_lines:
        order.lines.all().delete()
    if remove_address:
        order.shipping_address = None
        order.billing_address = None
    order.should_refresh_prices = True
    order.save(
        update_fields=["shipping_address", "billing_address", "should_refresh_prices"]
    )


def _assert_untaxed_prices(order_data: dict, stored_order: Order):
    """Assert response prices are untaxed and equal to the stored base prices."""
    for price_field, expected in [
        ("total", stored_order.total),
        ("subtotal", stored_order.subtotal),
        ("shippingPrice", stored_order.shipping_price),
    ]:
        price = order_data[price_field]
        assert price["tax"]["amount"] == 0
        assert price["net"]["amount"] == float(expected.net.amount)
        assert price["gross"]["amount"] == float(expected.net.amount)
    stored_lines = {
        to_global_id_or_none(line): line for line in stored_order.lines.all()
    }
    assert len(order_data["lines"]) == len(stored_lines)
    stored_totals = sorted(
        float(line.total_price.net.amount) for line in stored_lines.values()
    )
    response_totals = []
    for line_data in order_data["lines"]:
        price = line_data["totalPrice"]
        assert price["tax"]["amount"] == 0
        assert price["net"]["amount"] == price["gross"]["amount"]
        response_totals.append(price["net"]["amount"])
    assert sorted(response_totals) == stored_totals
    assert stored_order.tax_error is None
    assert stored_order.should_refresh_prices is False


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
def test_order_query_skips_tax_app_when_requirements_not_met(
    mocked_send_tax_webhook,
    _case,
    require_lines,
    require_address,
    delete_lines,
    remove_address,
    staff_api_client,
    permission_group_manage_orders,
    draft_order,
    tax_configuration_tax_app,
    tax_app_with_requirements,
):
    # given
    permission_group_manage_orders.user_set.add(staff_api_client.user)
    _prepare_draft_order(draft_order, delete_lines, remove_address)
    tax_app_with_requirements(
        field="orderCalculateTaxes",
        require_lines=require_lines,
        require_address=require_address,
    )

    # when
    response = staff_api_client.post_graphql(
        ORDER_QUERY, {"id": to_global_id_or_none(draft_order)}
    )

    # then
    content = get_graphql_content(response)
    mocked_send_tax_webhook.assert_not_called()
    stored_order = Order.objects.get(pk=draft_order.pk)
    _assert_untaxed_prices(content["data"]["order"], stored_order)


@pytest.mark.parametrize(
    ("_case", "require_lines", "require_address"),
    [
        ("lines_required", True, None),
        ("address_required", None, True),
        ("both_required", True, True),
        ("not_required", None, None),
    ],
)
def test_order_query_calls_tax_app_when_requirements_met(
    mocked_send_tax_webhook,
    _case,
    require_lines,
    require_address,
    staff_api_client,
    permission_group_manage_orders,
    draft_order,
    tax_configuration_tax_app,
    taxed_tax_data_response_factory,
    tax_app_with_requirements,
):
    # given
    permission_group_manage_orders.user_set.add(staff_api_client.user)
    _prepare_draft_order(draft_order, delete_lines=False, remove_address=False)
    tax_app_with_requirements(
        field="orderCalculateTaxes",
        require_lines=require_lines,
        require_address=require_address,
    )
    tax_app_response = taxed_tax_data_response_factory(draft_order.lines.count())
    mocked_send_tax_webhook.return_value = tax_app_response

    # when
    response = staff_api_client.post_graphql(
        ORDER_QUERY, {"id": to_global_id_or_none(draft_order)}
    )

    # then
    content = get_graphql_content(response)
    mocked_send_tax_webhook.assert_called_once()
    shipping = content["data"]["order"]["shippingPrice"]
    assert shipping["net"]["amount"] == float(
        tax_app_response["shipping_price_net_amount"]
    )
    assert shipping["gross"]["amount"] == float(
        tax_app_response["shipping_price_gross_amount"]
    )
    expected_line_prices = {
        to_global_id_or_none(line): (
            float(line_response["total_net_amount"]),
            float(line_response["total_gross_amount"]),
        )
        for line, line_response in zip(
            draft_order.lines.all(), tax_app_response["lines"], strict=True
        )
    }
    assert {
        line_data["id"]: (
            line_data["totalPrice"]["net"]["amount"],
            line_data["totalPrice"]["gross"]["amount"],
        )
        for line_data in content["data"]["order"]["lines"]
    } == expected_line_prices
    assert Order.objects.get(pk=draft_order.pk).tax_error is None


def test_draft_order_update_calls_tax_app_once_address_is_set(
    mocked_send_tax_webhook,
    staff_api_client,
    permission_group_manage_orders,
    draft_order,
    tax_configuration_tax_app,
    taxed_tax_data_response_factory,
    tax_app_with_requirements,
    graphql_address_data,
):
    # given
    permission_group_manage_orders.user_set.add(staff_api_client.user)
    _prepare_draft_order(draft_order, delete_lines=False, remove_address=True)
    tax_app_with_requirements(field="orderCalculateTaxes", require_address=True)
    order_id = to_global_id_or_none(draft_order)
    tax_app_response = taxed_tax_data_response_factory(draft_order.lines.count())
    mocked_send_tax_webhook.return_value = tax_app_response

    response = staff_api_client.post_graphql(ORDER_QUERY, {"id": order_id})
    content = get_graphql_content(response)
    mocked_send_tax_webhook.assert_not_called()
    _assert_untaxed_prices(
        content["data"]["order"], Order.objects.get(pk=draft_order.pk)
    )

    # when
    response = staff_api_client.post_graphql(
        DRAFT_ORDER_UPDATE_MUTATION,
        {"id": order_id, "input": {"shippingAddress": graphql_address_data}},
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["draftOrderUpdate"]
    assert data["errors"] == []
    mocked_send_tax_webhook.assert_called_once()
    shipping = data["order"]["shippingPrice"]
    assert shipping["net"]["amount"] == float(
        tax_app_response["shipping_price_net_amount"]
    )
    assert shipping["gross"]["amount"] == float(
        tax_app_response["shipping_price_gross_amount"]
    )
    assert Order.objects.get(pk=draft_order.pk).tax_error is None
