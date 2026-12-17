import uuid
from email.headerregistry import Address
from email.utils import parseaddr
from typing import Final

from django.conf import settings
from django.contrib.sites.models import Site
from django.core.exceptions import ImproperlyConfigured
from django.core.validators import MaxLengthValidator, MinValueValidator, RegexValidator
from django.db import models

from ..core import TimePeriodType
from ..core.models import ModelWithMetadata
from ..core.units import WeightUnits
from ..core.utils.translations import Translation
from ..permission.enums import SitePermissions
from . import AccountConfirmMode, GiftCardSettingsExpiryType, PasswordLoginMode
from .error_codes import SiteErrorCode
from .patch_sites import patch_contrib_sites

patch_contrib_sites()

DEFAULT_LIMIT_QUANTITY_PER_CHECKOUT: Final[int] = 50


def email_sender_name_validators():
    return [
        RegexValidator(
            r"[\n\r]",
            inverse_match=True,
            message="New lines are not allowed.",
            code=SiteErrorCode.FORBIDDEN_CHARACTER.value,
        ),
        MaxLengthValidator(settings.DEFAULT_MAX_EMAIL_DISPLAY_NAME_LENGTH),
    ]


class SiteSettings(ModelWithMetadata):
    site = models.OneToOneField(Site, related_name="settings", on_delete=models.CASCADE)
    header_text = models.CharField(max_length=200, blank=True)
    description = models.CharField(max_length=500, blank=True)
    top_menu = models.ForeignKey(
        "menu.Menu", on_delete=models.SET_NULL, related_name="+", blank=True, null=True
    )
    bottom_menu = models.ForeignKey(
        "menu.Menu", on_delete=models.SET_NULL, related_name="+", blank=True, null=True
    )
    track_inventory_by_default = models.BooleanField(default=True)
    default_weight_unit = models.CharField(
        max_length=30,
        choices=WeightUnits.CHOICES,
        default=WeightUnits.KG,
    )
    company_address = models.ForeignKey(
        "account.Address", blank=True, null=True, on_delete=models.SET_NULL
    )
    # FIXME these values are configurable from email plugin. Not needed to be placed
    # here
    default_mail_sender_name = models.CharField(
        max_length=settings.DEFAULT_MAX_EMAIL_DISPLAY_NAME_LENGTH,
        blank=True,
        default="",
        validators=email_sender_name_validators(),
    )
    default_mail_sender_address = models.EmailField(blank=True, null=True)
    enable_account_confirmation_by_email = models.BooleanField(default=True)
    allow_login_without_confirmation = models.BooleanField(default=False)
    password_login_mode = models.CharField(
        max_length=32,
        choices=PasswordLoginMode.CHOICES,
        default=PasswordLoginMode.ENABLED,
        db_default=PasswordLoginMode.ENABLED,
    )
    customer_set_password_url = models.CharField(max_length=255, blank=True, null=True)
    fulfillment_auto_approve = models.BooleanField(default=True)
    fulfillment_allow_unpaid = models.BooleanField(default=True)
    allow_storefront_traffic = models.BooleanField(default=True, db_default=True)
    # Language of the untranslated (base) content, e.g. product names.
    # Null means the merchant has not set it yet.
    default_content_language = models.CharField(
        max_length=35, choices=settings.LANGUAGES, blank=True, null=True
    )
    preserve_all_address_fields = models.BooleanField(
        default=False,
        db_default=False,
    )

    # Duration in minutes
    reserve_stock_duration_anonymous_user = models.IntegerField(blank=True, null=True)
    reserve_stock_duration_authenticated_user = models.IntegerField(
        blank=True, null=True
    )

    limit_quantity_per_checkout = models.IntegerField(
        blank=True,
        null=True,
        default=DEFAULT_LIMIT_QUANTITY_PER_CHECKOUT,
        validators=[MinValueValidator(1)],
    )

    # gift card settings
    gift_card_expiry_type = models.CharField(
        max_length=32,
        choices=GiftCardSettingsExpiryType.CHOICES,
        default=GiftCardSettingsExpiryType.NEVER_EXPIRE,
    )
    gift_card_expiry_period_type = models.CharField(
        max_length=32, choices=TimePeriodType.CHOICES, null=True, blank=True
    )
    gift_card_expiry_period = models.PositiveIntegerField(null=True, blank=True)

    # refund settings
    refund_reason_reference_type = models.ForeignKey(
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        to="page.PageType",
        related_name="+",
    )

    # return settings
    return_reason_reference_type = models.ForeignKey(
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        to="page.PageType",
        related_name="+",
    )

    # usage telemetry
    instance_id = models.UUIDField(
        default=uuid.uuid4,
        null=True,
        blank=True,
    )
    usage_telemetry_reported_at = models.DateTimeField(null=True, blank=True)

    account_confirm_merge_mode = models.CharField(
        max_length=30,
        choices=AccountConfirmMode.CHOICES,
        default=(
            AccountConfirmMode.REQUIRE_PASSWORD
            if settings.ACCOUNT_CONFIRM_ASSOCIATE_ANONYMOUS_OBJECTS
            else AccountConfirmMode.MERGE_DISABLED
        ),
    )

    # deprecated
    charge_taxes_on_shipping = models.BooleanField(default=True)
    include_taxes_in_prices = models.BooleanField(default=True)
    display_gross_prices = models.BooleanField(default=True)

    # legacy settings
    use_legacy_update_webhook_emission = models.BooleanField(
        default=False,
        db_default=True,
        help_text=(
            "When enabled, update webhooks (e.g. `customerUpdated`,"
            "`productVariantUpdated`) are sent even when only metadata changes. "
            "When disabled, update webhooks are not sent for metadata-only changes; "
            "only metadata-specific webhooks (e.g., `customerMetadataUpdated`, "
            "`productVariantMetadataUpdated`) are sent."
        ),
    )
    use_legacy_shipping_zone_stock_availability = models.BooleanField(
        default=False,
        db_default=True,
    )

    class Meta:
        permissions = (
            (SitePermissions.MANAGE_SETTINGS.codename, "Manage settings."),
            (SitePermissions.MANAGE_TRANSLATIONS.codename, "Manage translations."),
        )

    def get_default_language_code(self) -> str:
        """Return the language code to use when a client doesn't provide one."""
        return self.default_content_language or settings.LANGUAGE_CODE

    @property
    def default_from_email(self) -> str:
        sender_name: str = self.default_mail_sender_name
        sender_address: str | None = self.default_mail_sender_address

        if not sender_address:
            sender_address = settings.DEFAULT_FROM_EMAIL

            if not sender_address:
                raise ImproperlyConfigured("No sender email address has been set-up")

            sender_name, sender_address = parseaddr(sender_address)

        # Note: we only want to format the address in accordance to RFC 5322
        # but our job is not to sanitize the values. The sanitized value, encoding, etc.
        # will depend on the email backend being used.
        #
        # Refer to email.header.Header and django.core.mail.message.sanitize_address.
        value = str(Address(sender_name, addr_spec=sender_address))
        return value


class SiteSettingsTranslation(Translation):
    site_settings = models.ForeignKey(
        SiteSettings, related_name="translations", on_delete=models.CASCADE
    )
    header_text = models.CharField(max_length=200, blank=True)
    description = models.CharField(max_length=500, blank=True)

    class Meta:
        unique_together = (("language_code", "site_settings"),)

    def __repr__(self):
        class_ = type(self)
        return f"{class_.__name__}(pk={self.pk!r}, site_settings_pk={self.site_settings_id!r})"

    def get_translated_object_id(self):
        return "Shop", self.site_settings_id

    def get_translated_keys(self):
        return {
            "header_text": self.header_text,
            "description": self.description,
        }
