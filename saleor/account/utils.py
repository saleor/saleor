from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.conf import settings
from django.db.models import Exists, F, OuterRef
from django.utils.crypto import get_random_string

from ..app.models import App
from ..checkout import AddressType
from ..core.tracing import traced_atomic_transaction
from ..core.utils.events import call_event
from ..permission.models import Permission
from ..plugins.manager import get_plugins_manager
from .exceptions import NoDefaultCustomerType
from .lock_objects import user_qs_select_for_update
from .models import CustomerType, Group, User

if TYPE_CHECKING:
    from ..plugins.manager import PluginsManager
    from .models import Address


@dataclass
class RequestorAwareContext:
    allow_replica: bool
    user: User | None = None
    app: App | None = None

    @property
    def META(self):
        return {}

    @staticmethod
    def _get_or_none(model, pk_value):
        return (
            model.objects.using(settings.DATABASE_CONNECTION_REPLICA_NAME)
            .filter(pk=pk_value)
            .first()
            if pk_value
            else None
        )

    @classmethod
    def from_context_data(cls, context_data):
        return cls(
            allow_replica=context_data["allow_replica"],
            user=cls._get_or_none(User, context_data["user_pk"]),
            app=cls._get_or_none(App, context_data["app_pk"]),
        )

    @staticmethod
    def create_context_data(context):
        return {
            "allow_replica": context.allow_replica,
            "user_pk": context.user.pk if context.user else None,
            "app_pk": context.app.pk if context.app else None,
        }


def get_default_customer_type(
    database_connection_name: str = settings.DATABASE_CONNECTION_DEFAULT_NAME,
) -> CustomerType:
    """Return the default customer type.

    :raises NoDefaultCustomerType: When the default customer type is missing.
    """
    customer_type = (
        CustomerType.objects.using(database_connection_name)
        .filter(is_default=True)
        .first()
    )
    if customer_type is None:
        raise NoDefaultCustomerType()
    return customer_type


def store_user_address(
    user: User,
    address: "Address",
    address_type: str,
    manager: "PluginsManager",
):
    """Add address to user address book and set as default one."""

    # user can only have specified number of addresses
    # so we do not want to store additional one if user already reached the max
    # number of addresses
    if is_user_address_limit_reached(user):
        return

    address_data = address.as_data()

    address = user.addresses.filter(**address_data).first()
    if address is None:
        address = user.addresses.create(**address_data)

    if address_type == AddressType.BILLING:
        if not user.default_billing_address:
            set_user_default_billing_address(user, address)
    elif address_type == AddressType.SHIPPING:
        if not user.default_shipping_address:
            set_user_default_shipping_address(user, address)


def is_user_address_limit_reached(user: "User"):
    """Return True if user cannot have more addresses."""
    return user.addresses.count() >= settings.MAX_USER_ADDRESSES


def remove_the_oldest_user_address_if_address_limit_is_reached(user: "User"):
    """Remove the oldest user address when max address limit is reached."""
    if is_user_address_limit_reached(user):
        remove_the_oldest_user_address(user)


def remove_the_oldest_user_address(user: "User"):
    user_default_addresses_ids = [
        user.default_billing_address_id,
        user.default_shipping_address_id,
    ]
    user_address = (
        user.addresses.exclude(pk__in=user_default_addresses_ids).order_by("pk").first()
    )
    if user_address:
        user_address.delete()


def set_user_default_billing_address(user, address):
    user.default_billing_address = address
    user.save(update_fields=["default_billing_address", "updated_at"])


def set_user_default_shipping_address(user, address):
    user.default_shipping_address = address
    user.save(update_fields=["default_shipping_address", "updated_at"])


def change_user_default_address(
    user: User, address: "Address", address_type: str, manager: "PluginsManager"
):
    if address_type == AddressType.BILLING:
        if user.default_billing_address:
            user.addresses.add(user.default_billing_address)
        set_user_default_billing_address(user, address)
    elif address_type == AddressType.SHIPPING:
        if user.default_shipping_address:
            user.addresses.add(user.default_shipping_address)
        set_user_default_shipping_address(user, address)


def retrieve_user_by_email(email):
    """Retrieve user by email.

    Email lookup is case-insensitive, unless the query returns more than one user. In
    such a case, function return case-sensitive result.
    """
    users = list(User.objects.filter(email__iexact=email))

    if len(users) > 1:
        users_exact = [user for user in users if user.email == email]
        users_iexact = [user for user in users if user.email == email.lower()]
        users = users_exact or users_iexact

    if users:
        return users[0]
    return None


def get_user_groups_permissions(user: User):
    GroupUser = User.groups.through
    group_users = GroupUser._default_manager.filter(user_id=user.id).values("group_id")
    GroupPermissions = Group.permissions.through
    group_permissions = GroupPermissions.objects.filter(
        Exists(group_users.filter(group_id=OuterRef("group_id")))
    ).values("permission_id")
    return Permission.objects.filter(
        Exists(group_permissions.filter(permission_id=OuterRef("id")))
    )


def send_user_event(user: User, created: bool, updated: bool):
    """Send created or updated event for user."""
    manager = get_plugins_manager(allow_replica=False)
    event = None
    if created:
        event = manager.staff_created if user.is_staff else manager.customer_created
    elif updated:
        event = manager.staff_updated if user.is_staff else manager.customer_updated
    if event:
        call_event(event, user)


def update_user_orders_count(user_orders_count: dict[int, int]):
    user_ids = [user_id for user_id, count in user_orders_count.items() if count > 0]
    users_to_update = []
    with traced_atomic_transaction():
        users = user_qs_select_for_update().filter(id__in=user_ids)
        users_in_bulk = users.in_bulk()
        for user_id, count in user_orders_count.items():
            if count > 0:
                user = users_in_bulk.get(user_id)
                if user:
                    user.number_of_orders = F("number_of_orders") + count
                    users_to_update.append(user)

        if users_to_update:
            User.objects.bulk_update(users_to_update, ["number_of_orders"])


# Columns owned by the authentication flows (password reset, token rotation).
# Other writers must not save them back: a stale copy would silently revert a
# concurrent forced password reset.
CREDENTIAL_FIELDS = frozenset(
    {"password", "jwt_token_key", "is_password_change_required"}
)


def save_user_without_credentials(user: User) -> None:
    user.save(
        update_fields=[
            field.name
            for field in User._meta.concrete_fields
            if not field.primary_key and field.name not in CREDENTIAL_FIELDS
        ]
    )


def require_password_change(user: User) -> None:
    """Log the user out of all sessions and invalidate their password.

    Rotating `jwt_token_key` invalidates every issued Saleor JWT; the unusable
    password blocks password login until the user sets a new one with a reset token.
    """
    user.set_unusable_password()
    user.jwt_token_key = get_random_string(length=12)
    user.is_password_change_required = True
    user.save(
        update_fields=[
            "password",
            "jwt_token_key",
            "is_password_change_required",
            "updated_at",
        ]
    )
