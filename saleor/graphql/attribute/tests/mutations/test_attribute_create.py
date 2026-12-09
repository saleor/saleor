import json
from unittest import mock

import graphene
import pytest
from django.utils.functional import SimpleLazyObject
from django.utils.text import slugify
from freezegun import freeze_time

from .....attribute import AttributeType
from .....attribute.error_codes import AttributeErrorCode
from .....attribute.models import Attribute
from .....core.utils.json_serializer import CustomJsonEncoder
from .....webhook.event_types import WebhookEventAsyncType
from .....webhook.payloads import generate_meta, generate_requestor
from ....core.enums import MeasurementUnitsEnum
from ....tests.utils import assert_no_permission, get_graphql_content
from ...enums import AttributeEntityTypeEnum, AttributeInputTypeEnum, AttributeTypeEnum

CREATE_ATTRIBUTE_MUTATION = """
    mutation createAttribute(
        $input: AttributeCreateInput!
    ){
        attributeCreate(input: $input) {
            errors {
                field
                message
                code
            }
            attribute {
                name
                slug
                type
                unit
                inputType
                entityType
                referenceTypes {
                    ... on ProductType {
                        id
                        slug
                    }
                    ... on PageType {
                        id
                        slug
                    }
                }
                filterableInStorefront
                filterableInDashboard
                availableInGrid
                storefrontSearchPosition
                externalReference
                choices(first: 10) {
                    edges {
                        node {
                            name
                            slug
                            value
                            file {
                                url
                                contentType
                            }
                        }
                    }
                }
                productTypes(first: 10) {
                    edges {
                        node {
                            id
                        }
                    }
                }
            }
        }
    }
"""


def test_create_attribute_and_attribute_values(
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Example name"
    name = "Value name"
    external_reference = "test-ext-ref"
    variables = {
        "input": {
            "name": attribute_name,
            "externalReference": external_reference,
            "values": [{"name": name}],
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    assert not content["data"]["attributeCreate"]["errors"]
    data = content["data"]["attributeCreate"]

    # Check if the attribute was correctly created
    assert data["attribute"]["name"] == attribute_name
    assert data["attribute"]["slug"] == slugify(attribute_name), (
        "The default slug should be the slugified name"
    )
    assert data["attribute"]["productTypes"]["edges"] == [], (
        "The attribute should not have been assigned to a product type"
    )
    assert data["attribute"]["externalReference"] == external_reference

    # Check if the attribute values were correctly created
    assert len(data["attribute"]["choices"]) == 1
    assert data["attribute"]["type"] == AttributeTypeEnum.PRODUCT_TYPE.name
    assert data["attribute"]["choices"]["edges"][0]["node"]["name"] == name
    assert data["attribute"]["choices"]["edges"][0]["node"]["slug"] == slugify(name)


@freeze_time("2022-05-12 12:00:00")
@mock.patch("saleor.plugins.webhook.plugin.get_webhooks_for_event")
@mock.patch("saleor.plugins.webhook.plugin.trigger_webhooks_async")
def test_create_attribute_trigger_webhook(
    mocked_webhook_trigger,
    mocked_get_webhooks_for_event,
    any_webhook,
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
    settings,
):
    # given
    mocked_get_webhooks_for_event.return_value = [any_webhook]
    settings.PLUGINS = ["saleor.plugins.webhook.plugin.WebhookPlugin"]

    attribute_name = "Example name"
    name = "Value name"
    variables = {
        "input": {
            "name": attribute_name,
            "values": [{"name": name}],
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        CREATE_ATTRIBUTE_MUTATION,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )
    content = get_graphql_content(response)
    data = content["data"]["attributeCreate"]
    attribute = Attribute.objects.last()

    # then
    assert not data["errors"]
    assert data["attribute"]

    mocked_webhook_trigger.assert_called_once_with(
        json.dumps(
            {
                "id": graphene.Node.to_global_id("Attribute", attribute.id),
                "name": attribute.name,
                "slug": attribute.slug,
                "meta": generate_meta(
                    requestor_data=generate_requestor(
                        SimpleLazyObject(lambda: staff_api_client.user)
                    )
                ),
            },
            cls=CustomJsonEncoder,
        ),
        WebhookEventAsyncType.ATTRIBUTE_CREATED,
        [any_webhook],
        attribute,
        SimpleLazyObject(lambda: staff_api_client.user),
        allow_replica=False,
    )


def test_create_numeric_attribute_and_attribute_values(
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Example numeric attribute name"
    name = "12.1"
    variables = {
        "input": {
            "name": attribute_name,
            "values": [{"name": name}],
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "unit": MeasurementUnitsEnum.M.name,
            "inputType": AttributeInputTypeEnum.NUMERIC.name,
            "filterableInStorefront": True,
            "filterableInDashboard": True,
            "availableInGrid": True,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["attributeCreate"]
    assert len(data["errors"]) == 1
    assert data["errors"][0]["code"] == AttributeErrorCode.INVALID.name
    assert data["errors"][0]["field"] == "values"


def test_create_numeric_attribute_and_attribute_values_not_numeric_value_provided(
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Example numeric attribute name"
    name = "Width"
    variables = {
        "input": {
            "name": attribute_name,
            "values": [{"name": name}],
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "unit": MeasurementUnitsEnum.M.name,
            "inputType": AttributeInputTypeEnum.NUMERIC.name,
            "filterableInStorefront": True,
            "filterableInDashboard": True,
            "availableInGrid": True,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["attributeCreate"]
    errors = content["data"]["attributeCreate"]["errors"]

    assert not data["attribute"]
    assert len(errors) == 1
    assert errors[0]["field"] == "values"
    assert errors[0]["code"] == AttributeErrorCode.INVALID.name


def test_create_swatch_attribute_and_attribute_values_only_name_provided(
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Example numeric attribute name"
    name = "Pink"
    variables = {
        "input": {
            "name": attribute_name,
            "values": [{"name": name}],
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "inputType": AttributeInputTypeEnum.SWATCH.name,
            "filterableInStorefront": True,
            "filterableInDashboard": True,
            "availableInGrid": True,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    assert not content["data"]["attributeCreate"]["errors"]
    data = content["data"]["attributeCreate"]

    # Check if the attribute was correctly created
    assert data["attribute"]["name"] == attribute_name
    assert data["attribute"]["slug"] == slugify(attribute_name), (
        "The default slug should be the slugified name"
    )
    assert data["attribute"]["productTypes"]["edges"] == [], (
        "The attribute should not have been assigned to a product type"
    )

    # Check if the attribute values were correctly created
    assert len(data["attribute"]["choices"]) == 1
    assert data["attribute"]["type"] == AttributeTypeEnum.PRODUCT_TYPE.name
    assert data["attribute"]["unit"] is None
    assert data["attribute"]["inputType"] == AttributeInputTypeEnum.SWATCH.name
    assert data["attribute"]["filterableInStorefront"] is True
    assert data["attribute"]["filterableInDashboard"] is True
    assert data["attribute"]["availableInGrid"] is True
    assert data["attribute"]["storefrontSearchPosition"] == 0
    assert data["attribute"]["choices"]["edges"][0]["node"]["name"] == name
    assert data["attribute"]["choices"]["edges"][0]["node"]["slug"] == slugify(name)


def test_create_swatch_attribute_and_attribute_values_with_file(
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Example numeric attribute name"
    name = "Logo"
    file_url = "https://example.com/test_media/test_logo.png"
    content_type = "image/png"
    variables = {
        "input": {
            "name": attribute_name,
            "values": [
                {"name": name, "fileUrl": file_url, "contentType": content_type}
            ],
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "inputType": AttributeInputTypeEnum.SWATCH.name,
            "filterableInStorefront": True,
            "filterableInDashboard": True,
            "availableInGrid": True,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    assert not content["data"]["attributeCreate"]["errors"]
    data = content["data"]["attributeCreate"]

    # Check if the attribute was correctly created
    assert data["attribute"]["name"] == attribute_name
    assert data["attribute"]["slug"] == slugify(attribute_name), (
        "The default slug should be the slugified name"
    )
    assert data["attribute"]["productTypes"]["edges"] == [], (
        "The attribute should not have been assigned to a product type"
    )

    # Check if the attribute values were correctly created
    assert len(data["attribute"]["choices"]["edges"]) == 1
    assert data["attribute"]["type"] == AttributeTypeEnum.PRODUCT_TYPE.name
    assert data["attribute"]["unit"] is None
    assert data["attribute"]["inputType"] == AttributeInputTypeEnum.SWATCH.name
    assert data["attribute"]["filterableInStorefront"] is True
    assert data["attribute"]["filterableInDashboard"] is True
    assert data["attribute"]["availableInGrid"] is True
    assert data["attribute"]["storefrontSearchPosition"] == 0
    assert data["attribute"]["choices"]["edges"][0]["node"]["name"] == name
    assert data["attribute"]["choices"]["edges"][0]["node"]["slug"] == slugify(name)
    assert data["attribute"]["choices"]["edges"][0]["node"]["file"] == {
        "url": file_url,
        "contentType": content_type,
    }


def test_create_swatch_attribute_and_attribute_values_with_value(
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Example numeric attribute name"
    name = "Pink"
    value = "#ffc0cb"
    variables = {
        "input": {
            "name": attribute_name,
            "values": [{"name": name, "value": value}],
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "inputType": AttributeInputTypeEnum.SWATCH.name,
            "filterableInStorefront": True,
            "filterableInDashboard": True,
            "availableInGrid": True,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    assert not content["data"]["attributeCreate"]["errors"]
    data = content["data"]["attributeCreate"]

    # Check if the attribute was correctly created
    assert data["attribute"]["name"] == attribute_name
    assert data["attribute"]["slug"] == slugify(attribute_name), (
        "The default slug should be the slugified name"
    )
    assert data["attribute"]["productTypes"]["edges"] == [], (
        "The attribute should not have been assigned to a product type"
    )

    # Check if the attribute values were correctly created
    assert len(data["attribute"]["choices"]["edges"]) == 1
    assert data["attribute"]["type"] == AttributeTypeEnum.PRODUCT_TYPE.name
    assert data["attribute"]["unit"] is None
    assert data["attribute"]["inputType"] == AttributeInputTypeEnum.SWATCH.name
    assert data["attribute"]["filterableInStorefront"] is True
    assert data["attribute"]["filterableInDashboard"] is True
    assert data["attribute"]["availableInGrid"] is True
    assert data["attribute"]["storefrontSearchPosition"] == 0
    assert data["attribute"]["choices"]["edges"][0]["node"]["name"] == name
    assert data["attribute"]["choices"]["edges"][0]["node"]["slug"] == slugify(name)
    assert data["attribute"]["choices"]["edges"][0]["node"]["file"] is None
    assert data["attribute"]["choices"]["edges"][0]["node"]["value"] == value


def test_create_swatch_attribute_and_attribute_values_file_and_value_provided(
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Example numeric attribute name"
    name = "Pink"
    file_url = "https://example.com/test_media/test_file.jpeg"
    variables = {
        "input": {
            "name": attribute_name,
            "values": [{"name": name, "value": "#A8A8A8", "fileUrl": file_url}],
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "inputType": AttributeInputTypeEnum.SWATCH.name,
            "filterableInStorefront": True,
            "filterableInDashboard": True,
            "availableInGrid": True,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["attributeCreate"]
    errors = data["errors"]
    assert not data["attribute"]
    assert len(errors) == 1
    assert errors[0]["field"] == "values"
    assert errors[0]["code"] == AttributeErrorCode.INVALID.name


@pytest.mark.parametrize(
    ("field", "value"),
    [("fileUrl", "test.jpg"), ("value", "blue"), ("contentType", "jpg")],
)
def test_create_not_swatch_attribute_provide_not_valid_data(
    field,
    value,
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Example numeric attribute name"
    name = "Test"
    variables = {
        "input": {
            "name": attribute_name,
            "values": [{"name": name, field: value}],
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "inputType": AttributeInputTypeEnum.DROPDOWN.name,
            "filterableInStorefront": True,
            "filterableInDashboard": True,
            "availableInGrid": True,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["attributeCreate"]
    errors = data["errors"]
    assert not data["attribute"]
    assert len(errors) == 1
    assert errors[0]["field"] == "values"
    assert errors[0]["code"] == AttributeErrorCode.INVALID.name


def test_create_attribute_with_file_input_type(
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Example name"
    variables = {
        "input": {
            "name": attribute_name,
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "inputType": AttributeInputTypeEnum.FILE.name,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    assert not content["data"]["attributeCreate"]["errors"]
    data = content["data"]["attributeCreate"]

    # Check if the attribute was correctly created
    assert data["attribute"]["name"] == attribute_name
    assert data["attribute"]["slug"] == slugify(attribute_name), (
        "The default slug should be the slugified name"
    )
    assert data["attribute"]["productTypes"]["edges"] == [], (
        "The attribute should not have been assigned to a product type"
    )

    # Check if the attribute values were correctly created
    assert len(data["attribute"]["choices"]["edges"]) == 0
    assert data["attribute"]["type"] == AttributeTypeEnum.PRODUCT_TYPE.name
    assert data["attribute"]["inputType"] == AttributeInputTypeEnum.FILE.name


@pytest.mark.parametrize(
    "entity_type",
    [
        AttributeEntityTypeEnum.PAGE.name,
        AttributeEntityTypeEnum.PRODUCT.name,
        AttributeEntityTypeEnum.COLLECTION.name,
        AttributeEntityTypeEnum.CATEGORY.name,
    ],
)
def test_create_attribute_with_reference_input_type(
    entity_type,
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Example name"
    variables = {
        "input": {
            "name": attribute_name,
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "inputType": AttributeInputTypeEnum.REFERENCE.name,
            "entityType": entity_type,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    assert not content["data"]["attributeCreate"]["errors"]
    data = content["data"]["attributeCreate"]

    # Check if the attribute was correctly created
    assert data["attribute"]["name"] == attribute_name
    assert data["attribute"]["slug"] == slugify(attribute_name), (
        "The default slug should be the slugified name"
    )
    assert data["attribute"]["productTypes"]["edges"] == [], (
        "The attribute should not have been assigned to a product type"
    )

    # Check if the attribute values were correctly created
    assert len(data["attribute"]["choices"]["edges"]) == 0
    assert data["attribute"]["type"] == AttributeTypeEnum.PRODUCT_TYPE.name
    assert data["attribute"]["inputType"] == AttributeInputTypeEnum.REFERENCE.name
    assert data["attribute"]["entityType"] == entity_type


def test_create_attribute_with_reference_input_type_entity_type_not_given(
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Example name"
    variables = {
        "input": {
            "name": attribute_name,
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "inputType": AttributeInputTypeEnum.REFERENCE.name,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["attributeCreate"]
    errors = data["errors"]

    assert not data["attribute"]
    assert len(errors) == 1
    assert errors[0]["field"] == "entityType"
    assert errors[0]["code"] == AttributeErrorCode.REQUIRED.name


@pytest.mark.parametrize(
    "entity_type",
    [
        AttributeEntityTypeEnum.PAGE.name,
        AttributeEntityTypeEnum.PRODUCT.name,
        AttributeEntityTypeEnum.COLLECTION.name,
        AttributeEntityTypeEnum.CATEGORY.name,
    ],
)
def test_create_attribute_with_single_reference_input_type(
    entity_type,
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Example name"
    variables = {
        "input": {
            "name": attribute_name,
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "inputType": AttributeInputTypeEnum.SINGLE_REFERENCE.name,
            "entityType": entity_type,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    assert not content["data"]["attributeCreate"]["errors"]
    data = content["data"]["attributeCreate"]

    # Check if the attribute was correctly created
    assert data["attribute"]["name"] == attribute_name
    assert data["attribute"]["slug"] == slugify(attribute_name), (
        "The default slug should be the slugified name"
    )
    assert data["attribute"]["productTypes"]["edges"] == [], (
        "The attribute should not have been assigned to a product type"
    )

    # Check if the attribute values were correctly created
    assert len(data["attribute"]["choices"]["edges"]) == 0
    assert data["attribute"]["type"] == AttributeTypeEnum.PRODUCT_TYPE.name
    assert (
        data["attribute"]["inputType"] == AttributeInputTypeEnum.SINGLE_REFERENCE.name
    )
    assert data["attribute"]["entityType"] == entity_type


def test_create_attribute_with_single_reference_input_type_entity_type_not_given(
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Example name"
    variables = {
        "input": {
            "name": attribute_name,
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "inputType": AttributeInputTypeEnum.SINGLE_REFERENCE.name,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["attributeCreate"]
    errors = data["errors"]

    assert not data["attribute"]
    assert len(errors) == 1
    assert errors[0]["field"] == "entityType"
    assert errors[0]["code"] == AttributeErrorCode.REQUIRED.name


def test_create_attribute_with_plain_text_input_type(
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Example name"
    variables = {
        "input": {
            "name": attribute_name,
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "inputType": AttributeInputTypeEnum.PLAIN_TEXT.name,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    assert not content["data"]["attributeCreate"]["errors"]
    data = content["data"]["attributeCreate"]

    # Check if the attribute was correctly created
    assert data["attribute"]["name"] == attribute_name
    assert data["attribute"]["slug"] == slugify(attribute_name), (
        "The default slug should be the slugified name"
    )
    assert data["attribute"]["productTypes"]["edges"] == [], (
        "The attribute should not have been assigned to a product type"
    )

    # Check if the attribute values were correctly created
    assert len(data["attribute"]["choices"]["edges"]) == 0
    assert data["attribute"]["type"] == AttributeTypeEnum.PRODUCT_TYPE.name
    assert data["attribute"]["inputType"] == AttributeInputTypeEnum.PLAIN_TEXT.name


def test_create_page_attribute_and_attribute_values(
    staff_api_client,
    permission_manage_page_types_and_attributes,
    permission_manage_pages,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Example name"
    name = "Value name"
    variables = {
        "input": {
            "name": attribute_name,
            "values": [{"name": name}],
            "type": AttributeTypeEnum.PAGE_TYPE.name,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_page_types_and_attributes,
            permission_manage_pages,
        ],
    )

    # then
    content = get_graphql_content(response)
    assert not content["data"]["attributeCreate"]["errors"]
    data = content["data"]["attributeCreate"]

    # Check if the attribute was correctly created
    assert data["attribute"]["name"] == attribute_name
    assert data["attribute"]["slug"] == slugify(attribute_name), (
        "The default slug should be the slugified name"
    )
    assert data["attribute"]["productTypes"]["edges"] == [], (
        "The attribute should not have been assigned to a product type"
    )
    assert data["attribute"]["filterableInStorefront"] is False
    assert data["attribute"]["filterableInDashboard"] is False
    assert data["attribute"]["availableInGrid"] is False
    assert data["attribute"]["storefrontSearchPosition"] == 0

    # Check if the attribute values were correctly created
    assert len(data["attribute"]["choices"]["edges"]) == 1
    assert data["attribute"]["type"] == AttributeTypeEnum.PAGE_TYPE.name
    assert data["attribute"]["choices"]["edges"][0]["node"]["name"] == name
    assert data["attribute"]["choices"]["edges"][0]["node"]["slug"] == slugify(name)


def test_create_attribute_with_file_input_type_and_values(
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Example name"
    name = "Value name"
    variables = {
        "input": {
            "name": attribute_name,
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "values": [{"name": name}],
            "inputType": AttributeInputTypeEnum.FILE.name,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["attributeCreate"]
    errors = data["errors"]

    assert not data["attribute"]
    assert len(errors) == 1
    assert errors[0]["field"] == "values"
    assert errors[0]["code"] == AttributeErrorCode.INVALID.name


def test_create_attribute_with_file_input_type_correct_attribute_settings(
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Example name"
    variables = {
        "input": {
            "name": attribute_name,
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "inputType": AttributeInputTypeEnum.FILE.name,
            "filterableInStorefront": False,
            "filterableInDashboard": False,
            "availableInGrid": False,
            "storefrontSearchPosition": 0,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    assert not content["data"]["attributeCreate"]["errors"]
    data = content["data"]["attributeCreate"]

    # Check if the attribute was correctly created
    assert data["attribute"]["name"] == attribute_name
    assert data["attribute"]["slug"] == slugify(attribute_name), (
        "The default slug should be the slugified name"
    )
    assert data["attribute"]["productTypes"]["edges"] == [], (
        "The attribute should not have been assigned to a product type"
    )

    # Check if the attribute values were correctly created
    assert len(data["attribute"]["choices"]["edges"]) == 0
    assert data["attribute"]["type"] == AttributeTypeEnum.PRODUCT_TYPE.name
    assert data["attribute"]["inputType"] == AttributeInputTypeEnum.FILE.name


def test_create_attribute_with_file_input_type_and_invalid_settings(
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Example name"
    variables = {
        "input": {
            "name": attribute_name,
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "inputType": AttributeInputTypeEnum.FILE.name,
            "filterableInStorefront": True,
            "filterableInDashboard": True,
            "availableInGrid": True,
            "storefrontSearchPosition": 1,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["attributeCreate"]
    errors = data["errors"]

    assert not data["attribute"]
    assert len(errors) == 4
    assert {error["field"] for error in errors} == {
        "filterableInStorefront",
        "filterableInDashboard",
        "availableInGrid",
        "storefrontSearchPosition",
    }
    assert {error["code"] for error in errors} == {AttributeErrorCode.INVALID.name}


@pytest.mark.parametrize(
    "entity_type",
    [AttributeEntityTypeEnum.PAGE.name, AttributeEntityTypeEnum.PRODUCT.name],
)
def test_create_attribute_with_reference_input_type_invalid_settings(
    entity_type,
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Example name"
    variables = {
        "input": {
            "name": attribute_name,
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "inputType": AttributeInputTypeEnum.REFERENCE.name,
            "entityType": entity_type,
            "filterableInStorefront": True,
            "filterableInDashboard": True,
            "availableInGrid": True,
            "storefrontSearchPosition": 1,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["attributeCreate"]
    errors = data["errors"]

    assert not data["attribute"]
    assert len(errors) == 4
    assert {error["field"] for error in errors} == {
        "filterableInStorefront",
        "filterableInDashboard",
        "availableInGrid",
        "storefrontSearchPosition",
    }
    assert {error["code"] for error in errors} == {AttributeErrorCode.INVALID.name}


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("filterableInStorefront", True),
        ("filterableInDashboard", True),
        ("availableInGrid", True),
        ("storefrontSearchPosition", 4),
    ],
)
def test_create_attribute_with_file_input_type_and_invalid_one_settings_value(
    field,
    value,
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Example name"
    variables = {
        "input": {
            "name": attribute_name,
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "inputType": AttributeInputTypeEnum.FILE.name,
            field: value,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["attributeCreate"]
    errors = data["errors"]

    assert not data["attribute"]
    assert len(errors) == 1
    assert errors[0]["field"] == field
    assert errors[0]["code"] == AttributeErrorCode.INVALID.name


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("filterableInStorefront", True),
        ("filterableInDashboard", True),
        ("availableInGrid", True),
        ("storefrontSearchPosition", 4),
    ],
)
def test_create_attribute_with_reference_input_type_invalid_one_settings_value(
    field,
    value,
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Example name"
    variables = {
        "input": {
            "name": attribute_name,
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "inputType": AttributeInputTypeEnum.REFERENCE.name,
            "entityType": AttributeEntityTypeEnum.PAGE.name,
            field: value,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["attributeCreate"]
    errors = data["errors"]

    assert not data["attribute"]
    assert len(errors) == 1
    assert errors[0]["field"] == field
    assert errors[0]["code"] == AttributeErrorCode.INVALID.name


@pytest.mark.parametrize(
    "entity_type",
    [AttributeEntityTypeEnum.PAGE.name, AttributeEntityTypeEnum.PRODUCT.name],
)
def test_create_attribute_with_reference_input_type_values_given(
    entity_type,
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Example name"
    variables = {
        "input": {
            "name": attribute_name,
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "inputType": AttributeInputTypeEnum.REFERENCE.name,
            "entityType": entity_type,
            "values": [{"name": "test-value"}],
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["attributeCreate"]
    errors = data["errors"]

    assert not data["attribute"]
    assert len(errors) == 1
    assert errors[0]["field"] == "values"
    assert errors[0]["code"] == AttributeErrorCode.INVALID.name


@pytest.mark.parametrize(
    ("input_slug", "expected_slug"),
    [
        ("my-slug", "my-slug"),
        (None, "my-name"),
        ("", "my-name"),
        ("わたし-わ-にっぽん-です", "わたし-わ-にっぽん-です"),
    ],
)
def test_create_attribute_with_given_slug(
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
    input_slug,
    expected_slug,
):
    # given
    staff_api_client.user.user_permissions.add(
        permission_manage_product_types_and_attributes
    )
    query = """
        mutation createAttribute(
            $name: String!, $slug: String, $type: AttributeTypeEnum!) {
        attributeCreate(input: {name: $name, slug: $slug, type: $type}) {
            errors {
                field
                message
                code
            }
            attribute {
                slug
            }
        }
    }
    """

    attribute_name = "My Name"
    variables = {
        "name": attribute_name,
        "slug": input_slug,
        "type": AttributeTypeEnum.PRODUCT_TYPE.name,
    }

    # when
    content = get_graphql_content(staff_api_client.post_graphql(query, variables))

    # then
    assert not content["data"]["attributeCreate"]["errors"]
    assert content["data"]["attributeCreate"]["attribute"]["slug"] == expected_slug


def test_create_attribute_value_name_and_slug_with_unicode(
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION
    name = "わたし わ にっぽん です"
    slug = "わたし-わ-にっぽん-で"
    variables = {
        "input": {
            "name": name,
            "slug": slug,
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["attributeCreate"]
    assert not data["errors"]
    assert data["attribute"]["name"] == name
    assert data["attribute"]["slug"] == slug


@pytest.mark.parametrize(
    ("name_1", "name_2", "error_msg", "error_code"),
    [
        (
            "Red color",
            "Red color",
            "Provided values are not unique.",
            AttributeErrorCode.UNIQUE,
        ),
        (
            "Red color",
            "red color",
            "Provided values are not unique.",
            AttributeErrorCode.UNIQUE,
        ),
    ],
)
def test_create_attribute_and_attribute_values_errors(
    staff_api_client,
    name_1,
    name_2,
    error_msg,
    error_code,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
    product_type,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION
    variables = {
        "input": {
            "name": "Example name",
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "values": [{"name": name_1}, {"name": name_2}],
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    errors = content["data"]["attributeCreate"]["errors"]
    assert errors
    assert errors[0]["field"] == "values"
    assert errors[0]["message"] == error_msg
    assert errors[0]["code"] == error_code.name


def test_create_attribute_with_non_unique_external_reference(
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
    color_attribute,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    ext_ref = "test-ext-ref"
    color_attribute.external_reference = ext_ref
    color_attribute.save(update_fields=["external_reference"])

    variables = {
        "input": {
            "name": "some test name",
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "externalReference": ext_ref,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )
    content = get_graphql_content(response)

    # then
    error = content["data"]["attributeCreate"]["errors"][0]
    assert error["field"] == "externalReference"
    assert error["code"] == AttributeErrorCode.UNIQUE.name
    assert error["message"] == "Attribute with this External reference already exists."


def test_create_attribute_similar_names(
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
    product_type,
):
    # given
    name_1 = "15"
    name_2 = "1.5"

    query = CREATE_ATTRIBUTE_MUTATION
    variables = {
        "input": {
            "name": "Example name",
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "values": [{"name": name_1}, {"name": name_2}],
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    assert slugify(name_1) == slugify(name_2)
    content = get_graphql_content(response)
    errors = content["data"]["attributeCreate"]["errors"]
    assert len(errors) == 0
    values_edges = content["data"]["attributeCreate"]["attribute"]["choices"]["edges"]
    assert len(values_edges) == 2
    slugs = [node["node"]["slug"] for node in values_edges]
    assert set(slugs) == {"15", "15-2"}


@pytest.mark.parametrize(
    "input_type",
    [
        AttributeInputTypeEnum.SINGLE_REFERENCE.name,
        AttributeInputTypeEnum.REFERENCE.name,
    ],
)
def test_create_product_reference_attribute_with_reference_types(
    input_type,
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
    product_type,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Reference attribute"
    product_reference_type_id = graphene.Node.to_global_id(
        "ProductType", product_type.id
    )
    type = AttributeTypeEnum.PRODUCT_TYPE.name
    entity_type = AttributeEntityTypeEnum.PRODUCT.name
    variables = {
        "input": {
            "name": attribute_name,
            "type": type,
            "inputType": input_type,
            "entityType": entity_type,
            "referenceTypes": [product_reference_type_id],
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    assert not content["data"]["attributeCreate"]["errors"]
    data = content["data"]["attributeCreate"]

    # Check if the attribute was correctly created
    assert data["attribute"]["name"] == attribute_name
    assert data["attribute"]["slug"] == slugify(attribute_name)
    assert data["attribute"]["productTypes"]["edges"] == []
    assert data["attribute"]["type"] == type
    assert data["attribute"]["inputType"] == input_type
    assert data["attribute"]["entityType"] == entity_type
    assert len(data["attribute"]["referenceTypes"]) == 1
    assert data["attribute"]["referenceTypes"][0]["id"] == product_reference_type_id
    assert data["attribute"]["referenceTypes"][0]["slug"] == product_type.slug


@pytest.mark.parametrize(
    "input_type",
    [
        AttributeInputTypeEnum.SINGLE_REFERENCE.name,
        AttributeInputTypeEnum.REFERENCE.name,
    ],
)
def test_create_variant_reference_attribute_with_reference_types(
    input_type,
    staff_api_client,
    permission_manage_page_types_and_attributes,
    permission_manage_products,
    product_type,
    product_type_with_product_attributes,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Reference attribute"
    type = AttributeTypeEnum.PAGE_TYPE.name
    entity_type = AttributeEntityTypeEnum.PRODUCT_VARIANT.name
    product_type_ids = [
        graphene.Node.to_global_id("ProductType", ref_type.id)
        for ref_type in [product_type_with_product_attributes, product_type]
    ]
    variables = {
        "input": {
            "name": attribute_name,
            "type": type,
            "inputType": input_type,
            "entityType": entity_type,
            "referenceTypes": product_type_ids,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_page_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    assert not content["data"]["attributeCreate"]["errors"]
    data = content["data"]["attributeCreate"]

    # Check if the attribute was correctly created
    assert data["attribute"]["name"] == attribute_name
    assert data["attribute"]["slug"] == slugify(attribute_name)
    assert data["attribute"]["productTypes"]["edges"] == []
    assert data["attribute"]["type"] == type
    assert data["attribute"]["inputType"] == input_type
    assert data["attribute"]["entityType"] == entity_type
    assert len(data["attribute"]["referenceTypes"]) == len(product_type_ids)
    assert {ref_type["id"] for ref_type in data["attribute"]["referenceTypes"]} == set(
        product_type_ids
    )


@pytest.mark.parametrize(
    "input_type",
    [
        AttributeInputTypeEnum.SINGLE_REFERENCE.name,
        AttributeInputTypeEnum.REFERENCE.name,
    ],
)
def test_create_page_reference_attribute_with_reference_types(
    input_type,
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
    page_type_list,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Reference attribute"
    type = AttributeTypeEnum.PRODUCT_TYPE.name
    entity_type = AttributeEntityTypeEnum.PAGE.name
    page_type_ids = [
        graphene.Node.to_global_id("PageType", ref_type.id)
        for ref_type in page_type_list
    ]
    variables = {
        "input": {
            "name": attribute_name,
            "type": type,
            "inputType": input_type,
            "entityType": entity_type,
            "referenceTypes": page_type_ids,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    assert not content["data"]["attributeCreate"]["errors"]
    data = content["data"]["attributeCreate"]

    # Check if the attribute was correctly created
    assert data["attribute"]["name"] == attribute_name
    assert data["attribute"]["slug"] == slugify(attribute_name)
    assert data["attribute"]["productTypes"]["edges"] == []
    assert data["attribute"]["type"] == type
    assert data["attribute"]["inputType"] == input_type
    assert data["attribute"]["entityType"] == entity_type
    assert len(data["attribute"]["referenceTypes"]) == len(page_type_ids)
    assert {ref_type["id"] for ref_type in data["attribute"]["referenceTypes"]} == set(
        page_type_ids
    )


@pytest.mark.parametrize(
    "entity_type",
    [
        AttributeEntityTypeEnum.COLLECTION.name,
        AttributeEntityTypeEnum.CATEGORY.name,
    ],
)
def test_create_reference_attribute_with_reference_types_not_valid_entity_type(
    entity_type,
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
    product_type,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Reference attribute"
    type = AttributeTypeEnum.PRODUCT_TYPE.name
    input_type = AttributeInputTypeEnum.REFERENCE.name
    product_reference_type_id = graphene.Node.to_global_id(
        "ProductType", product_type.id
    )
    variables = {
        "input": {
            "name": attribute_name,
            "type": type,
            "inputType": input_type,
            "entityType": entity_type,
            "referenceTypes": [product_reference_type_id],
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    assert not content["data"]["attributeCreate"]["attribute"]
    errors = content["data"]["attributeCreate"]["errors"]
    assert len(errors) == 1
    assert errors[0]["field"] == "referenceTypes"
    assert errors[0]["code"] == AttributeErrorCode.INVALID.name


def test_create_attribute_with_reference_types_invalid_input_type(
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
    product_type,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Reference attribute"
    input_type = AttributeInputTypeEnum.DROPDOWN.name
    product_reference_type_id = graphene.Node.to_global_id(
        "ProductType", product_type.id
    )
    variables = {
        "input": {
            "name": attribute_name,
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "inputType": input_type,
            "referenceTypes": [product_reference_type_id],
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    assert not content["data"]["attributeCreate"]["attribute"]
    errors = content["data"]["attributeCreate"]["errors"]
    assert len(errors) == 1
    assert errors[0]["field"] == "referenceTypes"
    assert errors[0]["code"] == AttributeErrorCode.INVALID.name


@mock.patch("saleor.graphql.attribute.mutations.mixins.REFERENCE_TYPES_LIMIT", 1)
def test_create_attribute_with_reference_types_limit_exceeded(
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
    product_type,
    product_type_with_product_attributes,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Single variant reference attribute"
    input_type = AttributeInputTypeEnum.REFERENCE.name
    product_type_ids = [
        graphene.Node.to_global_id("ProductType", ref_type.id)
        for ref_type in [product_type_with_product_attributes, product_type]
    ]
    variables = {
        "input": {
            "name": attribute_name,
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "entityType": AttributeEntityTypeEnum.PRODUCT_VARIANT.name,
            "inputType": input_type,
            "referenceTypes": product_type_ids,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    assert not content["data"]["attributeCreate"]["attribute"]
    errors = content["data"]["attributeCreate"]["errors"]
    assert len(errors) == 1
    assert errors[0]["field"] == "referenceTypes"
    assert errors[0]["code"] == AttributeErrorCode.INVALID.name


def test_create_attribute_with_reference_types_page_types_provided_for_variant_ref(
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
    page_type_list,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Single variant reference attribute"
    input_type = AttributeInputTypeEnum.REFERENCE.name
    page_type_ids = [
        graphene.Node.to_global_id("PageType", ref_type.id)
        for ref_type in page_type_list
    ]
    variables = {
        "input": {
            "name": attribute_name,
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "entityType": AttributeEntityTypeEnum.PRODUCT_VARIANT.name,
            "inputType": input_type,
            "referenceTypes": page_type_ids,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    assert not content["data"]["attributeCreate"]["attribute"]
    errors = content["data"]["attributeCreate"]["errors"]
    assert len(errors) == 1
    assert errors[0]["field"] == "referenceTypes"
    assert errors[0]["code"] == AttributeErrorCode.INVALID.name


def test_create_attribute_with_reference_types_product_types_provided_for_page_ref(
    staff_api_client,
    permission_manage_product_types_and_attributes,
    permission_manage_products,
    product_type,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Single variant reference attribute"
    input_type = AttributeInputTypeEnum.REFERENCE.name
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.id)
    variables = {
        "input": {
            "name": attribute_name,
            "type": AttributeTypeEnum.PRODUCT_TYPE.name,
            "entityType": AttributeEntityTypeEnum.PAGE.name,
            "inputType": input_type,
            "referenceTypes": [product_type_id],
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_product_types_and_attributes,
            permission_manage_products,
        ],
    )

    # then
    content = get_graphql_content(response)
    assert not content["data"]["attributeCreate"]["attribute"]
    errors = content["data"]["attributeCreate"]["errors"]
    assert len(errors) == 1
    assert errors[0]["field"] == "referenceTypes"
    assert errors[0]["code"] == AttributeErrorCode.INVALID.name


def test_create_customer_attribute(
    staff_api_client, permission_manage_customer_types_and_attributes
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Loyalty level"
    variables = {
        "input": {
            "name": attribute_name,
            "type": AttributeTypeEnum.CUSTOMER_TYPE.name,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[permission_manage_customer_types_and_attributes],
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["attributeCreate"]
    assert data["errors"] == []
    assert data["attribute"]["name"] == attribute_name
    assert data["attribute"]["slug"] == slugify(attribute_name)
    assert data["attribute"]["type"] == AttributeTypeEnum.CUSTOMER_TYPE.name

    attribute = Attribute.objects.get(slug=slugify(attribute_name))
    assert attribute.type == AttributeType.CUSTOMER_TYPE


def test_create_customer_attribute_without_customer_type_permission(
    staff_api_client,
    permission_manage_page_types_and_attributes,
    permission_manage_product_types_and_attributes,
):
    # given
    query = CREATE_ATTRIBUTE_MUTATION

    attribute_name = "Loyalty level"
    variables = {
        "input": {
            "name": attribute_name,
            "type": AttributeTypeEnum.CUSTOMER_TYPE.name,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[
            permission_manage_page_types_and_attributes,
            permission_manage_product_types_and_attributes,
        ],
    )

    # then
    assert_no_permission(response)
    assert not Attribute.objects.filter(slug=slugify(attribute_name)).exists()


def test_create_with_metadata(
    staff_api_client, permission_manage_product_types_and_attributes, mocker
):
    # given
    webhook = mocker.patch("saleor.plugins.manager.PluginsManager.attribute_created")
    attribute_input = {
        "name": "Attribute with metadata",
        "type": AttributeTypeEnum.PRODUCT_TYPE.name,
    }
    metadata = {"public-key": "public-value"}
    private_metadata = {"private-key": "private-value"}
    variables = {
        "input": {
            **attribute_input,
            "metadata": [
                {"key": key, "value": value} for key, value in metadata.items()
            ],
            "privateMetadata": [
                {"key": key, "value": value} for key, value in private_metadata.items()
            ],
        }
    }

    # when
    response = staff_api_client.post_graphql(
        CREATE_ATTRIBUTE_MUTATION,
        variables,
        permissions=[permission_manage_product_types_and_attributes],
    )

    # then
    data = get_graphql_content(response)["data"]["attributeCreate"]
    assert data["errors"] == []
    instance = Attribute.objects.get(name=attribute_input["name"])
    assert instance.metadata == metadata
    assert instance.private_metadata == private_metadata
    webhook.assert_called_once()


@pytest.mark.parametrize(
    ("_case", "input_field"),
    [
        ("public", "metadata"),
        ("private", "privateMetadata"),
    ],
)
def test_create_with_empty_metadata_key(
    _case,
    input_field,
    staff_api_client,
    permission_manage_product_types_and_attributes,
    mocker,
):
    # given
    webhook = mocker.patch("saleor.plugins.manager.PluginsManager.attribute_created")
    attribute_input = {
        "name": "Attribute with metadata",
        "type": AttributeTypeEnum.PRODUCT_TYPE.name,
    }
    variables = {
        "input": {**attribute_input, input_field: [{"key": "", "value": "value"}]}
    }

    # when
    response = staff_api_client.post_graphql(
        CREATE_ATTRIBUTE_MUTATION,
        variables,
        permissions=[permission_manage_product_types_and_attributes],
    )

    # then
    data = get_graphql_content(response)["data"]["attributeCreate"]
    assert data["attribute"] is None
    assert data["errors"] == [
        {
            "field": input_field,
            "code": AttributeErrorCode.REQUIRED.name,
            "message": "Metadata key cannot be empty.",
        }
    ]
    assert Attribute.objects.filter(name=attribute_input["name"]).exists() is False
    webhook.assert_not_called()
