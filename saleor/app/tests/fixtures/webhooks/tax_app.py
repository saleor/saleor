from decimal import Decimal
from unittest.mock import patch

import pytest

from .....app.models import App
from .....app.types import AppType
from .....graphql.core.utils import to_global_id_or_none
from .....webhook.event_types import WebhookEventSyncType
from .....webhook.models import Webhook, WebhookEvent

CALCULATE_TAXES_SUBSCRIPTION_QUERY = """
subscription CalculateTaxes {
  event {
    ...CalculateTaxesEvent
  }
}

fragment CalculateTaxesEvent on Event {
  __typename
  ... on CalculateTaxes {
    taxBase {
      ...TaxBase
    }
    recipient {
      privateMetadata {
        key
        value
      }
    }
  }
}

fragment TaxBase on TaxableObject {
  pricesEnteredWithTax
  currency
  channel {
    slug
  }
  discounts {
    ...TaxDiscount
  }
  address {
    ...Address
  }
  shippingPrice {
    amount
  }
  lines {
    ...TaxBaseLine
  }
  sourceObject {
    __typename
    ... on Checkout {
      avataxEntityCode: metafield(key: "avataxEntityCode")
      user {
        ...User
      }
    }
    ... on Order {
      avataxEntityCode: metafield(key: "avataxEntityCode")
      user {
        ...User
      }
    }
  }
}

fragment TaxDiscount on TaxableObjectDiscount {
  name
  amount {
    amount
  }
}

fragment Address on Address {
  streetAddress1
  streetAddress2
  city
  countryArea
  postalCode
  country {
    code
  }
}

fragment TaxBaseLine on TaxableObjectLine {
  sourceLine {
    __typename
    ... on CheckoutLine {
      id
      checkoutProductVariant: variant {
        id
        product {
          taxClass {
            id
            name
          }
        }
      }
    }
    ... on OrderLine {
      id
      orderProductVariant: variant {
        id
        product {
          taxClass {
            id
            name
          }
        }
      }
    }
  }
  quantity
  unitPrice {
    amount
  }
  totalPrice {
    amount
  }
}

fragment User on User {
  id
  email
  avataxCustomerCode: metafield(key: "avataxCustomerCode")
}
"""


@pytest.fixture
def tax_app(db, permission_handle_taxes, permission_manage_users):
    app = App.objects.create(name="Tax App", is_active=True)
    app.identifier = to_global_id_or_none(app)
    app.save()
    app.permissions.add(permission_handle_taxes)
    app.permissions.add(permission_manage_users)

    webhook = Webhook.objects.create(
        name="tax-webhook-1",
        app=app,
        target_url="https://tax-app.com/api/",
        subscription_query=CALCULATE_TAXES_SUBSCRIPTION_QUERY,
    )
    webhook.events.bulk_create(
        [
            WebhookEvent(event_type=event_type, webhook=webhook)
            for event_type in [
                WebhookEventSyncType.ORDER_CALCULATE_TAXES,
                WebhookEventSyncType.CHECKOUT_CALCULATE_TAXES,
            ]
        ]
    )
    return app


@pytest.fixture
def external_tax_app(db, permission_handle_taxes):
    app = App.objects.create(
        name="External App",
        is_active=True,
        type=AppType.THIRDPARTY,
        identifier="mirumee.app.simple.tax",
        about_app="About app text.",
        data_privacy="Data privacy text.",
        data_privacy_url="http://www.example.com/privacy/",
        homepage_url="http://www.example.com/homepage/",
        support_url="http://www.example.com/support/contact/",
        configuration_url="http://www.example.com/app-configuration/",
        app_url="http://www.example.com/app/",
    )
    app.tokens.create(name="Default")
    app.permissions.add(permission_handle_taxes)

    webhook = Webhook.objects.create(
        name="external-tax-webhook-1",
        app=app,
        target_url="https://tax-app.example.com/api/",
        subscription_query=CALCULATE_TAXES_SUBSCRIPTION_QUERY,
    )
    webhook.events.bulk_create(
        [
            WebhookEvent(event_type=event_type, webhook=webhook)
            for event_type in [
                WebhookEventSyncType.ORDER_CALCULATE_TAXES,
                WebhookEventSyncType.CHECKOUT_CALCULATE_TAXES,
            ]
        ]
    )
    return app


@pytest.fixture
def tax_app_requirements_query_factory():
    """Build a tax subscription using the root field that accepts requirements.

    Arguments left as `None` are omitted from the query.
    """

    def factory(
        field: str = "checkoutCalculateTaxes",
        require_lines: bool | None = None,
        require_address: bool | None = None,
    ) -> str:
        arguments = []
        if require_lines is not None:
            arguments.append(f"requireLines: {str(require_lines).lower()}")
        if require_address is not None:
            arguments.append(f"requireAddress: {str(require_address).lower()}")
        arguments_str = f"({', '.join(arguments)})" if arguments else ""
        return (
            f"subscription {{ {field}{arguments_str} "
            "{ taxBase { currency lines { quantity } } } }"
        )

    return factory


@pytest.fixture
def tax_app_with_requirements(tax_app, tax_app_requirements_query_factory):
    """Configure the tax app webhook to subscribe with given requirements."""

    def factory(
        field: str = "checkoutCalculateTaxes",
        require_lines: bool | None = None,
        require_address: bool | None = None,
    ) -> Webhook:
        webhook = tax_app.webhooks.get(name="tax-webhook-1")
        webhook.subscription_query = tax_app_requirements_query_factory(
            field, require_lines, require_address
        )
        webhook.save(update_fields=["subscription_query"])
        return webhook

    return factory


@pytest.fixture
def second_tax_webhook_factory(tax_app):
    """Add another tax webhook to the tax app, by default subscribed with `event`."""

    def factory(
        event_type: str,
        subscription_query: str = (
            "subscription { event { ... on CalculateTaxes { taxBase { currency } } } }"
        ),
    ) -> Webhook:
        webhook = Webhook.objects.create(
            name="second-tax-webhook",
            app=tax_app,
            target_url="https://tax-app.example.com/second/",
            subscription_query=subscription_query,
        )
        webhook.events.create(event_type=event_type)
        return webhook

    return factory


@pytest.fixture
def mocked_send_tax_webhook():
    """Mock the HTTP call of synchronous webhooks, including tax webhooks."""
    with patch(
        "saleor.webhook.transport.synchronous.transport.send_webhook_request_sync"
    ) as mocked:
        yield mocked


@pytest.fixture
def taxed_tax_data_response_factory(tax_data_response_factory):
    """Build a 23% tax app response with a distinct total for every line."""

    def factory(lines_count: int) -> dict:
        response = tax_data_response_factory(
            shipping_price_net_amount=Decimal("10.00"),
            shipping_price_gross_amount=Decimal("12.30"),
            shipping_tax_rate=Decimal(23),
            lines_length=0,
        )
        for index in range(lines_count):
            net = Decimal(11 + index)
            response["lines"].append(
                {
                    "total_net_amount": net,
                    "total_gross_amount": net * Decimal("1.23"),
                    "tax_rate": Decimal(23),
                }
            )
        return response

    return factory


@pytest.fixture
def remove_addresses():
    """Remove the shipping and billing address of a checkout or an order."""

    def remove(taxable_object):
        taxable_object.shipping_address = None
        taxable_object.billing_address = None
        taxable_object.save(update_fields=["shipping_address", "billing_address"])

    return remove
