import pytest

from ...checkout.fetch import fetch_checkout_lines
from ...core.exceptions import InsufficientStock
from ..availability import (
    _get_available_quantity,
    check_stock_and_preorder_quantity,
    check_stock_quantity,
    check_stock_quantity_bulk,
    get_available_quantity,
    is_product_in_stock,
)
from ..models import Allocation

COUNTRY_CODE = "US"


def test_check_stock_quantity(variant_with_many_stocks, channel_USD):
    assert (
        check_stock_quantity(
            variant_with_many_stocks,
            COUNTRY_CODE,
            channel_USD.slug,
            7,
            include_shipping_zones=True,
        )
        is None
    )


def test_check_stock_quantity_out_of_stock(variant_with_many_stocks, channel_USD):
    with pytest.raises(InsufficientStock):
        check_stock_quantity(
            variant_with_many_stocks,
            COUNTRY_CODE,
            channel_USD.slug,
            8,
            include_shipping_zones=True,
        )


def test_check_stock_quantity_with_allocations(
    variant_with_many_stocks,
    order_line_with_allocation_in_many_stocks,
    order_line_with_one_allocation,
    channel_USD,
):
    assert (
        check_stock_quantity(
            variant_with_many_stocks,
            COUNTRY_CODE,
            channel_USD.slug,
            3,
            include_shipping_zones=True,
        )
        is None
    )


def test_check_stock_quantity_with_allocations_out_of_stock(
    variant_with_many_stocks, order_line_with_allocation_in_many_stocks, channel_USD
):
    with pytest.raises(InsufficientStock):
        check_stock_quantity(
            variant_with_many_stocks,
            COUNTRY_CODE,
            channel_USD.slug,
            5,
            include_shipping_zones=True,
        )


def test_check_stock_quantity_with_reservations(
    variant_with_many_stocks,
    checkout_line_with_reservation_in_many_stocks,
    checkout_line_with_one_reservation,
    channel_USD,
):
    assert (
        check_stock_quantity(
            variant_with_many_stocks,
            COUNTRY_CODE,
            channel_USD.slug,
            2,
            include_shipping_zones=True,
            check_reservations=True,
        )
        is None
    )


def test_check_stock_quantity_with_reservations_excluding_given_checkout_lines(
    variant_with_many_stocks,
    checkout_line_with_reservation_in_many_stocks,
    checkout_line_with_one_reservation,
    channel_USD,
):
    assert (
        check_stock_quantity(
            variant_with_many_stocks,
            COUNTRY_CODE,
            channel_USD.slug,
            7,
            checkout_lines=[
                checkout_line_with_reservation_in_many_stocks,
                checkout_line_with_one_reservation,
            ],
            include_shipping_zones=True,
            check_reservations=True,
        )
        is None
    )


def test_check_stock_quantity_without_stocks(variant_with_many_stocks, channel_USD):
    variant_with_many_stocks.stocks.all().delete()
    with pytest.raises(InsufficientStock):
        check_stock_quantity(
            variant_with_many_stocks,
            COUNTRY_CODE,
            channel_USD.slug,
            1,
            include_shipping_zones=True,
        )


def test_check_stock_quantity_without_one_stock(variant_with_many_stocks, channel_USD):
    variant_with_many_stocks.stocks.get(quantity=3).delete()
    assert (
        check_stock_quantity(
            variant_with_many_stocks,
            COUNTRY_CODE,
            channel_USD.slug,
            4,
            include_shipping_zones=True,
        )
        is None
    )


def test_get_available_quantity(variant_with_many_stocks, channel_USD):
    available_quantity = get_available_quantity(
        variant_with_many_stocks,
        COUNTRY_CODE,
        channel_USD.slug,
        calculate_stocks_with_shipping_zones=True,
    )
    assert available_quantity == 7


@pytest.mark.parametrize(
    ("_case", "stock_quantities", "requested_quantity", "expected_total_available"),
    [
        ("Different in-stock quantity in both warehouses", (2, 1), 3, 3),
        ("Same in-stock quantity in both warehouses", (2, 2), 3, 4),
    ],
)
def test_get_available_quantity_with_equal_quantities_in_different_stocks(
    _case: str,
    stock_quantities: tuple[int, int],
    requested_quantity: int,
    expected_total_available: int,
    variant_with_many_stocks,
    channel_USD,
):
    """Should count properly when multiple warehouses have variants in stock.

    When warehouse A has 1 quantity in stock, and warehouse B has 1 quantity in stock too,
    then when creating an order or retrieving the available quantity for purchasing
    2 quantities, then it should be flagged as 'in stock' as 2 quantities are in-stock
    even though the stock is spread across 2 warehouses.

    The same should be true when warehouse A has a different in-stock amount compared
    to warehouse B.
    """

    # given
    stocks = list(variant_with_many_stocks.stocks.only("warehouse"))
    assert len(stocks) == 2, "should have 2 stocks"
    assert stocks[0].warehouse != stocks[1].warehouse, (
        "should be using 2 different warehouses"
    )
    for i, quantity in enumerate(stock_quantities):
        stocks[i].quantity = quantity
        stocks[i].save(update_fields=("quantity",))

    # when
    available_quantity = get_available_quantity(
        variant_with_many_stocks,
        COUNTRY_CODE,
        channel_USD.slug,
        calculate_stocks_with_shipping_zones=True,
    )

    # then
    assert available_quantity == expected_total_available
    assert (  # Shouldn't raise `InsufficientStock`
        check_stock_quantity(
            variant_with_many_stocks,
            COUNTRY_CODE,
            channel_USD.slug,
            requested_quantity,
            include_shipping_zones=True,
        )
        is None  # function never returns anything, thus we expect `None`
    )


def test_get_available_quantity_without_allocation(order_line, stock, channel_USD):
    assert not Allocation.objects.filter(order_line=order_line, stock=stock).exists()
    available_quantity = get_available_quantity(
        order_line.variant,
        COUNTRY_CODE,
        channel_USD.slug,
        calculate_stocks_with_shipping_zones=True,
    )
    assert available_quantity == stock.quantity


def test_get_available_quantity_with_allocations(
    variant_with_many_stocks,
    order_line_with_allocation_in_many_stocks,
    order_line_with_one_allocation,
    channel_USD,
):
    available_quantity = get_available_quantity(
        variant_with_many_stocks,
        COUNTRY_CODE,
        channel_USD.slug,
        calculate_stocks_with_shipping_zones=True,
    )
    assert available_quantity == 3


def test_get_available_quantity_with_reservations(
    variant_with_many_stocks,
    checkout_line_with_reservation_in_many_stocks,
    checkout_line_with_one_reservation,
    channel_USD,
):
    available_quantity = get_available_quantity(
        variant_with_many_stocks,
        COUNTRY_CODE,
        channel_USD.slug,
        calculate_stocks_with_shipping_zones=True,
        check_reservations=True,
    )
    assert available_quantity == 2


def test_get_available_quantity_with_allocations_and_reservations(
    variant_with_many_stocks,
    order_line_with_one_allocation,
    checkout_line_with_one_reservation,
    channel_USD,
):
    available_quantity = get_available_quantity(
        variant_with_many_stocks,
        COUNTRY_CODE,
        channel_USD.slug,
        calculate_stocks_with_shipping_zones=True,
        check_reservations=True,
    )
    assert available_quantity == 4


def test_get_available_quantity_with_reservations_excluding_given_checkout_lines(
    variant_with_many_stocks,
    checkout_line_with_reservation_in_many_stocks,
    checkout_line_with_one_reservation,
    channel_USD,
):
    available_quantity = get_available_quantity(
        variant_with_many_stocks,
        COUNTRY_CODE,
        channel_USD.slug,
        checkout_lines=[
            checkout_line_with_reservation_in_many_stocks,
            checkout_line_with_one_reservation,
        ],
        calculate_stocks_with_shipping_zones=True,
        check_reservations=True,
    )
    assert available_quantity == 7


def test_get_available_quantity_without_stocks(variant_with_many_stocks, channel_USD):
    variant_with_many_stocks.stocks.all().delete()
    available_quantity = get_available_quantity(
        variant_with_many_stocks,
        COUNTRY_CODE,
        channel_USD.slug,
        calculate_stocks_with_shipping_zones=True,
    )
    assert available_quantity == 0


def test_check_stock_quantity_bulk(variant_with_many_stocks, channel_USD):
    variant = variant_with_many_stocks
    country_code = "US"
    available_quantity = _get_available_quantity(variant.stocks.all())
    global_quantity_limit = 50

    # test that it doesn't raise error for available quantity
    assert (
        check_stock_quantity_bulk(
            [variant_with_many_stocks],
            country_code,
            [available_quantity],
            channel_USD.slug,
            global_quantity_limit,
            include_shipping_zones=True,
        )
        is None
    )

    # test that it raises an error for exceeded quantity
    with pytest.raises(InsufficientStock):
        check_stock_quantity_bulk(
            [variant_with_many_stocks],
            country_code,
            [available_quantity + 1],
            channel_USD,
            global_quantity_limit,
            include_shipping_zones=True,
        )

    # test that it raises an error if no stocks are found
    variant.stocks.all().delete()
    with pytest.raises(InsufficientStock):
        check_stock_quantity_bulk(
            [variant_with_many_stocks],
            country_code,
            [available_quantity],
            channel_USD.slug,
            global_quantity_limit,
            include_shipping_zones=True,
        )

    # test that it doesn't raise an error if variant.track_inventory is False
    variant.track_inventory = False
    variant.save(update_fields=["track_inventory"])
    check_stock_quantity_bulk(
        [variant],
        country_code,
        [available_quantity],
        channel_USD.slug,
        global_quantity_limit,
        include_shipping_zones=True,
    )


def test_check_stock_quantity_bulk_no_channel_shipping_zones(
    variant_with_many_stocks, channel_USD
):
    # given
    variant = variant_with_many_stocks
    country_code = "US"
    available_quantity = _get_available_quantity(variant.stocks.all())
    global_quantity_limit = 50

    channel_USD.shipping_zones.clear()

    # when / then - with legacy flag, clearing shipping zones makes stock unavailable
    with pytest.raises(InsufficientStock):
        check_stock_quantity_bulk(
            [variant_with_many_stocks],
            country_code,
            [available_quantity],
            channel_USD.slug,
            global_quantity_limit,
            include_shipping_zones=True,
        )


def test_check_stock_quantity_bulk_no_channel_shipping_zones_excluded_from_stock_calculations(
    variant_with_many_stocks, channel_USD
):
    # given
    variant = variant_with_many_stocks
    country_code = "US"
    available_quantity = _get_available_quantity(variant.stocks.all())
    global_quantity_limit = 50

    channel_USD.shipping_zones.clear()

    # when / then - with flag disabled, shipping zones don't affect availability
    assert (
        check_stock_quantity_bulk(
            [variant_with_many_stocks],
            country_code,
            [available_quantity],
            channel_USD.slug,
            global_quantity_limit,
            include_shipping_zones=False,
        )
        is None
    )


def test_check_stock_quantity_bulk_with_reservations(
    variant_with_many_stocks,
    checkout_line_with_reservation_in_many_stocks,
    checkout_line_with_one_reservation,
    channel_USD,
):
    variant = variant_with_many_stocks
    country_code = "US"
    available_quantity = get_available_quantity(
        variant,
        country_code,
        channel_USD.slug,
        calculate_stocks_with_shipping_zones=True,
        check_reservations=True,
    )
    global_quantity_limit = 50

    # test that it doesn't raise error for available quantity
    assert (
        check_stock_quantity_bulk(
            [variant_with_many_stocks],
            country_code,
            [available_quantity],
            channel_USD.slug,
            global_quantity_limit,
            include_shipping_zones=True,
            check_reservations=True,
        )
        is None
    )

    # test that it raises an error for exceeded quantity
    with pytest.raises(InsufficientStock):
        check_stock_quantity_bulk(
            [variant_with_many_stocks],
            country_code,
            [available_quantity + 1],
            channel_USD.slug,
            global_quantity_limit,
            include_shipping_zones=True,
            check_reservations=True,
        )

    # test that it passes if checkout lines are excluded: their reservations are
    # no longer subtracted, while their quantities count towards the total
    checkout_lines, _ = fetch_checkout_lines(
        checkout_line_with_one_reservation.checkout
    )
    assert (
        check_stock_quantity_bulk(
            [variant_with_many_stocks],
            country_code,
            [available_quantity],
            channel_USD.slug,
            global_quantity_limit,
            include_shipping_zones=True,
            existing_lines=checkout_lines,
            check_reservations=True,
        )
        is None
    )


def test_check_stock_quantity_no_shipping_zones_included(
    variant_with_many_stocks, channel_USD
):
    # given
    include_shipping_zones = True
    channel_USD.shipping_zones.clear()

    # when / then - legacy behavior: no shipping zones means no stock
    with pytest.raises(InsufficientStock):
        check_stock_quantity(
            variant_with_many_stocks,
            COUNTRY_CODE,
            channel_USD.slug,
            1,
            include_shipping_zones=include_shipping_zones,
        )


def test_check_stock_quantity_no_shipping_zones_excluded_from_stock_calculations(
    variant_with_many_stocks, channel_USD
):
    # given
    include_shipping_zones = False
    channel_USD.shipping_zones.clear()

    # when / then - flag disabled: shipping zones ignored, stock found
    assert (
        check_stock_quantity(
            variant_with_many_stocks,
            COUNTRY_CODE,
            channel_USD.slug,
            7,
            include_shipping_zones=include_shipping_zones,
        )
        is None
    )


def test_get_available_quantity_no_shipping_zones_included(
    variant_with_many_stocks, channel_USD
):
    # given
    include_shipping_zones = True
    channel_USD.shipping_zones.clear()

    # when
    available_quantity = get_available_quantity(
        variant_with_many_stocks,
        COUNTRY_CODE,
        channel_USD.slug,
        calculate_stocks_with_shipping_zones=include_shipping_zones,
    )

    # then - legacy behavior: no shipping zones means no stock
    assert available_quantity == 0


def test_get_available_quantity_no_shipping_zones_excluded_from_stock_calculations(
    variant_with_many_stocks, channel_USD
):
    # given
    include_shipping_zones = False
    channel_USD.shipping_zones.clear()

    # when
    available_quantity = get_available_quantity(
        variant_with_many_stocks,
        COUNTRY_CODE,
        channel_USD.slug,
        calculate_stocks_with_shipping_zones=include_shipping_zones,
    )

    # then - flag disabled: shipping zones ignored, stock found
    assert available_quantity == 7


def test_check_stock_quantity_country_not_in_zone_include_shipping_zones(
    variant_with_many_stocks, channel_USD, shipping_zone
):
    # given - restrict shipping zone to PL only
    include_shipping_zones = True
    shipping_zone.countries = ["PL"]
    shipping_zone.save(update_fields=["countries"])
    non_matching_country = "DE"

    # when / then - legacy behavior: country not in zone means no stock
    with pytest.raises(InsufficientStock):
        check_stock_quantity(
            variant_with_many_stocks,
            non_matching_country,
            channel_USD.slug,
            1,
            include_shipping_zones=include_shipping_zones,
        )


def test_check_stock_quantity_country_not_in_zone_shipping_zones_excluded_from_stock_calculations(
    variant_with_many_stocks, channel_USD, shipping_zone
):
    # given - restrict shipping zone to PL only
    include_shipping_zones = False
    shipping_zone.countries = ["PL"]
    shipping_zone.save(update_fields=["countries"])
    non_matching_country = "DE"

    # when / then - flag disabled: country/zone ignored, stock found
    assert (
        check_stock_quantity(
            variant_with_many_stocks,
            non_matching_country,
            channel_USD.slug,
            7,
            include_shipping_zones=include_shipping_zones,
        )
        is None
    )


def test_check_stock_and_preorder_quantity_no_shipping_zones_included(
    variant_with_many_stocks, channel_USD
):
    # given
    include_shipping_zones = True
    channel_USD.shipping_zones.clear()

    # when / then - legacy: no shipping zones means no stock
    with pytest.raises(InsufficientStock):
        check_stock_and_preorder_quantity(
            variant_with_many_stocks,
            COUNTRY_CODE,
            channel_USD.slug,
            1,
            include_shipping_zones=include_shipping_zones,
        )


def test_check_stock_and_preorder_quantity_no_shipping_zones_excluded_from_stock_calculations(
    variant_with_many_stocks, channel_USD
):
    # given
    include_shipping_zones = False
    channel_USD.shipping_zones.clear()

    # when / then - flag disabled: shipping zones ignored, stock found
    assert (
        check_stock_and_preorder_quantity(
            variant_with_many_stocks,
            COUNTRY_CODE,
            channel_USD.slug,
            7,
            include_shipping_zones=include_shipping_zones,
        )
        is None
    )


def test_is_product_in_stock_no_shipping_zones_included(
    variant_with_many_stocks, channel_USD
):
    # given
    include_shipping_zones = True
    channel_USD.shipping_zones.clear()
    product = variant_with_many_stocks.product

    # when
    result = is_product_in_stock(
        product,
        COUNTRY_CODE,
        channel_USD.slug,
        calculate_stocks_with_shipping_zones=include_shipping_zones,
    )

    # then - legacy: no shipping zones means not in stock
    assert result is False


def test_is_product_in_stock_no_shipping_zones_excluded_from_stock_calculations(
    variant_with_many_stocks, channel_USD
):
    # given
    include_shipping_zones = False
    channel_USD.shipping_zones.clear()
    product = variant_with_many_stocks.product

    # when
    result = is_product_in_stock(
        product,
        COUNTRY_CODE,
        channel_USD.slug,
        calculate_stocks_with_shipping_zones=include_shipping_zones,
    )

    # then - flag disabled: shipping zones ignored, product in stock
    assert result is True
