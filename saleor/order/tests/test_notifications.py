from decimal import Decimal
from functools import partial
from unittest import mock

import graphene
import pytest
from django.core.files import File
from measurement.measures import Weight
from prices import Money, fixed_discount

from ...attribute.tests.model_helpers import (
    get_product_attribute_values,
    get_product_attributes,
)
from ...core.notify import NotifyEventType
from ...core.prices import quantize_price
from ...core.tests.utils import get_site_context_payload
from ...core.utils import get_domain
from ...discount import DiscountValueType
from ...graphql.core.utils import to_global_id_or_none
from ...graphql.order.utils import OrderLineData
from ...order import notifications
from ...order.fetch import fetch_order_info
from ...payment.model_helpers import get_subtotal
from ...plugins.manager import get_plugins_manager
from ...thumbnail import THUMBNAIL_SIZES
from ...thumbnail.models import Thumbnail
from ..notifications import (
    get_address_payload,
    get_attribute_data_from_order_lines,
    get_custom_order_payload,
    get_default_fulfillment_line_payload,
    get_default_fulfillment_payload,
    get_default_images_payload,
    get_default_order_payload,
    get_order_line_payload,
)
from ..utils import add_variant_to_order


def test_get_custom_order_payload(order, site_settings):
    expected_payload = get_custom_order_payload(order)
    assert expected_payload == {
        "order": {
            "id": to_global_id_or_none(order),
            "number": order.number,
            "private_metadata": {},
            "metadata": order.metadata,
            "status": "unfulfilled",
            "language_code": "en",
            "currency": "USD",
            "token": expected_payload["order"]["token"],
            "total_net_amount": 0,
            "undiscounted_total_net_amount": 0,
            "total_gross_amount": 0,
            "undiscounted_total_gross_amount": 0,
            "display_gross_prices": True,
            "channel_slug": "main",
            "created": expected_payload["order"]["created"],
            "shipping_price_net_amount": 0,
            "shipping_price_gross_amount": 0,
            "order_details_url": "",
            "email": "test@example.com",
            "subtotal_gross_amount": expected_payload["order"]["subtotal_gross_amount"],
            "subtotal_net_amount": expected_payload["order"]["subtotal_net_amount"],
            "tax_amount": 0,
            "lines": [],
            "billing_address": {
                "first_name": "John",
                "last_name": "Doe",
                "company_name": "Mirumee Software",
                "street_address_1": "Tęczowa 7",
                "street_address_2": "",
                "city": "WROCŁAW",
                "city_area": "",
                "postal_code": "53-601",
                "country": "PL",
                "country_area": "",
                "phone": "+48713988102",
            },
            "shipping_address": {
                "first_name": "John",
                "last_name": "Doe",
                "company_name": "Mirumee Software",
                "street_address_1": "Tęczowa 7",
                "street_address_2": "",
                "city": "WROCŁAW",
                "city_area": "",
                "postal_code": "53-601",
                "country": "PL",
                "country_area": "",
                "phone": "+48713988102",
            },
            "shipping_method_name": None,
            "collection_point_name": None,
            "voucher_discount": None,
            "discounts": [],
            "discount_amount": 0,
        },
        "recipient_email": "test@example.com",
        **get_site_context_payload(site_settings.site),
    }


def test_get_order_line_payload(order_line):
    # given
    product = order_line.variant.product
    product.weight = Weight(kg=5)
    product.save()
    attribute_data = get_attribute_data_from_order_lines([order_line])

    # when
    payload = get_order_line_payload(order_line, attribute_data, get_domain())

    # then
    attributes = get_product_attributes(product)
    expected_attributes_payload = []
    for attr in attributes:
        expected_attributes_payload.append(
            {
                "assignment": {
                    "attribute": {
                        "slug": attr.slug,
                        "name": attr.name,
                    }
                },
                "values": [
                    {
                        "name": value.name,
                        "value": value.value,
                        "slug": value.slug,
                        "file_url": value.file_url,
                    }
                    for value in get_product_attribute_values(product, attr)
                ],
            }
        )
    unit_tax_amount = (
        order_line.unit_price_gross_amount - order_line.unit_price_net_amount
    )
    total_gross = order_line.unit_price_gross * order_line.quantity
    total_net = order_line.unit_price_net * order_line.quantity
    total_tax = total_gross - total_net
    currency = order_line.currency
    assert payload == {
        "variant": {
            "id": to_global_id_or_none(order_line.variant),
            "first_image": None,
            "images": None,
            "weight": "",
            "is_preorder": False,
            "preorder_global_threshold": None,
            "preorder_end_date": None,
        },
        "product": {
            "attributes": expected_attributes_payload,
            "first_image": None,
            "images": None,
            "weight": "5.0 kg",
            "id": to_global_id_or_none(order_line.variant.product),
        },
        "translated_product_name": order_line.translated_product_name
        or order_line.product_name,
        "translated_variant_name": order_line.translated_variant_name
        or order_line.variant_name,
        "id": to_global_id_or_none(order_line),
        "product_name": order_line.product_name,
        "variant_name": order_line.variant_name,
        "product_sku": order_line.product_sku,
        "product_variant_id": to_global_id_or_none(order_line.variant),
        "is_shipping_required": order_line.is_shipping_required,
        "quantity": order_line.quantity,
        "quantity_fulfilled": order_line.quantity_fulfilled,
        "currency": order_line.currency,
        "unit_price_net_amount": quantize_price(
            order_line.unit_price_net_amount, currency
        ),
        "unit_price_gross_amount": quantize_price(
            order_line.unit_price_gross_amount, currency
        ),
        "unit_tax_amount": quantize_price(unit_tax_amount, currency),
        "total_gross_amount": quantize_price(total_gross.amount, currency),
        "total_net_amount": quantize_price(total_net.amount, currency),
        "total_tax_amount": quantize_price(total_tax.amount, currency),
        "tax_rate": order_line.tax_rate,
        "unit_discount_amount": order_line.unit_discount_amount,
        "unit_discount_reason": order_line.unit_discount_reason,
        "unit_discount_type": order_line.unit_discount_type,
        "unit_discount_value": order_line.unit_discount_value,
        "metadata": order_line.metadata,
    }


def test_get_order_line_payload_deleted_variant(order_line):
    # given
    order_line.variant = None
    attribute_data = get_attribute_data_from_order_lines([order_line])

    # when
    payload = get_order_line_payload(order_line, attribute_data, get_domain())

    # then
    assert payload["variant"] is None
    assert payload["product"] is None


def test_get_address_payload(address):
    payload = get_address_payload(address)
    assert payload == {
        "first_name": address.first_name,
        "last_name": address.last_name,
        "company_name": address.company_name,
        "street_address_1": address.street_address_1,
        "street_address_2": address.street_address_2,
        "city": address.city,
        "city_area": address.city_area,
        "postal_code": address.postal_code,
        "country": str(address.country),
        "country_area": address.country_area,
        "phone": str(address.phone),
    }


def test_get_default_order_payload(order_line):
    # given
    order_line.refresh_from_db()
    order = order_line.order
    attribute_data = get_attribute_data_from_order_lines(order.lines.all())
    order.subtotal = get_subtotal(order.lines.all(), order.currency)
    order_line_payload = get_order_line_payload(
        order_line, attribute_data, get_domain()
    )
    redirect_url = "http://redirect.com/path"
    subtotal = order.subtotal
    order.total = subtotal + order.shipping_price
    tax = order.total_gross_amount - order.total_net_amount

    value = Decimal(20)
    discount = partial(fixed_discount, discount=Money(value, order.currency))
    order.undiscounted_total = order.total
    order.total = discount(order.total)
    order.discounts.create(
        value_type=DiscountValueType.FIXED,
        value=value,
        reason="Discount reason",
        amount=(order.undiscounted_total - order.total).gross,
    )
    order.save()

    # when
    payload = get_default_order_payload(order, redirect_url)

    # then
    assert payload == {
        "discounts": [
            {
                "amount_value": Decimal("20.000"),
                "name": None,
                "reason": "Discount reason",
                "translated_name": None,
                "type": "manual",
                "value": Decimal("20.000"),
                "value_type": "fixed",
            }
        ],
        "channel_slug": order.channel.slug,
        "id": to_global_id_or_none(order),
        "number": order.number,
        "token": order.id,
        "created": str(order.created_at),
        "display_gross_prices": order.display_gross_prices,
        "currency": order.currency,
        "total_gross_amount": order.total_gross_amount,
        "total_net_amount": order.total_net_amount,
        "shipping_method_name": order.shipping_method_name,
        "collection_point_name": order.collection_point_name,
        "status": order.status,
        "metadata": order.metadata,
        "private_metadata": {},
        "shipping_price_net_amount": order.shipping_price_net_amount,
        "shipping_price_gross_amount": order.shipping_price_gross_amount,
        "order_details_url": f"{redirect_url}?token={order.id}",
        "email": order.get_customer_email(),
        "subtotal_gross_amount": subtotal.gross.amount,
        "subtotal_net_amount": subtotal.net.amount,
        "tax_amount": tax,
        "lines": [order_line_payload],
        "billing_address": get_address_payload(order.billing_address),
        "shipping_address": get_address_payload(order.shipping_address),
        "language_code": order.language_code,
        "discount_amount": Decimal("20.000"),
        "undiscounted_total_gross_amount": order.undiscounted_total.gross.amount,
        "undiscounted_total_net_amount": order.undiscounted_total.net.amount,
        "voucher_discount": None,
    }


def test_get_default_fulfillment_payload(fulfillment, site_settings):
    # given
    order = fulfillment.order
    fulfillment.tracking_number = "http://tracking.url.com/123"
    fulfillment.save(update_fields=["tracking_number"])
    attribute_data = get_attribute_data_from_order_lines(order.lines.all())

    order_payload = get_default_order_payload(order)

    # when
    payload = get_default_fulfillment_payload(order, fulfillment)

    # then
    # make sure that test will not fail because of the list order
    payload["order"]["lines"] = sorted(
        payload["order"]["lines"], key=lambda line: line["id"]
    )
    payload["physical_lines"] = sorted(
        payload["physical_lines"], key=lambda line: line["id"]
    )
    order_payload["lines"] = sorted(order_payload["lines"], key=lambda line: line["id"])
    expected_physical_lines = sorted(
        [
            get_default_fulfillment_line_payload(line, attribute_data, get_domain())
            for line in fulfillment.lines.all()
        ],
        key=lambda line: line["id"],
    )

    assert payload == {
        "order": order_payload,
        "fulfillment": {
            "tracking_number": fulfillment.tracking_number,
            "is_tracking_number_url": fulfillment.is_tracking_number_url,
        },
        "physical_lines": expected_physical_lines,
        "digital_lines": [],
        "recipient_email": order.get_customer_email(),
        **get_site_context_payload(site_settings.site),
    }


@mock.patch("saleor.plugins.manager.PluginsManager.notify")
def test_send_email_payment_confirmation(mocked_notify, site_settings, payment_dummy):
    # given
    manager = get_plugins_manager(allow_replica=False)
    order = payment_dummy.order
    order_info = fetch_order_info(order)
    expected_payload = {
        "order": get_default_order_payload(order),
        "recipient_email": order.get_customer_email(),
        "payment": {
            "created": payment_dummy.created_at,
            "modified": payment_dummy.modified_at,
            "charge_status": payment_dummy.charge_status,
            "total": payment_dummy.total,
            "captured_amount": payment_dummy.captured_amount,
            "currency": payment_dummy.currency,
        },
        **get_site_context_payload(site_settings.site),
    }

    # when
    notifications.send_payment_confirmation(order_info, manager)

    # then
    assert mocked_notify.call_count == 1
    call_args = mocked_notify.call_args_list[0]
    called_args = call_args.args
    called_kwargs = call_args.kwargs
    assert called_args[0] == NotifyEventType.ORDER_PAYMENT_CONFIRMATION
    assert len(called_kwargs) == 2
    assert called_kwargs["payload_func"]() == expected_payload
    assert called_kwargs["channel_slug"] == order.channel.slug


@mock.patch("saleor.plugins.manager.PluginsManager.notify")
def test_send_email_order_confirmation(mocked_notify, order, site_settings):
    # given
    manager = get_plugins_manager(allow_replica=False)
    redirect_url = "https://www.example.com"
    order_info = fetch_order_info(order)

    # when
    notifications.send_order_confirmation(order_info, redirect_url, manager)

    # then
    expected_payload = {
        "order": get_default_order_payload(order, redirect_url),
        "recipient_email": order.get_customer_email(),
        **get_site_context_payload(site_settings.site),
    }
    assert mocked_notify.call_count == 1
    call_args = mocked_notify.call_args_list[0]
    called_args = call_args.args
    called_kwargs = call_args.kwargs
    assert called_args[0] == NotifyEventType.ORDER_CONFIRMATION
    assert len(called_kwargs) == 2
    assert called_kwargs["payload_func"]() == expected_payload
    assert called_kwargs["channel_slug"] == order.channel.slug


@mock.patch("saleor.plugins.manager.PluginsManager.notify")
def test_send_email_order_confirmation_for_cc(
    mocked_notify, order_with_lines_for_cc, site_settings, warehouse_for_cc
):
    # given
    manager = get_plugins_manager(allow_replica=False)
    redirect_url = "https://www.example.com"
    order_info = fetch_order_info(order_with_lines_for_cc)

    # when
    notifications.send_order_confirmation(order_info, redirect_url, manager)

    # then
    expected_payload = {
        "order": get_default_order_payload(order_with_lines_for_cc, redirect_url),
        "recipient_email": order_with_lines_for_cc.get_customer_email(),
        **get_site_context_payload(site_settings.site),
    }
    assert mocked_notify.call_count == 1
    call_args = mocked_notify.call_args_list[0]
    called_args = call_args.args
    called_kwargs = call_args.kwargs
    assert called_args[0] == NotifyEventType.ORDER_CONFIRMATION
    assert len(called_kwargs) == 2
    assert called_kwargs["payload_func"]() == expected_payload
    assert called_kwargs["channel_slug"] == order_with_lines_for_cc.channel.slug

    assert expected_payload["order"]["collection_point_name"] == warehouse_for_cc.name


@mock.patch("saleor.plugins.manager.PluginsManager.notify")
def test_send_email_order_confirmation_with_staff_recipients(
    mocked_notify, order, site_settings, staff_notification_recipient
):
    # given
    manager = get_plugins_manager(allow_replica=False)
    redirect_url = "https://www.example.com"
    order_info = fetch_order_info(order)

    # when
    notifications.send_order_confirmation(order_info, redirect_url, manager)

    # then
    expected_payload = {
        "order": get_default_order_payload(order, redirect_url),
        "recipient_list": [staff_notification_recipient.get_email()],
        **get_site_context_payload(site_settings.site),
    }
    assert mocked_notify.call_count == 2
    call_args = mocked_notify.call_args_list[1]
    called_args = call_args.args
    called_kwargs = call_args.kwargs
    assert called_args[0] == NotifyEventType.STAFF_ORDER_CONFIRMATION
    assert len(called_kwargs) == 1
    assert called_kwargs["payload_func"]() == expected_payload


@pytest.mark.parametrize(
    ("_case", "input_kwargs", "expects_customers_notify"),
    [
        # When ``notify_customer`` argument is omitted, then it should notify everyone
        ("default args should notify customers", {}, True),
        (
            "notify_customer=True should notify customers",
            {"notify_customer": True},
            True,
        ),
        (
            "notify_customer=False should not notify customers",
            {"notify_customer": False},
            False,
        ),
    ],
)
@mock.patch("saleor.plugins.manager.PluginsManager.notify")
def test_send_email_order_confirmation_only_to_staff(
    mocked_notify,
    order,
    staff_notification_recipient,  # needed to dispatch staff notification
    _case: str,
    input_kwargs: dict,
    expects_customers_notify: bool,
):
    """Calling with ``notify_customer=False`` shouldn't notify customers.

    When calling ``send_order_confirmation()`` with ``notify_customer=False``
    it shouldn't notify customers, and instead only notify staff users.
    """

    # given
    manager = get_plugins_manager(allow_replica=False)
    redirect_url = "https://www.example.com"
    order_info = fetch_order_info(order)

    # when
    notifications.send_order_confirmation(
        order_info,
        redirect_url,
        manager,
        **input_kwargs,
    )

    # then
    expected_calls = [
        mock.call(NotifyEventType.STAFF_ORDER_CONFIRMATION, payload_func=mock.ANY),
    ]
    if expects_customers_notify is True:
        expected_calls.insert(
            0,
            mock.call(
                NotifyEventType.ORDER_CONFIRMATION,
                payload_func=mock.ANY,
                channel_slug=order.channel.slug,
            ),
        )

    mocked_notify.assert_has_calls(expected_calls)


@mock.patch("saleor.plugins.manager.PluginsManager.notify")
def test_send_confirmation_emails_without_addresses_for_payment(
    mocked_notify,
    site_settings,
    anonymous_plugins,
    product_without_shipping,
    payment_dummy,
):
    # given
    order = payment_dummy.order
    variant = product_without_shipping.variants.get()
    line_data = OrderLineData(
        variant_id=str(variant.pk),
        variant=variant,
        quantity=1,
    )

    add_variant_to_order(
        order=order,
        line_data=line_data,
        user=None,
        app=None,
        manager=anonymous_plugins,
        site_settings=site_settings,
    )

    order.shipping_address = None
    order.shipping_method = None
    order.billing_address = None
    order.save(update_fields=["shipping_address", "shipping_method", "billing_address"])
    order_info = fetch_order_info(order)

    # when
    notifications.send_payment_confirmation(order_info, anonymous_plugins)

    # then
    expected_payload = {
        "order": get_default_order_payload(order),
        "recipient_email": order.get_customer_email(),
        "payment": {
            "created": payment_dummy.created_at,
            "modified": payment_dummy.modified_at,
            "charge_status": payment_dummy.charge_status,
            "total": payment_dummy.total,
            "captured_amount": payment_dummy.captured_amount,
            "currency": payment_dummy.currency,
        },
        **get_site_context_payload(site_settings.site),
    }
    assert mocked_notify.call_count == 1
    call_args = mocked_notify.call_args_list[0]
    called_args = call_args.args
    called_kwargs = call_args.kwargs
    assert called_args[0] == NotifyEventType.ORDER_PAYMENT_CONFIRMATION
    assert len(called_kwargs) == 2
    assert called_kwargs["payload_func"]() == expected_payload
    assert called_kwargs["channel_slug"] == order.channel.slug


@mock.patch("saleor.plugins.manager.PluginsManager.notify")
def test_send_confirmation_emails_without_addresses_for_order(
    mocked_notify,
    order,
    site_settings,
    product_without_shipping,
    anonymous_plugins,
):
    # given
    assert not order.lines.count()
    variant = product_without_shipping.variants.get()
    line_data = OrderLineData(
        variant_id=str(variant.pk),
        variant=variant,
        quantity=1,
    )

    add_variant_to_order(
        order=order,
        line_data=line_data,
        user=None,
        app=None,
        manager=anonymous_plugins,
        site_settings=site_settings,
    )

    order.shipping_address = None
    order.shipping_method = None
    order.billing_address = None
    order.save(update_fields=["shipping_address", "shipping_method", "billing_address"])
    order_info = fetch_order_info(order)

    redirect_url = "https://www.example.com"

    # when
    notifications.send_order_confirmation(order_info, redirect_url, anonymous_plugins)

    # then
    expected_payload = {
        "order": get_default_order_payload(order, redirect_url),
        "recipient_email": order.get_customer_email(),
        **get_site_context_payload(site_settings.site),
    }
    assert mocked_notify.call_count == 1
    call_args = mocked_notify.call_args_list[0]
    called_args = call_args.args
    called_kwargs = call_args.kwargs
    assert called_args[0] == NotifyEventType.ORDER_CONFIRMATION
    assert len(called_kwargs) == 2
    assert called_kwargs["payload_func"]() == expected_payload
    assert called_kwargs["channel_slug"] == order.channel.slug


@mock.patch("saleor.plugins.manager.PluginsManager.notify")
def test_send_fulfillment_confirmation_by_user(
    mocked_notify, fulfilled_order, site_settings, staff_user
):
    # given
    fulfillment = fulfilled_order.fulfillments.first()
    fulfillment.tracking_number = "https://www.example.com"
    fulfillment.save()
    manager = get_plugins_manager(allow_replica=False)

    # when
    notifications.send_fulfillment_confirmation_to_customer(
        order=fulfilled_order,
        fulfillment=fulfillment,
        user=staff_user,
        app=None,
        manager=manager,
    )

    # then
    expected_payload = get_default_fulfillment_payload(fulfilled_order, fulfillment)
    expected_payload["requester_user_id"] = to_global_id_or_none(staff_user)
    expected_payload["requester_app_id"] = None
    assert mocked_notify.call_count == 1
    call_args = mocked_notify.call_args_list[0]
    called_args = call_args.args
    called_kwargs = call_args.kwargs
    assert called_args[0] == NotifyEventType.ORDER_FULFILLMENT_CONFIRMATION
    assert len(called_kwargs) == 2
    assert called_kwargs["payload_func"]() == expected_payload
    assert called_kwargs["channel_slug"] == fulfilled_order.channel.slug


@mock.patch("saleor.plugins.manager.PluginsManager.notify")
def test_send_fulfillment_confirmation_by_app(
    mocked_notify, fulfilled_order, site_settings, app
):
    # given
    fulfillment = fulfilled_order.fulfillments.first()
    fulfillment.tracking_number = "https://www.example.com"
    fulfillment.save()
    manager = get_plugins_manager(allow_replica=False)

    # when
    notifications.send_fulfillment_confirmation_to_customer(
        order=fulfilled_order,
        fulfillment=fulfillment,
        user=None,
        app=app,
        manager=manager,
    )

    # then
    expected_payload = get_default_fulfillment_payload(fulfilled_order, fulfillment)
    expected_payload["requester_user_id"] = None
    expected_payload["requester_app_id"] = to_global_id_or_none(app)

    assert mocked_notify.call_count == 1
    call_args = mocked_notify.call_args_list[0]
    called_args = call_args.args
    called_kwargs = call_args.kwargs
    assert called_args[0] == NotifyEventType.ORDER_FULFILLMENT_CONFIRMATION
    assert len(called_kwargs) == 2
    assert called_kwargs["payload_func"]() == expected_payload
    assert called_kwargs["channel_slug"] == fulfilled_order.channel.slug


@mock.patch("saleor.plugins.manager.PluginsManager.notify")
def test_send_fulfillment_update(mocked_notify, fulfilled_order, site_settings):
    # given
    fulfillment = fulfilled_order.fulfillments.first()
    fulfillment.tracking_number = "https://www.example.com"
    fulfillment.save()
    manager = get_plugins_manager(allow_replica=False)

    # when
    notifications.send_fulfillment_update(
        order=fulfilled_order, fulfillment=fulfillment, manager=manager
    )

    # then
    expected_payload = get_default_fulfillment_payload(fulfilled_order, fulfillment)

    assert mocked_notify.call_count == 1
    call_args = mocked_notify.call_args_list[0]
    called_args = call_args.args
    called_kwargs = call_args.kwargs
    assert called_args[0] == NotifyEventType.ORDER_FULFILLMENT_UPDATE
    assert len(called_kwargs) == 2
    assert called_kwargs["payload_func"]() == expected_payload
    assert called_kwargs["channel_slug"] == fulfilled_order.channel.slug


@mock.patch("saleor.plugins.manager.PluginsManager.notify")
def test_send_email_order_canceled_by_user(
    mocked_notify, order, site_settings, staff_user
):
    # given
    manager = get_plugins_manager(allow_replica=False)

    # when
    notifications.send_order_canceled_confirmation(order, staff_user, None, manager)

    # then
    expected_payload = {
        "order": get_default_order_payload(order),
        "recipient_email": order.get_customer_email(),
        "requester_user_id": to_global_id_or_none(staff_user),
        "requester_app_id": None,
        **get_site_context_payload(site_settings.site),
    }

    assert mocked_notify.call_count == 1
    call_args = mocked_notify.call_args_list[0]
    called_args = call_args.args
    called_kwargs = call_args.kwargs
    assert called_args[0] == NotifyEventType.ORDER_CANCELED
    assert len(called_kwargs) == 2
    assert called_kwargs["payload_func"]() == expected_payload
    assert called_kwargs["channel_slug"] == order.channel.slug


@mock.patch("saleor.plugins.manager.PluginsManager.notify")
def test_send_email_order_canceled_by_app(mocked_notify, order, site_settings, app):
    # given
    manager = get_plugins_manager(allow_replica=False)

    # when
    notifications.send_order_canceled_confirmation(order, None, app, manager)

    # then
    expected_payload = {
        "order": get_default_order_payload(order),
        "recipient_email": order.get_customer_email(),
        "requester_user_id": None,
        "requester_app_id": to_global_id_or_none(app),
        **get_site_context_payload(site_settings.site),
    }
    assert mocked_notify.call_count == 1
    call_args = mocked_notify.call_args_list[0]
    called_args = call_args.args
    called_kwargs = call_args.kwargs
    assert called_args[0] == NotifyEventType.ORDER_CANCELED
    assert len(called_kwargs) == 2
    assert called_kwargs["payload_func"]() == expected_payload
    assert called_kwargs["channel_slug"] == order.channel.slug


@mock.patch("saleor.plugins.manager.PluginsManager.notify")
def test_send_email_order_refunded_by_user(
    mocked_notify, order, site_settings, staff_user
):
    # given
    manager = get_plugins_manager(allow_replica=False)
    amount = order.total.gross.amount

    # when
    notifications.send_order_refunded_confirmation(
        order, staff_user, None, amount, order.currency, manager
    )

    # then
    expected_payload = {
        "requester_user_id": to_global_id_or_none(staff_user),
        "requester_app_id": None,
        "order": get_default_order_payload(order),
        "amount": amount,
        "currency": order.currency,
        "recipient_email": order.get_customer_email(),
        **get_site_context_payload(site_settings.site),
    }

    assert mocked_notify.call_count == 1
    call_args = mocked_notify.call_args_list[0]
    called_args = call_args.args
    called_kwargs = call_args.kwargs
    assert called_args[0] == NotifyEventType.ORDER_REFUND_CONFIRMATION
    assert len(called_kwargs) == 2
    assert called_kwargs["payload_func"]() == expected_payload
    assert called_kwargs["channel_slug"] == order.channel.slug


@mock.patch("saleor.plugins.manager.PluginsManager.notify")
def test_send_email_order_refunded_by_app(mocked_notify, order, site_settings, app):
    # given
    manager = get_plugins_manager(allow_replica=False)
    amount = order.total.gross.amount

    # when
    notifications.send_order_refunded_confirmation(
        order, None, app, amount, order.currency, manager
    )

    # then
    expected_payload = {
        "requester_user_id": None,
        "requester_app_id": to_global_id_or_none(app),
        "order": get_default_order_payload(order),
        "amount": amount,
        "currency": order.currency,
        "recipient_email": order.get_customer_email(),
        **get_site_context_payload(site_settings.site),
    }

    assert mocked_notify.call_count == 1
    call_args = mocked_notify.call_args_list[0]
    called_args = call_args.args
    called_kwargs = call_args.kwargs
    assert called_args[0] == NotifyEventType.ORDER_REFUND_CONFIRMATION
    assert len(called_kwargs) == 2
    assert called_kwargs["payload_func"]() == expected_payload
    assert called_kwargs["channel_slug"] == order.channel.slug


def test_get_default_images_payload(product_with_image):
    # given
    size = 128

    thumbnail_mock = mock.MagicMock(spec=File)
    thumbnail_mock.name = "thumbnail_image.jpg"

    media = product_with_image.media.first()
    Thumbnail.objects.create(product_media=media, image=thumbnail_mock, size=size)

    media_id = graphene.Node.to_global_id("ProductMedia", media.id)

    # when
    payload = get_default_images_payload([media], get_domain())

    # then
    images_payload = payload["first_image"]["original"]
    for th_size in THUMBNAIL_SIZES:
        assert (
            images_payload[str(th_size)]
            == f"https://example.com/thumbnail/{media_id}/{th_size}/"
        )
