import graphene
from django.core.exceptions import ValidationError

from ....core.error_codes import ShopErrorCode
from ....core.jwt import JWT_SALEOR_OWNER_NAME
from ....core.utils.url import validate_storefront_url
from ....permission.enums import SitePermissions
from ....site import PasswordLoginMode
from ....site.models import DEFAULT_LIMIT_QUANTITY_PER_CHECKOUT
from ....webhook.event_types import WebhookEventAsyncType
from ...core import ResolveInfo
from ...core.descriptions import ADDED_IN_323, DEPRECATED_IN_3X_INPUT
from ...core.doc_category import DOC_CATEGORY_SHOP
from ...core.enums import LanguageCodeEnum, WeightUnitsEnum
from ...core.mutations import BaseMutation
from ...core.types import ShopError
from ...core.types import common as common_types
from ...core.utils import WebhookEventInfo
from ...meta.inputs import MetadataInput, MetadataInputDescription
from ...plugins.dataloaders import get_plugin_manager_promise
from ...site.dataloaders import get_site_promise
from ...storefront_traffic import set_allow_storefront_traffic_cache
from ..enums import AccountConfirmModeEnum, PasswordLoginModeEnum
from ..types import Shop


class ShopSettingsInput(graphene.InputObjectType):
    name = graphene.String(description="Shop's name." + ADDED_IN_323)
    header_text = graphene.String(description="Header text.")
    description = graphene.String(description="SEO description.")
    track_inventory_by_default = graphene.Boolean(
        description=(
            "This field is used as a default value for `ProductVariant.trackInventory`."
        )
    )
    default_weight_unit = WeightUnitsEnum(description="Default weight unit.")
    fulfillment_auto_approve = graphene.Boolean(
        description="Enable automatic approval of all new fulfillments."
    )
    fulfillment_allow_unpaid = graphene.Boolean(
        description="Enable ability to approve fulfillments which are unpaid."
    )
    default_mail_sender_name = graphene.String(
        description="Default email sender's name."
    )
    default_mail_sender_address = graphene.String(
        description="Default email sender's address."
    )
    customer_set_password_url = graphene.String(
        description="URL of a view where customers can set their password."
    )
    reserve_stock_duration_anonymous_user = graphene.Int(
        description=(
            "Default number of minutes stock will be reserved for "
            "anonymous checkout. Enter 0 or null to disable."
        )
    )
    reserve_stock_duration_authenticated_user = graphene.Int(
        description=(
            "Default number of minutes stock will be reserved for "
            "authenticated checkout. Enter 0 or null to disable."
        )
    )
    limit_quantity_per_checkout = graphene.Int(
        description=(
            "Default number of maximum line quantity "
            "in single checkout. Minimum possible value is 1, default "
            f"value is {DEFAULT_LIMIT_QUANTITY_PER_CHECKOUT}."
        )
    )

    enable_account_confirmation_by_email = graphene.Boolean(
        description="Enable automatic account confirmation by email."
    )
    allow_login_without_confirmation = graphene.Boolean(
        description="Enable possibility to login without account confirmation."
    )
    allow_storefront_traffic = graphene.Boolean(
        description=(
            "Determines whether the GraphQL API accepts storefront requests "
            "(anonymous requests and authenticated non-staff customers). When "
            "disabled, only apps and staff users may call the API directly; all "
            "other requests are rejected with an HTTP 401 and the "
            "`STOREFRONT_TRAFFIC_NOT_ALLOWED` error code." + ADDED_IN_323
        ),
    )
    default_content_language = LanguageCodeEnum(
        description=(
            "Language of the untranslated (base) content, such as product names "
            "and descriptions. Clients should use the base fields for this language "
            "instead of looking for translations. Once set, it can be changed but not "
            "unset; `null` is rejected. When not set, Saleor uses `EN` "
            "as the fallback language for new checkouts, orders, and customers that "
            "don't provide a language code." + ADDED_IN_323
        ),
    )
    metadata = common_types.NonNullList(
        MetadataInput,
        description="Shop public metadata. "
        f"{MetadataInputDescription.PUBLIC_METADATA_INPUT}",
        required=False,
    )
    private_metadata = common_types.NonNullList(
        MetadataInput,
        description="Shop private metadata. "
        f"{MetadataInputDescription.PRIVATE_METADATA_INPUT}",
        required=False,
    )
    preserve_all_address_fields = graphene.Boolean(
        description=(
            "When enabled, address fields that are not valid for a given country "
            "(according to Google's i18n address data) will be preserved instead of "
            "being removed during validation. Validation errors are still returned."
        ),
    )
    password_login_mode = PasswordLoginModeEnum(
        description="Controls whether password-based authentication is allowed."
        + ADDED_IN_323,
    )
    use_legacy_shipping_zone_stock_availability = graphene.Boolean(
        description=(
            "When enabled, stock availability is filtered by shipping zones "
            "and the destination address (legacy behavior). "
            "When disabled, stock availability is determined only by the direct "
            "warehouse-channel link, ignoring shipping zones." + ADDED_IN_323
        ),
    )

    # deprecated
    include_taxes_in_prices = graphene.Boolean(
        description=(
            f"Include taxes in prices. {DEPRECATED_IN_3X_INPUT} Use "
            "`taxConfigurationUpdate` mutation to configure this setting per channel "
            "or country."
        )
    )
    display_gross_prices = graphene.Boolean(
        description=(
            f"Display prices with tax in store. {DEPRECATED_IN_3X_INPUT} Use "
            "`taxConfigurationUpdate` mutation to configure this setting per channel "
            "or country."
        )
    )
    charge_taxes_on_shipping = graphene.Boolean(
        description=(
            f"Charge taxes on shipping. {DEPRECATED_IN_3X_INPUT} To enable taxes for "
            "a shipping method, assign a tax class to the shipping method with "
            "`shippingPriceCreate` or `shippingPriceUpdate` mutations."
        ),
    )
    # legacy settings
    use_legacy_update_webhook_emission = graphene.Boolean(
        description=(
            "Use legacy update webhook emission. "
            "When enabled, update webhooks (e.g. `customerUpdated`,"
            "`productVariantUpdated`) are sent even when only metadata changes. "
            "When disabled, update webhooks are not sent for metadata-only changes; "
            "only metadata-specific webhooks (e.g., `customerMetadataUpdated`, "
            "`productVariantMetadataUpdated`) are sent." + DEPRECATED_IN_3X_INPUT
        ),
    )

    account_confirm_merge_mode = AccountConfirmModeEnum(
        description=(
            "Controls the method used for merging existing orders and giftcards "
            "when password-based authentication is used. "
            "Learn more at "
            "https://docs.saleor.io/upgrade-guides/core/migrate-account-merging"
        ),
    )


class ShopSettingsUpdate(BaseMutation):
    shop = graphene.Field(Shop, description="Updated shop.")

    class Arguments:
        input = ShopSettingsInput(
            description="Fields required to update shop settings.", required=True
        )

    class Meta:
        description = "Updates shop settings."
        doc_category = DOC_CATEGORY_SHOP
        permissions = (SitePermissions.MANAGE_SETTINGS,)
        error_type_class = ShopError
        error_type_field = "shop_errors"
        support_meta_field = True
        support_private_meta_field = True
        webhook_events_info = [
            WebhookEventInfo(
                type=WebhookEventAsyncType.SHOP_METADATA_UPDATED,
                description=(
                    "Optionally triggered when public or private metadata is updated."
                ),
            ),
        ]

    @classmethod
    def _validate_password_login_mode_restriction(cls, info, data):
        if "password_login_mode" in data and data["password_login_mode"] in (
            PasswordLoginMode.DISABLED,
            PasswordLoginMode.CUSTOMERS_ONLY,
        ):
            decoded_token = info.context.decoded_auth_token or {}
            if decoded_token.get("owner") == JWT_SALEOR_OWNER_NAME:
                raise ValidationError(
                    {
                        "password_login_mode": ValidationError(
                            "Cannot restrict password login while authenticated "
                            "with a password.",
                            code=ShopErrorCode.PASSWORD_AUTH_RESTRICTION.value,
                        )
                    }
                )

    @classmethod
    def clean_input(cls, info, _instance, data):
        cls._validate_password_login_mode_restriction(info, data)

        if data.get("customer_set_password_url"):
            try:
                validate_storefront_url(data["customer_set_password_url"])
            except ValidationError as e:
                raise ValidationError(
                    {"customer_set_password_url": e},
                    code=ShopErrorCode.INVALID.value,
                ) from e

        if (
            "default_content_language" in data
            and data["default_content_language"] is None
        ):
            raise ValidationError(
                {
                    "default_content_language": ValidationError(
                        "Default content language cannot be unset.",
                        code=ShopErrorCode.REQUIRED.value,
                    )
                }
            )

        if "reserve_stock_duration_anonymous_user" in data:
            new_value = data["reserve_stock_duration_anonymous_user"]
            if not new_value or new_value < 1:
                data["reserve_stock_duration_anonymous_user"] = None
        if "reserve_stock_duration_authenticated_user" in data:
            new_value = data["reserve_stock_duration_authenticated_user"]
            if not new_value or new_value < 1:
                data["reserve_stock_duration_authenticated_user"] = None
        if "limit_quantity_per_checkout" in data:
            new_value = data["limit_quantity_per_checkout"]
            if new_value is not None and new_value < 1:
                raise ValidationError(
                    {
                        "limit_quantity_per_checkout": ValidationError(
                            "Quantity limit cannot be lower than 1.",
                            code=ShopErrorCode.INVALID.value,
                        )
                    }
                )
            if not new_value:
                data["limit_quantity_per_checkout"] = None

        return data

    @classmethod
    def construct_instance(cls, instance, cleaned_data):
        for field_name, desired_value in cleaned_data.items():
            current_value = getattr(instance, field_name)
            if current_value != desired_value:
                setattr(instance, field_name, desired_value)
        return instance

    @classmethod
    def perform_mutation(cls, _root, info: ResolveInfo, /, **data):
        site = get_site_promise(info.context).get()
        instance = site.settings
        data = data.get("input")
        cleaned_input = cls.clean_input(info, instance, data)

        metadata_list: list[MetadataInput] = cleaned_input.pop("metadata", None)
        private_metadata_list: list[MetadataInput] = cleaned_input.pop(
            "private_metadata", None
        )

        metadata_collection = cls.create_metadata_from_graphql_input(
            metadata_list, error_field_name="metadata"
        )
        private_metadata_collection = cls.create_metadata_from_graphql_input(
            private_metadata_list, error_field_name="private_metadata"
        )

        old_metadata = dict(instance.metadata)
        old_private_metadata = dict(instance.private_metadata)

        # `name` is stored on the `Site` object, not on `SiteSettings`, so it must
        # be popped before `construct_instance` runs over the remaining input.
        name = cleaned_input.pop("name", None)
        if name is not None and site.name != name:
            site.name = name
            cls.clean_instance(info, site)
            site.save(update_fields=["name"])

        should_update_storefront_traffic_cache = (
            "allow_storefront_traffic" in cleaned_input
        )
        instance = cls.construct_instance(instance, cleaned_input)
        cls.validate_and_update_metadata(
            instance, metadata_collection, private_metadata_collection
        )
        cls.clean_instance(info, instance)
        instance.save()

        if should_update_storefront_traffic_cache:
            # Note: we do not use any locks here as we do not expect any use-case
            #       where this mutation would be called concurrently with different
            #       modes.
            set_allow_storefront_traffic_cache(instance.allow_storefront_traffic)

        if (
            instance.metadata != old_metadata
            or instance.private_metadata != old_private_metadata
        ):
            manager = get_plugin_manager_promise(info.context).get()
            cls.call_event(manager.shop_metadata_updated, instance)

        return ShopSettingsUpdate(shop=Shop())
