from prices import Money

from ...shipping.interface import ShippingMethodData
from ..delivery_context import ShippingMethodInfo


def test_checkout_info_repr_does_not_expand_lines(checkout_info):
    result = repr(checkout_info)

    assert "CheckoutInfo" in result
    assert "CheckoutLineInfo" not in result
    assert "billing_address=" not in result
    assert "shipping_address=" not in result


def test_checkout_line_info_repr_does_not_expand_product(checkout_lines_info):
    info = checkout_lines_info[0]

    result = repr(info)

    assert "CheckoutLineInfo" in result
    assert "product_type=" not in result
    assert str(info.line.pk) in result


def test_shipping_method_data_repr_does_not_expand_metadata():
    method = ShippingMethodData(
        id="delivery-1",
        price=Money(10, "USD"),
        description="Long description",
        metadata={"note": "Additional details"},
    )

    result = repr(method)

    assert "ShippingMethodData" in result
    assert method.id in result
    assert "Long description" not in result
    assert "Additional details" not in result


def test_shipping_method_info_repr_does_not_expand_related_objects():
    method = ShippingMethodData(id="delivery-2", price=Money(10, "USD"))
    info = ShippingMethodInfo(delivery_method=method, shipping_address=None)

    result = repr(info)

    assert "ShippingMethodInfo" in result
    assert method.id in result
    assert "shipping_address=" not in result
    assert "ShippingMethodData" not in result
