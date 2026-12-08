"""Order prices when the tax app opts out via `requireLines` / `requireAddress`."""

from decimal import Decimal
from uuid import UUID

import pytest
from prices import Money, TaxedMoney

from ...plugins.manager import get_plugins_manager
from ...webhook.event_types import WebhookEventSyncType
from ...webhook.models import Webhook
from .. import base_calculations
from ..calculations import fetch_order_prices_if_expired
from ..models import Order

ORDER_FIELD = "orderCalculateTaxes"


def _recalculate(order: Order):
    manager = get_plugins_manager(allow_replica=False)
    fetch_order_prices_if_expired(
        order, manager, requestor=None, force_update=True
    ).get()


def _assert_base_prices(
    order: Order,
    expected_subtotal: Money,
    expected_shipping: Money,
    expected_unit_prices: dict[UUID, tuple[Money, int]] | None,
):
    """Assert stored prices are untaxed base prices and no tax error is set.

    `expected_unit_prices` maps line IDs to their base unit price and quantity. Pass
    `None` when an order-level discount spreads over line prices.
    """
    stored_order = Order.objects.get(pk=order.pk)
    stored_lines = list(stored_order.lines.all())
    lines_total = Money(0, order.currency)
    for line in stored_lines:
        assert line.total_price.net == line.total_price.gross
        assert line.unit_price.net == line.unit_price.gross
        assert line.tax_rate == Decimal("0.0")
        lines_total += line.total_price.net
    assert lines_total == expected_subtotal
    if expected_unit_prices is not None:
        assert {line.pk for line in stored_lines} == expected_unit_prices.keys()
        for line in stored_lines:
            unit_price, quantity = expected_unit_prices[line.pk]
            assert line.unit_price.net == unit_price
            assert line.total_price.net == unit_price * quantity
    assert stored_order.subtotal == TaxedMoney(
        net=expected_subtotal, gross=expected_subtotal
    )
    assert stored_order.shipping_price == TaxedMoney(
        net=expected_shipping, gross=expected_shipping
    )
    assert stored_order.shipping_tax_rate == Decimal("0.0")
    assert stored_order.total == TaxedMoney(
        net=expected_subtotal + expected_shipping,
        gross=expected_subtotal + expected_shipping,
    )
    assert stored_order.tax_error is None
    assert stored_order.should_refresh_prices is False


def _base_prices(order: Order) -> tuple[Money, Money, dict[UUID, tuple[Money, int]]]:
    lines = list(order.lines.all())
    unit_prices = {line.pk: (line.base_unit_price, line.quantity) for line in lines}
    return (
        base_calculations.base_order_subtotal(order, lines),
        base_calculations.base_order_shipping(order),
        unit_prices,
    )


@pytest.mark.parametrize(
    ("_case", "prices_entered_with_tax", "charge_taxes"),
    [
        ("net_prices_charge_taxes", False, True),
        ("gross_prices_charge_taxes", True, True),
        ("gross_prices_no_charge_taxes", True, False),
    ],
)
def test_require_address_without_address_sets_base_prices(
    mocked_send_tax_webhook,
    _case,
    prices_entered_with_tax,
    charge_taxes,
    draft_order,
    tax_configuration_tax_app,
    remove_addresses,
    tax_app_with_requirements,
):
    # given
    remove_addresses(draft_order)
    tax_configuration_tax_app.prices_entered_with_tax = prices_entered_with_tax
    tax_configuration_tax_app.charge_taxes = charge_taxes
    tax_configuration_tax_app.save(
        update_fields=["prices_entered_with_tax", "charge_taxes"]
    )
    tax_app_with_requirements(field=ORDER_FIELD, require_address=True)
    expected_subtotal, expected_shipping, expected_unit_prices = _base_prices(
        draft_order
    )

    # when
    _recalculate(draft_order)

    # then
    mocked_send_tax_webhook.assert_not_called()
    _assert_base_prices(
        draft_order, expected_subtotal, expected_shipping, expected_unit_prices
    )


def test_require_lines_with_empty_order_sets_base_prices(
    mocked_send_tax_webhook,
    draft_order,
    tax_configuration_tax_app,
    tax_app_with_requirements,
):
    # given
    draft_order.lines.all().delete()
    tax_app_with_requirements(field=ORDER_FIELD, require_lines=True)
    expected_shipping = base_calculations.base_order_shipping(draft_order)

    # when
    _recalculate(draft_order)

    # then
    mocked_send_tax_webhook.assert_not_called()
    _assert_base_prices(
        draft_order, Money(0, draft_order.currency), expected_shipping, {}
    )


@pytest.mark.parametrize(
    "order_fixture",
    ["draft_order_with_fixed_discount_order", "draft_order_with_voucher"],
)
def test_skipped_calculation_with_order_level_discount_sets_discounted_base_prices(
    mocked_send_tax_webhook,
    order_fixture,
    request,
    tax_configuration_tax_app,
    remove_addresses,
    tax_app_with_requirements,
):
    # given
    order = request.getfixturevalue(order_fixture)
    remove_addresses(order)
    tax_app_with_requirements(field=ORDER_FIELD, require_address=True)
    undiscounted_subtotal, _, _ = _base_prices(order)
    expected_subtotal, expected_shipping = base_calculations.calculate_prices(
        order, list(order.lines.all()), assign_prices=False
    )
    assert expected_subtotal < undiscounted_subtotal

    # when
    _recalculate(order)

    # then
    mocked_send_tax_webhook.assert_not_called()
    _assert_base_prices(order, expected_subtotal, expected_shipping, None)


def test_skipped_calculation_replaces_previously_taxed_prices(
    mocked_send_tax_webhook,
    draft_order,
    tax_configuration_tax_app,
    taxed_tax_data_response_factory,
    remove_addresses,
    tax_app_with_requirements,
):
    # given
    tax_app_with_requirements(field=ORDER_FIELD, require_address=True)
    tax_app_response = taxed_tax_data_response_factory(draft_order.lines.count())
    mocked_send_tax_webhook.return_value = tax_app_response

    _recalculate(draft_order)
    taxed_order = Order.objects.get(pk=draft_order.pk)
    assert taxed_order.shipping_price == TaxedMoney(
        net=Money(tax_app_response["shipping_price_net_amount"], draft_order.currency),
        gross=Money(
            tax_app_response["shipping_price_gross_amount"], draft_order.currency
        ),
    )
    assert mocked_send_tax_webhook.call_count == 1

    remove_addresses(draft_order)
    expected_subtotal, expected_shipping, expected_unit_prices = _base_prices(
        draft_order
    )

    # when
    _recalculate(draft_order)

    # then
    assert mocked_send_tax_webhook.call_count == 1
    _assert_base_prices(
        draft_order, expected_subtotal, expected_shipping, expected_unit_prices
    )


def test_skipped_calculation_clears_previous_tax_error(
    mocked_send_tax_webhook,
    draft_order,
    tax_configuration_tax_app,
    remove_addresses,
    tax_app_with_requirements,
):
    # given
    remove_addresses(draft_order)
    draft_order.tax_error = "Previous tax app error."
    draft_order.save(update_fields=["tax_error"])
    tax_app_with_requirements(field=ORDER_FIELD, require_address=True)
    expected_subtotal, expected_shipping, expected_unit_prices = _base_prices(
        draft_order
    )

    # when
    _recalculate(draft_order)

    # then
    mocked_send_tax_webhook.assert_not_called()
    _assert_base_prices(
        draft_order, expected_subtotal, expected_shipping, expected_unit_prices
    )


@pytest.mark.parametrize(
    ("_case", "keep_shipping_address", "keep_billing_address"),
    [
        ("shipping_only", True, False),
        ("billing_only", False, True),
        ("both", True, True),
    ],
)
def test_require_address_with_address_calls_tax_app(
    mocked_send_tax_webhook,
    _case,
    keep_shipping_address,
    keep_billing_address,
    draft_order,
    tax_configuration_tax_app,
    taxed_tax_data_response_factory,
    tax_app_with_requirements,
):
    # given
    if not keep_shipping_address:
        draft_order.shipping_address = None
    if not keep_billing_address:
        draft_order.billing_address = None
    draft_order.save(update_fields=["shipping_address", "billing_address"])
    tax_app_with_requirements(
        field=ORDER_FIELD, require_lines=True, require_address=True
    )
    lines_count = draft_order.lines.count()
    tax_app_response = taxed_tax_data_response_factory(lines_count)
    mocked_send_tax_webhook.return_value = tax_app_response
    currency = draft_order.currency

    # when
    _recalculate(draft_order)

    # then
    mocked_send_tax_webhook.assert_called_once()
    stored_order = Order.objects.get(pk=draft_order.pk)
    assert stored_order.shipping_price == TaxedMoney(
        net=Money(tax_app_response["shipping_price_net_amount"], currency),
        gross=Money(tax_app_response["shipping_price_gross_amount"], currency),
    )
    stored_lines = list(stored_order.lines.all())
    assert len(stored_lines) == lines_count
    for line, line_response in zip(
        stored_lines, tax_app_response["lines"], strict=True
    ):
        assert line.total_price == TaxedMoney(
            net=Money(line_response["total_net_amount"], currency),
            gross=Money(line_response["total_gross_amount"], currency),
        )
        assert line.tax_rate == line_response["tax_rate"] / 100
    assert stored_order.tax_error is None


def test_event_subscription_calls_tax_app_for_order_without_address(
    mocked_send_tax_webhook,
    draft_order,
    tax_configuration_tax_app,
    taxed_tax_data_response_factory,
    remove_addresses,
    tax_app,
):
    # given
    remove_addresses(draft_order)
    tax_app_response = taxed_tax_data_response_factory(draft_order.lines.count())
    mocked_send_tax_webhook.return_value = tax_app_response

    # when
    _recalculate(draft_order)

    # then
    mocked_send_tax_webhook.assert_called_once()
    stored_order = Order.objects.get(pk=draft_order.pk)
    assert stored_order.shipping_price.gross == Money(
        tax_app_response["shipping_price_gross_amount"], draft_order.currency
    )


def test_legacy_flow_without_tax_app_id_skips_webhook_and_sets_base_prices(
    mocked_send_tax_webhook,
    draft_order,
    tax_configuration_tax_app,
    remove_addresses,
    tax_app_with_requirements,
):
    # given
    remove_addresses(draft_order)
    tax_configuration_tax_app.tax_app_id = None
    tax_configuration_tax_app.save(update_fields=["tax_app_id"])
    tax_app_with_requirements(field=ORDER_FIELD, require_address=True)
    expected_subtotal, expected_shipping, expected_unit_prices = _base_prices(
        draft_order
    )

    # when
    _recalculate(draft_order)

    # then
    mocked_send_tax_webhook.assert_not_called()
    _assert_base_prices(
        draft_order, expected_subtotal, expected_shipping, expected_unit_prices
    )


def test_legacy_flow_calls_only_webhooks_meeting_requirements(
    mocked_send_tax_webhook,
    draft_order,
    tax_configuration_tax_app,
    taxed_tax_data_response_factory,
    remove_addresses,
    tax_app,
    tax_app_with_requirements,
):
    # given
    remove_addresses(draft_order)
    tax_configuration_tax_app.tax_app_id = None
    tax_configuration_tax_app.save(update_fields=["tax_app_id"])
    tax_app_with_requirements(field=ORDER_FIELD, require_address=True)
    plain_webhook = Webhook.objects.create(
        name="plain-tax-webhook",
        app=tax_app,
        target_url="https://tax-app.example.com/plain/",
        subscription_query=(
            "subscription { event { ... on CalculateTaxes { taxBase { currency } } } }"
        ),
    )
    plain_webhook.events.create(event_type=WebhookEventSyncType.ORDER_CALCULATE_TAXES)
    tax_app_response = taxed_tax_data_response_factory(draft_order.lines.count())
    mocked_send_tax_webhook.return_value = tax_app_response

    # when
    _recalculate(draft_order)

    # then
    mocked_send_tax_webhook.assert_called_once()
    delivery = mocked_send_tax_webhook.call_args.args[0]
    assert delivery.webhook == plain_webhook
    stored_order = Order.objects.get(pk=draft_order.pk)
    assert stored_order.shipping_price == TaxedMoney(
        net=Money(tax_app_response["shipping_price_net_amount"], draft_order.currency),
        gross=Money(
            tax_app_response["shipping_price_gross_amount"], draft_order.currency
        ),
    )
