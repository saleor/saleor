from typing import Final

import graphene
from django.conf import settings

from ...account import error_codes as account_error_codes
from ...app import error_codes as app_error_codes
from ...attribute import error_codes as attribute_error_codes
from ...channel import error_codes as channel_error_codes
from ...checkout import error_codes as checkout_error_codes
from ...core import JobStatus, TimePeriodType
from ...core import error_codes as core_error_codes
from ...core.units import (
    AreaUnits,
    DistanceUnits,
    MeasurementUnits,
    VolumeUnits,
    WeightUnits,
)
from ...csv import error_codes as csv_error_codes
from ...discount import PromoCodeRejectionReason as promo_code_rejection_reason
from ...discount import error_codes as discount_error_codes
from ...giftcard import error_codes as giftcard_error_codes
from ...invoice import error_codes as invoice_error_codes
from ...menu import error_codes as menu_error_codes
from ...order import error_codes as order_error_codes
from ...page import error_codes as page_error_codes
from ...payment import error_codes as payment_error_codes
from ...permission.enums import AppPermission, get_permissions_enum_list
from ...plugins import error_codes as plugin_error_codes
from ...product import error_codes as product_error_codes
from ...shipping import error_codes as shipping_error_codes
from ...site import error_codes as site_error_codes
from ...thumbnail import IconThumbnailFormat, ThumbnailFormat, ThumbnailSizeRounding
from ...translations import error_codes as translatable_error_codes
from ...warehouse import error_codes as warehouse_error_codes
from ...webhook import error_codes as webhook_error_codes
from ..notifications import error_codes as external_notifications_error_codes
from .descriptions import ADDED_IN_323, DEPRECATED_PREORDER
from .doc_category import (
    DOC_CATEGORY_APPS,
    DOC_CATEGORY_ATTRIBUTES,
    DOC_CATEGORY_CHANNELS,
    DOC_CATEGORY_CHECKOUT,
    DOC_CATEGORY_DISCOUNTS,
    DOC_CATEGORY_GIFT_CARDS,
    DOC_CATEGORY_ORDERS,
    DOC_CATEGORY_PAGES,
    DOC_CATEGORY_PAYMENTS,
    DOC_CATEGORY_PRODUCTS,
    DOC_CATEGORY_SHIPPING,
    DOC_CATEGORY_SHOP,
    DOC_CATEGORY_USERS,
    DOC_CATEGORY_WEBHOOKS,
)
from .utils import str_to_enum


class OrderDirection(graphene.Enum):
    ASC = ""
    DESC = "-"

    @property
    def description(self):
        # Disable all the no-member violations in this function
        # pylint: disable=no-member
        if self == OrderDirection.ASC:
            return "Specifies an ascending sort order."
        if self == OrderDirection.DESC:
            return "Specifies a descending sort order."
        raise ValueError(f"Unsupported enum value: {self.value}")


class ReportingPeriod(graphene.Enum):
    TODAY = "TODAY"
    THIS_MONTH = "THIS_MONTH"


def to_enum(enum_cls, *, type_name=None, **options) -> graphene.Enum:
    """Create a Graphene enum from a class containing a set of options.

    :param enum_cls:
        The class to build the enum from.
    :param type_name:
        The name of the type. Default is the class name + 'Enum'.
    :param options:
        - description:
            Contains the type description (default is the class's docstring)
        - deprecation_reason:
            Contains the deprecation reason.
            The default is enum_cls.__deprecation_reason__ or None.
    :return:
    """

    deprecation_reason = getattr(enum_cls, "__deprecation_reason__", None)
    if deprecation_reason:
        options.setdefault("deprecation_reason", deprecation_reason)

    type_name = type_name or (enum_cls.__name__ + "Enum")
    enum_data = [(str_to_enum(code.upper()), code) for code, name in enum_cls.CHOICES]
    return graphene.Enum(type_name, enum_data, **options)


def __language_code_enum_description(enum):
    if not enum:
        return "Language code enum. It contains all the languages supported by Saleor."
    for code, name in settings.LANGUAGES:
        if enum.value == code:
            return name
    return None


LanguageCodeEnum = graphene.Enum(
    "LanguageCodeEnum",
    [(lang[0].replace("-", "_").upper(), lang[0]) for lang in settings.LANGUAGES],
    description=__language_code_enum_description,
)


JobStatusEnum: Final[graphene.Enum] = to_enum(JobStatus)


def permission_enum_deprecation_reason(enum):
    if enum.value == AppPermission.MANAGE_OBSERVABILITY.value:
        return (
            "The observability feature is no longer supported. "
            "This permission will be removed in Saleor 3.24."
        )
    return None


PermissionEnum: Final[graphene.Enum] = graphene.Enum(
    "PermissionEnum",
    get_permissions_enum_list(),
    deprecation_reason=permission_enum_deprecation_reason,
)
PermissionEnum.doc_category = DOC_CATEGORY_USERS

TimePeriodTypeEnum: Final[graphene.Enum] = to_enum(TimePeriodType)
ThumbnailFormatEnum: Final[graphene.Enum] = to_enum(ThumbnailFormat)
IconThumbnailFormatEnum: Final[graphene.Enum] = to_enum(
    IconThumbnailFormat,
    type_name="IconThumbnailFormatEnum",
    description=IconThumbnailFormat.__doc__,
)


class ThumbnailSizeRoundingEnum(graphene.Enum):
    class Meta:
        enum = ThumbnailSizeRounding
        description = (
            "Determines how a requested size is matched to an available thumbnail "
            "size: 32, 64, 128, 256, 512, 1024, 2048, 4096.\n\n"
            "NEAREST - the closest available size; it may be smaller than "
            "requested.\n"
            "UP - the smallest available size not smaller than requested, so the "
            "image is never smaller than requested unless the original is smaller "
            "or the requested size exceeds 4096." + ADDED_IN_323
        )


# unit enums
MeasurementUnitsEnum: Final[graphene.Enum] = to_enum(MeasurementUnits)
DistanceUnitsEnum: Final[graphene.Enum] = to_enum(DistanceUnits)
AreaUnitsEnum: Final[graphene.Enum] = to_enum(AreaUnits)
VolumeUnitsEnum: Final[graphene.Enum] = to_enum(VolumeUnits)
WeightUnitsEnum: Final[graphene.Enum] = to_enum(WeightUnits)
unit_enums = [DistanceUnitsEnum, AreaUnitsEnum, VolumeUnitsEnum, WeightUnitsEnum]


class ErrorPolicy:
    IGNORE_FAILED = "ignore_failed"
    REJECT_EVERYTHING = "reject_everything"
    REJECT_FAILED_ROWS = "reject_failed_rows"

    CHOICES = [
        (IGNORE_FAILED, "Ignore failed"),
        (REJECT_EVERYTHING, "Reject everything"),
        (REJECT_FAILED_ROWS, "Reject failed rows"),
    ]


def error_policy_enum_description(enum):
    if enum == ErrorPolicyEnum.IGNORE_FAILED:
        return (
            "Save what is possible within a single row. If there are errors in an "
            "input data row, try to save it partially and skip the invalid part."
        )
    if enum == ErrorPolicyEnum.REJECT_FAILED_ROWS:
        return "Reject rows with errors."
    if enum == ErrorPolicyEnum.REJECT_EVERYTHING:
        return "Reject all rows if there is at least one error in any of them."
    return None


ErrorPolicyEnum: Final[graphene.Enum] = to_enum(
    ErrorPolicy, description=error_policy_enum_description
)

AccountErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    account_error_codes.AccountErrorCode
)
AccountErrorCode.doc_category = DOC_CATEGORY_USERS

AppErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    app_error_codes.AppErrorCode
)
AppErrorCode.doc_category = DOC_CATEGORY_APPS

AttributeErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    attribute_error_codes.AttributeErrorCode
)
AttributeErrorCode.doc_category = DOC_CATEGORY_ATTRIBUTES


AttributeBulkCreateErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    attribute_error_codes.AttributeBulkCreateErrorCode
)
AttributeBulkCreateErrorCode.doc_category = DOC_CATEGORY_ATTRIBUTES


AttributeBulkUpdateErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    attribute_error_codes.AttributeBulkUpdateErrorCode
)
AttributeBulkUpdateErrorCode.doc_category = DOC_CATEGORY_ATTRIBUTES


AttributeTranslateErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    translatable_error_codes.AttributeTranslateErrorCode
)
AttributeTranslateErrorCode.doc_category = DOC_CATEGORY_ATTRIBUTES

AttributeValueTranslateErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    translatable_error_codes.AttributeValueTranslateErrorCode
)
AttributeValueTranslateErrorCode.doc_category = DOC_CATEGORY_ATTRIBUTES

ChannelErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    channel_error_codes.ChannelErrorCode
)
ChannelErrorCode.doc_category = DOC_CATEGORY_CHANNELS

CheckoutErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    checkout_error_codes.CheckoutErrorCode
)
CheckoutErrorCode.doc_category = DOC_CATEGORY_CHECKOUT

CustomerBulkUpdateErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    account_error_codes.CustomerBulkUpdateErrorCode
)
CustomerBulkUpdateErrorCode.doc_category = DOC_CATEGORY_USERS

CustomerTypeAssignAttributesErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    account_error_codes.CustomerTypeAssignAttributesErrorCode
)
CustomerTypeAssignAttributesErrorCode.doc_category = DOC_CATEGORY_USERS

CustomerTypeUnassignAttributesErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    account_error_codes.CustomerTypeUnassignAttributesErrorCode
)
CustomerTypeUnassignAttributesErrorCode.doc_category = DOC_CATEGORY_USERS

CustomerTypeCreateErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    account_error_codes.CustomerTypeCreateErrorCode
)
CustomerTypeCreateErrorCode.doc_category = DOC_CATEGORY_USERS

CustomerTypeUpdateErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    account_error_codes.CustomerTypeUpdateErrorCode
)
CustomerTypeUpdateErrorCode.doc_category = DOC_CATEGORY_USERS

CustomerTypeDeleteErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    account_error_codes.CustomerTypeDeleteErrorCode
)
CustomerTypeDeleteErrorCode.doc_category = DOC_CATEGORY_USERS

StaffForcePasswordResetErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    account_error_codes.StaffForcePasswordResetErrorCode
)
StaffForcePasswordResetErrorCode.doc_category = DOC_CATEGORY_USERS

CustomerTypeReorderAttributesErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    account_error_codes.CustomerTypeReorderAttributesErrorCode
)
CustomerTypeReorderAttributesErrorCode.doc_category = DOC_CATEGORY_USERS

ExternalNotificationTriggerErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    external_notifications_error_codes.ExternalNotificationErrorCodes
)
ExportErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    csv_error_codes.ExportErrorCode
)

DiscountErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    discount_error_codes.DiscountErrorCode
)
DiscountErrorCode.doc_category = DOC_CATEGORY_DISCOUNTS

VoucherCodeBulkDeleteErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    discount_error_codes.VoucherCodeBulkDeleteErrorCode
)
VoucherCodeBulkDeleteErrorCode.doc_category = DOC_CATEGORY_DISCOUNTS


def promo_code_rejection_reason_description(enum):
    if enum is None:
        return (
            "The specific reason why a promo code cannot be applied. "
            "A code that has not been proven usable yet is only ever reported "
            "as `NOT_FOUND`, `EXPIRED` or `USAGE_LIMIT_REACHED`, so that a "
            "rejected code cannot be told apart from one that does not exist. "
            "The reason never depends on the caller's permissions."
        )
    return {
        promo_code_rejection_reason.NOT_FOUND: (
            "No promo code matches the given code. Also reported in place of a "
            "reason that may not be disclosed, so this value does not prove "
            "that no voucher or gift card exists with that code."
        ),
        promo_code_rejection_reason.EXPIRED: (
            "The voucher's end date, or the gift card's expiry date, is in the past."
        ),
        promo_code_rejection_reason.USAGE_LIMIT_REACHED: (
            "The voucher's total usage limit, summed over all of its codes, is "
            "exhausted, or a single-use code was already redeemed."
        ),
        promo_code_rejection_reason.NOT_APPLICABLE: (
            "The promo code exists but cannot be used here. Reported when the "
            "reason is specific to the code's configuration rather than to "
            "something the customer can change: a voucher limited to staff, to "
            "other countries, to another channel or to one use per customer, "
            "or a gift card restricted to another customer."
        ),
        promo_code_rejection_reason.MIN_SPENT_NOT_REACHED: (
            "The order value is below the voucher's minimum. "
            "Populates the `minSpent` field."
        ),
        promo_code_rejection_reason.MIN_QUANTITY_NOT_REACHED: (
            "The order contains fewer items than the voucher's minimum. "
            "Populates the `minCheckoutItemsQuantity` field."
        ),
        promo_code_rejection_reason.CUSTOMER_EMAIL_REQUIRED: (
            "The voucher is limited to one use per customer, so a customer email "
            "must be set on the checkout before it can be applied."
        ),
        promo_code_rejection_reason.SHIPPING_NOT_REQUIRED: (
            "The voucher applies to shipping, but nothing in the order requires "
            "shipping."
        ),
        promo_code_rejection_reason.DELIVERY_METHOD_NOT_SET: (
            "The voucher applies to shipping, but no delivery method is selected "
            "yet. Selecting one may make the voucher applicable."
        ),
        promo_code_rejection_reason.NO_ELIGIBLE_PRODUCTS: (
            "The voucher applies to specific products, collections or categories, "
            "and none of the ordered lines match."
        ),
        promo_code_rejection_reason.NO_LONGER_AVAILABLE: (
            "The promo code was applicable when it was added to the checkout, "
            "but is no longer available."
        ),
    }.get(enum)


PromoCodeRejectionReason: Final[graphene.Enum] = graphene.Enum.from_enum(
    promo_code_rejection_reason,
    description=promo_code_rejection_reason_description,
)
PromoCodeRejectionReason.doc_category = DOC_CATEGORY_DISCOUNTS

PluginErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    plugin_error_codes.PluginErrorCode
)

GiftCardErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    giftcard_error_codes.GiftCardErrorCode
)
GiftCardErrorCode.doc_category = DOC_CATEGORY_GIFT_CARDS

MenuErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    menu_error_codes.MenuErrorCode
)

OrderSettingsErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    site_error_codes.OrderSettingsErrorCode
)
OrderSettingsErrorCode.doc_category = DOC_CATEGORY_ORDERS

GiftCardSettingsErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    site_error_codes.GiftCardSettingsErrorCode
)
GiftCardSettingsErrorCode.doc_category = DOC_CATEGORY_GIFT_CARDS

RefundSettingsErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    site_error_codes.RefundSettingsErrorCode
)
RefundSettingsErrorCode.doc_category = DOC_CATEGORY_SHOP

ReturnSettingsErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    site_error_codes.ReturnSettingsErrorCode
)
ReturnSettingsErrorCode.doc_category = DOC_CATEGORY_SHOP

MetadataErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    core_error_codes.MetadataErrorCode
)

OrderErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    order_error_codes.OrderErrorCode
)
OrderErrorCode.doc_category = DOC_CATEGORY_ORDERS
OrderBulkCreateErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    order_error_codes.OrderBulkCreateErrorCode
)

InvoiceErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    invoice_error_codes.InvoiceErrorCode
)
InvoiceErrorCode.doc_category = DOC_CATEGORY_ORDERS

PageErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    page_error_codes.PageErrorCode
)
PageErrorCode.doc_category = DOC_CATEGORY_PAGES

PaymentErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    payment_error_codes.PaymentErrorCode
)
PaymentErrorCode.doc_category = DOC_CATEGORY_PAYMENTS


ProductTranslateErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    translatable_error_codes.ProductTranslateErrorCode
)
ProductTranslateErrorCode.doc_category = DOC_CATEGORY_PRODUCTS


ProductMediaTranslateErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    translatable_error_codes.ProductMediaTranslateErrorCode
)
ProductMediaTranslateErrorCode.doc_category = DOC_CATEGORY_PRODUCTS


ProductVariantTranslateErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    translatable_error_codes.ProductVariantTranslateErrorCode
)
ProductVariantTranslateErrorCode.doc_category = DOC_CATEGORY_PRODUCTS


TransactionCreateErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    payment_error_codes.TransactionCreateErrorCode
)
TransactionCreateErrorCode.doc_category = DOC_CATEGORY_PAYMENTS

TransactionUpdateErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    payment_error_codes.TransactionUpdateErrorCode
)
TransactionUpdateErrorCode.doc_category = DOC_CATEGORY_PAYMENTS

TransactionRequestActionErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    payment_error_codes.TransactionRequestActionErrorCode
)
TransactionRequestActionErrorCode.doc_category = DOC_CATEGORY_PAYMENTS

TransactionRequestRefundForGrantedRefundErrorCode: Final[graphene.Enum] = (
    graphene.Enum.from_enum(
        payment_error_codes.TransactionRequestRefundForGrantedRefundErrorCode
    )
)
TransactionRequestRefundForGrantedRefundErrorCode.doc_category = DOC_CATEGORY_PAYMENTS
TransactionEventReportErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    payment_error_codes.TransactionEventReportErrorCode
)
TransactionEventReportErrorCode.doc_category = DOC_CATEGORY_PAYMENTS

TransactionInitializeErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    payment_error_codes.TransactionInitializeErrorCode
)
TransactionInitializeErrorCode.doc_category = DOC_CATEGORY_PAYMENTS

TransactionProcessErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    payment_error_codes.TransactionProcessErrorCode
)
TransactionProcessErrorCode.doc_category = DOC_CATEGORY_PAYMENTS

PaymentGatewayConfigErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    payment_error_codes.PaymentGatewayConfigErrorCode
)
PaymentGatewayConfigErrorCode.doc_category = DOC_CATEGORY_PAYMENTS

PaymentGatewayInitializeErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    payment_error_codes.PaymentGatewayInitializeErrorCode
)
PaymentGatewayInitializeErrorCode.doc_category = DOC_CATEGORY_PAYMENTS

StoredPaymentMethodRequestDeleteErrorCode: Final[graphene.Enum] = (
    graphene.Enum.from_enum(
        payment_error_codes.StoredPaymentMethodRequestDeleteErrorCode
    )
)
StoredPaymentMethodRequestDeleteErrorCode.doc_category = DOC_CATEGORY_PAYMENTS

PaymentGatewayInitializeTokenizationErrorCode: Final[graphene.Enum] = (
    graphene.Enum.from_enum(
        payment_error_codes.PaymentGatewayInitializeTokenizationErrorCode
    )
)
PaymentGatewayInitializeTokenizationErrorCode.doc_category = DOC_CATEGORY_PAYMENTS

PaymentMethodInitializeTokenizationErrorCode: Final[graphene.Enum] = (
    graphene.Enum.from_enum(
        payment_error_codes.PaymentMethodInitializeTokenizationErrorCode
    )
)
PaymentMethodInitializeTokenizationErrorCode.doc_category = DOC_CATEGORY_PAYMENTS

PaymentMethodProcessTokenizationErrorCode: Final[graphene.Enum] = (
    graphene.Enum.from_enum(
        payment_error_codes.PaymentMethodProcessTokenizationErrorCode
    )
)
PaymentMethodProcessTokenizationErrorCode.doc_category = DOC_CATEGORY_PAYMENTS

PermissionGroupErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    account_error_codes.PermissionGroupErrorCode
)
PermissionGroupErrorCode.doc_category = DOC_CATEGORY_USERS


def product_error_code_deprecation_reason(enum):
    preorder_code = (
        product_error_codes.ProductErrorCode.PREORDER_VARIANT_CANNOT_BE_DEACTIVATED
    )
    if enum == preorder_code:
        return DEPRECATED_PREORDER
    return None


ProductErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    product_error_codes.ProductErrorCode,
    deprecation_reason=product_error_code_deprecation_reason,
)
ProductErrorCode.doc_category = DOC_CATEGORY_PRODUCTS

ProductBulkCreateErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    product_error_codes.ProductBulkCreateErrorCode
)
ProductBulkCreateErrorCode.doc_category = DOC_CATEGORY_PRODUCTS

ProductVariantBulkErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    product_error_codes.ProductVariantBulkErrorCode
)
ProductVariantBulkErrorCode.doc_category = DOC_CATEGORY_PRODUCTS


def collection_error_deprecation_reason(enum):
    if enum == CollectionErrorCode.CANNOT_MANAGE_PRODUCT_WITHOUT_VARIANT:
        return (
            "Products without variants can now be assigned to collections. "
            "This error will never be returned."
        )
    return None


CollectionErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    product_error_codes.CollectionErrorCode,
    deprecation_reason=collection_error_deprecation_reason,
)
CollectionErrorCode.doc_category = DOC_CATEGORY_PRODUCTS

SendConfirmationEmailErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    account_error_codes.SendConfirmationEmailErrorCode
)
SendConfirmationEmailErrorCode.doc_category = DOC_CATEGORY_USERS

ShopErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    core_error_codes.ShopErrorCode
)

ShippingErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    shipping_error_codes.ShippingErrorCode
)
ShippingErrorCode.doc_category = DOC_CATEGORY_SHIPPING

DeliveryOptionsCalculateErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    shipping_error_codes.DeliveryOptionsCalculateErrorCode
)
DeliveryOptionsCalculateErrorCode.doc_category = DOC_CATEGORY_SHIPPING

StockErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    warehouse_error_codes.StockErrorCode
)
StockErrorCode.doc_category = DOC_CATEGORY_PRODUCTS

StockBulkUpdateErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    warehouse_error_codes.StockBulkUpdateErrorCode
)
StockBulkUpdateErrorCode.doc_category = DOC_CATEGORY_PRODUCTS

UploadErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    core_error_codes.UploadErrorCode
)

WarehouseErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    warehouse_error_codes.WarehouseErrorCode
)
WarehouseErrorCode.doc_category = DOC_CATEGORY_PRODUCTS

TranslationErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    core_error_codes.TranslationErrorCode
)

WebhookErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    webhook_error_codes.WebhookErrorCode
)
WebhookErrorCode.doc_category = DOC_CATEGORY_WEBHOOKS

WebhookDryRunErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    webhook_error_codes.WebhookDryRunErrorCode
)
WebhookDryRunErrorCode.doc_category = DOC_CATEGORY_WEBHOOKS

WebhookTriggerErrorCode: Final[graphene.Enum] = graphene.Enum.from_enum(
    webhook_error_codes.WebhookTriggerErrorCode
)
WebhookTriggerErrorCode.doc_category = DOC_CATEGORY_WEBHOOKS
