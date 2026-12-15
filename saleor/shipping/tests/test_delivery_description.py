import pytest
from prices import Money

from ...checkout.models import Checkout, CheckoutDelivery
from ...tests.utils import dummy_editorjs
from ..interface import ShippingMethodData
from ..utils import (
    convert_checkout_delivery_to_shipping_method_data,
    convert_shipping_method_data_to_checkout_delivery,
)


@pytest.mark.parametrize(
    ("_case", "description"),
    [
        ("rich text", {"blocks": [{"type": "paragraph", "data": {"text": "It's €5"}}]}),
        ("empty object", {}),
        ("absent", None),
    ],
)
def test_shipping_description_round_trip(_case, description):
    # given
    method = ShippingMethodData(id="42", price=Money(3, "USD"), description=description)

    # when
    delivery = convert_shipping_method_data_to_checkout_delivery(method, Checkout())
    field = CheckoutDelivery._meta.get_field("description")
    delivery.description = field.get_prep_value(delivery.description)
    restored = convert_checkout_delivery_to_shipping_method_data(delivery)

    # then
    assert restored.description == description


@pytest.mark.parametrize(
    ("_case", "is_external", "description", "expected"),
    [
        ("legacy cached repr", False, "{'blocks': []}", {"blocks": []}),
        (
            "unreadable legacy text",
            False,
            "{'blocks': [__import__('os')]}",
            "{'blocks': [__import__('os')]}",
        ),
        ("external JSON text", True, '{"blocks": []}', '{"blocks": []}'),
        ("external plain text", True, "Next day", "Next day"),
    ],
)
def test_cached_description_is_read(_case, is_external, description, expected):
    # given
    delivery = CheckoutDelivery(
        is_external=is_external, description=description, price_amount=3, currency="USD"
    )

    # when
    method = convert_checkout_delivery_to_shipping_method_data(delivery)

    # then
    assert method.description == expected


def test_shipping_description_round_trip_through_database(checkout):
    # given
    description = dummy_editorjs("Delivered anywhere in Canada.")
    method = ShippingMethodData(
        id="42", name="Courier", price=Money(3, "USD"), description=description
    )

    # when
    delivery = convert_shipping_method_data_to_checkout_delivery(method, checkout)
    delivery.save()
    delivery.refresh_from_db()
    restored = convert_checkout_delivery_to_shipping_method_data(delivery)

    # then
    assert restored.description == description
