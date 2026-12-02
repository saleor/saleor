import graphene
from django.contrib.auth import password_validation
from django.core.exceptions import ValidationError

from .....account import events as account_events
from .....account import models
from .....account.error_codes import AccountErrorCode
from .....account.lock_objects import user_qs_select_for_update
from .....core.db.connection import allow_writer
from .....core.tokens import (
    legacy_password_reset_token_generator,
    password_reset_token_generator,
    try_generators,
)
from .....core.tracing import traced_atomic_transaction
from .....order.utils import match_orders_with_new_user
from .....webhook.event_types import WebhookEventAsyncType
from ....core import ResolveInfo
from ....core.context import disallow_replica_in_context
from ....core.doc_category import DOC_CATEGORY_USERS
from ....core.mutations import validation_error_to_error_type
from ....core.types import AccountError
from ....core.utils import WebhookEventInfo
from ....plugins.dataloaders import get_plugin_manager_promise
from ....site.dataloaders import get_site_promise
from ..base import INVALID_TOKEN
from . import CreateToken
from .utils import check_password_login_not_disabled


class SetPassword(CreateToken):
    class Arguments:
        token = graphene.String(
            description="A one-time token required to set the password.", required=True
        )
        email = graphene.String(required=True, description="Email of a user.")
        password = graphene.String(required=True, description="Password of a user.")

    class Meta:
        description = (
            "Sets the user's password from the token sent by email "
            "using the RequestPasswordReset mutation."
        )
        doc_category = DOC_CATEGORY_USERS
        error_type_class = AccountError
        error_type_field = "account_errors"
        webhook_events_info = [
            WebhookEventInfo(
                type=WebhookEventAsyncType.ACCOUNT_CONFIRMED,
                description="Called if the account was not previously confirmed.",
            ),
            WebhookEventInfo(
                type=WebhookEventAsyncType.CUSTOMER_UPDATED,
                description="Called if a customer account was confirmed.",
            ),
            WebhookEventInfo(
                type=WebhookEventAsyncType.STAFF_UPDATED,
                description="Called if a staff account was confirmed.",
            ),
        ]

    @classmethod
    @allow_writer()
    def mutate(  # type: ignore[override]
        cls, root, info: ResolveInfo, /, *, email, password, token
    ):
        disallow_replica_in_context(info.context)

        site_settings = get_site_promise(info.context).get().settings
        try:
            check_password_login_not_disabled(site_settings)
            user, confirmed = cls._set_password_for_user(email, password, token)
        except ValidationError as e:
            errors = validation_error_to_error_type(e, AccountError)
            return cls.handle_typed_errors(errors)
        if confirmed:
            manager = get_plugin_manager_promise(info.context).get()
            cls.call_event(manager.account_confirmed, user)
            cls.call_event(
                manager.staff_updated if user.is_staff else manager.customer_updated,
                user,
            )
        return super().mutate(root, info, email=email, password=password)

    @classmethod
    def _set_password_for_user(cls, email, password, token):
        # Lock the row so the token is checked against the current password hash:
        # a concurrent forced reset must invalidate links issued before it.
        with traced_atomic_transaction():
            user = user_qs_select_for_update().filter(email=email).first()
            error = user is None
            if user is None:
                # If user doesn't exists in the database we create fake user for
                # calculation purpose, as we don't want to indicate non existence of
                # user in the system.
                user = models.User()

            valid_token = try_generators(
                current_generator=password_reset_token_generator,
                fallback_generator=legacy_password_reset_token_generator,
                user=user,
                token=token,
            )
            if not valid_token or error:
                raise ValidationError(
                    {
                        "token": ValidationError(
                            INVALID_TOKEN, code=AccountErrorCode.INVALID.value
                        )
                    }
                )
            try:
                password_validation.validate_password(password, user)
            except ValidationError as e:
                raise ValidationError({"password": e}) from e
            fields_to_save = ["password", "is_password_change_required", "updated_at"]
            user.set_password(password)
            user.is_password_change_required = False
            # To reset the password user need to process the token sent separately by
            # email, so we can be sure that the user has access to email account and
            # can be confirmed.
            confirmed = not user.is_confirmed
            if confirmed:
                user.is_confirmed = True
                fields_to_save.append("is_confirmed")
            user.save(update_fields=fields_to_save)
        if confirmed:
            match_orders_with_new_user(user)
        account_events.customer_password_reset_event(user=user)
        return user, confirmed
