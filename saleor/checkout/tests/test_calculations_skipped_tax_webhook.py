"""Checkout prices when the tax app opts out via `requireLines` / `requireAddress`."""

from decimal import Decimal

import pytest
from django.conf import settings
from django.utils import timezone
from freezegun import freeze_time
from prices import Money, TaxedMoney

from ...core.prices import quantize_price
from ...plugins.manager import get_plugins_manager
from ...webhook.event_types import WebhookEventSyncType
from ...webhook.models import Webhook
from .. import base_calculations
from ..calculations import fetch_checkout_data
from ..fetch import fetch_checkout_info, fetch_checkout_lines
from ..models import Checkout


def _recalculate(checkout: Checkout):
    manager = get_plugins_manager(allow_replica=False)
    lines, _ = fetch_checkout_lines(checkout)
    checkout_info = fetch_checkout_info(checkout, lines, manager)
    fetch_checkout_data(
        checkout_info=checkout_info,
        manager=manager,
        lines=lines,
        requestor=None,
        force_update=True,
    ).get()
    return checkout_info, lines


def _assert_base_prices(checkout: Checkout, checkout_info, lines):
    """Assert stored prices are untaxed base prices and no tax error is set."""
    currency = checkout.currency
    stored_checkout = Checkout.objects.get(pk=checkout.pk)
    stored_lines = {line.pk: line for line in stored_checkout.lines.all()}

    subtotal = Money(0, currency)
    for line_info in lines:
        expected = quantize_price(
            base_calculations.get_line_total_price_with_propagated_checkout_discount(
                checkout_info, lines, line_info
            ),
            currency,
        )
        stored_line = stored_lines[line_info.line.pk]
        assert stored_line.total_price == TaxedMoney(net=expected, gross=expected)
        assert stored_line.tax_rate == Decimal("0.0")
        subtotal += expected

    shipping = quantize_price(
        base_calculations.base_checkout_delivery_price(checkout_info, lines), currency
    )
    assert stored_checkout.shipping_price == TaxedMoney(net=shipping, gross=shipping)
    assert stored_checkout.shipping_tax_rate == Decimal("0.0")
    assert stored_checkout.subtotal == TaxedMoney(net=subtotal, gross=subtotal)
    assert stored_checkout.total == TaxedMoney(
        net=subtotal + shipping, gross=subtotal + shipping
    )
    assert stored_checkout.tax_error is None
    assert stored_checkout.price_expiration == (
        timezone.now() + settings.CHECKOUT_PRICES_TTL
    )


@freeze_time("2020-12-12 12:00:00")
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
    checkout_with_items_and_shipping,
    tax_configuration_tax_app,
    remove_addresses,
    tax_app_with_requirements,
):
    # given
    checkout = checkout_with_items_and_shipping
    remove_addresses(checkout)
    tax_configuration_tax_app.prices_entered_with_tax = prices_entered_with_tax
    tax_configuration_tax_app.charge_taxes = charge_taxes
    tax_configuration_tax_app.save(
        update_fields=["prices_entered_with_tax", "charge_taxes"]
    )
    tax_app_with_requirements(require_address=True)

    # when
    checkout_info, lines = _recalculate(checkout)

    # then
    mocked_send_tax_webhook.assert_not_called()
    _assert_base_prices(checkout, checkout_info, lines)


@freeze_time("2020-12-12 12:00:00")
def test_require_lines_with_empty_checkout_sets_base_prices(
    mocked_send_tax_webhook,
    checkout_with_items_and_shipping,
    tax_configuration_tax_app,
    tax_app_with_requirements,
):
    # given
    checkout = checkout_with_items_and_shipping
    checkout.lines.all().delete()
    tax_app_with_requirements(require_lines=True)

    # when
    checkout_info, lines = _recalculate(checkout)

    # then
    assert lines == []
    mocked_send_tax_webhook.assert_not_called()
    _assert_base_prices(checkout, checkout_info, lines)
    stored_checkout = Checkout.objects.get(pk=checkout.pk)
    assert stored_checkout.subtotal == TaxedMoney(
        net=Money(0, checkout.currency), gross=Money(0, checkout.currency)
    )


@freeze_time("2020-12-12 12:00:00")
def test_require_both_with_empty_checkout_without_address_sets_base_prices(
    mocked_send_tax_webhook,
    checkout,
    tax_configuration_tax_app,
    tax_app_with_requirements,
):
    # given
    assert checkout.lines.exists() is False
    assert checkout.shipping_address_id is None
    assert checkout.billing_address_id is None
    tax_app_with_requirements(require_lines=True, require_address=True)

    # when
    checkout_info, lines = _recalculate(checkout)

    # then
    mocked_send_tax_webhook.assert_not_called()
    _assert_base_prices(checkout, checkout_info, lines)


@freeze_time("2020-12-12 12:00:00")
def test_require_lines_from_variable_default_with_empty_checkout_sets_base_prices(
    mocked_send_tax_webhook,
    checkout_with_items_and_shipping,
    tax_configuration_tax_app,
    tax_app_with_requirements,
):
    # given
    checkout = checkout_with_items_and_shipping
    checkout.lines.all().delete()
    webhook = tax_app_with_requirements()
    webhook.subscription_query = (
        "subscription CalculateTaxes($need: Boolean = true) "
        "{ checkoutCalculateTaxes(requireLines: $need) { taxBase { currency } } }"
    )
    webhook.save(update_fields=["subscription_query"])

    # when
    checkout_info, lines = _recalculate(checkout)

    # then
    mocked_send_tax_webhook.assert_not_called()
    _assert_base_prices(checkout, checkout_info, lines)


@freeze_time("2020-12-12 12:00:00")
@pytest.mark.parametrize(
    "checkout_fixture",
    ["checkout_with_item_and_voucher", "checkout_with_item_and_order_discount"],
)
def test_skipped_calculation_with_order_level_discount_sets_discounted_base_prices(
    mocked_send_tax_webhook,
    checkout_fixture,
    request,
    tax_configuration_tax_app,
    remove_addresses,
    tax_app_with_requirements,
):
    # given
    checkout = request.getfixturevalue(checkout_fixture)
    remove_addresses(checkout)
    expected_discount = checkout.discount
    assert expected_discount != Money(0, checkout.currency)
    tax_app_with_requirements(require_address=True)

    # when
    checkout_info, lines = _recalculate(checkout)

    # then
    mocked_send_tax_webhook.assert_not_called()
    _assert_base_prices(checkout, checkout_info, lines)
    stored_checkout = Checkout.objects.get(pk=checkout.pk)
    undiscounted_subtotal = sum(
        (
            base_calculations.calculate_base_line_total_price(line_info)
            for line_info in lines
        ),
        Money(0, checkout.currency),
    )
    assert stored_checkout.discount == expected_discount
    assert stored_checkout.subtotal == TaxedMoney(
        net=undiscounted_subtotal - expected_discount,
        gross=undiscounted_subtotal - expected_discount,
    )


@freeze_time("2020-12-12 12:00:00")
def test_skipped_calculation_replaces_previously_taxed_prices(
    mocked_send_tax_webhook,
    checkout_with_items_and_shipping,
    tax_configuration_tax_app,
    taxed_tax_data_response_factory,
    remove_addresses,
    tax_app_with_requirements,
):
    # given
    checkout = checkout_with_items_and_shipping
    tax_app_with_requirements(require_address=True)
    lines_count = checkout.lines.count()
    tax_app_response = taxed_tax_data_response_factory(lines_count)
    mocked_send_tax_webhook.return_value = tax_app_response

    _recalculate(checkout)
    taxed_checkout = Checkout.objects.get(pk=checkout.pk)
    assert taxed_checkout.shipping_price == TaxedMoney(
        net=Money(tax_app_response["shipping_price_net_amount"], checkout.currency),
        gross=Money(tax_app_response["shipping_price_gross_amount"], checkout.currency),
    )
    assert mocked_send_tax_webhook.call_count == 1

    remove_addresses(checkout)

    # when
    checkout_info, lines = _recalculate(checkout)

    # then
    assert mocked_send_tax_webhook.call_count == 1
    _assert_base_prices(checkout, checkout_info, lines)


@freeze_time("2020-12-12 12:00:00")
def test_skipped_calculation_clears_previous_tax_error(
    mocked_send_tax_webhook,
    checkout_with_items_and_shipping,
    tax_configuration_tax_app,
    remove_addresses,
    tax_app_with_requirements,
):
    # given
    checkout = checkout_with_items_and_shipping
    remove_addresses(checkout)
    checkout.tax_error = "Previous tax app error."
    checkout.save(update_fields=["tax_error"])
    tax_app_with_requirements(require_address=True)

    # when
    checkout_info, lines = _recalculate(checkout)

    # then
    mocked_send_tax_webhook.assert_not_called()
    _assert_base_prices(checkout, checkout_info, lines)


@freeze_time("2020-12-12 12:00:00")
@pytest.mark.parametrize(
    ("_case", "shipping_address_fixture", "billing_address_fixture"),
    [
        ("shipping_only", "address", None),
        ("billing_only", None, "address"),
        ("both", "address", "address_usa"),
    ],
)
def test_require_address_with_address_calls_tax_app(
    mocked_send_tax_webhook,
    _case,
    shipping_address_fixture,
    billing_address_fixture,
    request,
    checkout_with_items_and_shipping,
    tax_configuration_tax_app,
    taxed_tax_data_response_factory,
    tax_app_with_requirements,
):
    # given
    checkout = checkout_with_items_and_shipping
    checkout.shipping_address = (
        request.getfixturevalue(shipping_address_fixture)
        if shipping_address_fixture
        else None
    )
    checkout.billing_address = (
        request.getfixturevalue(billing_address_fixture)
        if billing_address_fixture
        else None
    )
    checkout.save(update_fields=["shipping_address", "billing_address"])
    tax_app_with_requirements(require_lines=True, require_address=True)
    lines_count = checkout.lines.count()
    tax_app_response = taxed_tax_data_response_factory(lines_count)
    mocked_send_tax_webhook.return_value = tax_app_response

    # when
    _recalculate(checkout)

    # then
    mocked_send_tax_webhook.assert_called_once()
    stored_checkout = Checkout.objects.get(pk=checkout.pk)
    currency = checkout.currency
    assert stored_checkout.shipping_price == TaxedMoney(
        net=Money(tax_app_response["shipping_price_net_amount"], currency),
        gross=Money(tax_app_response["shipping_price_gross_amount"], currency),
    )
    stored_lines = list(stored_checkout.lines.all())
    assert len(stored_lines) == lines_count
    for line, line_response in zip(
        stored_lines, tax_app_response["lines"], strict=True
    ):
        assert line.total_price == TaxedMoney(
            net=Money(line_response["total_net_amount"], currency),
            gross=Money(line_response["total_gross_amount"], currency),
        )
        assert line.tax_rate == line_response["tax_rate"] / 100
    assert stored_checkout.tax_error is None


@freeze_time("2020-12-12 12:00:00")
@pytest.mark.parametrize(
    ("_case", "require_lines", "require_address"),
    [
        ("omitted", None, None),
        ("explicit_false", False, False),
    ],
)
def test_requirements_not_set_calls_tax_app_without_address(
    mocked_send_tax_webhook,
    _case,
    require_lines,
    require_address,
    checkout_with_items_and_shipping,
    tax_configuration_tax_app,
    taxed_tax_data_response_factory,
    remove_addresses,
    tax_app_with_requirements,
):
    # given
    checkout = checkout_with_items_and_shipping
    remove_addresses(checkout)
    tax_app_with_requirements(
        require_lines=require_lines, require_address=require_address
    )
    lines_count = checkout.lines.count()
    tax_app_response = taxed_tax_data_response_factory(lines_count)
    mocked_send_tax_webhook.return_value = tax_app_response

    # when
    _recalculate(checkout)

    # then
    mocked_send_tax_webhook.assert_called_once()
    stored_checkout = Checkout.objects.get(pk=checkout.pk)
    currency = checkout.currency
    assert stored_checkout.shipping_price == TaxedMoney(
        net=Money(tax_app_response["shipping_price_net_amount"], currency),
        gross=Money(tax_app_response["shipping_price_gross_amount"], currency),
    )
    assert stored_checkout.tax_error is None


@freeze_time("2020-12-12 12:00:00")
def test_event_subscription_calls_tax_app_for_empty_checkout(
    mocked_send_tax_webhook,
    checkout,
    tax_configuration_tax_app,
    taxed_tax_data_response_factory,
    tax_app,
):
    # given
    assert checkout.lines.exists() is False
    tax_app_response = taxed_tax_data_response_factory(0)
    mocked_send_tax_webhook.return_value = tax_app_response

    # when
    _recalculate(checkout)

    # then
    mocked_send_tax_webhook.assert_called_once()


@freeze_time("2020-12-12 12:00:00")
def test_legacy_flow_without_tax_app_id_skips_webhook_and_sets_base_prices(
    mocked_send_tax_webhook,
    checkout_with_items_and_shipping,
    tax_configuration_tax_app,
    remove_addresses,
    tax_app_with_requirements,
):
    # given
    checkout = checkout_with_items_and_shipping
    remove_addresses(checkout)
    tax_configuration_tax_app.tax_app_id = None
    tax_configuration_tax_app.save(update_fields=["tax_app_id"])
    tax_app_with_requirements(require_address=True)

    # when
    checkout_info, lines = _recalculate(checkout)

    # then
    mocked_send_tax_webhook.assert_not_called()
    _assert_base_prices(checkout, checkout_info, lines)


@freeze_time("2020-12-12 12:00:00")
def test_legacy_flow_calls_only_webhooks_meeting_requirements(
    mocked_send_tax_webhook,
    checkout_with_items_and_shipping,
    tax_configuration_tax_app,
    taxed_tax_data_response_factory,
    remove_addresses,
    tax_app,
    tax_app_with_requirements,
):
    # given
    checkout = checkout_with_items_and_shipping
    remove_addresses(checkout)
    tax_configuration_tax_app.tax_app_id = None
    tax_configuration_tax_app.save(update_fields=["tax_app_id"])
    tax_app_with_requirements(require_address=True)
    plain_webhook = Webhook.objects.create(
        name="plain-tax-webhook",
        app=tax_app,
        target_url="https://tax-app.example.com/plain/",
        subscription_query=(
            "subscription { event { ... on CalculateTaxes { taxBase { currency } } } }"
        ),
    )
    plain_webhook.events.create(
        event_type=WebhookEventSyncType.CHECKOUT_CALCULATE_TAXES
    )
    lines_count = checkout.lines.count()
    tax_app_response = taxed_tax_data_response_factory(lines_count)
    mocked_send_tax_webhook.return_value = tax_app_response

    # when
    _recalculate(checkout)

    # then
    mocked_send_tax_webhook.assert_called_once()
    delivery = mocked_send_tax_webhook.call_args.args[0]
    assert delivery.webhook == plain_webhook
    stored_checkout = Checkout.objects.get(pk=checkout.pk)
    assert stored_checkout.shipping_price == TaxedMoney(
        net=Money(tax_app_response["shipping_price_net_amount"], checkout.currency),
        gross=Money(tax_app_response["shipping_price_gross_amount"], checkout.currency),
    )
