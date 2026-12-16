import functools
from unittest.mock import ANY, patch

import pytest

from .....core.error_codes import ShopErrorCode
from .....core.jwt import JWT_OWNER_FIELD
from .....site.models import Site
from ....core.enums import LanguageCodeEnum
from ....storefront_traffic import (
    get_allow_storefront_traffic,
    set_allow_storefront_traffic_cache,
)
from ....tests.utils import (
    assert_no_permission,
    get_graphql_content,
    get_graphql_content_from_response,
)
from ...enums import AccountConfirmModeEnum, PasswordLoginModeEnum

SHOP_SETTINGS_UPDATE_MUTATION = """
    mutation updateSettings($input: ShopSettingsInput!) {
        shopSettingsUpdate(input: $input) {
            shop {
                headerText,
                includeTaxesInPrices,
                chargeTaxesOnShipping,
                fulfillmentAutoApprove,
                fulfillmentAllowUnpaid
                enableAccountConfirmationByEmail
                reserveStockDurationAnonymousUser
                reserveStockDurationAuthenticatedUser
                limitQuantityPerCheckout
                allowLoginWithoutConfirmation
                useLegacyUpdateWebhookEmission
                preserveAllAddressFields
                useLegacyShippingZoneStockAvailability
            }
            errors {
                field
                message
                code
            }
        }
    }
"""


def test_shop_settings_mutation(
    staff_api_client, site_settings, permission_manage_settings
):
    # given
    query = SHOP_SETTINGS_UPDATE_MUTATION
    assert site_settings.enable_account_confirmation_by_email
    charge_taxes_on_shipping = site_settings.charge_taxes_on_shipping
    new_charge_taxes_on_shipping = not charge_taxes_on_shipping
    variables = {
        "input": {
            "includeTaxesInPrices": False,
            "headerText": "Lorem ipsum",
            "chargeTaxesOnShipping": new_charge_taxes_on_shipping,
            "fulfillmentAllowUnpaid": False,
            "enableAccountConfirmationByEmail": False,
            "allowLoginWithoutConfirmation": True,
            "useLegacyUpdateWebhookEmission": False,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_settings]
    )
    content = get_graphql_content(response)
    data = content["data"]["shopSettingsUpdate"]["shop"]

    # then
    assert data["headerText"] == "Lorem ipsum"
    assert data["includeTaxesInPrices"] is False
    assert data["chargeTaxesOnShipping"] == new_charge_taxes_on_shipping
    assert data["fulfillmentAutoApprove"] is True
    assert data["fulfillmentAllowUnpaid"] is False
    assert data["enableAccountConfirmationByEmail"] is False
    assert data["allowLoginWithoutConfirmation"] is True
    assert data["useLegacyUpdateWebhookEmission"] is False

    site_settings.refresh_from_db()
    assert not site_settings.include_taxes_in_prices
    assert site_settings.charge_taxes_on_shipping == new_charge_taxes_on_shipping
    assert site_settings.enable_account_confirmation_by_email is False
    assert site_settings.allow_login_without_confirmation is True
    assert site_settings.use_legacy_update_webhook_emission is False
    assert site_settings.preserve_all_address_fields is False
    assert site_settings.use_legacy_shipping_zone_stock_availability is True


def test_shop_reservation_settings_mutation(
    staff_api_client, site_settings, permission_manage_settings
):
    # given
    query = SHOP_SETTINGS_UPDATE_MUTATION
    variables = {
        "input": {
            "reserveStockDurationAnonymousUser": 42,
            "reserveStockDurationAuthenticatedUser": 24,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_settings]
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["shopSettingsUpdate"]["shop"]
    assert data["reserveStockDurationAnonymousUser"] == 42
    assert data["reserveStockDurationAuthenticatedUser"] == 24
    site_settings.refresh_from_db()
    assert site_settings.reserve_stock_duration_anonymous_user == 42
    assert site_settings.reserve_stock_duration_authenticated_user == 24


def test_shop_reservation_disable_settings_mutation(
    staff_api_client, site_settings, permission_manage_settings
):
    # given
    query = SHOP_SETTINGS_UPDATE_MUTATION
    variables = {
        "input": {
            "reserveStockDurationAnonymousUser": None,
            "reserveStockDurationAuthenticatedUser": None,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_settings]
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["shopSettingsUpdate"]["shop"]
    assert data["reserveStockDurationAnonymousUser"] is None
    assert data["reserveStockDurationAuthenticatedUser"] is None
    site_settings.refresh_from_db()
    assert site_settings.reserve_stock_duration_anonymous_user is None
    assert site_settings.reserve_stock_duration_authenticated_user is None


def test_shop_reservation_set_negative_settings_mutation(
    staff_api_client, site_settings, permission_manage_settings
):
    # given
    query = SHOP_SETTINGS_UPDATE_MUTATION
    variables = {
        "input": {
            "reserveStockDurationAnonymousUser": -14,
            "reserveStockDurationAuthenticatedUser": -6,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_settings]
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["shopSettingsUpdate"]["shop"]
    assert data["reserveStockDurationAnonymousUser"] is None
    assert data["reserveStockDurationAuthenticatedUser"] is None
    site_settings.refresh_from_db()
    assert site_settings.reserve_stock_duration_anonymous_user is None
    assert site_settings.reserve_stock_duration_authenticated_user is None


@pytest.mark.parametrize("quantity_value", [25, 1, None])
def test_limit_quantity_per_checkout_mutation(
    staff_api_client, site_settings, permission_manage_settings, quantity_value
):
    # given
    query = SHOP_SETTINGS_UPDATE_MUTATION
    variables = {"input": {"limitQuantityPerCheckout": quantity_value}}

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_settings]
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["shopSettingsUpdate"]["shop"]
    site_settings.refresh_from_db()

    assert data["limitQuantityPerCheckout"] == quantity_value
    assert site_settings.limit_quantity_per_checkout == quantity_value


@pytest.mark.parametrize("quantity_value", [0, -25])
def test_limit_quantity_per_checkout_neg_or_zero_value(
    staff_api_client, site_settings, permission_manage_settings, quantity_value
):
    # given
    query = SHOP_SETTINGS_UPDATE_MUTATION
    variables = {"input": {"limitQuantityPerCheckout": quantity_value}}

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_settings]
    )

    # then
    content = get_graphql_content(response)
    errors = content["data"]["shopSettingsUpdate"]["errors"]
    site_settings.refresh_from_db()

    assert len(errors) == 1
    assert errors.pop() == {
        "field": "limitQuantityPerCheckout",
        "message": "Quantity limit cannot be lower than 1.",
        "code": ShopErrorCode.INVALID.name,
    }

    assert site_settings.limit_quantity_per_checkout == 50  # default


def test_shop_customer_set_password_url_update(
    staff_api_client, site_settings, permission_manage_settings
):
    # given
    customer_set_password_url = "http://www.example.com/set_pass/"
    variables = {"input": {"customerSetPasswordUrl": customer_set_password_url}}
    assert site_settings.customer_set_password_url != customer_set_password_url

    # when
    response = staff_api_client.post_graphql(
        SHOP_SETTINGS_UPDATE_MUTATION,
        variables,
        permissions=[permission_manage_settings],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["shopSettingsUpdate"]
    assert not data["errors"]
    Site.objects.clear_cache()
    site_settings = Site.objects.get_current().settings
    assert site_settings.customer_set_password_url == customer_set_password_url


@pytest.mark.parametrize(
    "customer_set_password_url",
    [
        "http://not-allowed-storefron.com/pass",
        "http://[value-error-in-urlparse@test/pass",
        "without-protocole.com/pass",
    ],
)
def test_shop_customer_set_password_url_update_invalid_url(
    staff_api_client,
    site_settings,
    permission_manage_settings,
    customer_set_password_url,
):
    # given
    variables = {"input": {"customerSetPasswordUrl": customer_set_password_url}}
    assert not site_settings.customer_set_password_url

    # when
    response = staff_api_client.post_graphql(
        SHOP_SETTINGS_UPDATE_MUTATION,
        variables,
        permissions=[permission_manage_settings],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["shopSettingsUpdate"]
    assert data["errors"][0] == {
        "field": "customerSetPasswordUrl",
        "code": ShopErrorCode.INVALID.name,
        "message": ANY,
    }
    site_settings.refresh_from_db()
    assert not site_settings.customer_set_password_url


MUTATION_UPDATE_PRESERVE_ALL_ADDRESS_FIELDS = """
    mutation updateSettings($input: ShopSettingsInput!) {
        shopSettingsUpdate(input: $input) {
            shop {
                preserveAllAddressFields
            }
            errors {
                field
                message
                code
            }
        }
    }
"""


def test_shop_settings_update_preserve_all_address_fields_enable(
    staff_api_client, site_settings, permission_manage_settings
):
    # given
    assert site_settings.preserve_all_address_fields is False
    variables = {"input": {"preserveAllAddressFields": True}}

    # when
    response = staff_api_client.post_graphql(
        MUTATION_UPDATE_PRESERVE_ALL_ADDRESS_FIELDS,
        variables,
        permissions=[permission_manage_settings],
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["shopSettingsUpdate"]
    assert not data["errors"]
    assert data["shop"]["preserveAllAddressFields"] is True
    site_settings.refresh_from_db()
    assert site_settings.preserve_all_address_fields is True


def test_shop_settings_update_preserve_all_address_fields_disable(
    staff_api_client, site_settings, permission_manage_settings
):
    # given
    site_settings.preserve_all_address_fields = True
    site_settings.save(update_fields=["preserve_all_address_fields"])
    variables = {"input": {"preserveAllAddressFields": False}}

    # when
    response = staff_api_client.post_graphql(
        MUTATION_UPDATE_PRESERVE_ALL_ADDRESS_FIELDS,
        variables,
        permissions=[permission_manage_settings],
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["shopSettingsUpdate"]
    assert not data["errors"]
    assert data["shop"]["preserveAllAddressFields"] is False
    site_settings.refresh_from_db()
    assert site_settings.preserve_all_address_fields is False


MUTATION_UPDATE_use_legacy_shipping_zone_stock_availability = """
    mutation updateSettings($input: ShopSettingsInput!) {
        shopSettingsUpdate(input: $input) {
            shop {
                useLegacyShippingZoneStockAvailability
            }
            errors {
                field
                message
                code
            }
        }
    }
"""


def test_shop_settings_update_use_legacy_shipping_zone_stock_availability_disable(
    staff_api_client, site_settings, permission_manage_settings
):
    # given
    use_legacy_shipping_zone_stock_availability_value = False
    assert (
        site_settings.use_legacy_shipping_zone_stock_availability
        is not use_legacy_shipping_zone_stock_availability_value
    )
    variables = {
        "input": {
            "useLegacyShippingZoneStockAvailability": use_legacy_shipping_zone_stock_availability_value
        }
    }

    # when
    response = staff_api_client.post_graphql(
        MUTATION_UPDATE_use_legacy_shipping_zone_stock_availability,
        variables,
        permissions=[permission_manage_settings],
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["shopSettingsUpdate"]
    assert not data["errors"]
    assert (
        data["shop"]["useLegacyShippingZoneStockAvailability"]
        is use_legacy_shipping_zone_stock_availability_value
    )
    site_settings.refresh_from_db()
    assert (
        site_settings.use_legacy_shipping_zone_stock_availability
        == use_legacy_shipping_zone_stock_availability_value
    )


def test_shop_settings_update_use_legacy_shipping_zone_stock_availability_enable(
    staff_api_client, site_settings, permission_manage_settings
):
    # given
    use_legacy_shipping_zone_stock_availability_value = True
    site_settings.use_legacy_shipping_zone_stock_availability = False
    site_settings.save(update_fields=["use_legacy_shipping_zone_stock_availability"])

    variables = {
        "input": {
            "useLegacyShippingZoneStockAvailability": use_legacy_shipping_zone_stock_availability_value
        }
    }

    # when
    response = staff_api_client.post_graphql(
        MUTATION_UPDATE_use_legacy_shipping_zone_stock_availability,
        variables,
        permissions=[permission_manage_settings],
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["shopSettingsUpdate"]
    assert not data["errors"]
    assert (
        data["shop"]["useLegacyShippingZoneStockAvailability"]
        == use_legacy_shipping_zone_stock_availability_value
    )
    site_settings.refresh_from_db()
    assert (
        site_settings.use_legacy_shipping_zone_stock_availability
        == use_legacy_shipping_zone_stock_availability_value
    )


MUTATION_UPDATE_DEFAULT_MAIL_SENDER_SETTINGS = """
    mutation updateDefaultSenderSettings($input: ShopSettingsInput!) {
      shopSettingsUpdate(input: $input) {
        shop {
          defaultMailSenderName
          defaultMailSenderAddress
        }
        errors {
          field
          message
        }
      }
    }
"""


def test_update_default_sender_settings(staff_api_client, permission_manage_settings):
    # given
    query = MUTATION_UPDATE_DEFAULT_MAIL_SENDER_SETTINGS

    variables = {
        "input": {
            "defaultMailSenderName": "Dummy Name",
            "defaultMailSenderAddress": "dummy@example.com",
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_settings]
    )

    # then
    content = get_graphql_content(response)

    data = content["data"]["shopSettingsUpdate"]["shop"]
    assert data["defaultMailSenderName"] == "Dummy Name"
    assert data["defaultMailSenderAddress"] == "dummy@example.com"


@pytest.mark.parametrize(
    "sender_name",
    [
        "\nDummy Name",
        "\rDummy Name",
        "Dummy Name\r",
        "Dummy Name\n",
        "Dummy\rName",
        "Dummy\nName",
    ],
)
def test_update_default_sender_settings_invalid_name(
    staff_api_client, permission_manage_settings, sender_name
):
    # given
    query = MUTATION_UPDATE_DEFAULT_MAIL_SENDER_SETTINGS

    variables = {"input": {"defaultMailSenderName": sender_name}}

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_settings]
    )

    # then
    content = get_graphql_content(response)

    errors = content["data"]["shopSettingsUpdate"]["errors"]
    assert errors == [
        {"field": "defaultMailSenderName", "message": "New lines are not allowed."}
    ]


@pytest.mark.parametrize(
    "sender_email",
    [
        "\ndummy@example.com",
        "\rdummy@example.com",
        "dummy@example.com\r",
        "dummy@example.com\n",
        "dummy@example\r.com",
        "dummy@example\n.com",
    ],
)
def test_update_default_sender_settings_invalid_email(
    staff_api_client, permission_manage_settings, sender_email
):
    # given
    query = MUTATION_UPDATE_DEFAULT_MAIL_SENDER_SETTINGS

    variables = {"input": {"defaultMailSenderAddress": sender_email}}

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_settings]
    )

    # then
    content = get_graphql_content(response)

    errors = content["data"]["shopSettingsUpdate"]["errors"]
    assert errors == [
        {"field": "defaultMailSenderAddress", "message": "Enter a valid email address."}
    ]


MUTATION_UPDATE_PASSWORD_LOGIN_MODE = """
    mutation updateSettings($input: ShopSettingsInput!) {
        shopSettingsUpdate(input: $input) {
            shop {
                passwordLoginMode
            }
            errors {
                field
                message
                code
            }
        }
    }
"""


@pytest.mark.parametrize(
    "mode",
    [PasswordLoginModeEnum.DISABLED.name, PasswordLoginModeEnum.CUSTOMERS_ONLY.name],
)
def test_shop_settings_update_password_login_mode_blocked_for_password_auth(
    staff_api_client, site_settings, permission_manage_settings, mode
):
    # given
    variables = {"input": {"passwordLoginMode": mode}}

    # when
    response = staff_api_client.post_graphql(
        MUTATION_UPDATE_PASSWORD_LOGIN_MODE,
        variables,
        permissions=[permission_manage_settings],
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["shopSettingsUpdate"]
    assert len(data["errors"]) == 1
    error = data["errors"][0]
    assert error["field"] == "passwordLoginMode"
    assert error["code"] == ShopErrorCode.PASSWORD_AUTH_RESTRICTION.name
    site_settings.refresh_from_db()
    assert site_settings.password_login_mode == PasswordLoginModeEnum.ENABLED.value


@pytest.mark.parametrize(
    "mode",
    [
        PasswordLoginModeEnum.ENABLED.name,
        PasswordLoginModeEnum.DISABLED.name,
        PasswordLoginModeEnum.CUSTOMERS_ONLY.name,
    ],
)
def test_shop_settings_update_password_login_mode_allowed_for_oidc_auth(
    staff_api_client, site_settings, permission_manage_settings, mode
):
    # given
    oidc_owner = "mirumee.authentication.openidconnect"
    oidc_token_payload = {JWT_OWNER_FIELD: oidc_owner}
    variables = {"input": {"passwordLoginMode": mode}}

    # when
    with patch(
        "saleor.graphql.context.jwt_decode_with_exception_handler",
        return_value=oidc_token_payload,
    ):
        response = staff_api_client.post_graphql(
            MUTATION_UPDATE_PASSWORD_LOGIN_MODE,
            variables,
            permissions=[permission_manage_settings],
        )
    content = get_graphql_content(response)

    # then
    data = content["data"]["shopSettingsUpdate"]
    assert not data["errors"]
    assert data["shop"]["passwordLoginMode"] == mode


def test_shop_settings_update_password_login_mode_preserves_when_not_provided(
    staff_api_client, site_settings, permission_manage_settings
):
    # given
    login_mode = PasswordLoginModeEnum.ENABLED.value
    site_settings.password_login_mode = login_mode
    site_settings.save(update_fields=["password_login_mode"])
    variables = {"input": {"headerText": "New header"}}

    # when
    response = staff_api_client.post_graphql(
        MUTATION_UPDATE_PASSWORD_LOGIN_MODE,
        variables,
        permissions=[permission_manage_settings],
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["shopSettingsUpdate"]
    assert not data["errors"]
    assert data["shop"]["passwordLoginMode"] == login_mode.upper()
    site_settings.refresh_from_db()
    assert site_settings.password_login_mode == login_mode


MUTATION_UPDATE_SHOP_NAME = """
    mutation updateSettings($input: ShopSettingsInput!) {
        shopSettingsUpdate(input: $input) {
            shop {
                name
            }
            errors {
                field
                message
                code
            }
        }
    }
"""


def test_shop_settings_update_name(
    staff_api_client, site_settings, permission_manage_settings
):
    # given
    new_name = "New shop name"
    assert site_settings.site.name != new_name
    variables = {"input": {"name": new_name}}

    # when
    response = staff_api_client.post_graphql(
        MUTATION_UPDATE_SHOP_NAME,
        variables,
        permissions=[permission_manage_settings],
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["shopSettingsUpdate"]
    assert not data["errors"]
    assert data["shop"]["name"] == new_name
    # Read the row back rather than `Site.objects.get_current()`, which may serve a
    # site cached earlier in the process and miss the update.
    site_settings.site.refresh_from_db(fields=("name",))
    assert site_settings.site.name == new_name


def test_shop_settings_update_name_too_long(
    staff_api_client, site_settings, permission_manage_settings
):
    # given
    # `Site.name` is limited to 50 characters.
    too_long_name = "x" * 51
    original_name = site_settings.site.name
    variables = {"input": {"name": too_long_name}}

    # when
    response = staff_api_client.post_graphql(
        MUTATION_UPDATE_SHOP_NAME,
        variables,
        permissions=[permission_manage_settings],
    )
    content = get_graphql_content(response)

    # then
    errors = content["data"]["shopSettingsUpdate"]["errors"]
    assert len(errors) == 1
    assert errors[0]["field"] == "name"
    # Read the row back rather than `Site.objects.get_current()`, which may serve a
    # site cached earlier in the process and hide a write that should not have
    # happened.
    site_settings.site.refresh_from_db(fields=("name",))
    assert site_settings.site.name == original_name


MUTATION_UPDATE_ACCOUNT_MERGE_MODE = """
    mutation updateSettings($input: ShopSettingsInput!) {
        shopSettingsUpdate(input: $input) {
            shop {
                accountConfirmMergeMode
            }
            errors {
                field
                message
                code
            }
        }
    }
"""


def test_shop_settings_update_account_merge_requires_permission(
    staff_api_client,
    site_settings,
    permission_manage_settings,
):
    """Account merge mode should only be changeable with MANAGE_SETTINGS permission."""

    initial_setting = AccountConfirmModeEnum.MERGE_DISABLED
    new_setting = AccountConfirmModeEnum.REQUIRE_PASSWORD
    site_settings.account_confirm_merge_mode = initial_setting.value
    site_settings.save(update_fields=("account_confirm_merge_mode",))

    send_gql = functools.partial(
        staff_api_client.post_graphql,
        MUTATION_UPDATE_ACCOUNT_MERGE_MODE,
        variables={"input": {"accountConfirmMergeMode": new_setting.name}},
    )

    content = get_graphql_content_from_response(send_gql())

    errors = content["errors"]
    assert len(errors) == 1
    assert (
        errors[0]["message"]
        == "To access this path, you need one of the following permissions: MANAGE_SETTINGS"
    )
    # Should not have altered the settings
    site_settings.refresh_from_db(fields=("account_confirm_merge_mode",))
    assert site_settings.account_confirm_merge_mode == initial_setting.value, (
        "shouldn't have changed"
    )

    # Sanity check: when adding the permisison, it should then work
    staff_api_client.user.user_permissions.add(permission_manage_settings)
    content = get_graphql_content_from_response(send_gql())
    assert "errors" not in content
    assert content["data"] == {
        "shopSettingsUpdate": {
            "shop": {"accountConfirmMergeMode": "REQUIRE_PASSWORD"},
            "errors": [],
        }
    }, "should have succeeded the request"

    # Should have change the settings
    site_settings.refresh_from_db(fields=("account_confirm_merge_mode",))
    assert site_settings.account_confirm_merge_mode == new_setting.value, (
        "should have changed"
    )


@pytest.mark.parametrize(
    ("initial_setting", "new_setting"),
    [
        (
            AccountConfirmModeEnum.MERGE_DISABLED,
            AccountConfirmModeEnum.REQUIRE_PASSWORD,
        ),
        (
            AccountConfirmModeEnum.REQUIRE_PASSWORD,
            AccountConfirmModeEnum.MERGE_DISABLED,
        ),
    ],
)
def test_shop_settings_update_account_merge_mode(
    staff_api_client,
    site_settings,
    permission_manage_settings,
    initial_setting,
    new_setting,
):
    """Setting should be changed when the user sets a new preference."""

    # Set the initial state
    site_settings.account_confirm_merge_mode = initial_setting.value
    site_settings.save(update_fields=("account_confirm_merge_mode",))
    expected_site_setting = new_setting.value
    assert site_settings.account_confirm_merge_mode != expected_site_setting

    variables = {"input": {"accountConfirmMergeMode": new_setting.name}}
    content = get_graphql_content(
        staff_api_client.post_graphql(
            MUTATION_UPDATE_ACCOUNT_MERGE_MODE,
            variables,
            permissions=[permission_manage_settings],
        )
    )
    data = content["data"]["shopSettingsUpdate"]
    assert data["errors"] == [], "shouldn't have errored"

    # Should have updated the settings
    assert data["shop"]["accountConfirmMergeMode"] == new_setting.name
    site_settings.refresh_from_db(fields=("account_confirm_merge_mode",))
    assert site_settings.account_confirm_merge_mode == expected_site_setting


@pytest.mark.parametrize(
    "initial_setting",
    [AccountConfirmModeEnum.MERGE_DISABLED, AccountConfirmModeEnum.REQUIRE_PASSWORD],
)
def test_shop_settings_update_account_merge_mode_omitted(
    staff_api_client,
    site_settings,
    permission_manage_settings,
    initial_setting,
):
    """When omitting the account merge mode, it shoudn't change it."""

    site_settings.account_confirm_merge_mode = initial_setting.value
    site_settings.save(update_fields=("account_confirm_merge_mode",))

    content = get_graphql_content(
        staff_api_client.post_graphql(
            MUTATION_UPDATE_ACCOUNT_MERGE_MODE,
            variables={"input": {}},
            permissions=[permission_manage_settings],
        )
    )
    data = content["data"]["shopSettingsUpdate"]
    assert data["errors"] == [], "shouldn't have errored"

    # Should not have altered the settings
    assert data["shop"]["accountConfirmMergeMode"] == initial_setting.name
    site_settings.refresh_from_db(fields=("account_confirm_merge_mode",))
    assert site_settings.account_confirm_merge_mode == initial_setting.value


def test_shop_settings_update_account_merge_only_valid_values(
    staff_api_client,
    site_settings,
    permission_manage_settings,
):
    """Account merge mode should only allow valid enum values."""

    initial_setting = site_settings.account_confirm_merge_mode
    staff_api_client.user.user_permissions.add(permission_manage_settings)

    content = get_graphql_content_from_response(
        staff_api_client.post_graphql(
            MUTATION_UPDATE_ACCOUNT_MERGE_MODE,
            variables={"input": {"accountConfirmMergeMode": "INVALID"}},
        )
    )

    errors = content["errors"]
    assert len(errors) == 1
    assert (
        'Expected type "AccountConfirmModeEnum", found "INVALID"'
        in errors[0]["message"]
    )

    # Should not have altered the settings
    site_settings.refresh_from_db(fields=("account_confirm_merge_mode",))
    assert site_settings.account_confirm_merge_mode == initial_setting


SHOP_SETTINGS_UPDATE_STOREFRONT_TRAFFIC_MUTATION = """
    mutation updateSettings($input: ShopSettingsInput!) {
        shopSettingsUpdate(input: $input) {
            shop { allowStorefrontTraffic }
            errors { field message code }
        }
    }
"""


def test_shop_settings_update_sets_allow_storefront_traffic(
    staff_api_client, site_settings, permission_manage_settings
):
    # given
    site_settings.allow_storefront_traffic = True
    site_settings.save(update_fields=["allow_storefront_traffic"])
    set_allow_storefront_traffic_cache(True)
    variables = {"input": {"allowStorefrontTraffic": False}}

    # when
    response = staff_api_client.post_graphql(
        SHOP_SETTINGS_UPDATE_STOREFRONT_TRAFFIC_MUTATION,
        variables,
        permissions=[permission_manage_settings],
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["shopSettingsUpdate"]
    assert data["errors"] == []
    assert data["shop"]["allowStorefrontTraffic"] is False
    site_settings.refresh_from_db()
    assert site_settings.allow_storefront_traffic is False
    assert get_allow_storefront_traffic() is False


@pytest.mark.parametrize(
    ("_case", "client_fixture"),
    [
        ("staff_without_permission", "staff_api_client"),
        ("anonymous", "api_client"),
    ],
)
def test_shop_settings_update_allow_storefront_traffic_requires_permission(
    _case, client_fixture, request, site_settings
):
    # given: no MANAGE_SETTINGS granted
    assert site_settings.allow_storefront_traffic is True
    variables = {"input": {"allowStorefrontTraffic": False}}
    client = request.getfixturevalue(client_fixture)

    # when
    response = client.post_graphql(
        SHOP_SETTINGS_UPDATE_STOREFRONT_TRAFFIC_MUTATION, variables
    )

    # then
    assert_no_permission(response)
    site_settings.refresh_from_db(fields=("allow_storefront_traffic",))
    assert site_settings.allow_storefront_traffic is True


SHOP_SETTINGS_UPDATE_DEFAULT_CONTENT_LANGUAGE_MUTATION = """
    mutation updateSettings($input: ShopSettingsInput!) {
        shopSettingsUpdate(input: $input) {
            shop {
                defaultContentLanguage {
                    code
                }
            }
            errors {
                field
                message
                code
            }
        }
    }
"""


def test_shop_settings_update_sets_default_content_language(
    staff_api_client, site_settings, permission_manage_settings
):
    # given
    assert site_settings.default_content_language is None
    language = LanguageCodeEnum.DE
    variables = {"input": {"defaultContentLanguage": language.name}}

    # when
    response = staff_api_client.post_graphql(
        SHOP_SETTINGS_UPDATE_DEFAULT_CONTENT_LANGUAGE_MUTATION,
        variables,
        permissions=[permission_manage_settings],
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["shopSettingsUpdate"]
    assert data["errors"] == []
    assert data["shop"]["defaultContentLanguage"] == {"code": language.name}
    site_settings.refresh_from_db(fields=["default_content_language"])
    assert site_settings.default_content_language == language.value


def test_shop_settings_update_default_content_language_null_is_rejected(
    staff_api_client, site_settings, permission_manage_settings
):
    # given
    language = LanguageCodeEnum.DE
    site_settings.default_content_language = language.value
    site_settings.save(update_fields=["default_content_language"])
    variables = {"input": {"defaultContentLanguage": None}}

    # when
    response = staff_api_client.post_graphql(
        SHOP_SETTINGS_UPDATE_DEFAULT_CONTENT_LANGUAGE_MUTATION,
        variables,
        permissions=[permission_manage_settings],
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["shopSettingsUpdate"]
    assert data["shop"] is None
    assert len(data["errors"]) == 1
    error = data["errors"][0]
    assert error["field"] == "defaultContentLanguage"
    assert error["code"] == ShopErrorCode.REQUIRED.name
    assert error["message"] == "Default content language cannot be unset."
    site_settings.refresh_from_db(fields=["default_content_language"])
    assert site_settings.default_content_language == language.value


def test_shop_settings_update_omitted_default_content_language_is_kept(
    staff_api_client, site_settings, permission_manage_settings
):
    # given
    language = LanguageCodeEnum.DE
    site_settings.default_content_language = language.value
    site_settings.save(update_fields=["default_content_language"])
    variables = {"input": {"headerText": "Header"}}

    # when
    response = staff_api_client.post_graphql(
        SHOP_SETTINGS_UPDATE_DEFAULT_CONTENT_LANGUAGE_MUTATION,
        variables,
        permissions=[permission_manage_settings],
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["shopSettingsUpdate"]
    assert data["errors"] == []
    assert data["shop"]["defaultContentLanguage"] == {"code": language.name}


def test_shop_settings_update_default_content_language_invalid_value(
    staff_api_client, site_settings, permission_manage_settings
):
    # given
    variables = {"input": {"defaultContentLanguage": "NOT_A_LANGUAGE"}}

    # when
    response = staff_api_client.post_graphql(
        SHOP_SETTINGS_UPDATE_DEFAULT_CONTENT_LANGUAGE_MUTATION,
        variables,
        permissions=[permission_manage_settings],
        check_no_permissions=False,
    )
    content = response.json()

    # then
    assert len(content["errors"]) == 1
    assert content["errors"][0]["message"] == (
        'Variable "$input" got invalid value '
        '{"defaultContentLanguage": "NOT_A_LANGUAGE"}.\n'
        'In field "defaultContentLanguage": Expected type "LanguageCodeEnum", '
        'found "NOT_A_LANGUAGE".'
    )
    site_settings.refresh_from_db(fields=["default_content_language"])
    assert site_settings.default_content_language is None


def test_shop_settings_update_default_content_language_no_permission(
    staff_api_client, site_settings
):
    # given
    variables = {"input": {"defaultContentLanguage": LanguageCodeEnum.DE.name}}

    # when
    response = staff_api_client.post_graphql(
        SHOP_SETTINGS_UPDATE_DEFAULT_CONTENT_LANGUAGE_MUTATION, variables
    )

    # then
    assert_no_permission(response)
    site_settings.refresh_from_db(fields=["default_content_language"])
    assert site_settings.default_content_language is None


CHECKOUT_CREATE_LANGUAGE_MUTATION = """
    mutation createCheckout($input: CheckoutCreateInput!) {
        checkoutCreate(input: $input) {
            checkout {
                languageCode
            }
            errors {
                field
                code
            }
        }
    }
"""


def test_default_content_language_update_is_used_with_warm_site_cache(
    staff_api_client,
    api_client,
    site_settings,
    permission_manage_settings,
    channel_USD,
):
    # given - warm the process-wide site cache with the old (unset) value
    Site.objects.clear_cache()
    assert Site.objects.get_current().settings.default_content_language is None
    language = LanguageCodeEnum.DE
    response = staff_api_client.post_graphql(
        SHOP_SETTINGS_UPDATE_DEFAULT_CONTENT_LANGUAGE_MUTATION,
        {"input": {"defaultContentLanguage": language.name}},
        permissions=[permission_manage_settings],
    )
    assert get_graphql_content(response)["data"]["shopSettingsUpdate"]["errors"] == []

    # when
    response = api_client.post_graphql(
        CHECKOUT_CREATE_LANGUAGE_MUTATION,
        {
            "input": {
                "channel": channel_USD.slug,
                "email": "customer@example.com",
                "lines": [],
            }
        },
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["checkoutCreate"]
    assert data["errors"] == []
    assert data["checkout"]["languageCode"] == language.name
