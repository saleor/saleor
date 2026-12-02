from unittest.mock import patch

import graphene
import pytest

from ......account.error_codes import StaffForcePasswordResetErrorCode
from ......account.tests.fixtures.user import dangerously_create_test_user
from ......account.utils import require_password_change
from ......core.jwt import create_access_token, create_access_token_for_app
from ......core.tokens import password_reset_token_generator
from .....tests.utils import (
    assert_no_permission,
    get_graphql_content,
)
from ..authentication.test_set_password import SET_PASSWORD_MUTATION

STAFF_FORCE_PASSWORD_RESET_MUTATION = """
    mutation StaffForcePasswordReset($id: ID!, $redirectUrl: String!) {
        staffForcePasswordReset(id: $id, redirectUrl: $redirectUrl) {
            errors {
                field
                code
                message
            }
            user {
                id
            }
        }
    }
"""

ME_QUERY = """
    query {
        me {
            id
        }
    }
"""

TASK_PATH = (
    "saleor.graphql.account.mutations.staff.staff_force_password_reset."
    "trigger_send_password_reset_notification.delay"
)
REDIRECT_URL = "https://www.example.com"


@pytest.fixture
def target_staff_user(db):
    return dangerously_create_test_user(
        email="target_staff@example.com",
        password="old-password",
        is_staff=True,
        is_active=True,
    )


@patch(TASK_PATH)
def test_staff_requestor(
    mocked_task,
    staff_api_client,
    permission_manage_staff,
    target_staff_user,
):
    # given
    staff_api_client.user.user_permissions.add(permission_manage_staff)
    old_jwt_token_key = target_staff_user.jwt_token_key
    user_id = graphene.Node.to_global_id("User", target_staff_user.pk)
    variables = {"id": user_id, "redirectUrl": REDIRECT_URL}

    # when
    response = staff_api_client.post_graphql(
        STAFF_FORCE_PASSWORD_RESET_MUTATION,
        variables,
    )

    # then
    data = get_graphql_content(response)["data"]["staffForcePasswordReset"]
    assert data["errors"] == []
    assert data["user"]["id"] == user_id

    target_staff_user.refresh_from_db()
    assert target_staff_user.is_password_change_required is True
    assert target_staff_user.has_usable_password() is False
    assert target_staff_user.jwt_token_key != old_jwt_token_key

    mocked_task.assert_called_once()
    assert mocked_task.call_args.kwargs["user_pk"] == target_staff_user.pk
    assert mocked_task.call_args.kwargs["redirect_url"] == REDIRECT_URL


@patch(TASK_PATH)
def test_app_requestor(
    mocked_task,
    app_api_client,
    permission_manage_staff,
    target_staff_user,
):
    # given
    app_api_client.app.permissions.add(permission_manage_staff)
    user_id = graphene.Node.to_global_id("User", target_staff_user.pk)
    variables = {"id": user_id, "redirectUrl": REDIRECT_URL}

    # when
    response = app_api_client.post_graphql(
        STAFF_FORCE_PASSWORD_RESET_MUTATION,
        variables,
    )

    # then
    data = get_graphql_content(response)["data"]["staffForcePasswordReset"]
    assert data["errors"] == []
    target_staff_user.refresh_from_db()
    assert target_staff_user.is_password_change_required is True
    mocked_task.assert_called_once()


@patch(TASK_PATH)
def test_no_permission(mocked_task, staff_api_client, target_staff_user):
    # given
    user_id = graphene.Node.to_global_id("User", target_staff_user.pk)
    variables = {"id": user_id, "redirectUrl": REDIRECT_URL}

    # when
    response = staff_api_client.post_graphql(
        STAFF_FORCE_PASSWORD_RESET_MUTATION, variables
    )

    # then
    assert_no_permission(response)
    target_staff_user.refresh_from_db()
    assert target_staff_user.is_password_change_required is False
    assert target_staff_user.has_usable_password() is True
    mocked_task.assert_not_called()


@patch(TASK_PATH)
def test_non_staff_target(
    mocked_task, staff_api_client, permission_manage_staff, customer_user
):
    # given
    staff_api_client.user.user_permissions.add(permission_manage_staff)
    user_id = graphene.Node.to_global_id("User", customer_user.pk)
    variables = {"id": user_id, "redirectUrl": REDIRECT_URL}

    # when
    response = staff_api_client.post_graphql(
        STAFF_FORCE_PASSWORD_RESET_MUTATION,
        variables,
    )

    # then
    errors = get_graphql_content(response)["data"]["staffForcePasswordReset"]["errors"]
    assert len(errors) == 1
    assert errors[0]["field"] == "id"
    assert errors[0]["code"] == StaffForcePasswordResetErrorCode.NOT_STAFF_USER.name
    assert errors[0]["message"] == "User is not a staff member."
    customer_user.refresh_from_db()
    assert customer_user.is_password_change_required is False
    mocked_task.assert_not_called()


@patch(TASK_PATH)
def test_out_of_scope_target(
    mocked_task,
    staff_api_client,
    permission_manage_staff,
    permission_manage_orders,
    target_staff_user,
):
    # given
    staff_api_client.user.user_permissions.add(permission_manage_staff)
    target_staff_user.user_permissions.add(permission_manage_orders)
    user_id = graphene.Node.to_global_id("User", target_staff_user.pk)
    variables = {"id": user_id, "redirectUrl": REDIRECT_URL}

    # when
    response = staff_api_client.post_graphql(
        STAFF_FORCE_PASSWORD_RESET_MUTATION,
        variables,
    )

    # then
    errors = get_graphql_content(response)["data"]["staffForcePasswordReset"]["errors"]
    assert len(errors) == 1
    assert errors[0]["field"] == "id"
    assert errors[0]["code"] == StaffForcePasswordResetErrorCode.OUT_OF_SCOPE_USER.name
    assert errors[0]["message"] == "You can't manage this user."
    target_staff_user.refresh_from_db()
    assert target_staff_user.is_password_change_required is False
    mocked_task.assert_not_called()


@patch(TASK_PATH)
def test_invalid_redirect_url(
    mocked_task, staff_api_client, permission_manage_staff, target_staff_user
):
    # given
    staff_api_client.user.user_permissions.add(permission_manage_staff)
    user_id = graphene.Node.to_global_id("User", target_staff_user.pk)
    variables = {"id": user_id, "redirectUrl": "not-a-url"}

    # when
    response = staff_api_client.post_graphql(
        STAFF_FORCE_PASSWORD_RESET_MUTATION,
        variables,
    )

    # then
    errors = get_graphql_content(response)["data"]["staffForcePasswordReset"]["errors"]
    assert len(errors) == 1
    assert errors[0]["field"] == "redirectUrl"
    assert errors[0]["code"] == StaffForcePasswordResetErrorCode.INVALID.name
    target_staff_user.refresh_from_db()
    assert target_staff_user.is_password_change_required is False
    mocked_task.assert_not_called()


@patch(TASK_PATH)
def test_existing_session_is_logged_out(
    mocked_task,
    staff_api_client,
    api_client,
    permission_manage_staff,
    target_staff_user,
):
    # given
    staff_api_client.user.user_permissions.add(permission_manage_staff)
    access_token = create_access_token(target_staff_user)
    user_id = graphene.Node.to_global_id("User", target_staff_user.pk)
    me_response = api_client.post_graphql(
        ME_QUERY, HTTP_AUTHORIZATION=f"JWT {access_token}"
    )
    assert get_graphql_content(me_response)["data"]["me"]["id"] == user_id

    # when
    staff_api_client.post_graphql(
        STAFF_FORCE_PASSWORD_RESET_MUTATION,
        {"id": user_id, "redirectUrl": REDIRECT_URL},
    )

    # then
    response = api_client.post_graphql(
        ME_QUERY, HTTP_AUTHORIZATION=f"JWT {access_token}"
    )
    content = response.json()
    assert content["data"]["me"] is None
    assert len(content["errors"]) == 1
    assert content["errors"][0]["message"] == (
        "Invalid token. Create new one by using tokenCreate mutation."
    )


@patch(TASK_PATH)
def test_pending_reset(
    mocked_task, staff_api_client, permission_manage_staff, target_staff_user
):
    # given
    staff_api_client.user.user_permissions.add(permission_manage_staff)
    require_password_change(target_staff_user)
    jwt_token_key = target_staff_user.jwt_token_key
    user_id = graphene.Node.to_global_id("User", target_staff_user.pk)
    variables = {"id": user_id, "redirectUrl": REDIRECT_URL}

    # when
    response = staff_api_client.post_graphql(
        STAFF_FORCE_PASSWORD_RESET_MUTATION, variables
    )

    # then
    errors = get_graphql_content(response)["data"]["staffForcePasswordReset"]["errors"]
    assert len(errors) == 1
    assert errors[0]["field"] == "id"
    assert (
        errors[0]["code"]
        == StaffForcePasswordResetErrorCode.PASSWORD_RESET_PENDING.name
    )
    assert errors[0]["message"] == "A password reset is already pending."
    target_staff_user.refresh_from_db()
    assert target_staff_user.jwt_token_key == jwt_token_key
    mocked_task.assert_not_called()


@patch(TASK_PATH)
def test_out_of_scope_target_without_password_reports_scope_error(
    mocked_task,
    staff_api_client,
    permission_manage_staff,
    permission_manage_orders,
    target_staff_user,
):
    # given
    staff_api_client.user.user_permissions.add(permission_manage_staff)
    target_staff_user.user_permissions.add(permission_manage_orders)
    target_staff_user.set_unusable_password()
    target_staff_user.save(update_fields=["password"])
    user_id = graphene.Node.to_global_id("User", target_staff_user.pk)
    variables = {"id": user_id, "redirectUrl": REDIRECT_URL}

    # when
    response = staff_api_client.post_graphql(
        STAFF_FORCE_PASSWORD_RESET_MUTATION, variables
    )

    # then
    errors = get_graphql_content(response)["data"]["staffForcePasswordReset"]["errors"]
    assert len(errors) == 1
    assert errors[0]["field"] == "id"
    assert errors[0]["code"] == StaffForcePasswordResetErrorCode.OUT_OF_SCOPE_USER.name
    assert errors[0]["message"] == "You can't manage this user."
    mocked_task.assert_not_called()


@patch(TASK_PATH)
def test_target_without_password(
    mocked_task, staff_api_client, permission_manage_staff, target_staff_user
):
    # given
    staff_api_client.user.user_permissions.add(permission_manage_staff)
    target_staff_user.set_unusable_password()
    target_staff_user.save(update_fields=["password"])
    jwt_token_key = target_staff_user.jwt_token_key
    user_id = graphene.Node.to_global_id("User", target_staff_user.pk)
    variables = {"id": user_id, "redirectUrl": REDIRECT_URL}

    # when
    response = staff_api_client.post_graphql(
        STAFF_FORCE_PASSWORD_RESET_MUTATION,
        variables,
    )

    # then
    errors = get_graphql_content(response)["data"]["staffForcePasswordReset"]["errors"]
    assert len(errors) == 1
    assert errors[0]["field"] == "id"
    assert errors[0]["code"] == StaffForcePasswordResetErrorCode.NO_PASSWORD.name
    assert errors[0]["message"] == (
        "The user has no password to reset. Users signing in through an external "
        "identity provider must be signed out there."
    )
    target_staff_user.refresh_from_db()
    assert target_staff_user.is_password_change_required is False
    assert target_staff_user.jwt_token_key == jwt_token_key
    mocked_task.assert_not_called()


@patch("saleor.account.throttling.cache")
@patch(TASK_PATH)
def test_set_password_restores_login(
    mocked_task,
    mocked_cache,
    setup_mock_for_cache,
    staff_api_client,
    api_client,
    permission_manage_staff,
    target_staff_user,
):
    # given
    staff_api_client.user.user_permissions.add(permission_manage_staff)
    setup_mock_for_cache({}, mocked_cache)
    user_id = graphene.Node.to_global_id("User", target_staff_user.pk)
    staff_api_client.post_graphql(
        STAFF_FORCE_PASSWORD_RESET_MUTATION,
        {"id": user_id, "redirectUrl": REDIRECT_URL},
    )
    target_staff_user.refresh_from_db()
    assert target_staff_user.is_password_change_required is True
    token = password_reset_token_generator.make_token(target_staff_user)
    new_password = "spanish-inquisition"

    # when
    response = api_client.post_graphql(
        SET_PASSWORD_MUTATION,
        {
            "email": target_staff_user.email,
            "password": new_password,
            "token": token,
        },
    )

    # then
    data = get_graphql_content(response)["data"]["setPassword"]
    assert data["errors"] == []
    target_staff_user.refresh_from_db()
    assert target_staff_user.is_password_change_required is False
    assert target_staff_user.check_password(new_password) is True

    me_response = api_client.post_graphql(
        ME_QUERY, HTTP_AUTHORIZATION=f"JWT {data['token']}"
    )
    assert get_graphql_content(me_response)["data"]["me"]["id"] == user_id


@patch(TASK_PATH)
def test_superuser_delegated_token_out_of_scope_target(
    mocked_task,
    superuser_api_client,
    app,
    permission_manage_staff,
    permission_manage_orders,
    target_staff_user,
):
    # given
    app.permissions.set([permission_manage_staff])
    superuser_api_client.token = create_access_token_for_app(
        app, superuser_api_client.user
    )
    target_staff_user.user_permissions.add(permission_manage_orders)
    user_id = graphene.Node.to_global_id("User", target_staff_user.pk)
    variables = {"id": user_id, "redirectUrl": REDIRECT_URL}

    # when
    response = superuser_api_client.post_graphql(
        STAFF_FORCE_PASSWORD_RESET_MUTATION, variables
    )

    # then
    errors = get_graphql_content(response)["data"]["staffForcePasswordReset"]["errors"]
    assert len(errors) == 1
    assert errors[0]["field"] == "id"
    assert errors[0]["code"] == StaffForcePasswordResetErrorCode.OUT_OF_SCOPE_USER.name
    assert errors[0]["message"] == "You can't manage this user."
    target_staff_user.refresh_from_db()
    assert target_staff_user.is_password_change_required is False
    assert target_staff_user.has_usable_password() is True
    mocked_task.assert_not_called()


@patch(TASK_PATH)
def test_superuser_requestor_target_with_any_permission(
    mocked_task,
    superuser_api_client,
    permission_manage_orders,
    target_staff_user,
):
    # given
    target_staff_user.user_permissions.add(permission_manage_orders)
    user_id = graphene.Node.to_global_id("User", target_staff_user.pk)
    variables = {"id": user_id, "redirectUrl": REDIRECT_URL}

    # when
    response = superuser_api_client.post_graphql(
        STAFF_FORCE_PASSWORD_RESET_MUTATION, variables
    )

    # then
    data = get_graphql_content(response)["data"]["staffForcePasswordReset"]
    assert data["errors"] == []
    target_staff_user.refresh_from_db()
    assert target_staff_user.is_password_change_required is True
    mocked_task.assert_called_once()
