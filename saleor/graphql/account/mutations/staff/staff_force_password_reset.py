import graphene
from django.core.exceptions import ValidationError
from django.db.transaction import on_commit

from .....account import models
from .....account.error_codes import StaffForcePasswordResetErrorCode
from .....account.tasks import trigger_send_password_reset_notification
from .....account.utils import RequestorAwareContext, require_password_change
from .....core.tracing import traced_atomic_transaction
from .....core.utils.url import validate_storefront_url
from .....permission.enums import AccountPermissions
from .....webhook.event_types import WebhookEventAsyncType
from ....core import ResolveInfo
from ....core.descriptions import ADDED_IN_323
from ....core.doc_category import DOC_CATEGORY_USERS
from ....core.enums import (
    StaffForcePasswordResetErrorCode as StaffForcePasswordResetErrorCodeEnum,
)
from ....core.mutations import BaseMutation
from ....core.types import Error
from ....core.utils import WebhookEventInfo
from ....utils import get_user_or_app_from_context
from ...types import User
from ...utils import get_out_of_scope_users


class StaffForcePasswordResetError(Error):
    code = StaffForcePasswordResetErrorCodeEnum(
        description="The error code.", required=True
    )

    class Meta:
        doc_category = DOC_CATEGORY_USERS


class StaffForcePasswordReset(BaseMutation):
    user = graphene.Field(User, description="The staff user that was logged out.")

    class Arguments:
        id = graphene.ID(required=True, description="ID of a staff user.")
        redirect_url = graphene.String(
            required=True,
            description=(
                "URL of a view where the user should be redirected to set a new "
                "password. URL in RFC 1808 format."
            ),
        )

    class Meta:
        description = (
            "Logs a staff user out of all sessions and invalidates their password. "
            "The user receives an email with a link to set a new password and can't "
            "log in with a password until they do. Fails for a user with a pending "
            "reset; they can request a new link with `requestPasswordReset`. Only "
            "users with a password can be targeted; users signing in through an external identity provider (OIDC) must be "
            "signed out at the provider." + ADDED_IN_323
        )
        doc_category = DOC_CATEGORY_USERS
        permissions = (AccountPermissions.MANAGE_STAFF,)
        error_type_class = StaffForcePasswordResetError
        webhook_events_info = [
            WebhookEventInfo(
                type=WebhookEventAsyncType.NOTIFY_USER,
                description="A notification for setting a new password.",
            ),
            WebhookEventInfo(
                type=WebhookEventAsyncType.STAFF_SET_PASSWORD_REQUESTED,
                description="Setting a new password for the staff account is requested.",
            ),
        ]

    @classmethod
    def clean_user(cls, info: ResolveInfo, user: models.User) -> None:
        requestor = get_user_or_app_from_context(info.context)
        # Runs first so an out-of-scope requestor learns nothing else about the
        # user. No `is_superuser` shortcut: a superuser acting through a delegated
        # token (e.g. an app extension) holds only the token's permissions.
        # `has_perms` already grants a non-delegated superuser everything.
        if requestor is None or get_out_of_scope_users(requestor, [user]):
            raise ValidationError(
                {
                    "id": ValidationError(
                        "You can't manage this user.",
                        code=StaffForcePasswordResetErrorCode.OUT_OF_SCOPE_USER.value,
                    )
                }
            )
        if not user.is_staff:
            raise ValidationError(
                {
                    "id": ValidationError(
                        "User is not a staff member.",
                        code=StaffForcePasswordResetErrorCode.NOT_STAFF_USER.value,
                    )
                }
            )
        if user.is_password_change_required:
            raise ValidationError(
                {
                    "id": ValidationError(
                        "A password reset is already pending.",
                        code=StaffForcePasswordResetErrorCode.PASSWORD_RESET_PENDING.value,
                    )
                }
            )
        if not user.has_usable_password():
            raise ValidationError(
                {
                    "id": ValidationError(
                        "The user has no password to reset. Users signing in "
                        "through an external identity provider must be signed out "
                        "there.",
                        code=StaffForcePasswordResetErrorCode.NO_PASSWORD.value,
                    )
                }
            )

    @classmethod
    def perform_mutation(  # type: ignore[override]
        cls, _root, info: ResolveInfo, /, *, id: str, redirect_url: str
    ):
        try:
            validate_storefront_url(redirect_url)
        except ValidationError as e:
            raise ValidationError(
                {"redirect_url": e}, code=StaffForcePasswordResetErrorCode.INVALID.value
            ) from e

        user = cls.get_node_or_error(info, id, only_type=User)
        cls.clean_user(info, user)

        context_data = RequestorAwareContext.create_context_data(info.context)
        with traced_atomic_transaction():
            require_password_change(user)
            on_commit(
                lambda: trigger_send_password_reset_notification.delay(
                    redirect_url=redirect_url,
                    user_pk=user.pk,
                    context_data=context_data,
                    channel_slug=None,
                )
            )
        return cls(user=user)
