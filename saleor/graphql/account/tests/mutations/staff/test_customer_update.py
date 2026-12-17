from unittest.mock import patch

import graphene
import pytest

from ......account import events as account_events
from ......account import models
from ......account.error_codes import AccountErrorCode
from ......attribute.models import AssignedUserAttributeValue
from ......giftcard.models import GiftCard
from ......giftcard.search import update_gift_cards_search_vector
from .....core.enums import LanguageCodeEnum
from .....tests.utils import get_graphql_content
from ....tests.utils import convert_dict_keys_to_camel_case

CUSTOMER_UPDATE_MUTATION = """
    mutation UpdateCustomer(
            $id: ID!
            $externalReference: String
            $input: CustomerInput!
        ) {
        customerUpdate(
            id: $id,
            externalReference: $externalReference,
            input: $input
        ) {
            errors {
                field
                message
            }
            user {
                id
                firstName
                lastName
                defaultBillingAddress {
                    id
                    postalCode
                    metadata {
                        key
                        value
                    }
                }
                defaultShippingAddress {
                    id
                    postalCode
                    metadata {
                        key
                        value
                    }
                }
                languageCode
                isActive
                note
                externalReference
                metadata {
                    key
                    value
                }
                privateMetadata {
                    key
                    value
                }
            }
        }
    }
"""


@patch("saleor.plugins.manager.PluginsManager.customer_metadata_updated")
def test_customer_update(
    mocked_customer_metadata_updated,
    staff_api_client,
    staff_user,
    customer_user,
    address,
    permission_manage_users,
):
    # given
    query = CUSTOMER_UPDATE_MUTATION

    # this test requires addresses to be set and checks whether new address
    # instances weren't created, but the existing ones got updated
    assert customer_user.default_billing_address
    assert customer_user.default_shipping_address
    billing_address_pk = customer_user.default_billing_address.pk
    shipping_address_pk = customer_user.default_shipping_address.pk
    updated_at = customer_user.updated_at

    user_id = graphene.Node.to_global_id("User", customer_user.id)
    first_name = "new_first_name"
    last_name = "new_last_name"
    note = "Test update note"
    external_reference = "test-ext-ref"
    address_data = convert_dict_keys_to_camel_case(address.as_data())
    metadata = [{"key": "test key", "value": "test value"}]
    private_metadata = [{"key": "private test key", "value": "private test value"}]
    address_data["metadata"] = metadata
    stored_metadata = {"test key": "test value"}
    address_data.pop("privateMetadata")
    address_data.pop("validationSkipped")

    new_street_address = "Updated street address"
    address_data["streetAddress1"] = new_street_address

    variables = {
        "id": user_id,
        "input": {
            "externalReference": external_reference,
            "firstName": first_name,
            "lastName": last_name,
            "isActive": False,
            "note": note,
            "defaultBillingAddress": address_data,
            "defaultShippingAddress": address_data,
            "languageCode": "PL",
            "metadata": metadata,
            "privateMetadata": private_metadata,
        },
    }

    assert customer_user.language_code == "en"

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_users]
    )

    # then
    content = get_graphql_content(response)

    data = content["data"]["customerUpdate"]
    assert data["errors"] == []
    assert data["user"]["firstName"] == first_name
    assert data["user"]["lastName"] == last_name
    assert data["user"]["note"] == note
    assert data["user"]["languageCode"] == "PL"
    assert data["user"]["externalReference"] == external_reference
    assert not data["user"]["isActive"]
    assert metadata[0] in data["user"]["metadata"]
    assert private_metadata[0] in data["user"]["privateMetadata"]
    assert data["user"]["defaultShippingAddress"]["metadata"] == metadata
    assert data["user"]["defaultBillingAddress"]["metadata"] == metadata

    customer_user.refresh_from_db()

    # check that existing instances are updated
    shipping_address, billing_address = (
        customer_user.default_shipping_address,
        customer_user.default_billing_address,
    )
    assert billing_address.pk == billing_address_pk
    assert shipping_address.pk == shipping_address_pk

    assert billing_address.metadata == stored_metadata
    assert billing_address.metadata == stored_metadata

    assert billing_address.street_address_1 == new_street_address
    assert shipping_address.street_address_1 == new_street_address
    (
        name_changed_event,
        deactivated_event,
    ) = account_events.CustomerEvent.objects.order_by("pk")

    assert name_changed_event.type == account_events.CustomerEvents.NAME_ASSIGNED
    assert name_changed_event.user.pk == staff_user.pk
    assert name_changed_event.parameters == {"message": customer_user.get_full_name()}

    assert deactivated_event.type == account_events.CustomerEvents.ACCOUNT_DEACTIVATED
    assert deactivated_event.user.pk == staff_user.pk
    assert deactivated_event.parameters == {"account_id": customer_user.id}

    assert customer_user.updated_at > updated_at

    assert customer_user.language_code == "pl"

    customer_user.refresh_from_db()
    assert customer_user.search_vector
    assert customer_user.search_vector
    mocked_customer_metadata_updated.assert_called_once_with(customer_user)


@patch("saleor.plugins.manager.PluginsManager.customer_updated")
@patch("saleor.plugins.manager.PluginsManager.customer_metadata_updated")
@pytest.mark.parametrize("use_legacy_update_webhook_emission", [True, False])
def test_customer_data_update_sends_customer_updated_webhook(
    mocked_customer_metadata_updated,
    mocked_customer_updated,
    staff_api_client,
    customer_user,
    permission_manage_users,
    site_settings,
    use_legacy_update_webhook_emission,
):
    # given
    site_settings.use_legacy_update_webhook_emission = (
        use_legacy_update_webhook_emission
    )
    site_settings.save(update_fields=["use_legacy_update_webhook_emission"])

    user_id = graphene.Node.to_global_id("User", customer_user.id)
    variables = {
        "id": user_id,
        "input": {"firstName": "UpdatedName"},
    }

    # when
    response = staff_api_client.post_graphql(
        CUSTOMER_UPDATE_MUTATION, variables, permissions=[permission_manage_users]
    )

    # then
    content = get_graphql_content(response)
    assert not content["data"]["customerUpdate"]["errors"]
    customer_user.refresh_from_db()
    assert customer_user.first_name == "UpdatedName"

    # Verify customer_updated webhook was sent
    mocked_customer_updated.assert_called_once_with(customer_user)
    mocked_customer_metadata_updated.assert_not_called()


@patch("saleor.plugins.manager.PluginsManager.customer_updated")
@patch("saleor.plugins.manager.PluginsManager.customer_metadata_updated")
@pytest.mark.parametrize(
    ("field", "model_field"),
    [("metadata", "metadata"), ("privateMetadata", "private_metadata")],
)
def test_metadata_update_with_changed_legacy_webhook_on(
    mocked_customer_metadata_updated,
    mocked_customer_updated,
    staff_api_client,
    customer_user,
    permission_manage_users,
    site_settings,
    field,
    model_field,
):
    # given
    site_settings.use_legacy_update_webhook_emission = True
    site_settings.save(update_fields=["use_legacy_update_webhook_emission"])

    user_id = graphene.Node.to_global_id("User", customer_user.id)
    key = "test_key"
    value = "test_value"
    metadata = [{"key": key, "value": value}]
    variables = {
        "id": user_id,
        "input": {field: metadata},
    }

    # when
    response = staff_api_client.post_graphql(
        CUSTOMER_UPDATE_MUTATION, variables, permissions=[permission_manage_users]
    )

    # then
    content = get_graphql_content(response)
    assert not content["data"]["customerUpdate"]["errors"]
    customer_user.refresh_from_db()
    assert getattr(customer_user, model_field)[key] == value

    # Verify webhooks
    mocked_customer_updated.assert_called_once_with(customer_user)
    mocked_customer_metadata_updated.assert_called_once_with(customer_user)


@patch("saleor.plugins.manager.PluginsManager.customer_updated")
@patch("saleor.plugins.manager.PluginsManager.customer_metadata_updated")
@pytest.mark.parametrize(
    ("field", "model_field"),
    [("metadata", "metadata"), ("privateMetadata", "private_metadata")],
)
def test_metadata_update_with_changed_legacy_webhook_off(
    mocked_customer_metadata_updated,
    mocked_customer_updated,
    staff_api_client,
    customer_user,
    permission_manage_users,
    site_settings,
    field,
    model_field,
):
    # given
    site_settings.use_legacy_update_webhook_emission = False
    site_settings.save(update_fields=["use_legacy_update_webhook_emission"])

    user_id = graphene.Node.to_global_id("User", customer_user.id)
    key = "test_key"
    value = "test_value"
    metadata = [{"key": key, "value": value}]
    variables = {
        "id": user_id,
        "input": {field: metadata},
    }

    # when
    response = staff_api_client.post_graphql(
        CUSTOMER_UPDATE_MUTATION, variables, permissions=[permission_manage_users]
    )

    # then
    content = get_graphql_content(response)
    assert not content["data"]["customerUpdate"]["errors"]
    customer_user.refresh_from_db()
    assert getattr(customer_user, model_field)[key] == value

    # Verify webhooks
    mocked_customer_updated.assert_not_called()
    mocked_customer_metadata_updated.assert_called_once_with(customer_user)


@patch("saleor.plugins.manager.PluginsManager.customer_updated")
@patch("saleor.plugins.manager.PluginsManager.customer_metadata_updated")
@pytest.mark.parametrize("use_legacy_update_webhook_emission", [True, False])
def test_metadata_and_customer_data_update_sends_both_webhooks(
    mocked_customer_metadata_updated,
    mocked_customer_updated,
    staff_api_client,
    customer_user,
    permission_manage_users,
    site_settings,
    use_legacy_update_webhook_emission,
):
    # given
    site_settings.use_legacy_update_webhook_emission = (
        use_legacy_update_webhook_emission
    )
    site_settings.save(update_fields=["use_legacy_update_webhook_emission"])

    user_id = graphene.Node.to_global_id("User", customer_user.id)
    key = "test_key"
    value = "test_value"
    metadata = [{"key": key, "value": value}]
    variables = {
        "id": user_id,
        "input": {
            "firstName": "UpdatedName",
            "metadata": metadata,
            "privateMetadata": metadata,
        },
    }

    # when
    response = staff_api_client.post_graphql(
        CUSTOMER_UPDATE_MUTATION, variables, permissions=[permission_manage_users]
    )

    # then
    content = get_graphql_content(response)
    assert not content["data"]["customerUpdate"]["errors"]
    customer_user.refresh_from_db()
    assert customer_user.first_name == "UpdatedName"
    assert customer_user.metadata[key] == value

    # Verify both webhooks were sent
    mocked_customer_updated.assert_called_once_with(customer_user)
    mocked_customer_metadata_updated.assert_called_once_with(customer_user)


UPDATE_CUSTOMER_BY_EXTERNAL_REFERENCE = """
    mutation UpdateCustomer(
        $id: ID, $externalReference: String, $input: CustomerInput!
    ) {
        customerUpdate(id: $id, externalReference: $externalReference, input: $input) {
            errors {
                field
                message
                code
            }
            user {
                id
                externalReference
                firstName
            }
        }
    }
    """


def test_customer_update_by_external_reference(
    staff_api_client, customer_user, permission_manage_users
):
    # given
    query = UPDATE_CUSTOMER_BY_EXTERNAL_REFERENCE
    user = customer_user
    new_name = "updated name"
    ext_ref = "test-ext-ref"
    user.external_reference = ext_ref
    user.save(update_fields=["external_reference"])

    variables = {
        "externalReference": ext_ref,
        "input": {"firstName": new_name},
    }

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_users]
    )
    content = get_graphql_content(response)

    # then
    user.refresh_from_db()
    data = content["data"]["customerUpdate"]
    assert not data["errors"]
    assert data["user"]["firstName"] == new_name == user.first_name
    assert data["user"]["id"] == graphene.Node.to_global_id("User", user.id)
    assert data["user"]["externalReference"] == ext_ref


def test_update_customer_by_both_id_and_external_reference(
    staff_api_client, customer_user, permission_manage_users
):
    # given
    query = UPDATE_CUSTOMER_BY_EXTERNAL_REFERENCE
    variables = {"input": {}, "externalReference": "whatever", "id": "whatever"}

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_users]
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["customerUpdate"]
    assert not data["user"]
    assert (
        data["errors"][0]["message"]
        == "Argument 'id' cannot be combined with 'external_reference'"
    )


def test_update_customer_by_external_reference_not_existing(
    staff_api_client, customer_user, permission_manage_users
):
    # given
    query = UPDATE_CUSTOMER_BY_EXTERNAL_REFERENCE
    ext_ref = "non-existing-ext-ref"
    variables = {
        "input": {},
        "externalReference": ext_ref,
    }

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_users]
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["customerUpdate"]
    assert not data["user"]
    assert data["errors"][0]["message"] == f"Couldn't resolve to a node: {ext_ref}"
    assert data["errors"][0]["field"] == "externalReference"


def test_update_customer_with_non_unique_external_reference(
    staff_api_client, permission_manage_users, user_list
):
    # given
    query = UPDATE_CUSTOMER_BY_EXTERNAL_REFERENCE

    ext_ref = "test-ext-ref"
    user_1 = user_list[0]
    user_1.external_reference = ext_ref
    user_1.save(update_fields=["external_reference"])
    user_2_id = graphene.Node.to_global_id("User", user_list[1].id)

    variables = {"input": {"externalReference": ext_ref}, "id": user_2_id}

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_users]
    )
    content = get_graphql_content(response)

    # then
    error = content["data"]["customerUpdate"]["errors"][0]
    assert error["field"] == "externalReference"
    assert error["code"] == AccountErrorCode.UNIQUE.name
    assert error["message"] == "User with this External reference already exists."


UPDATE_CUSTOMER_EMAIL_MUTATION = """
    mutation UpdateCustomer(
            $id: ID!, $firstName: String, $lastName: String, $email: String) {
        customerUpdate(id: $id, input: {
            firstName: $firstName,
            lastName: $lastName,
            email: $email
        }) {
            errors {
                field
                message
            }
        }
    }
"""


def test_customer_update_generates_event_when_changing_email(
    staff_api_client, staff_user, customer_user, address, permission_manage_users
):
    query = UPDATE_CUSTOMER_EMAIL_MUTATION

    user_id = graphene.Node.to_global_id("User", customer_user.id)
    address_data = convert_dict_keys_to_camel_case(address.as_data())

    new_street_address = "Updated street address"
    address_data["streetAddress1"] = new_street_address

    variables = {
        "id": user_id,
        "firstName": customer_user.first_name,
        "lastName": customer_user.last_name,
        "email": "mirumee@example.com",
    }
    staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_users]
    )

    # The email was changed, an event should have been triggered
    email_changed_event = account_events.CustomerEvent.objects.get()
    assert email_changed_event.type == account_events.CustomerEvents.EMAIL_ASSIGNED
    assert email_changed_event.user.pk == staff_user.pk
    assert email_changed_event.parameters == {"message": "mirumee@example.com"}


UPDATE_CUSTOMER_IS_ACTIVE_MUTATION = """
    mutation UpdateCustomer(
        $id: ID!, $isActive: Boolean) {
            customerUpdate(id: $id, input: {
            isActive: $isActive,
        }) {
            errors {
                field
                message
            }
        }
    }
"""


def test_customer_update_generates_event_when_deactivating(
    staff_api_client, staff_user, customer_user, address, permission_manage_users
):
    query = UPDATE_CUSTOMER_IS_ACTIVE_MUTATION

    user_id = graphene.Node.to_global_id("User", customer_user.id)

    variables = {"id": user_id, "isActive": False}
    staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_users]
    )

    account_deactivated_event = account_events.CustomerEvent.objects.get()
    assert (
        account_deactivated_event.type
        == account_events.CustomerEvents.ACCOUNT_DEACTIVATED
    )
    assert account_deactivated_event.user.pk == staff_user.pk
    assert account_deactivated_event.parameters == {"account_id": customer_user.id}


def test_customer_update_generates_event_when_activating(
    staff_api_client, staff_user, customer_user, address, permission_manage_users
):
    customer_user.is_active = False
    customer_user.save(update_fields=["is_active"])

    query = UPDATE_CUSTOMER_IS_ACTIVE_MUTATION

    user_id = graphene.Node.to_global_id("User", customer_user.id)

    variables = {"id": user_id, "isActive": True}
    staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_users]
    )

    account_activated_event = account_events.CustomerEvent.objects.get()
    assert (
        account_activated_event.type == account_events.CustomerEvents.ACCOUNT_ACTIVATED
    )
    assert account_activated_event.user.pk == staff_user.pk
    assert account_activated_event.parameters == {"account_id": customer_user.id}


def test_customer_update_generates_event_when_deactivating_as_app(
    app_api_client, staff_user, customer_user, address, permission_manage_users
):
    query = UPDATE_CUSTOMER_IS_ACTIVE_MUTATION

    user_id = graphene.Node.to_global_id("User", customer_user.id)

    variables = {"id": user_id, "isActive": False}
    app_api_client.post_graphql(query, variables, permissions=[permission_manage_users])

    account_deactivated_event = account_events.CustomerEvent.objects.get()
    assert (
        account_deactivated_event.type
        == account_events.CustomerEvents.ACCOUNT_DEACTIVATED
    )
    assert account_deactivated_event.user is None
    assert account_deactivated_event.app.pk == app_api_client.app.pk
    assert account_deactivated_event.parameters == {"account_id": customer_user.id}


def test_customer_update_generates_event_when_activating_as_app(
    app_api_client, staff_user, customer_user, address, permission_manage_users
):
    customer_user.is_active = False
    customer_user.save(update_fields=["is_active"])

    query = UPDATE_CUSTOMER_IS_ACTIVE_MUTATION

    user_id = graphene.Node.to_global_id("User", customer_user.id)

    variables = {"id": user_id, "isActive": True}
    app_api_client.post_graphql(query, variables, permissions=[permission_manage_users])

    account_activated_event = account_events.CustomerEvent.objects.get()
    assert (
        account_activated_event.type == account_events.CustomerEvents.ACCOUNT_ACTIVATED
    )
    assert account_activated_event.user is None
    assert account_activated_event.app.pk == app_api_client.app.pk
    assert account_activated_event.parameters == {"account_id": customer_user.id}


def test_customer_update_without_any_changes_generates_no_event(
    staff_api_client, customer_user, address, permission_manage_users
):
    query = UPDATE_CUSTOMER_EMAIL_MUTATION

    user_id = graphene.Node.to_global_id("User", customer_user.id)
    address_data = convert_dict_keys_to_camel_case(address.as_data())

    new_street_address = "Updated street address"
    address_data["streetAddress1"] = new_street_address

    variables = {
        "id": user_id,
        "firstName": customer_user.first_name,
        "lastName": customer_user.last_name,
        "email": customer_user.email,
    }
    staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_users]
    )

    # No event should have been generated
    assert not account_events.CustomerEvent.objects.exists()


def test_customer_update_generates_event_when_changing_email_by_app(
    app_api_client, staff_user, customer_user, address, permission_manage_users
):
    query = UPDATE_CUSTOMER_EMAIL_MUTATION

    user_id = graphene.Node.to_global_id("User", customer_user.id)
    address_data = convert_dict_keys_to_camel_case(address.as_data())

    new_street_address = "Updated street address"
    address_data["streetAddress1"] = new_street_address

    variables = {
        "id": user_id,
        "firstName": customer_user.first_name,
        "lastName": customer_user.last_name,
        "email": "mirumee@example.com",
    }
    app_api_client.post_graphql(query, variables, permissions=[permission_manage_users])

    # The email was changed, an event should have been triggered
    email_changed_event = account_events.CustomerEvent.objects.get()
    assert email_changed_event.type == account_events.CustomerEvents.EMAIL_ASSIGNED
    assert email_changed_event.user is None
    assert email_changed_event.parameters == {"message": "mirumee@example.com"}


def test_customer_update_existing_user_does_not_merge_with_existing_account(
    staff_api_client,
    staff_user,
    customer_user,
    gift_card,
    order,
    permission_manage_users,
):
    """Ensure customerUpdate() doesn't allowing merging with existing users.

    When setting the email address of a customer to an email address that already
    is associated to an account, it should reject the change and shouldn't merge
    the account (i.e., orders and giftcards shouldn't associated).

    When there is no account associated, then it should automatically merge.
    """
    staff_user.user_permissions.add(permission_manage_users)

    user_for_update = customer_user
    existing_email = "existing-user@example.com"
    existing_user = models.User.objects.create(email=existing_email)

    assert user_for_update.email != existing_user.email

    # Create anonymous objects assigned to the targeted email
    order.user = gift_card.created_by = None
    order.user_email = gift_card.created_by_email = existing_email
    gift_card.save(update_fields=["created_by", "created_by_email"])
    order.save(update_fields=["user", "user_email"])

    # When attempting to merge onto an existing account, it should reject
    # the request, and shouldn't assign the anonymous objects.
    query = UPDATE_CUSTOMER_EMAIL_MUTATION
    variables = {
        "id": graphene.Node.to_global_id("User", user_for_update.pk),
        "email": existing_email,
    }
    response = staff_api_client.post_graphql(query, variables)

    # then
    content = get_graphql_content(response)
    errors = content["data"]["customerUpdate"]["errors"]
    assert len(errors) == 1
    assert errors == [
        {
            "field": "email",
            "message": "User with this Email already exists.",
        }
    ]

    customer_user.refresh_from_db(fields=("email",))
    assert customer_user.email != existing_email, "shoudln't have updated the customer"

    gift_card.refresh_from_db(fields=("created_by", "created_by_email"))
    assert gift_card.created_by is None, "shouldn't have merged the gift card"
    assert gift_card.created_by_email == existing_email, (
        "shouldn't have changed the email"
    )

    order.refresh_from_db(fields=("user", "user_email"))
    assert order.user is None, "shouldn't have merged the gift card"
    assert order.user_email == existing_email, "shouldn't have changed the email"

    # sanity check: if the conflicting user is gone, the same update should merge
    existing_user.delete()
    response = staff_api_client.post_graphql(query, variables)
    content = get_graphql_content(response)
    errors = content["data"]["customerUpdate"]["errors"]
    assert len(errors) == 0

    customer_user.refresh_from_db(fields=("email",))
    assert customer_user.email == existing_email, "should have updated the customer"

    gift_card.refresh_from_db(fields=("created_by", "created_by_email"))
    assert gift_card.created_by == customer_user, "should have merged the gift card"
    assert gift_card.created_by_email == existing_email, (
        "shouldn't have changed the email"
    )

    order.refresh_from_db(fields=("user", "user_email"))
    assert order.user == customer_user, "should have merged the gift card"
    assert order.user_email == existing_email, "shouldn't have changed the email"


def test_customer_update_assign_gift_cards_and_orders(
    staff_api_client,
    staff_user,
    customer_user,
    address,
    gift_card,
    order,
    permission_manage_users,
):
    # given
    query = UPDATE_CUSTOMER_EMAIL_MUTATION

    user_id = graphene.Node.to_global_id("User", customer_user.id)
    address_data = convert_dict_keys_to_camel_case(address.as_data())

    new_street_address = "Updated street address"
    address_data["streetAddress1"] = new_street_address
    new_email = "mirumee@example.com"

    gift_card.created_by = None
    gift_card.created_by_email = new_email
    gift_card.save(update_fields=["created_by", "created_by_email"])

    order.user = None
    order.user_email = new_email
    order.save(update_fields=["user_email", "user"])

    variables = {
        "id": user_id,
        "firstName": customer_user.first_name,
        "lastName": customer_user.last_name,
        "email": new_email,
    }

    # when
    staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_users]
    )

    # then
    email_changed_event = account_events.CustomerEvent.objects.get()
    assert email_changed_event.type == account_events.CustomerEvents.EMAIL_ASSIGNED
    gift_card.refresh_from_db()
    customer_user.refresh_from_db()
    assert gift_card.created_by == customer_user
    assert gift_card.created_by_email == customer_user.email
    order.refresh_from_db()
    assert order.user == customer_user


def test_customer_update_trigger_gift_card_search_vector_update(
    staff_api_client,
    customer_user,
    gift_card_list,
    permission_manage_users,
):
    # given
    query = UPDATE_CUSTOMER_EMAIL_MUTATION

    user_id = graphene.Node.to_global_id("User", customer_user.id)
    new_email = "mirumee@example.com"

    gift_card_1, gift_card_2, gift_card_3 = gift_card_list
    gift_card_1.created_by = customer_user
    gift_card_2.used_by = customer_user
    gift_card_3.used_by_email = new_email
    GiftCard.objects.bulk_update(
        gift_card_list, ["created_by", "used_by", "used_by_email"]
    )

    update_gift_cards_search_vector(gift_card_list)
    for card in gift_card_list:
        card.refresh_from_db()
        assert card.search_index_dirty is False

    variables = {
        "id": user_id,
        "email": new_email,
    }

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_users]
    )

    # then
    content = get_graphql_content(response)
    assert not content["data"]["customerUpdate"]["errors"]
    customer_user.refresh_from_db()
    assert customer_user.email == new_email
    for card in gift_card_list:
        card.refresh_from_db()
        assert card.search_index_dirty is True


UPDATE_CUSTOMER_IS_CONFIRMED_MUTATION = """
    mutation UpdateCustomer(
        $id: ID!, $isConfirmed: Boolean) {
            customerUpdate(id: $id, input: {
            isConfirmed: $isConfirmed,
        }) {
            errors {
                field
                message
            }
        }
    }
"""


def test_customer_confirm_assign_gift_cards_and_orders(
    staff_api_client,
    staff_user,
    customer_user,
    address,
    gift_card,
    order,
    permission_manage_users,
):
    # given
    query = UPDATE_CUSTOMER_IS_CONFIRMED_MUTATION

    customer_user.is_confirmed = False
    customer_user.save()

    user_id = graphene.Node.to_global_id("User", customer_user.id)

    gift_card.created_by = None
    gift_card.created_by_email = customer_user.email
    gift_card.save(update_fields=["created_by", "created_by_email"])

    order.user = None
    order.user_email = customer_user.email
    order.save(update_fields=["user_email", "user"])

    variables = {
        "id": user_id,
        "isConfirmed": True,
    }

    # when
    staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_users]
    )

    # then
    gift_card.refresh_from_db()
    customer_user.refresh_from_db()
    assert gift_card.created_by == customer_user
    assert gift_card.created_by_email == customer_user.email

    order.refresh_from_db()
    assert order.user == customer_user


CUSTOMER_UPDATE_ATTRIBUTES_MUTATION = """
    mutation UpdateCustomer(
        $id: ID!, $customerType: ID, $attributes: [AttributeValueInput!]
    ) {
        customerUpdate(id: $id, input: {
            customerType: $customerType,
            attributes: $attributes
        }) {
            errors {
                field
                code
                message
            }
            user {
                id
                customerType {
                    id
                }
            }
        }
    }
"""


@patch("saleor.plugins.manager.PluginsManager.customer_updated")
def test_update_with_attributes_assigns_values(
    mocked_customer_updated,
    staff_api_client,
    permission_manage_users,
    customer_user,
    customer_type_with_attributes,
    loyalty_customer_attribute,
    description_customer_attribute,
    default_customer_type,
):
    # given
    customer_user.customer_type = customer_type_with_attributes
    customer_user.save(update_fields=["customer_type"])
    value = loyalty_customer_attribute.values.get(slug="gold")
    description_text = "Long-time customer."
    variables = {
        "id": graphene.Node.to_global_id("User", customer_user.id),
        "attributes": [
            {
                "id": graphene.Node.to_global_id(
                    "Attribute", loyalty_customer_attribute.pk
                ),
                "dropdown": {
                    "id": graphene.Node.to_global_id("AttributeValue", value.pk)
                },
            },
            {
                "id": graphene.Node.to_global_id(
                    "Attribute", description_customer_attribute.pk
                ),
                "plainText": description_text,
            },
        ],
    }

    # when
    response = staff_api_client.post_graphql(
        CUSTOMER_UPDATE_ATTRIBUTES_MUTATION,
        variables,
        permissions=[permission_manage_users],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["customerUpdate"]
    assert not data["errors"]
    assigned_values = AssignedUserAttributeValue.objects.filter(user=customer_user)
    assert assigned_values.count() == 2
    assert (
        assigned_values.get(value__attribute=loyalty_customer_attribute).value == value
    )
    description_value = assigned_values.get(
        value__attribute=description_customer_attribute
    ).value
    assert description_value.plain_text == description_text
    mocked_customer_updated.assert_called_once_with(customer_user)


@patch("saleor.plugins.manager.PluginsManager.customer_updated")
def test_update_changes_customer_type(
    mocked_customer_updated,
    staff_api_client,
    permission_manage_users,
    customer_user,
    customer_type,
    default_customer_type,
):
    # given
    customer_user.customer_type = default_customer_type
    customer_user.save(update_fields=["customer_type"])
    customer_type_id = graphene.Node.to_global_id("CustomerType", customer_type.pk)
    variables = {
        "id": graphene.Node.to_global_id("User", customer_user.id),
        "customerType": customer_type_id,
    }

    # when
    response = staff_api_client.post_graphql(
        CUSTOMER_UPDATE_ATTRIBUTES_MUTATION,
        variables,
        permissions=[permission_manage_users],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["customerUpdate"]
    assert not data["errors"]
    assert data["user"]["customerType"]["id"] == customer_type_id
    customer_user.refresh_from_db()
    assert customer_user.customer_type == customer_type
    mocked_customer_updated.assert_called_once_with(customer_user)


def test_update_attributes_validated_against_new_customer_type(
    staff_api_client,
    permission_manage_users,
    customer_user,
    customer_type,
    customer_type_with_attributes,
    loyalty_customer_attribute,
    description_customer_attribute,
    default_customer_type,
):
    # given: the user's current type has the attributes, but the new type
    # from the input does not
    customer_user.customer_type = customer_type_with_attributes
    customer_user.save(update_fields=["customer_type"])
    new_customer_type = default_customer_type
    assert not new_customer_type.customer_attributes.filter(
        pk__in=[loyalty_customer_attribute.pk, description_customer_attribute.pk]
    ).exists()
    attribute_id = graphene.Node.to_global_id(
        "Attribute", loyalty_customer_attribute.pk
    )
    variables = {
        "id": graphene.Node.to_global_id("User", customer_user.id),
        "customerType": graphene.Node.to_global_id(
            "CustomerType", new_customer_type.pk
        ),
        "attributes": [
            {"id": attribute_id, "dropdown": {"value": "gold"}},
            {
                "id": graphene.Node.to_global_id(
                    "Attribute", description_customer_attribute.pk
                ),
                "plainText": "A very important customer.",
            },
        ],
    }

    # when
    response = staff_api_client.post_graphql(
        CUSTOMER_UPDATE_ATTRIBUTES_MUTATION,
        variables,
        permissions=[permission_manage_users],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["customerUpdate"]
    assert len(data["errors"]) == 1
    error = data["errors"][0]
    assert error["field"] == "attributes"
    assert error["code"] == AccountErrorCode.NOT_FOUND.name
    customer_user.refresh_from_db()
    assert customer_user.customer_type == customer_type_with_attributes


def test_update_customer_type_change_keeps_attribute_values(
    staff_api_client,
    permission_manage_users,
    customer_user,
    customer_type,
    customer_type_with_attributes,
    loyalty_customer_attribute,
    default_customer_type,
):
    # given: the user has a value assigned for an attribute of the current type
    customer_user.customer_type = customer_type_with_attributes
    customer_user.save(update_fields=["customer_type"])
    value = loyalty_customer_attribute.values.get(slug="gold")
    AssignedUserAttributeValue.objects.create(user=customer_user, value=value)

    # when: the type changes to one without that attribute
    variables = {
        "id": graphene.Node.to_global_id("User", customer_user.id),
        "customerType": graphene.Node.to_global_id(
            "CustomerType", default_customer_type.pk
        ),
    }
    response = staff_api_client.post_graphql(
        CUSTOMER_UPDATE_ATTRIBUTES_MUTATION,
        variables,
        permissions=[permission_manage_users],
    )

    # then: the value persists in the database
    content = get_graphql_content(response)
    assert not content["data"]["customerUpdate"]["errors"]
    customer_user.refresh_from_db()
    assert customer_user.customer_type == default_customer_type
    assigned_values = AssignedUserAttributeValue.objects.filter(user=customer_user)
    assert assigned_values.count() == 1
    assert assigned_values.first().value == value


def test_update_with_attributes_replaces_existing_value(
    staff_api_client,
    permission_manage_users,
    customer_user,
    customer_type_with_attributes,
    loyalty_customer_attribute,
    default_customer_type,
):
    # given: the user already has a value assigned for the attribute
    customer_user.customer_type = customer_type_with_attributes
    customer_user.save(update_fields=["customer_type"])
    old_value = loyalty_customer_attribute.values.get(slug="gold")
    new_value = loyalty_customer_attribute.values.get(slug="silver")
    AssignedUserAttributeValue.objects.create(user=customer_user, value=old_value)
    variables = {
        "id": graphene.Node.to_global_id("User", customer_user.id),
        "attributes": [
            {
                "id": graphene.Node.to_global_id(
                    "Attribute", loyalty_customer_attribute.pk
                ),
                "dropdown": {
                    "id": graphene.Node.to_global_id("AttributeValue", new_value.pk)
                },
            },
        ],
    }

    # when
    response = staff_api_client.post_graphql(
        CUSTOMER_UPDATE_ATTRIBUTES_MUTATION,
        variables,
        permissions=[permission_manage_users],
    )

    # then: the assignment is replaced, not appended to
    content = get_graphql_content(response)
    assert not content["data"]["customerUpdate"]["errors"]
    assigned_value = AssignedUserAttributeValue.objects.get(
        user=customer_user, value__attribute=loyalty_customer_attribute
    )
    assert assigned_value.value == new_value
    # the old value remains a choice of the attribute
    assert loyalty_customer_attribute.values.filter(pk=old_value.pk).exists()


@pytest.mark.parametrize(
    ("_case", "skip_validation", "expected_error_field"),
    [
        ("validation skipped", True, None),
        ("validation enforced", False, "postalCode"),
    ],
)
def test_update_address_skip_validation(
    _case,
    skip_validation,
    expected_error_field,
    staff_api_client,
    customer_user,
    permission_manage_users,
    graphql_address_data,
):
    # given
    invalid_postal_code = "invalid_postal_code"
    address_data = {
        **graphql_address_data,
        "postalCode": invalid_postal_code,
        "skipValidation": skip_validation,
    }
    previous_postal_code = customer_user.default_billing_address.postal_code
    assert previous_postal_code != invalid_postal_code

    variables = {
        "id": graphene.Node.to_global_id("User", customer_user.pk),
        "input": {"defaultBillingAddress": address_data},
    }

    # when
    response = staff_api_client.post_graphql(
        CUSTOMER_UPDATE_MUTATION, variables, permissions=[permission_manage_users]
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["customerUpdate"]
    customer_user.refresh_from_db()
    if expected_error_field:
        assert len(data["errors"]) == 1
        assert data["errors"][0]["field"] == expected_error_field
        assert (
            data["errors"][0]["message"] == "This value is not valid for the address."
        )
        assert data["user"] is None
        assert customer_user.default_billing_address.postal_code == (
            previous_postal_code
        )
    else:
        assert data["errors"] == []
        assert data["user"]["defaultBillingAddress"]["postalCode"] == (
            invalid_postal_code
        )
        address = customer_user.default_billing_address
        assert address.postal_code == invalid_postal_code
        assert address.validation_skipped is True


CUSTOMER_UPDATE_LANGUAGE_MUTATION = """
    mutation UpdateCustomer($id: ID!, $input: CustomerInput!) {
        customerUpdate(id: $id, input: $input) {
            user {
                languageCode
            }
            errors {
                field
                code
            }
        }
    }
"""


def test_customer_update_keeps_language_code_when_default_content_language_set(
    staff_api_client, site_settings, customer_user, permission_manage_users
):
    # given
    customer_language = LanguageCodeEnum.PL
    customer_user.language_code = customer_language.value
    customer_user.save(update_fields=["language_code"])
    site_settings.default_content_language = LanguageCodeEnum.DE.value
    site_settings.save(update_fields=["default_content_language"])
    variables = {
        "id": graphene.Node.to_global_id("User", customer_user.pk),
        "input": {"note": "Updated note"},
    }

    # when
    response = staff_api_client.post_graphql(
        CUSTOMER_UPDATE_LANGUAGE_MUTATION,
        variables,
        permissions=[permission_manage_users],
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["customerUpdate"]
    assert data["errors"] == []
    assert data["user"]["languageCode"] == customer_language.name
    customer_user.refresh_from_db(fields=["language_code"])
    assert customer_user.language_code == customer_language.value
