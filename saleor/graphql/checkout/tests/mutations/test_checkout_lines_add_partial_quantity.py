import threading
from unittest.mock import patch

import graphene
import pytest
from django.db import connections

from .....checkout.error_codes import CheckoutErrorCode
from .....checkout.models import CheckoutLine
from .....product.models import ProductChannelListing
from .....tests.utils import prepare_test_db_connections
from .....warehouse.models import Stock
from ....core.utils import to_global_id_or_none
from ....tests.utils import get_graphql_content
from ...mutations import checkout_lines_add

MUTATION_CHECKOUT_LINES_ADD = """
mutation checkoutLinesAdd(
  $id: ID, $lines: [CheckoutLineInput!]!, $allowPartialQuantity: Boolean
) {
  checkoutLinesAdd(
    id: $id, lines: $lines, allowPartialQuantity: $allowPartialQuantity
  ) {
    checkout {
      lines {
        id
        quantity
        variant {
          id
        }
      }
    }
    adjustedLines {
      line {
        id
        quantity
        metadata {
          key
          value
        }
      }
      variant {
        id
      }
      requestedQuantity
      addedQuantity
      availableQuantity
    }
    errors {
      field
      code
      message
      variants
      lines
      availableQuantity
    }
  }
}
"""

MUTATION_CHECKOUT_LINES_UPDATE = """
mutation checkoutLinesUpdate($id: ID, $lines: [CheckoutLineUpdateInput!]!) {
  checkoutLinesUpdate(id: $id, lines: $lines) {
    errors {
      field
      code
      message
      variants
      lines
      availableQuantity
    }
  }
}
"""

MUTATION_CHECKOUT_CREATE = """
mutation checkoutCreate($input: CheckoutCreateInput!) {
  checkoutCreate(input: $input) {
    checkout {
      id
    }
    errors {
      field
      code
      message
      variants
      lines
      availableQuantity
    }
  }
}
"""

QUERY_PAYLOAD_FIELDS = """
query payloadFields($name: String!) {
  __type(name: $name) {
    fields {
      name
    }
  }
}
"""


def _create_line(checkout, variant, quantity):
    return CheckoutLine.objects.create(
        checkout=checkout,
        variant=variant,
        quantity=quantity,
        currency=checkout.currency,
        undiscounted_unit_price_amount=variant.channel_listings.get(
            channel=checkout.channel
        ).price_amount,
    )


@pytest.fixture
def checkout_line(checkout, stock):
    return _create_line(checkout, stock.product_variant, 3)


@pytest.fixture
def stocked_variants(product_variant_list, warehouse):
    variants = product_variant_list[:2]
    Stock.objects.bulk_create(
        [
            Stock(product_variant=variant, warehouse=warehouse, quantity=15)
            for variant in variants
        ]
    )
    return variants


def _add_lines(api_client, checkout, lines, **variables):
    response = api_client.post_graphql(
        MUTATION_CHECKOUT_LINES_ADD,
        {"id": to_global_id_or_none(checkout), "lines": lines, **variables},
    )
    return get_graphql_content(response)["data"]["checkoutLinesAdd"]


def test_insufficient_stock_error_returns_available_quantity(
    user_api_client, checkout, checkout_line, stock
):
    # given
    variant = stock.product_variant
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.pk)
    line_id = graphene.Node.to_global_id("CheckoutLine", checkout_line.pk)
    existing_quantity = checkout_line.quantity

    # when
    data = _add_lines(
        user_api_client,
        checkout,
        [{"variantId": variant_id, "quantity": stock.quantity}],
    )

    # then
    assert data["errors"] == [
        {
            "field": "quantity",
            "code": CheckoutErrorCode.INSUFFICIENT_STOCK.name,
            "message": (
                f"Could not add items {variant}. "
                f"Only {stock.quantity} remaining in stock."
            ),
            "variants": [variant_id],
            "lines": [line_id],
            "availableQuantity": stock.quantity,
        }
    ]
    checkout_line.refresh_from_db(fields=["quantity"])
    assert checkout_line.quantity == existing_quantity


@pytest.mark.parametrize(
    ("_case", "quantity_limit", "expected_available_quantity"),
    [
        ("limit_below_stock", 5, 5),
        ("limit_above_stock", 20, 15),
    ],
)
def test_quantity_limit_error_returns_available_quantity(
    _case,
    quantity_limit,
    expected_available_quantity,
    user_api_client,
    checkout,
    checkout_line,
    stock,
):
    # given
    variant = stock.product_variant
    assert stock.quantity == 15
    variant.quantity_limit_per_customer = quantity_limit
    variant.save(update_fields=["quantity_limit_per_customer"])
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.pk)
    line_id = graphene.Node.to_global_id("CheckoutLine", checkout_line.pk)

    # when
    data = _add_lines(
        user_api_client,
        checkout,
        [{"variantId": variant_id, "quantity": quantity_limit}],
    )

    # then
    assert data["errors"] == [
        {
            "field": "quantity",
            "code": CheckoutErrorCode.QUANTITY_GREATER_THAN_LIMIT.name,
            "message": (
                f"Cannot add more than {quantity_limit} times this item: {variant}."
            ),
            "variants": [variant_id],
            "lines": [line_id],
            "availableQuantity": expected_available_quantity,
        }
    ]


def test_errors_returned_for_every_failing_variant(
    user_api_client, checkout, stocked_variants
):
    # given
    quantity_limit = 5
    for variant in stocked_variants:
        variant.quantity_limit_per_customer = quantity_limit
        variant.save(update_fields=["quantity_limit_per_customer"])
    variant_ids = [
        graphene.Node.to_global_id("ProductVariant", variant.pk)
        for variant in stocked_variants
    ]

    # when
    data = _add_lines(
        user_api_client,
        checkout,
        [
            {"variantId": variant_id, "quantity": quantity_limit + 1}
            for variant_id in variant_ids
        ],
    )

    # then
    assert data["errors"] == [
        {
            "field": "quantity",
            "code": CheckoutErrorCode.QUANTITY_GREATER_THAN_LIMIT.name,
            "message": (
                f"Cannot add more than {quantity_limit} times this item: {variant}."
            ),
            "variants": [variant_id],
            "lines": None,
            "availableQuantity": quantity_limit,
        }
        for variant, variant_id in zip(stocked_variants, variant_ids, strict=True)
    ]
    assert checkout.lines.exists() is False


def test_stock_errors_stay_before_preorder_limit_errors(
    user_api_client, checkout, stock, preorder_variant_channel_threshold
):
    # given
    stock_variant = stock.product_variant
    preorder_variant = preorder_variant_channel_threshold
    quantity_limit = 2
    preorder_variant.quantity_limit_per_customer = quantity_limit
    preorder_variant.save(update_fields=["quantity_limit_per_customer"])
    stock_variant_id = graphene.Node.to_global_id("ProductVariant", stock_variant.pk)
    preorder_variant_id = graphene.Node.to_global_id(
        "ProductVariant", preorder_variant.pk
    )

    # when
    data = _add_lines(
        user_api_client,
        checkout,
        [
            {"variantId": stock_variant_id, "quantity": stock.quantity + 1},
            {"variantId": preorder_variant_id, "quantity": quantity_limit + 1},
        ],
    )

    # then
    assert len(data["errors"]) == 2
    stock_error, limit_error = data["errors"]
    assert stock_error["code"] == CheckoutErrorCode.INSUFFICIENT_STOCK.name
    assert stock_error["message"] == (
        f"Could not add items {stock_variant}. "
        f"Only {stock.quantity} remaining in stock."
    )
    assert stock_error["variants"] == [stock_variant_id]
    assert stock_error["availableQuantity"] == stock.quantity
    assert limit_error["code"] == CheckoutErrorCode.QUANTITY_GREATER_THAN_LIMIT.name
    assert limit_error["message"] == (
        f"Cannot add more than {quantity_limit} times this item: {preorder_variant}."
    )
    assert limit_error["variants"] == [preorder_variant_id]
    assert limit_error["availableQuantity"] == quantity_limit
    assert checkout.lines.exists() is False


def test_error_message_with_percent_in_variant_name(user_api_client, checkout, stock):
    # given
    variant = stock.product_variant
    variant.name = "50% off"
    variant.save(update_fields=["name"])
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.pk)

    # when
    data = _add_lines(
        user_api_client,
        checkout,
        [{"variantId": variant_id, "quantity": stock.quantity + 1}],
    )

    # then
    assert len(data["errors"]) == 1
    assert data["errors"][0]["message"] == (
        f"Could not add items {variant}. Only {stock.quantity} remaining in stock."
    )


@pytest.mark.parametrize(
    ("_case", "flag_variables"),
    [
        ("omitted", {}),
        ("null", {"allowPartialQuantity": None}),
        ("false", {"allowPartialQuantity": False}),
    ],
)
def test_without_partial_quantity_nothing_is_added(
    _case, flag_variables, user_api_client, checkout, stock
):
    # given
    variant_id = graphene.Node.to_global_id("ProductVariant", stock.product_variant.pk)

    # when
    data = _add_lines(
        user_api_client,
        checkout,
        [{"variantId": variant_id, "quantity": stock.quantity + 1}],
        **flag_variables,
    )

    # then
    assert len(data["errors"]) == 1
    assert data["errors"][0]["code"] == CheckoutErrorCode.INSUFFICIENT_STOCK.name
    assert data["errors"][0]["message"] == (
        f"Could not add items {stock.product_variant}. "
        f"Only {stock.quantity} remaining in stock."
    )
    assert data["adjustedLines"] is None
    assert checkout.lines.exists() is False


def test_partial_quantity_adds_available_stock(
    user_api_client, checkout, checkout_line, stock
):
    # given
    variant_id = graphene.Node.to_global_id("ProductVariant", stock.product_variant.pk)
    line_id = graphene.Node.to_global_id("CheckoutLine", checkout_line.pk)
    requested_quantity = stock.quantity
    expected_added_quantity = stock.quantity - checkout_line.quantity

    # when
    data = _add_lines(
        user_api_client,
        checkout,
        [{"variantId": variant_id, "quantity": requested_quantity}],
        allowPartialQuantity=True,
    )

    # then
    assert data["errors"] == []
    assert data["adjustedLines"] == [
        {
            "line": {"id": line_id, "quantity": stock.quantity, "metadata": []},
            "variant": {"id": variant_id},
            "requestedQuantity": requested_quantity,
            "addedQuantity": expected_added_quantity,
            "availableQuantity": stock.quantity,
        }
    ]
    checkout_line.refresh_from_db(fields=["quantity"])
    assert checkout_line.quantity == stock.quantity


def test_partial_quantity_adds_up_to_quantity_limit(
    user_api_client, checkout, checkout_line, stock
):
    # given
    variant = stock.product_variant
    quantity_limit = 5
    variant.quantity_limit_per_customer = quantity_limit
    variant.save(update_fields=["quantity_limit_per_customer"])
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.pk)
    requested_quantity = quantity_limit
    expected_added_quantity = quantity_limit - checkout_line.quantity

    # when
    data = _add_lines(
        user_api_client,
        checkout,
        [{"variantId": variant_id, "quantity": requested_quantity}],
        allowPartialQuantity=True,
    )

    # then
    assert data["errors"] == []
    assert len(data["adjustedLines"]) == 1
    adjustment = data["adjustedLines"][0]
    assert adjustment["requestedQuantity"] == requested_quantity
    assert adjustment["addedQuantity"] == expected_added_quantity
    assert adjustment["availableQuantity"] == quantity_limit
    checkout_line.refresh_from_db(fields=["quantity"])
    assert checkout_line.quantity == quantity_limit


def test_partial_quantity_keeps_existing_line_when_nothing_available(
    user_api_client, checkout, stock
):
    # given
    variant = stock.product_variant
    line = _create_line(checkout, variant, stock.quantity)
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.pk)

    # when
    data = _add_lines(
        user_api_client,
        checkout,
        [{"variantId": variant_id, "quantity": 1}],
        allowPartialQuantity=True,
    )

    # then
    assert data["errors"] == []
    assert data["adjustedLines"] == [
        {
            "line": None,
            "variant": {"id": variant_id},
            "requestedQuantity": 1,
            "addedQuantity": 0,
            "availableQuantity": stock.quantity,
        }
    ]
    line.refresh_from_db(fields=["quantity"])
    assert line.quantity == stock.quantity


def test_partial_quantity_skips_new_line_when_nothing_available(
    user_api_client, checkout, stock
):
    # given
    stock.quantity = 0
    stock.save(update_fields=["quantity"])
    variant_id = graphene.Node.to_global_id("ProductVariant", stock.product_variant.pk)

    # when
    data = _add_lines(
        user_api_client,
        checkout,
        [{"variantId": variant_id, "quantity": 2}],
        allowPartialQuantity=True,
    )

    # then
    assert data["errors"] == []
    assert len(data["adjustedLines"]) == 1
    assert data["adjustedLines"][0]["line"] is None
    assert data["adjustedLines"][0]["addedQuantity"] == 0
    assert checkout.lines.exists() is False


def test_partial_quantity_fills_force_new_lines_in_input_order(
    user_api_client, checkout, stock
):
    # given
    variant_id = graphene.Node.to_global_id("ProductVariant", stock.product_variant.pk)
    first_quantity = 10
    second_quantity = 10
    expected_second_quantity = stock.quantity - first_quantity
    first_metadata = {"key": "entry", "value": "first"}
    second_metadata = {"key": "entry", "value": "second"}

    # when
    data = _add_lines(
        user_api_client,
        checkout,
        [
            {
                "variantId": variant_id,
                "quantity": first_quantity,
                "forceNewLine": True,
                "metadata": [first_metadata],
            },
            {
                "variantId": variant_id,
                "quantity": second_quantity,
                "forceNewLine": True,
                "metadata": [second_metadata],
            },
        ],
        allowPartialQuantity=True,
    )

    # then
    assert data["errors"] == []
    assert len(data["adjustedLines"]) == 1
    adjustment = data["adjustedLines"][0]
    assert adjustment["line"]["metadata"] == [second_metadata]
    assert adjustment["line"]["quantity"] == expected_second_quantity
    assert adjustment["requestedQuantity"] == second_quantity
    assert adjustment["addedQuantity"] == expected_second_quantity
    quantities_by_entry = {
        line.metadata["entry"]: line.quantity for line in checkout.lines.all()
    }
    assert quantities_by_entry == {
        first_metadata["value"]: first_quantity,
        second_metadata["value"]: expected_second_quantity,
    }


def test_partial_quantity_clamps_preorder_threshold(
    user_api_client, checkout, preorder_variant_channel_threshold
):
    # given
    variant = preorder_variant_channel_threshold
    threshold = variant.channel_listings.get(
        channel=checkout.channel
    ).preorder_quantity_threshold
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.pk)

    # when
    data = _add_lines(
        user_api_client,
        checkout,
        [{"variantId": variant_id, "quantity": threshold + 2}],
        allowPartialQuantity=True,
    )

    # then
    assert data["errors"] == []
    assert len(data["adjustedLines"]) == 1
    assert data["adjustedLines"][0]["addedQuantity"] == threshold
    assert data["adjustedLines"][0]["availableQuantity"] == threshold
    assert checkout.lines.get().quantity == threshold


@pytest.mark.parametrize(
    ("_case", "stock_quantity"),
    [
        ("reduced_to_some", 15),
        ("reduced_to_zero", 0),
    ],
)
def test_partial_quantity_does_not_skip_other_errors(
    _case, stock_quantity, user_api_client, checkout, stock
):
    # given
    stock.quantity = stock_quantity
    stock.save(update_fields=["quantity"])
    variant = stock.product_variant
    ProductChannelListing.objects.filter(
        product=variant.product, channel=checkout.channel
    ).update(is_published=False)
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.pk)

    # when
    data = _add_lines(
        user_api_client,
        checkout,
        [{"variantId": variant_id, "quantity": stock_quantity + 1}],
        allowPartialQuantity=True,
    )

    # then
    assert len(data["errors"]) == 1
    assert data["errors"][0]["code"] == CheckoutErrorCode.PRODUCT_NOT_PUBLISHED.name
    assert data["errors"][0]["message"] == "Cannot add lines for unpublished variants."
    assert data["adjustedLines"] is None
    assert checkout.lines.exists() is False


def test_stock_error_when_preorder_variant_is_not_listed_in_channel(
    user_api_client, checkout, stock, preorder_variant_channel_threshold
):
    # given
    preorder_variant = preorder_variant_channel_threshold
    preorder_variant.channel_listings.all().delete()
    stock_variant_id = graphene.Node.to_global_id(
        "ProductVariant", stock.product_variant.pk
    )
    preorder_variant_id = graphene.Node.to_global_id(
        "ProductVariant", preorder_variant.pk
    )

    # when
    data = _add_lines(
        user_api_client,
        checkout,
        [
            {"variantId": stock_variant_id, "quantity": stock.quantity + 1},
            {"variantId": preorder_variant_id, "quantity": 1},
        ],
    )

    # then
    assert len(data["errors"]) == 1
    assert data["errors"][0]["code"] == CheckoutErrorCode.INSUFFICIENT_STOCK.name
    assert data["errors"][0]["variants"] == [stock_variant_id]
    assert checkout.lines.exists() is False


def test_checkout_create_error_returns_available_quantity(
    api_client, channel_USD, stock
):
    # given
    variant_id = graphene.Node.to_global_id("ProductVariant", stock.product_variant.pk)

    # when
    response = api_client.post_graphql(
        MUTATION_CHECKOUT_CREATE,
        {
            "input": {
                "channel": channel_USD.slug,
                "lines": [{"variantId": variant_id, "quantity": stock.quantity + 1}],
            }
        },
    )

    # then
    data = get_graphql_content(response)["data"]["checkoutCreate"]
    assert data["errors"] == [
        {
            "field": "quantity",
            "code": CheckoutErrorCode.INSUFFICIENT_STOCK.name,
            "message": (
                f"Could not add items {stock.product_variant}. "
                f"Only {stock.quantity} remaining in stock."
            ),
            "variants": [variant_id],
            "lines": None,
            "availableQuantity": stock.quantity,
        }
    ]
    assert data["checkout"] is None


def test_lines_update_error_returns_available_quantity(
    user_api_client, checkout, checkout_line, stock
):
    # given
    variant = stock.product_variant
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.pk)
    line_id = graphene.Node.to_global_id("CheckoutLine", checkout_line.pk)

    # when
    response = user_api_client.post_graphql(
        MUTATION_CHECKOUT_LINES_UPDATE,
        {
            "id": to_global_id_or_none(checkout),
            "lines": [{"lineId": line_id, "quantity": stock.quantity + 1}],
        },
    )

    # then
    errors = get_graphql_content(response)["data"]["checkoutLinesUpdate"]["errors"]
    assert len(errors) == 1
    assert errors[0]["code"] == CheckoutErrorCode.INSUFFICIENT_STOCK.name
    assert errors[0]["message"] == (
        f"Could not add items {variant}. Only {stock.quantity} remaining in stock."
    )
    assert errors[0]["variants"] == [variant_id]
    assert errors[0]["lines"] == [line_id]
    assert errors[0]["availableQuantity"] == stock.quantity


@pytest.mark.parametrize(
    ("_case", "payload_name", "has_adjusted_lines"),
    [
        ("lines_add", "CheckoutLinesAdd", True),
        ("lines_update", "CheckoutLinesUpdate", False),
    ],
)
def test_adjusted_lines_only_in_lines_add_payload(
    _case, payload_name, has_adjusted_lines, api_client
):
    # when
    response = api_client.post_graphql(QUERY_PAYLOAD_FIELDS, {"name": payload_name})

    # then
    fields = get_graphql_content(response)["data"]["__type"]["fields"]
    assert ("adjustedLines" in {field["name"] for field in fields}) is (
        has_adjusted_lines
    )


def test_partial_quantity_returns_no_adjustments_when_everything_fits(
    user_api_client, checkout, stock
):
    # given
    variant_id = graphene.Node.to_global_id("ProductVariant", stock.product_variant.pk)
    requested_quantity = stock.quantity

    # when
    data = _add_lines(
        user_api_client,
        checkout,
        [{"variantId": variant_id, "quantity": requested_quantity}],
        allowPartialQuantity=True,
    )

    # then
    assert data["errors"] == []
    assert data["adjustedLines"] == []
    assert checkout.lines.get().quantity == requested_quantity


@pytest.fixture
def checkout_with_variant_in_two_lines(checkout, stock):
    variant = stock.product_variant
    _create_line(checkout, variant, 5)
    _create_line(checkout, variant, 5)
    return checkout


def test_partial_quantity_counts_every_line_of_variant(
    user_api_client, checkout_with_variant_in_two_lines, stock
):
    # given
    checkout = checkout_with_variant_in_two_lines
    existing_quantity = sum(line.quantity for line in checkout.lines.all())
    variant_id = graphene.Node.to_global_id("ProductVariant", stock.product_variant.pk)
    requested_quantity = 8
    expected_added_quantity = stock.quantity - existing_quantity

    # when
    data = _add_lines(
        user_api_client,
        checkout,
        [{"variantId": variant_id, "quantity": requested_quantity}],
        allowPartialQuantity=True,
    )

    # then
    assert data["errors"] == []
    assert len(data["adjustedLines"]) == 1
    adjustment = data["adjustedLines"][0]
    assert adjustment["requestedQuantity"] == requested_quantity
    assert adjustment["addedQuantity"] == expected_added_quantity
    assert adjustment["availableQuantity"] == stock.quantity
    assert sum(line.quantity for line in checkout.lines.all()) == stock.quantity


def test_insufficient_stock_counts_every_line_of_variant(
    user_api_client, checkout_with_variant_in_two_lines, stock
):
    # given
    checkout = checkout_with_variant_in_two_lines
    lines = list(checkout.lines.all())
    existing_quantities = {line.pk: line.quantity for line in lines}
    variant = stock.product_variant
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.pk)

    # when
    data = _add_lines(
        user_api_client, checkout, [{"variantId": variant_id, "quantity": 8}]
    )

    # then
    assert len(data["errors"]) == 1
    error = data["errors"][0]
    assert error["code"] == CheckoutErrorCode.INSUFFICIENT_STOCK.name
    assert error["message"] == (
        f"Could not add items {variant}. Only {stock.quantity} remaining in stock."
    )
    assert error["variants"] == [variant_id]
    assert sorted(error["lines"]) == sorted(
        graphene.Node.to_global_id("CheckoutLine", line.pk) for line in lines
    )
    assert error["availableQuantity"] == stock.quantity
    assert {
        line.pk: line.quantity for line in checkout.lines.all()
    } == existing_quantities


@patch("saleor.graphql.checkout.mutations.checkout_lines_add.call_checkout_info_event")
def test_partial_quantity_without_changes_does_not_update_checkout(
    mocked_call_checkout_info_event, user_api_client, checkout, stock
):
    # given
    stock.quantity = 0
    stock.save(update_fields=["quantity"])
    checkout.refresh_from_db(fields=["last_change", "delivery_methods_stale_at"])
    last_change = checkout.last_change
    delivery_methods_stale_at = checkout.delivery_methods_stale_at
    variant_id = graphene.Node.to_global_id("ProductVariant", stock.product_variant.pk)

    # when
    data = _add_lines(
        user_api_client,
        checkout,
        [{"variantId": variant_id, "quantity": 2}],
        allowPartialQuantity=True,
    )

    # then
    assert data["errors"] == []
    assert data["adjustedLines"][0]["addedQuantity"] == 0
    mocked_call_checkout_info_event.assert_not_called()
    checkout.refresh_from_db(fields=["last_change", "delivery_methods_stale_at"])
    assert checkout.last_change == last_change
    assert checkout.delivery_methods_stale_at == delivery_methods_stale_at


@patch("saleor.graphql.checkout.mutations.checkout_lines_add.call_checkout_info_event")
def test_partial_quantity_without_added_quantity_updates_line_price(
    mocked_call_checkout_info_event,
    app_api_client,
    permission_handle_checkouts,
    checkout,
    stock,
):
    # given
    variant = stock.product_variant
    line = _create_line(checkout, variant, stock.quantity)
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.pk)
    price = 13

    # when
    response = app_api_client.post_graphql(
        MUTATION_CHECKOUT_LINES_ADD,
        {
            "id": to_global_id_or_none(checkout),
            "lines": [{"variantId": variant_id, "quantity": 1, "price": price}],
            "allowPartialQuantity": True,
        },
        permissions=[permission_handle_checkouts],
    )

    # then
    data = get_graphql_content(response)["data"]["checkoutLinesAdd"]
    assert data["errors"] == []
    assert data["adjustedLines"][0]["addedQuantity"] == 0
    line.refresh_from_db(fields=["quantity", "price_override"])
    assert line.quantity == stock.quantity
    assert line.price_override == price
    mocked_call_checkout_info_event.assert_called_once()


@pytest.mark.parametrize(
    "variant_fixture",
    ["preorder_variant_channel_threshold", "preorder_variant_global_threshold"],
)
def test_partial_quantity_counts_existing_line_against_preorder_threshold(
    variant_fixture, request, user_api_client, checkout
):
    # given
    variant = request.getfixturevalue(variant_fixture)
    threshold = 10
    existing_quantity = 6
    line = _create_line(checkout, variant, existing_quantity)
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.pk)
    requested_quantity = 8

    # when
    data = _add_lines(
        user_api_client,
        checkout,
        [{"variantId": variant_id, "quantity": requested_quantity}],
        allowPartialQuantity=True,
    )

    # then
    assert data["errors"] == []
    assert data["adjustedLines"] == [
        {
            "line": {
                "id": to_global_id_or_none(line),
                "quantity": threshold,
                "metadata": [],
            },
            "variant": {"id": variant_id},
            "requestedQuantity": requested_quantity,
            "addedQuantity": threshold - existing_quantity,
            "availableQuantity": threshold,
        }
    ]
    line.refresh_from_db(fields=["quantity"])
    assert line.quantity == threshold


@pytest.mark.parametrize("allow_partial_quantity", [True, False])
def test_negative_quantity_is_rejected_before_grouping(
    allow_partial_quantity, user_api_client, checkout, stock
):
    # given
    variant_id = graphene.Node.to_global_id("ProductVariant", stock.product_variant.pk)

    # when
    data = _add_lines(
        user_api_client,
        checkout,
        [
            {"variantId": variant_id, "quantity": 3},
            {"variantId": variant_id, "quantity": -2, "forceNewLine": True},
        ],
        allowPartialQuantity=allow_partial_quantity,
    )

    # then
    assert len(data["errors"]) == 1
    error = data["errors"][0]
    assert error["code"] == CheckoutErrorCode.ZERO_QUANTITY.name
    assert error["field"] == "quantity"
    assert error["message"] == "The quantity should be higher than zero."
    assert checkout.lines.exists() is False


@pytest.mark.django_db(transaction=True)
def test_concurrent_partial_adds_do_not_exceed_quantity_limit(
    user_api_client, site_settings, checkout, stock
):
    # given
    quantity_limit = 5
    site_settings.limit_quantity_per_checkout = quantity_limit
    site_settings.save(update_fields=["limit_quantity_per_checkout"])
    variant = stock.product_variant
    line = _create_line(checkout, variant, quantity_limit - 1)
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.pk)
    lines = [{"variantId": variant_id, "quantity": 2}]

    first_clamped = threading.Event()
    release_first = threading.Event()
    clamp = checkout_lines_add.clamp_lines_data_to_available_quantity

    def clamp_and_pause_first_request(*args, **kwargs):
        result = clamp(*args, **kwargs)
        if threading.current_thread().name == "first":
            first_clamped.set()
            release_first.wait(timeout=10)
        return result

    added_quantities = {}

    def add(name):
        # Connections are per thread, so each request gets its own.
        prepare_test_db_connections()
        try:
            data = _add_lines(
                user_api_client, checkout, lines, allowPartialQuantity=True
            )
            added_quantities[name] = data["adjustedLines"][0]["addedQuantity"]
        finally:
            connections.close_all()

    first = threading.Thread(target=add, args=("first",), name="first")
    second = threading.Thread(target=add, args=("second",), name="second")

    # when
    with patch.object(
        checkout_lines_add,
        "clamp_lines_data_to_available_quantity",
        clamp_and_pause_first_request,
    ):
        first.start()
        assert first_clamped.wait(timeout=10) is True
        second.start()
        # The second request either finishes now or waits for the checkout lock.
        second.join(timeout=1)
        release_first.set()
        first.join(timeout=10)
        second.join(timeout=10)

    # then
    assert sorted(added_quantities.values()) == [0, 1]
    line.refresh_from_db(fields=["quantity"])
    assert line.quantity == quantity_limit
