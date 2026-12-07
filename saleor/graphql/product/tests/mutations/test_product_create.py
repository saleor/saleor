import datetime
import json
from unittest.mock import ANY, patch

import graphene
import pytest
from django.conf import settings
from django.utils.text import slugify
from freezegun import freeze_time

from .....core.taxes import TaxType
from .....discount.utils.promotion import get_active_catalogue_promotion_rules
from .....graphql.core.enums import AttributeErrorCode
from .....graphql.tests.utils import (
    get_graphql_content,
    get_graphql_content_from_response,
)
from .....plugins.manager import PluginsManager
from .....product.error_codes import ProductErrorCode
from .....product.models import Collection, Product
from .....tests.utils import dummy_editorjs

CREATE_PRODUCT_MUTATION = """
mutation createProduct($input: ProductCreateInput!) {
  productCreate(input: $input) {
    product {
      id
      category {
        name
      }
      description
      chargeTaxes
      taxClass {
        id
      }
      taxType {
        taxCode
        description
      }
      name
      slug
      rating
      productType {
        name
      }
      metadata {
        key
        value
      }
      privateMetadata {
        key
        value
      }
      assignedAttributes(limit:10) {
        attribute {
          slug
        }
        ... on AssignedNumericAttribute {
          value
        }
        ... on AssignedTextAttribute {
          text: value
        }
        ... on AssignedPlainTextAttribute {
          plain_text: value
        }
        ... on AssignedFileAttribute {
          file: value {
            contentType
            url
          }
        }
        ... on AssignedMultiPageReferenceAttribute {
          pages: value {
            slug
          }
        }
        ... on AssignedMultiProductReferenceAttribute {
          products: value {
            slug
          }
        }
        ... on AssignedMultiCategoryReferenceAttribute {
          categories: value {
            slug
          }
        }
        ... on AssignedMultiCollectionReferenceAttribute {
          collections: value {
            slug
          }
        }
        ... on AssignedSinglePageReferenceAttribute {
          page: value {
            slug
          }
        }
        ... on AssignedSingleProductReferenceAttribute {
          product: value {
            slug
          }
        }
        ... on AssignedSingleProductVariantReferenceAttribute {
          variant: value {
            sku
          }
        }
        ... on AssignedSingleCategoryReferenceAttribute {
          category: value {
            slug
          }
        }
        ... on AssignedSingleCollectionReferenceAttribute {
          collection: value {
            slug
          }
        }
        ... on AssignedMultiProductVariantReferenceAttribute {
          variants: value {
            sku
          }
        }
        ... on AssignedSingleChoiceAttribute {
          choice: value {
            name
            slug
          }
        }
        ... on AssignedMultiChoiceAttribute {
          multi: value {
            name
            slug
          }
        }
        ... on AssignedSwatchAttribute {
          swatch: value {
            name
            slug
            hexColor
            file {
              url
              contentType
            }
          }
        }
        ... on AssignedBooleanAttribute {
          bool: value
        }
        ... on AssignedDateAttribute {
          date: value
        }
        ... on AssignedDateTimeAttribute {
          datetime: value
        }
      }
      attributes {
        attribute {
          slug
        }
        values {
          slug
          name
          reference
          richText
          plainText
          boolean
          dateTime
          date
          file {
            url
            contentType
          }
        }
      }
      externalReference
    }
    errors {
      field
      code
      message
      attributes
    }
  }
}
"""


@patch("saleor.plugins.manager.PluginsManager.product_updated")
@patch("saleor.plugins.manager.PluginsManager.product_created")
def test_create_product(
    created_webhook_mock,
    updated_webhook_mock,
    staff_api_client,
    product_type,
    category,
    size_attribute,
    description_json,
    permission_manage_products,
    monkeypatch,
    tax_classes,
):
    # given

    description_json = json.dumps(description_json)
    metadata_key = "md key"
    metadata_value = "md value"
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"
    tax_class_id = graphene.Node.to_global_id("TaxClass", tax_classes[0].pk)
    external_reference = "test-ext-ref"

    # Mock tax interface with fake response from tax gateway
    monkeypatch.setattr(
        PluginsManager,
        "get_tax_code_from_object_meta",
        lambda self, x, channel_slug: TaxType(description="", code=product_tax_rate),
    )

    # Default attribute defined in product_type fixture
    color_attr = product_type.product_attributes.get(name="Color")
    color_value_slug = color_attr.values.first().slug
    color_value_name = color_attr.values.first().name
    color_attr_id = graphene.Node.to_global_id("Attribute", color_attr.id)

    # Add second attribute
    product_type.product_attributes.add(size_attribute)
    size_attr_id = graphene.Node.to_global_id("Attribute", size_attribute.id)
    non_existent_attr_value = "The cake is a lie"

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxClass": tax_class_id,
            "taxCode": product_tax_rate,
            "attributes": [
                {"id": color_attr_id, "values": [color_value_name]},
                {"id": size_attr_id, "values": [non_existent_attr_value]},
            ],
            "metadata": [{"key": metadata_key, "value": metadata_value}],
            "privateMetadata": [{"key": metadata_key, "value": metadata_value}],
            "externalReference": external_reference,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        CREATE_PRODUCT_MUTATION, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]

    # then
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["description"] == description_json
    assert data["product"]["chargeTaxes"] == product_charge_taxes
    assert data["product"]["taxType"]["taxCode"] == product_tax_rate
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name
    assert data["product"]["taxClass"]["id"] == tax_class_id
    assert data["product"]["externalReference"] == external_reference

    values = (
        data["product"]["attributes"][0]["values"][0]["slug"],
        data["product"]["attributes"][1]["values"][0]["slug"],
    )
    assert slugify(non_existent_attr_value) in values
    assert color_value_slug in values

    assigned_attributes = data["product"]["assignedAttributes"]
    assert len(assigned_attributes) == 2
    assert assigned_attributes[0]["choice"]["name"] == color_value_name
    assert assigned_attributes[1]["choice"]["name"] == non_existent_attr_value

    product = Product.objects.first()
    assert product.search_index_dirty is True
    assert product.metadata == {metadata_key: metadata_value}
    assert product.private_metadata == {metadata_key: metadata_value}

    created_webhook_mock.assert_called_once_with(product)
    updated_webhook_mock.assert_not_called()
    for rule in get_active_catalogue_promotion_rules():
        assert rule.variants_dirty


def test_create_product_without_slug_and_not_allowed_characters_for_slug_in_name(
    staff_api_client,
    product_type,
    permission_manage_products,
):
    # given
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    variables = {
        "input": {
            "productType": product_type_id,
            "name": "->>",
        }
    }

    # when
    response = staff_api_client.post_graphql(
        CREATE_PRODUCT_MUTATION, variables, permissions=[permission_manage_products]
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["slug"] == "-"


def test_create_second_product_without_slug_and_not_allowed_characters_for_slug_in_name(
    staff_api_client, product_type, permission_manage_products, product
):
    # given
    product.slug = "-"
    product.save(update_fields=["slug"])

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    variables = {
        "input": {
            "productType": product_type_id,
            "name": "->>",
        }
    }

    # when
    response = staff_api_client.post_graphql(
        CREATE_PRODUCT_MUTATION, variables, permissions=[permission_manage_products]
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["slug"] == "--2"


def test_create_product_use_tax_class_from_product_type(
    staff_api_client,
    product_type,
    permission_manage_products,
    default_tax_class,
    tax_classes,
):
    # given
    default_tax_class_id = graphene.Node.to_global_id("TaxClass", default_tax_class.pk)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    variables = {
        "input": {
            "productType": product_type_id,
            "name": "Test Empty Tax Class",
            "slug": "test-empty-tax-class",
        }
    }

    # when
    response = staff_api_client.post_graphql(
        CREATE_PRODUCT_MUTATION, variables, permissions=[permission_manage_products]
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["taxClass"]["id"] == default_tax_class_id


def test_create_product_description_plaintext(
    staff_api_client,
    product_type,
    category,
    size_attribute,
    permission_manage_products,
    monkeypatch,
):
    query = CREATE_PRODUCT_MUTATION
    description = "some test description"
    description_json = dummy_editorjs(description, json_format=True)

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    # Mock tax interface with fake response from tax gateway
    monkeypatch.setattr(
        PluginsManager,
        "get_tax_code_from_object_meta",
        lambda self, x: TaxType(description="", code=product_tax_rate),
    )

    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert not data["errors"]

    product = Product.objects.all().first()
    assert product.description_plaintext == description


def test_create_product_with_using_attribute_external_ref(
    staff_api_client,
    product_type,
    category,
    color_attribute,
    permission_manage_products,
):
    # given
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    expected_attr_value_name = "newColor"
    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [
                {
                    "externalReference": color_attribute.external_reference,
                    "dropdown": {"value": expected_attr_value_name},
                }
            ],
        }
    }

    # when
    response = staff_api_client.post_graphql(
        CREATE_PRODUCT_MUTATION, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]

    # then
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug

    expected_attributes_data = [
        {
            "attribute": {"slug": "color"},
            "values": [
                {
                    "slug": expected_attr_value_name.lower(),
                    "name": expected_attr_value_name,
                    "reference": None,
                    "richText": None,
                    "plainText": None,
                    "file": None,
                    "boolean": None,
                    "date": None,
                    "dateTime": None,
                }
            ],
        }
    ]

    for attr_data in data["product"]["attributes"]:
        assert attr_data in expected_attributes_data

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_choice_attribute = {
        "attribute": {"slug": color_attribute.slug},
        "choice": {
            "name": expected_attr_value_name,
            "slug": expected_attr_value_name.lower(),
        },
    }
    assert expected_assigned_choice_attribute in assigned_attributes


def test_create_product_with_using_attribute_id_and_external_ref(
    staff_api_client,
    product_type,
    category,
    color_attribute,
    permission_manage_products,
):
    # given
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [
                {
                    "id": graphene.Node.to_global_id("Attribute", color_attribute.pk),
                    "externalReference": color_attribute.external_reference,
                    "dropdown": {"value": "newColor"},
                }
            ],
        }
    }

    # when
    response = staff_api_client.post_graphql(
        CREATE_PRODUCT_MUTATION, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]

    # then
    assert data["errors"]
    assert data["errors"][0]["field"] == "attributes"
    assert data["errors"][0]["code"] == ProductErrorCode.REQUIRED.name
    assert data["errors"][0]["message"] == (
        "Argument 'id' cannot be combined with 'externalReference'"
    )


def test_create_product_with_using_attribute_and_value_external_ref(
    staff_api_client,
    product_type,
    category,
    color_attribute,
    permission_manage_products,
):
    # given
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    attr_value = color_attribute.values.first()

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [
                {
                    "externalReference": color_attribute.external_reference,
                    "dropdown": {"externalReference": attr_value.external_reference},
                }
            ],
        }
    }
    # when
    response = staff_api_client.post_graphql(
        CREATE_PRODUCT_MUTATION, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]

    # then
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug

    expected_attributes_data = [
        {
            "attribute": {"slug": "color"},
            "values": [
                {
                    "slug": attr_value.slug,
                    "name": attr_value.name,
                    "reference": None,
                    "richText": None,
                    "plainText": None,
                    "file": None,
                    "boolean": None,
                    "date": None,
                    "dateTime": None,
                }
            ],
        }
    ]

    for attr_data in data["product"]["attributes"]:
        assert attr_data in expected_attributes_data

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_attribute = {
        "attribute": {"slug": color_attribute.slug},
        "choice": {
            "name": attr_value.name,
            "slug": attr_value.slug,
        },
    }
    assert expected_assigned_attribute in assigned_attributes


def test_create_product_with_rich_text_attribute(
    staff_api_client,
    product_type,
    category,
    rich_text_attribute,
    color_attribute,
    permission_manage_products,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    # Add second attribute
    product_type.product_attributes.add(rich_text_attribute)
    rich_text_attribute_id = graphene.Node.to_global_id(
        "Attribute", rich_text_attribute.id
    )
    rich_text_value = dummy_editorjs("test product" * 5)
    rich_text = json.dumps(rich_text_value, sort_keys=True)

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [
                {
                    "id": rich_text_attribute_id,
                    "richText": rich_text,
                }
            ],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name
    _, product_id = graphene.Node.from_global_id(data["product"]["id"])

    expected_attributes_data = [
        {"attribute": {"slug": "color"}, "values": []},
        {
            "attribute": {"slug": "text"},
            "values": [
                {
                    "slug": f"product-{product_id}_{rich_text_attribute.id}",
                    "name": (
                        "test producttest producttest producttest producttest product"
                    ),
                    "reference": None,
                    "richText": rich_text,
                    "plainText": None,
                    "file": None,
                    "boolean": None,
                    "date": None,
                    "dateTime": None,
                }
            ],
        },
    ]

    for attr_data in data["product"]["attributes"]:
        assert attr_data in expected_attributes_data

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_attribute = {
        "attribute": {"slug": rich_text_attribute.slug},
        "text": rich_text_value,
    }
    assert expected_assigned_attribute in assigned_attributes


def test_create_product_no_value_for_rich_text_attribute(
    staff_api_client,
    product_type,
    rich_text_attribute,
    permission_manage_products,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    product_name = "test name"

    # Add second attribute
    product_type.product_attributes.add(rich_text_attribute)
    rich_text_attribute_id = graphene.Node.to_global_id(
        "Attribute", rich_text_attribute.id
    )

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "name": product_name,
            "attributes": [
                {
                    "id": rich_text_attribute_id,
                }
            ],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["productType"]["name"] == product_type.name

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_attribute = {
        "attribute": {"slug": rich_text_attribute.slug},
        "text": None,
    }
    assert expected_assigned_attribute in assigned_attributes

    expected_attributes_data = {
        "attribute": {"slug": rich_text_attribute.slug},
        "values": [],
    }
    assert expected_attributes_data in data["product"]["attributes"]


def test_create_product_with_plain_text_attribute(
    staff_api_client,
    product_type,
    category,
    plain_text_attribute,
    color_attribute,
    permission_manage_products,
):
    # given
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    # Add second attribute
    product_type.product_attributes.add(plain_text_attribute)
    plain_text_attribute_id = graphene.Node.to_global_id(
        "Attribute", plain_text_attribute.id
    )
    text_value = "test product" * 5

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [
                {
                    "id": plain_text_attribute_id,
                    "plainText": text_value,
                }
            ],
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name
    _, product_id = graphene.Node.from_global_id(data["product"]["id"])

    expected_attributes_data = [
        {"attribute": {"slug": "color"}, "values": []},
        {
            "attribute": {"slug": plain_text_attribute.slug},
            "values": [
                {
                    "slug": f"product-{product_id}_{plain_text_attribute.id}",
                    "name": text_value,
                    "reference": None,
                    "richText": None,
                    "plainText": text_value,
                    "file": None,
                    "boolean": None,
                    "date": None,
                    "dateTime": None,
                }
            ],
        },
    ]

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_attribute = {
        "attribute": {"slug": plain_text_attribute.slug},
        "plain_text": text_value,
    }
    assert expected_assigned_attribute in assigned_attributes

    for attr_data in data["product"]["attributes"]:
        assert attr_data in expected_attributes_data


def test_create_product_no_value_for_plain_text_attribute(
    staff_api_client,
    product_type,
    plain_text_attribute,
    permission_manage_products,
):
    # given
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    product_name = "test name"

    # Add second attribute
    product_type.product_attributes.add(plain_text_attribute)
    plain_text_attribute_id = graphene.Node.to_global_id(
        "Attribute", plain_text_attribute.id
    )

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "name": product_name,
            "attributes": [
                {
                    "id": plain_text_attribute_id,
                }
            ],
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["productType"]["name"] == product_type.name

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_attribute = {
        "attribute": {"slug": plain_text_attribute.slug},
        "plain_text": None,
    }
    assert expected_assigned_attribute in assigned_attributes

    expected_attributes_data = {
        "attribute": {"slug": plain_text_attribute.slug},
        "values": [],
    }
    assert expected_attributes_data in data["product"]["attributes"]


@freeze_time(datetime.datetime(2020, 5, 5, 5, 5, 5, tzinfo=datetime.UTC))
def test_create_product_with_date_time_attribute(
    staff_api_client,
    product_type,
    date_time_attribute,
    color_attribute,
    permission_manage_products,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    product_name = "test name"

    # Add second attribute
    product_type.product_attributes.add(date_time_attribute)
    date_time_attribute_id = graphene.Node.to_global_id(
        "Attribute", date_time_attribute.id
    )
    value = datetime.datetime.now(tz=datetime.UTC)

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "name": product_name,
            "attributes": [
                {
                    "id": date_time_attribute_id,
                    "dateTime": value,
                }
            ],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["productType"]["name"] == product_type.name
    _, product_id = graphene.Node.from_global_id(data["product"]["id"])

    expected_attributes_data = {
        "attribute": {"slug": "release-date-time"},
        "values": [
            {
                "slug": f"product-{product_id}_{date_time_attribute.id}",
                "name": str(value),
                "reference": None,
                "richText": None,
                "plainText": None,
                "boolean": None,
                "file": None,
                "date": None,
                "dateTime": str(value.isoformat()),
            }
        ],
    }

    assert expected_attributes_data in data["product"]["attributes"]

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_attribute = {
        "attribute": {"slug": date_time_attribute.slug},
        "datetime": str(value.isoformat()),
    }
    assert expected_assigned_attribute in assigned_attributes


@freeze_time(datetime.datetime(2020, 5, 5, 5, 5, 5, tzinfo=datetime.UTC))
def test_create_product_with_date_attribute(
    staff_api_client,
    product_type,
    date_attribute,
    color_attribute,
    permission_manage_products,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    product_name = "test name"

    # Add second attribute
    product_type.product_attributes.add(date_attribute)
    date_attribute_id = graphene.Node.to_global_id("Attribute", date_attribute.id)
    value = datetime.datetime.now(tz=datetime.UTC).date()

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "name": product_name,
            "attributes": [
                {
                    "id": date_attribute_id,
                    "date": value,
                }
            ],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["productType"]["name"] == product_type.name
    _, product_id = graphene.Node.from_global_id(data["product"]["id"])

    expected_attributes_data = {
        "attribute": {"slug": "release-date"},
        "values": [
            {
                "slug": f"product-{product_id}_{date_attribute.id}",
                "name": str(value),
                "reference": None,
                "richText": None,
                "plainText": None,
                "boolean": None,
                "file": None,
                "date": str(value),
                "dateTime": None,
            }
        ],
    }

    assert expected_attributes_data in data["product"]["attributes"]

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_attribute = {
        "attribute": {"slug": date_attribute.slug},
        "date": str(value),
    }
    assert expected_assigned_attribute in assigned_attributes


def test_create_product_no_value_for_date_attribute(
    staff_api_client,
    product_type,
    date_attribute,
    permission_manage_products,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    product_name = "test name"

    # Add second attribute
    product_type.product_attributes.add(date_attribute)
    date_attribute_id = graphene.Node.to_global_id("Attribute", date_attribute.id)

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "name": product_name,
            "attributes": [
                {
                    "id": date_attribute_id,
                }
            ],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["productType"]["name"] == product_type.name
    expected_attributes_data = {
        "attribute": {"slug": date_attribute.slug},
        "values": [],
    }
    assert expected_attributes_data in data["product"]["attributes"]

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_attribute = {
        "attribute": {"slug": date_attribute.slug},
        "date": None,
    }
    assert expected_assigned_attribute in assigned_attributes


def test_create_product_with_boolean_attribute(
    staff_api_client,
    product_type,
    category,
    boolean_attribute,
    permission_manage_products,
    product,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"

    # Add second attribute
    product_type.product_attributes.add(boolean_attribute)
    boolean_attribute_id = graphene.Node.to_global_id("Attribute", boolean_attribute.id)

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "attributes": [
                {
                    "id": boolean_attribute_id,
                    "boolean": False,
                }
            ],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name

    expected_attributes_data = {
        "attribute": {"slug": "boolean"},
        "values": [
            {
                "slug": f"{boolean_attribute.id}_false",
                "name": "Boolean: No",
                "reference": None,
                "richText": None,
                "plainText": None,
                "boolean": False,
                "date": None,
                "dateTime": None,
                "file": None,
            }
        ],
    }
    assert expected_attributes_data in data["product"]["attributes"]

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_attribute = {
        "attribute": {"slug": boolean_attribute.slug},
        "bool": False,
    }
    assert expected_assigned_attribute in assigned_attributes


def test_create_product_no_value_for_boolean_attribute(
    staff_api_client,
    product_type,
    boolean_attribute,
    permission_manage_products,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    product_name = "test name"

    # Add second attribute
    product_type.product_attributes.add(boolean_attribute)
    boolean_attribute_id = graphene.Node.to_global_id("Attribute", boolean_attribute.id)

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "name": product_name,
            "attributes": [
                {
                    "id": boolean_attribute_id,
                }
            ],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["productType"]["name"] == product_type.name
    expected_attributes_data = {
        "attribute": {"slug": boolean_attribute.slug},
        "values": [],
    }
    assert expected_attributes_data in data["product"]["attributes"]

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_attribute = {
        "attribute": {"slug": boolean_attribute.slug},
        "bool": None,
    }
    assert expected_assigned_attribute in assigned_attributes


@pytest.mark.parametrize("input_slug", ["", None])
def test_create_product_no_slug_in_input(
    staff_api_client,
    product_type,
    category,
    permission_manage_products,
    input_slug,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": input_slug,
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == "test-name"
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name


def test_create_product_no_category_id(
    staff_api_client,
    product_type,
    permission_manage_products,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    product_name = "test name"
    input_slug = "test-slug"

    variables = {
        "input": {
            "productType": product_type_id,
            "name": product_name,
            "slug": input_slug,
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == input_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"] is None


def test_create_product_with_negative_weight(
    staff_api_client,
    product_type,
    category,
    permission_manage_products,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"

    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "weight": -1,
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    error = data["errors"][0]
    assert error["field"] == "weight"
    assert error["code"] == ProductErrorCode.INVALID.name


def test_create_product_with_unicode_in_slug_and_name(
    staff_api_client,
    product_type,
    category,
    permission_manage_products,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "わたし-わ にっぽん です"
    slug = "わたし-わ-にっぽん-です-2"

    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": slug,
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    error = data["errors"]
    assert not error
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == slug


def test_create_product_invalid_product_attributes(
    staff_api_client,
    product_type,
    category,
    size_attribute,
    weight_attribute,
    description_json,
    permission_manage_products,
    monkeypatch,
):
    query = CREATE_PRODUCT_MUTATION

    description_json = json.dumps(description_json)

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    # Mock tax interface with fake response from tax gateway
    monkeypatch.setattr(
        PluginsManager,
        "get_tax_code_from_object_meta",
        lambda self, x: TaxType(description="", code=product_tax_rate),
    )

    # Default attribute defined in product_type fixture
    color_attr = product_type.product_attributes.get(name="Color")
    color_value_slug = color_attr.values.first().slug
    color_attr_id = graphene.Node.to_global_id("Attribute", color_attr.id)

    # Add second attribute
    product_type.product_attributes.add(size_attribute)
    size_attr_id = graphene.Node.to_global_id("Attribute", size_attribute.id)
    non_existent_attr_value = "The cake is a lie"

    # Add third attribute
    product_type.product_attributes.add(weight_attribute)
    weight_attr_id = graphene.Node.to_global_id("Attribute", weight_attribute.id)

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "attributes": [
                {"id": color_attr_id, "values": [" "]},
                {"id": weight_attr_id, "values": ["  "]},
                {
                    "id": size_attr_id,
                    "values": [non_existent_attr_value, color_value_slug],
                },
            ],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    errors = data["errors"]

    assert not data["product"]
    assert len(errors) == 2

    expected_errors = [
        {
            "attributes": [color_attr_id, weight_attr_id],
            "code": ProductErrorCode.REQUIRED.name,
            "field": "attributes",
            "message": ANY,
        },
        {
            "attributes": [size_attr_id],
            "code": ProductErrorCode.INVALID.name,
            "field": "attributes",
            "message": ANY,
        },
    ]
    for error in expected_errors:
        assert error in errors


QUERY_CREATE_PRODUCT_WITHOUT_VARIANTS = """
    mutation createProduct(
        $productTypeId: ID!,
        $categoryId: ID!
        $name: String!)
    {
        productCreate(
            input: {
                category: $categoryId,
                productType: $productTypeId,
                name: $name,
            })
        {
            product {
                id
                name
                slug
                rating
                category {
                    name
                }
                productType {
                    name
                }
            }
            errors {
                message
                field
            }
        }
    }
    """


def test_create_product_without_variants(
    staff_api_client, product_type_without_variant, category, permission_manage_products
):
    query = QUERY_CREATE_PRODUCT_WITHOUT_VARIANTS

    product_type = product_type_without_variant
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "test-name"

    variables = {
        "productTypeId": product_type_id,
        "categoryId": category_id,
        "name": product_name,
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name


def test_product_create_without_product_type(
    staff_api_client, category, permission_manage_products
):
    query = """
    mutation createProduct($categoryId: ID!) {
        productCreate(input: {
                name: "Product",
                productType: "",
                category: $categoryId}) {
            product {
                id
            }
            errors {
                message
                field
            }
        }
    }
    """

    category_id = graphene.Node.to_global_id("Category", category.id)
    response = staff_api_client.post_graphql(
        query, {"categoryId": category_id}, permissions=[permission_manage_products]
    )
    errors = get_graphql_content(response)["data"]["productCreate"]["errors"]

    assert errors[0]["field"] == "productType"
    assert errors[0]["message"] == "This field cannot be null."


def test_product_create_with_collections_webhook(
    staff_api_client,
    permission_manage_products,
    published_collection,
    product_type,
    category,
    monkeypatch,
):
    query = """
    mutation createProduct($productTypeId: ID!, $collectionId: ID!, $categoryId: ID!) {
        productCreate(input: {
                name: "Product",
                productType: $productTypeId,
                collections: [$collectionId],
                category: $categoryId
            }) {
            product {
                id,
                collections {
                    slug
                },
                category {
                    slug
                }
            }
            errors {
                message
                field
            }
        }
    }

    """

    def assert_product_has_collections(product):
        assert product.collections.count() > 0
        assert product.collections.first() == published_collection

    monkeypatch.setattr(
        "saleor.plugins.manager.PluginsManager.product_created",
        lambda _, product: assert_product_has_collections(product),
    )

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    collection_id = graphene.Node.to_global_id("Collection", published_collection.pk)

    response = staff_api_client.post_graphql(
        query,
        {
            "productTypeId": product_type_id,
            "categoryId": category_id,
            "collectionId": collection_id,
        },
        permissions=[permission_manage_products],
    )

    get_graphql_content(response)


def test_product_create_with_invalid_json_description(staff_api_client):
    query = """
        mutation ProductCreate {
            productCreate(
                input: {
                    description: "I'm not a valid JSON"
                    category: "Q2F0ZWdvcnk6MjQ="
                    name: "Breaky McErrorface"
                    productType: "UHJvZHVjdFR5cGU6NTE="
                }
            ) {
            errors {
                field
                message
            }
        }
    }
    """

    response = staff_api_client.post_graphql(query)
    content = get_graphql_content_from_response(response)

    assert content["errors"]
    assert len(content["errors"]) == 1
    assert content["errors"][0]["extensions"]["exception"]["code"] == "GraphQLError"
    assert 'Expected type "JSONString"' in content["errors"][0]["message"]


@freeze_time("2020-03-18 12:00:00")
def test_create_product_with_rating(
    staff_api_client,
    product_type,
    category,
    permission_manage_products,
    settings,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"
    expected_rating = 4.57

    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "rating": expected_rating,
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["rating"] == expected_rating
    assert Product.objects.get().rating == expected_rating


def test_create_product_with_file_attribute(
    staff_api_client,
    product_type,
    category,
    file_attribute,
    color_attribute,
    permission_manage_products,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)

    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    values_count = file_attribute.values.count()

    # Add second attribute
    product_type.product_attributes.add(file_attribute)
    file_attr_id = graphene.Node.to_global_id("Attribute", file_attribute.id)
    existing_value = file_attribute.values.first()
    file_url = f"https://example.com{settings.MEDIA_URL}{existing_value.file_url}"

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": file_attr_id, "file": file_url}],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name
    assert len(data["product"]["attributes"]) == 2

    expected_attributes_data = [
        {"attribute": {"slug": color_attribute.slug}, "values": []},
        {
            "attribute": {"slug": file_attribute.slug},
            "values": [
                {
                    "name": existing_value.name,
                    "slug": f"{existing_value.slug}-2",
                    "file": {
                        "url": file_url,
                        "contentType": None,
                    },
                    "reference": None,
                    "richText": None,
                    "plainText": None,
                    "boolean": None,
                    "date": None,
                    "dateTime": None,
                }
            ],
        },
    ]
    for attr_data in data["product"]["attributes"]:
        assert attr_data in expected_attributes_data

    file_attribute.refresh_from_db()
    assert file_attribute.values.count() == values_count + 1

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_attribute = {
        "attribute": {"slug": file_attribute.slug},
        "file": {
            "url": file_url,
            "contentType": None,
        },
    }
    assert expected_assigned_attribute in assigned_attributes


def test_create_product_with_page_reference_attribute(
    staff_api_client,
    product_type,
    category,
    color_attribute,
    product_type_page_reference_attribute,
    permission_manage_products,
    page,
):
    query = CREATE_PRODUCT_MUTATION

    values_count = product_type_page_reference_attribute.values.count()

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    # Add second attribute
    product_type.product_attributes.add(product_type_page_reference_attribute)
    reference_attr_id = graphene.Node.to_global_id(
        "Attribute", product_type_page_reference_attribute.id
    )
    reference = graphene.Node.to_global_id("Page", page.pk)

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": reference_attr_id, "references": [reference]}],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name
    _, product_id = graphene.Node.from_global_id(data["product"]["id"])
    expected_attributes_data = [
        {"attribute": {"slug": color_attribute.slug}, "values": []},
        {
            "attribute": {"slug": product_type_page_reference_attribute.slug},
            "values": [
                {
                    "slug": f"{product_id}_{page.id}",
                    "name": page.title,
                    "file": None,
                    "richText": None,
                    "plainText": None,
                    "boolean": None,
                    "date": None,
                    "dateTime": None,
                    "reference": reference,
                }
            ],
        },
    ]
    for attr_data in data["product"]["attributes"]:
        assert attr_data in expected_attributes_data

    product_type_page_reference_attribute.refresh_from_db()
    assert product_type_page_reference_attribute.values.count() == values_count + 1

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_attribute = {
        "attribute": {"slug": product_type_page_reference_attribute.slug},
        "pages": [{"slug": page.slug}],
    }
    assert expected_assigned_attribute in assigned_attributes


def test_create_product_with_page_reference_attribute_and_reference_types(
    staff_api_client,
    product_type,
    category,
    color_attribute,
    product_type_page_reference_attribute,
    permission_manage_products,
    page,
):
    query = CREATE_PRODUCT_MUTATION

    values_count = product_type_page_reference_attribute.values.count()
    product_type_page_reference_attribute.reference_page_types.add(page.page_type)

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    # Add second attribute
    product_type.product_attributes.add(product_type_page_reference_attribute)
    reference_attr_id = graphene.Node.to_global_id(
        "Attribute", product_type_page_reference_attribute.id
    )
    reference = graphene.Node.to_global_id("Page", page.pk)

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": reference_attr_id, "references": [reference]}],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name
    _, product_id = graphene.Node.from_global_id(data["product"]["id"])
    expected_attributes_data = [
        {"attribute": {"slug": color_attribute.slug}, "values": []},
        {
            "attribute": {"slug": product_type_page_reference_attribute.slug},
            "values": [
                {
                    "slug": f"{product_id}_{page.id}",
                    "name": page.title,
                    "file": None,
                    "richText": None,
                    "plainText": None,
                    "boolean": None,
                    "date": None,
                    "dateTime": None,
                    "reference": reference,
                }
            ],
        },
    ]
    for attr_data in data["product"]["attributes"]:
        assert attr_data in expected_attributes_data

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_page_ref_assigned_attribute = {
        "attribute": {"slug": product_type_page_reference_attribute.slug},
        "pages": [{"slug": page.slug}],
    }
    assert expected_page_ref_assigned_attribute in assigned_attributes

    product_type_page_reference_attribute.refresh_from_db()
    assert product_type_page_reference_attribute.values.count() == values_count + 1


def test_create_product_with_product_reference_attribute(
    staff_api_client,
    product_type,
    category,
    color_attribute,
    product_type_product_reference_attribute,
    permission_manage_products,
    product,
):
    query = CREATE_PRODUCT_MUTATION

    values_count = product_type_product_reference_attribute.values.count()

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    # Add second attribute
    product_type.product_attributes.add(product_type_product_reference_attribute)
    reference_attr_id = graphene.Node.to_global_id(
        "Attribute", product_type_product_reference_attribute.id
    )
    reference = graphene.Node.to_global_id("Product", product.pk)

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": reference_attr_id, "references": [reference]}],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name
    _, product_id = graphene.Node.from_global_id(data["product"]["id"])
    expected_attributes_data = [
        {"attribute": {"slug": color_attribute.slug}, "values": []},
        {
            "attribute": {"slug": product_type_product_reference_attribute.slug},
            "values": [
                {
                    "slug": f"{product_id}_{product.id}",
                    "name": product.name,
                    "file": None,
                    "richText": None,
                    "plainText": None,
                    "boolean": None,
                    "date": None,
                    "dateTime": None,
                    "reference": reference,
                }
            ],
        },
    ]
    for attr_data in data["product"]["attributes"]:
        assert attr_data in expected_attributes_data

    product_type_product_reference_attribute.refresh_from_db()
    assert product_type_product_reference_attribute.values.count() == values_count + 1

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_attribute = {
        "attribute": {"slug": product_type_product_reference_attribute.slug},
        "products": [{"slug": product.slug}],
    }
    assert expected_assigned_attribute in assigned_attributes


def test_create_product_with_product_reference_attribute_and_reference_types(
    staff_api_client,
    product_type,
    category,
    color_attribute,
    product_type_product_reference_attribute,
    permission_manage_products,
    product,
):
    query = CREATE_PRODUCT_MUTATION

    values_count = product_type_product_reference_attribute.values.count()
    product_type_product_reference_attribute.reference_product_types.add(
        product.product_type
    )

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    # Add second attribute
    product_type.product_attributes.add(product_type_product_reference_attribute)
    reference_attr_id = graphene.Node.to_global_id(
        "Attribute", product_type_product_reference_attribute.id
    )
    reference = graphene.Node.to_global_id("Product", product.pk)

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": reference_attr_id, "references": [reference]}],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name
    _, product_id = graphene.Node.from_global_id(data["product"]["id"])
    expected_attributes_data = [
        {"attribute": {"slug": color_attribute.slug}, "values": []},
        {
            "attribute": {"slug": product_type_product_reference_attribute.slug},
            "values": [
                {
                    "slug": f"{product_id}_{product.id}",
                    "name": product.name,
                    "file": None,
                    "richText": None,
                    "plainText": None,
                    "boolean": None,
                    "date": None,
                    "dateTime": None,
                    "reference": reference,
                }
            ],
        },
    ]
    for attr_data in data["product"]["attributes"]:
        assert attr_data in expected_attributes_data

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_page_ref_assigned_attribute = {
        "attribute": {"slug": product_type_product_reference_attribute.slug},
        "products": [{"slug": product.slug}],
    }
    assert expected_page_ref_assigned_attribute in assigned_attributes

    product_type_product_reference_attribute.refresh_from_db()
    assert product_type_product_reference_attribute.values.count() == values_count + 1


def test_create_product_with_variant_reference_attribute(
    staff_api_client,
    product_type,
    category,
    color_attribute,
    product_type_variant_reference_attribute,
    permission_manage_products,
    variant,
):
    # given
    query = CREATE_PRODUCT_MUTATION

    values_count = product_type_variant_reference_attribute.values.count()

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    # Add second attribute
    product_type.product_attributes.add(product_type_variant_reference_attribute)
    reference_attr_id = graphene.Node.to_global_id(
        "Attribute", product_type_variant_reference_attribute.id
    )
    reference = graphene.Node.to_global_id("ProductVariant", variant.pk)

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": reference_attr_id, "references": [reference]}],
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name
    _, product_id = graphene.Node.from_global_id(data["product"]["id"])
    expected_attributes_data = [
        {"attribute": {"slug": color_attribute.slug}, "values": []},
        {
            "attribute": {"slug": product_type_variant_reference_attribute.slug},
            "values": [
                {
                    "slug": f"{product_id}_{variant.id}",
                    "name": f"{variant.product.name}: {variant.name}",
                    "file": None,
                    "richText": None,
                    "plainText": None,
                    "boolean": None,
                    "date": None,
                    "dateTime": None,
                    "reference": reference,
                }
            ],
        },
    ]
    for attr_data in data["product"]["attributes"]:
        assert attr_data in expected_attributes_data

    product_type_variant_reference_attribute.refresh_from_db()
    assert product_type_variant_reference_attribute.values.count() == values_count + 1

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_attribute = {
        "attribute": {"slug": product_type_variant_reference_attribute.slug},
        "variants": [{"sku": variant.sku}],
    }
    assert expected_assigned_attribute in assigned_attributes


def test_create_product_with_variant_reference_attribute_and_reference_types(
    staff_api_client,
    product_type,
    category,
    color_attribute,
    product_type_variant_reference_attribute,
    permission_manage_products,
    variant,
):
    # given
    query = CREATE_PRODUCT_MUTATION

    values_count = product_type_variant_reference_attribute.values.count()
    product_type_variant_reference_attribute.reference_product_types.add(
        variant.product.product_type
    )

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    # Add second attribute
    product_type.product_attributes.add(product_type_variant_reference_attribute)
    reference_attr_id = graphene.Node.to_global_id(
        "Attribute", product_type_variant_reference_attribute.id
    )
    reference = graphene.Node.to_global_id("ProductVariant", variant.pk)

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": reference_attr_id, "references": [reference]}],
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name
    _, product_id = graphene.Node.from_global_id(data["product"]["id"])
    expected_attributes_data = [
        {"attribute": {"slug": color_attribute.slug}, "values": []},
        {
            "attribute": {"slug": product_type_variant_reference_attribute.slug},
            "values": [
                {
                    "slug": f"{product_id}_{variant.id}",
                    "name": f"{variant.product.name}: {variant.name}",
                    "file": None,
                    "richText": None,
                    "plainText": None,
                    "boolean": None,
                    "date": None,
                    "dateTime": None,
                    "reference": reference,
                }
            ],
        },
    ]
    for attr_data in data["product"]["attributes"]:
        assert attr_data in expected_attributes_data

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_page_ref_assigned_attribute = {
        "attribute": {"slug": product_type_variant_reference_attribute.slug},
        "variants": [{"sku": variant.sku}],
    }
    assert expected_page_ref_assigned_attribute in assigned_attributes

    product_type_variant_reference_attribute.refresh_from_db()
    assert product_type_variant_reference_attribute.values.count() == values_count + 1


def test_create_product_with_category_reference_attribute(
    staff_api_client,
    product_type,
    category,
    color_attribute,
    product_type_category_reference_attribute,
    permission_manage_products,
):
    # given
    query = CREATE_PRODUCT_MUTATION

    values_count = product_type_category_reference_attribute.values.count()
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    # Add second attribute
    product_type.product_attributes.add(product_type_category_reference_attribute)
    reference_attr_id = graphene.Node.to_global_id(
        "Attribute", product_type_category_reference_attribute.id
    )
    reference = graphene.Node.to_global_id("Category", category.pk)

    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": reference_attr_id, "references": [reference]}],
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name
    _, product_id = graphene.Node.from_global_id(data["product"]["id"])
    expected_attributes_data = [
        {"attribute": {"slug": color_attribute.slug}, "values": []},
        {
            "attribute": {"slug": product_type_category_reference_attribute.slug},
            "values": [
                {
                    "slug": f"{product_id}_{category.id}",
                    "name": category.name,
                    "file": None,
                    "richText": None,
                    "plainText": None,
                    "boolean": None,
                    "date": None,
                    "dateTime": None,
                    "reference": reference,
                }
            ],
        },
    ]
    for attr_data in data["product"]["attributes"]:
        assert attr_data in expected_attributes_data

    product_type_category_reference_attribute.refresh_from_db()
    assert product_type_category_reference_attribute.values.count() == values_count + 1

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_attribute = {
        "attribute": {"slug": product_type_category_reference_attribute.slug},
        "categories": [{"slug": category.slug}],
    }
    assert expected_assigned_attribute in assigned_attributes


def test_create_product_with_collection_reference_attribute(
    staff_api_client,
    product_type,
    category,
    color_attribute,
    product_type_collection_reference_attribute,
    permission_manage_products,
    collection,
):
    # given
    query = CREATE_PRODUCT_MUTATION

    values_count = product_type_collection_reference_attribute.values.count()
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    # Add second attribute
    product_type.product_attributes.add(product_type_collection_reference_attribute)
    reference_attr_id = graphene.Node.to_global_id(
        "Attribute", product_type_collection_reference_attribute.id
    )
    reference = graphene.Node.to_global_id("Collection", collection.pk)

    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": reference_attr_id, "references": [reference]}],
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name
    _, product_id = graphene.Node.from_global_id(data["product"]["id"])
    expected_attributes_data = [
        {"attribute": {"slug": color_attribute.slug}, "values": []},
        {
            "attribute": {"slug": product_type_collection_reference_attribute.slug},
            "values": [
                {
                    "slug": f"{product_id}_{collection.id}",
                    "name": collection.name,
                    "file": None,
                    "richText": None,
                    "plainText": None,
                    "boolean": None,
                    "date": None,
                    "dateTime": None,
                    "reference": reference,
                }
            ],
        },
    ]
    for attr_data in data["product"]["attributes"]:
        assert attr_data in expected_attributes_data

    product_type_collection_reference_attribute.refresh_from_db()
    assert (
        product_type_collection_reference_attribute.values.count() == values_count + 1
    )

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_attribute = {
        "attribute": {"slug": product_type_collection_reference_attribute.slug},
        "collections": [{"slug": collection.slug}],
    }
    assert expected_assigned_attribute in assigned_attributes


def test_create_product_with_single_reference_attributes(
    staff_api_client,
    product_type,
    category,
    color_attribute,
    product_type_page_single_reference_attribute,
    product_type_product_single_reference_attribute,
    product_type_variant_single_reference_attribute,
    product_type_category_single_reference_attribute,
    product_type_collection_single_reference_attribute,
    permission_manage_products,
    page,
    collection,
    categories,
    product_variant_list,
    product,
):
    # given
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    product_type.product_attributes.add(
        product_type_page_single_reference_attribute,
        product_type_product_single_reference_attribute,
        product_type_variant_single_reference_attribute,
        product_type_category_single_reference_attribute,
        product_type_collection_single_reference_attribute,
    )
    references = [
        (page, product_type_page_single_reference_attribute, page.title),
        (product, product_type_product_single_reference_attribute, product.name),
        (
            product_variant_list[0],
            product_type_variant_single_reference_attribute,
            f"{product_variant_list[0].product.name}: {product_variant_list[0].name}",
        ),
        (
            categories[0],
            product_type_category_single_reference_attribute,
            categories[0].name,
        ),
        (
            collection,
            product_type_collection_single_reference_attribute,
            collection.name,
        ),
    ]
    attributes = [
        {
            "id": graphene.Node.to_global_id("Attribute", attr.pk),
            "reference": graphene.Node.to_global_id(attr.entity_type, ref.pk),
        }
        for ref, attr, _name in references
    ]

    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": attributes,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name
    assert len(data["product"]["attributes"]) == len(references) + 1

    _, product_id = graphene.Node.from_global_id(data["product"]["id"])
    expected_attributes_data = [
        {"attribute": {"slug": color_attribute.slug}, "values": []}
    ]
    for ref, attr, name in references:
        expected_attributes_data.append(
            {
                "attribute": {"slug": attr.slug},
                "values": [
                    {
                        "slug": f"{product_id}_{ref.id}",
                        "name": name,
                        "file": None,
                        "richText": None,
                        "plainText": None,
                        "boolean": None,
                        "date": None,
                        "dateTime": None,
                        "reference": graphene.Node.to_global_id(
                            attr.entity_type, ref.pk
                        ),
                    }
                ],
            }
        )
    for attr_data in data["product"]["attributes"]:
        assert attr_data in expected_attributes_data

    assigned_attributes = data["product"]["assignedAttributes"]

    expected_assigned_page_attribute = {
        "attribute": {"slug": product_type_page_single_reference_attribute.slug},
        "page": {"slug": page.slug},
    }
    expected_assigned_product_attribute = {
        "attribute": {"slug": product_type_product_single_reference_attribute.slug},
        "product": {"slug": product.slug},
    }
    expected_assigned_variant_attribute = {
        "attribute": {"slug": product_type_variant_single_reference_attribute.slug},
        "variant": {"sku": product_variant_list[0].sku},
    }
    expected_assigned_category_attribute = {
        "attribute": {"slug": product_type_category_single_reference_attribute.slug},
        "category": {"slug": categories[0].slug},
    }
    expected_assigned_collection_attribute = {
        "attribute": {"slug": product_type_collection_single_reference_attribute.slug},
        "collection": {"slug": collection.slug},
    }
    assert expected_assigned_page_attribute in assigned_attributes
    assert expected_assigned_product_attribute in assigned_attributes
    assert expected_assigned_variant_attribute in assigned_attributes
    assert expected_assigned_category_attribute in assigned_attributes
    assert expected_assigned_collection_attribute in assigned_attributes


def test_create_product_with_product_reference_attribute_values_saved_in_order(
    staff_api_client,
    product_type,
    category,
    color_attribute,
    product_type_product_reference_attribute,
    permission_manage_products,
    product_list,
):
    query = CREATE_PRODUCT_MUTATION

    values_count = product_type_product_reference_attribute.values.count()

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    # Add second attribute
    product_type.product_attributes.set([product_type_product_reference_attribute])
    reference_attr_id = graphene.Node.to_global_id(
        "Attribute", product_type_product_reference_attribute.id
    )
    reference_1 = graphene.Node.to_global_id("Product", product_list[0].pk)
    reference_2 = graphene.Node.to_global_id("Product", product_list[1].pk)
    reference_3 = graphene.Node.to_global_id("Product", product_list[2].pk)

    # test creating root product
    reference_ids = [reference_3, reference_1, reference_2]
    reference_instances = [product_list[2], product_list[0], product_list[1]]
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": reference_attr_id, "references": reference_ids}],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name
    _, product_id = graphene.Node.from_global_id(data["product"]["id"])
    expected_values = [
        {
            "slug": f"{product_id}_{product.id}",
            "name": product.name,
            "file": None,
            "richText": None,
            "plainText": None,
            "boolean": None,
            "date": None,
            "dateTime": None,
            "reference": reference,
        }
        for product, reference in zip(reference_instances, reference_ids, strict=False)
    ]
    expected_assigned_attribute = [
        {
            "attribute": {"slug": product_type_product_reference_attribute.slug},
            "products": [{"slug": product.slug} for product in reference_instances],
        }
    ]

    assert len(data["product"]["attributes"]) == 1
    attribute_data = data["product"]["attributes"][0]
    assert (
        attribute_data["attribute"]["slug"]
        == product_type_product_reference_attribute.slug
    )
    assert len(attribute_data["values"]) == 3
    assert attribute_data["values"] == expected_values

    product_type_product_reference_attribute.refresh_from_db()
    assert product_type_product_reference_attribute.values.count() == values_count + 3

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_attribute = {
        "attribute": {"slug": product_type_product_reference_attribute.slug},
        "products": [{"slug": product.slug} for product in reference_instances],
    }
    assert expected_assigned_attribute in assigned_attributes


def test_create_product_with_page_reference_attribute_and_invalid_product_one(
    staff_api_client,
    product_type,
    product,
    category,
    color_attribute,
    product_type_page_reference_attribute,
    product_type_product_reference_attribute,
    permission_manage_products,
    page,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    # Add second attribute
    product_type.product_attributes.add(product_type_page_reference_attribute)
    reference_attr_id = graphene.Node.to_global_id(
        "Attribute", product_type_page_reference_attribute.id
    )

    reference = graphene.Node.to_global_id("Page", page.pk)
    invalid_reference = graphene.Node.to_global_id("Product", product.pk)

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [
                {"id": reference_attr_id, "references": [reference]},
                {"id": reference_attr_id, "references": [invalid_reference]},
            ],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"][0]["message"] == "Invalid reference type."
    assert data["errors"][0]["field"] == "attributes"
    assert data["errors"][0]["code"] == ProductErrorCode.INVALID.name


def test_create_product_with_file_attribute_new_attribute_value(
    staff_api_client,
    product_type,
    category,
    file_attribute,
    color_attribute,
    permission_manage_products,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    values_count = file_attribute.values.count()

    # Add second attribute
    product_type.product_attributes.add(file_attribute)
    file_attr_id = graphene.Node.to_global_id("Attribute", file_attribute.id)
    file_name = "new_test.jpg"
    file_url = f"https://example.com{settings.MEDIA_URL}{file_name}"

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": file_attr_id, "file": file_url}],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name
    assert len(data["product"]["attributes"]) == 2
    expected_attributes_data = [
        {"attribute": {"slug": color_attribute.slug}, "values": []},
        {
            "attribute": {"slug": file_attribute.slug},
            "values": [
                {
                    "name": file_name,
                    "slug": slugify(file_name, allow_unicode=True),
                    "reference": None,
                    "richText": None,
                    "plainText": None,
                    "boolean": None,
                    "date": None,
                    "dateTime": None,
                    "file": {
                        "url": file_url,
                        "contentType": None,
                    },
                }
            ],
        },
    ]
    for attr_data in data["product"]["attributes"]:
        assert attr_data in expected_attributes_data

    file_attribute.refresh_from_db()
    assert file_attribute.values.count() == values_count + 1

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_choice_attribute = {
        "attribute": {"slug": color_attribute.slug},
        "choice": None,
    }
    expected_assigned_file_attribute = {
        "attribute": {"slug": file_attribute.slug},
        "file": {
            "url": file_url,
            "contentType": None,
        },
    }
    assert expected_assigned_choice_attribute in assigned_attributes
    assert expected_assigned_file_attribute in assigned_attributes


def test_create_product_with_file_attribute_not_required_no_file_url_given(
    staff_api_client,
    product_type,
    category,
    file_attribute,
    color_attribute,
    permission_manage_products,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    file_attribute.value_required = False
    file_attribute.save(update_fields=["value_required"])

    # Add second attribute
    product_type.product_attributes.add(file_attribute)
    file_attr_id = graphene.Node.to_global_id("Attribute", file_attribute.id)

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": file_attr_id, "values": ["test.txt"]}],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name
    assert len(data["product"]["attributes"]) == 2
    expected_attributes_data = [
        {"attribute": {"slug": color_attribute.slug}, "values": []},
        {"attribute": {"slug": file_attribute.slug}, "values": []},
    ]
    for attr_data in data["product"]["attributes"]:
        assert attr_data in expected_attributes_data

    file_attribute.refresh_from_db()

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_choice_attribute = {
        "attribute": {"slug": color_attribute.slug},
        "choice": None,
    }
    expected_assigned_file_attribute = {
        "attribute": {"slug": file_attribute.slug},
        "file": None,
    }
    assert expected_assigned_choice_attribute in assigned_attributes
    assert expected_assigned_file_attribute in assigned_attributes


def test_create_product_with_file_attribute_required_no_file_url_given(
    staff_api_client,
    product_type,
    category,
    file_attribute,
    permission_manage_products,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    file_attribute.value_required = True
    file_attribute.save(update_fields=["value_required"])

    # Add second attribute
    product_type.product_attributes.add(file_attribute)
    file_attr_id = graphene.Node.to_global_id("Attribute", file_attribute.id)

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": file_attr_id, "values": ["test.txt"]}],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    errors = data["errors"]
    assert not data["product"]
    assert len(errors) == 1
    assert errors[0]["code"] == ProductErrorCode.REQUIRED.name
    assert errors[0]["field"] == "attributes"
    assert errors[0]["attributes"] == [
        graphene.Node.to_global_id("Attribute", file_attribute.pk)
    ]


def test_create_product_with_page_reference_attribute_required_no_references(
    staff_api_client,
    product_type,
    category,
    product_type_page_reference_attribute,
    permission_manage_products,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_page_reference_attribute.value_required = True
    product_type_page_reference_attribute.save(update_fields=["value_required"])

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    # Add second attribute
    product_type.product_attributes.add(product_type_page_reference_attribute)
    reference_attr_id = graphene.Node.to_global_id(
        "Attribute", product_type_page_reference_attribute.id
    )

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": reference_attr_id, "references": []}],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    errors = data["errors"]
    assert not data["product"]
    assert len(errors) == 1
    assert errors[0]["code"] == ProductErrorCode.REQUIRED.name
    assert errors[0]["field"] == "attributes"
    assert errors[0]["attributes"] == [
        graphene.Node.to_global_id(
            "Attribute", product_type_page_reference_attribute.pk
        )
    ]


def test_create_product_with_product_reference_attribute_required_no_references(
    staff_api_client,
    product_type,
    category,
    product_type_product_reference_attribute,
    permission_manage_products,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_product_reference_attribute.value_required = True
    product_type_product_reference_attribute.save(update_fields=["value_required"])

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    # Add second attribute
    product_type.product_attributes.add(product_type_product_reference_attribute)
    reference_attr_id = graphene.Node.to_global_id(
        "Attribute", product_type_product_reference_attribute.id
    )

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": reference_attr_id, "references": []}],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    errors = data["errors"]
    assert not data["product"]
    assert len(errors) == 1
    assert errors[0]["code"] == ProductErrorCode.REQUIRED.name
    assert errors[0]["field"] == "attributes"
    assert errors[0]["attributes"] == [
        graphene.Node.to_global_id(
            "Attribute", product_type_product_reference_attribute.pk
        )
    ]


def test_create_product_with_page_reference_attribute_ref_not_in_available_choices(
    staff_api_client,
    product_type,
    category,
    product_type_page_reference_attribute,
    permission_manage_products,
    page,
    page_type_list,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_page_reference_attribute.reference_page_types.add(page_type_list[1])

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"
    reference = graphene.Node.to_global_id("Page", page.pk)

    # Add second attribute
    product_type.product_attributes.add(product_type_page_reference_attribute)
    reference_attr_id = graphene.Node.to_global_id(
        "Attribute", product_type_page_reference_attribute.id
    )

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": reference_attr_id, "references": [reference]}],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    errors = data["errors"]
    assert not data["product"]
    assert len(errors) == 1
    assert errors[0]["code"] == ProductErrorCode.INVALID.name
    assert errors[0]["field"] == "attributes"
    assert errors[0]["attributes"] == [
        graphene.Node.to_global_id(
            "Attribute", product_type_page_reference_attribute.pk
        )
    ]


def test_create_product_with_product_reference_attribute_ref_not_in_available_choices(
    staff_api_client,
    product_type,
    category,
    product_type_product_reference_attribute,
    permission_manage_products,
    product,
    product_type_with_variant_attributes,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_product_reference_attribute.reference_product_types.add(
        product_type_with_variant_attributes
    )

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"
    reference = graphene.Node.to_global_id("Product", product.pk)

    # Add second attribute
    product_type.product_attributes.add(product_type_product_reference_attribute)
    reference_attr_id = graphene.Node.to_global_id(
        "Attribute", product_type_product_reference_attribute.id
    )

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": reference_attr_id, "references": [reference]}],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    errors = data["errors"]
    assert not data["product"]
    assert len(errors) == 1
    assert errors[0]["code"] == ProductErrorCode.INVALID.name
    assert errors[0]["field"] == "attributes"
    assert errors[0]["attributes"] == [
        graphene.Node.to_global_id(
            "Attribute", product_type_product_reference_attribute.pk
        )
    ]


def test_create_product_with_variant_reference_attribute_ref_not_in_available_choices(
    staff_api_client,
    product_type,
    category,
    product_type_variant_reference_attribute,
    permission_manage_products,
    variant,
    product_type_with_variant_attributes,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_variant_reference_attribute.reference_product_types.add(
        product_type_with_variant_attributes
    )

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"
    reference = graphene.Node.to_global_id("ProductVariant", variant.pk)

    # Add second attribute
    product_type.product_attributes.add(product_type_variant_reference_attribute)
    reference_attr_id = graphene.Node.to_global_id(
        "Attribute", product_type_variant_reference_attribute.id
    )

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": reference_attr_id, "references": [reference]}],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    errors = data["errors"]
    assert not data["product"]
    assert len(errors) == 1
    assert errors[0]["code"] == ProductErrorCode.INVALID.name
    assert errors[0]["field"] == "attributes"
    assert errors[0]["attributes"] == [
        graphene.Node.to_global_id(
            "Attribute", product_type_variant_reference_attribute.pk
        )
    ]


def test_create_product_no_values_given(
    staff_api_client,
    product_type,
    category,
    permission_manage_products,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    # Default attribute defined in product_type fixture
    color_attr = product_type.product_attributes.get(name="Color")
    color_attr_id = graphene.Node.to_global_id("Attribute", color_attr.id)

    file_name = "test.jpg"
    file_url = f"https://example.com{settings.MEDIA_URL}{file_name}"

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": color_attr_id, "file": file_url}],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name
    assert len(data["product"]["attributes"]) == 1
    assert data["product"]["attributes"][0]["values"] == []
    assert len(data["product"]["assignedAttributes"]) == 1
    assert data["product"]["assignedAttributes"][0]["choice"] is None


@pytest.mark.parametrize(
    ("value", "expected_name", "expected_slug"),
    [(20.1, "20.1", "20_1"), (20, "20", "20"), (1, "1", "1")],
)
def test_create_product_with_numeric_attribute_new_attribute_value(
    value,
    expected_name,
    expected_slug,
    staff_api_client,
    product_type,
    category,
    numeric_attribute,
    permission_manage_products,
):
    # given
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    # Add second attribute
    product_type.product_attributes.set([numeric_attribute])
    attr_id = graphene.Node.to_global_id("Attribute", numeric_attribute.id)

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": attr_id, "values": [value]}],
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    product_pk = graphene.Node.from_global_id(data["product"]["id"])[1]
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name
    assert len(data["product"]["attributes"]) == 1
    assert (
        data["product"]["attributes"][0]["attribute"]["slug"] == numeric_attribute.slug
    )
    values = data["product"]["attributes"][0]["values"]
    assert len(values) == 1
    assert values[0]["name"] == expected_name
    assert values[0]["slug"] == f"product-{product_pk}_{numeric_attribute.id}"

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_attribute = {
        "attribute": {"slug": numeric_attribute.slug},
        "value": value,
    }
    assert expected_assigned_attribute in assigned_attributes

    numeric_attribute.refresh_from_db()
    assert numeric_attribute.values.filter(name=expected_name, numeric=value).exists()


def test_create_product_with_numeric_attribute_existing_value(
    staff_api_client,
    product_type,
    category,
    numeric_attribute,
    permission_manage_products,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    values_count = numeric_attribute.values.count()

    # Add second attribute
    product_type.product_attributes.set([numeric_attribute])
    attr_id = graphene.Node.to_global_id("Attribute", numeric_attribute.id)
    existing_value = numeric_attribute.values.first()

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": attr_id, "values": [existing_value.name]}],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    product_pk = graphene.Node.from_global_id(data["product"]["id"])[1]
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name
    assert len(data["product"]["attributes"]) == 1
    assert (
        data["product"]["attributes"][0]["attribute"]["slug"] == numeric_attribute.slug
    )
    values = data["product"]["attributes"][0]["values"]
    assert len(values) == 1
    assert values[0]["name"] == existing_value.name
    assert values[0]["slug"] == f"product-{product_pk}_{numeric_attribute.id}"

    numeric_attribute.refresh_from_db()
    assert numeric_attribute.values.count() == values_count + 1

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_attribute = {
        "attribute": {"slug": numeric_attribute.slug},
        "value": existing_value.numeric,
    }
    assert expected_assigned_attribute in assigned_attributes


def test_create_product_with_swatch_attribute_new_attribute_value(
    staff_api_client,
    product_type,
    category,
    swatch_attribute,
    permission_manage_products,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    values_count = swatch_attribute.values.count()
    new_value = "Yellow"

    # Add second attribute
    product_type.product_attributes.set([swatch_attribute])
    attr_id = graphene.Node.to_global_id("Attribute", swatch_attribute.id)

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": attr_id, "swatch": {"value": new_value}}],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name
    assert len(data["product"]["attributes"]) == 1
    assert (
        data["product"]["attributes"][0]["attribute"]["slug"] == swatch_attribute.slug
    )
    values = data["product"]["attributes"][0]["values"]
    assert len(values) == 1
    assert values[0]["name"] == new_value
    assert values[0]["slug"] == slugify(new_value)

    swatch_attribute.refresh_from_db()
    assert swatch_attribute.values.count() == values_count + 1

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_attribute = {
        "attribute": {"slug": swatch_attribute.slug},
        "swatch": {
            "name": new_value,
            "slug": slugify(new_value),
            "hexColor": None,
            "file": None,
        },
    }
    assert expected_assigned_attribute in assigned_attributes


def test_create_product_with_swatch_attribute_new_value_using_values_field(
    staff_api_client,
    product_type,
    category,
    swatch_attribute,
    permission_manage_products,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    values_count = swatch_attribute.values.count()

    # Add second attribute
    product_type.product_attributes.set([swatch_attribute])
    attr_id = graphene.Node.to_global_id("Attribute", swatch_attribute.id)
    values_count = swatch_attribute.values.count()
    new_value = "Yellow"

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": attr_id, "values": [new_value]}],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name
    assert len(data["product"]["attributes"]) == 1
    assert (
        data["product"]["attributes"][0]["attribute"]["slug"] == swatch_attribute.slug
    )
    values = data["product"]["attributes"][0]["values"]
    assert len(values) == 1
    assert len(values) == 1
    assert values[0]["name"] == new_value
    assert values[0]["slug"] == slugify(new_value)

    swatch_attribute.refresh_from_db()
    assert swatch_attribute.values.count() == values_count + 1

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_attribute = {
        "attribute": {"slug": swatch_attribute.slug},
        "swatch": {
            "name": new_value,
            "slug": slugify(new_value),
            "hexColor": None,
            "file": None,
        },
    }
    assert expected_assigned_attribute in assigned_attributes


def test_create_product_with_swatch_attribute_existing_value(
    staff_api_client,
    product_type,
    category,
    swatch_attribute,
    permission_manage_products,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    values_count = swatch_attribute.values.count()

    # Add second attribute
    product_type.product_attributes.set([swatch_attribute])
    attr_id = graphene.Node.to_global_id("Attribute", swatch_attribute.id)
    existing_value = swatch_attribute.values.first()
    existing_value_id = graphene.Node.to_global_id("AttributeValue", existing_value.id)

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": attr_id, "swatch": {"id": existing_value_id}}],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name
    assert len(data["product"]["attributes"]) == 1
    assert (
        data["product"]["attributes"][0]["attribute"]["slug"] == swatch_attribute.slug
    )
    values = data["product"]["attributes"][0]["values"]
    assert len(values) == 1
    assert values[0]["name"] == existing_value.name
    assert values[0]["slug"] == existing_value.slug

    swatch_attribute.refresh_from_db()
    assert swatch_attribute.values.count() == values_count

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_attribute = {
        "attribute": {"slug": swatch_attribute.slug},
        "swatch": {
            "name": existing_value.name,
            "slug": existing_value.slug,
            "hexColor": existing_value.value,
            "file": None,
        },
    }
    assert expected_assigned_attribute in assigned_attributes


def test_create_product_with_swatch_attribute_existing_value_using_values_field(
    staff_api_client,
    product_type,
    category,
    swatch_attribute,
    permission_manage_products,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    values_count = swatch_attribute.values.count()

    # Add second attribute
    product_type.product_attributes.set([swatch_attribute])
    attr_id = graphene.Node.to_global_id("Attribute", swatch_attribute.id)
    existing_value = swatch_attribute.values.first()

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": attr_id, "values": [existing_value.name]}],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert data["errors"] == []
    assert data["product"]["name"] == product_name
    assert data["product"]["slug"] == product_slug
    assert data["product"]["productType"]["name"] == product_type.name
    assert data["product"]["category"]["name"] == category.name
    assert len(data["product"]["attributes"]) == 1
    assert (
        data["product"]["attributes"][0]["attribute"]["slug"] == swatch_attribute.slug
    )
    values = data["product"]["attributes"][0]["values"]
    assert len(values) == 1
    assert values[0]["name"] == existing_value.name
    assert values[0]["slug"] == existing_value.slug

    swatch_attribute.refresh_from_db()
    assert swatch_attribute.values.count() == values_count

    assigned_attributes = data["product"]["assignedAttributes"]
    expected_assigned_attribute = {
        "attribute": {"slug": swatch_attribute.slug},
        "swatch": {
            "name": existing_value.name,
            "slug": existing_value.slug,
            "hexColor": existing_value.value,
            "file": None,
        },
    }
    assert expected_assigned_attribute in assigned_attributes


def test_create_product_with_numeric_attribute_not_numeric_value_given(
    staff_api_client,
    product_type,
    category,
    numeric_attribute,
    permission_manage_products,
):
    query = CREATE_PRODUCT_MUTATION

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    product_slug = "product-test-slug"

    values_count = numeric_attribute.values.count()

    # Add second attribute
    product_type.product_attributes.set([numeric_attribute])
    attr_id = graphene.Node.to_global_id("Attribute", numeric_attribute.id)

    # test creating root product
    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": product_slug,
            "attributes": [{"id": attr_id, "values": ["abd"]}],
        }
    }

    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)
    data = content["data"]["productCreate"]
    assert not data["product"]
    assert len(data["errors"]) == 1
    assert data["errors"][0]["field"] == "attributes"
    assert data["errors"][0]["code"] == AttributeErrorCode.INVALID.name

    numeric_attribute.refresh_from_db()
    assert numeric_attribute.values.count() == values_count


# Because we use Scalars for Weight this test query tests only a scenario when weight
# value is passed by a variable
MUTATION_CREATE_PRODUCT_WITH_WEIGHT_GQL_VARIABLE = """
mutation createProduct(
        $productType: ID!,
        $category: ID!
        $name: String!,
        $weight: WeightScalar)
    {
        productCreate(
            input: {
                category: $category,
                productType: $productType,
                name: $name,
                weight: $weight
            })
        {
            product {
                id
                weight{
                    value
                    unit
                }
            }
            errors {
                message
                field
                code
            }
        }
    }
    """


@pytest.mark.parametrize(
    ("weight", "expected_weight_value"),
    [
        ("0", 0),
        (0, 0),
        (11.11, 11.11),
        (11, 11.0),
        ("11.11", 11.11),
        ({"value": 11.11, "unit": "kg"}, 11.11),
        ({"value": 11, "unit": "g"}, 0.011),
        ({"value": "1", "unit": "ounce"}, 0.028),
    ],
)
def test_create_product_with_weight_variable(
    weight,
    expected_weight_value,
    staff_api_client,
    category,
    permission_manage_products,
    product_type_without_variant,
    site_settings,
):
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_type_id = graphene.Node.to_global_id(
        "ProductType", product_type_without_variant.pk
    )
    variables = {
        "category": category_id,
        "productType": product_type_id,
        "name": "Test",
        "weight": weight,
    }
    response = staff_api_client.post_graphql(
        MUTATION_CREATE_PRODUCT_WITH_WEIGHT_GQL_VARIABLE,
        variables,
        permissions=[permission_manage_products],
    )
    content = get_graphql_content(response)
    result_weight = content["data"]["productCreate"]["product"]["weight"]
    assert result_weight["value"] == expected_weight_value
    assert result_weight["unit"] == site_settings.default_weight_unit.upper()


@pytest.mark.parametrize(
    ("weight", "expected_weight_value"),
    [
        ("0", 0),
        (0, 0),
        ("11.11", 11.11),
        ("11", 11.0),
        ('"11.11"', 11.11),
        ('{value: 11.11, unit: "kg"}', 11.11),
        ('{value: 11, unit: "g"}', 0.011),
        ('{value: "1", unit: "ounce"}', 0.028),
    ],
)
def test_create_product_with_weight_input(
    weight,
    expected_weight_value,
    staff_api_client,
    category,
    permission_manage_products,
    product_type_without_variant,
    site_settings,
):
    # Because we use Scalars for Weight this test query tests only a scenario when
    # weight value is passed by directly in input
    query = f"""
    mutation createProduct(
            $productType: ID!,
            $category: ID!,
            $name: String!)
        {{
            productCreate(
                input: {{
                    category: $category,
                    productType: $productType,
                    name: $name,
                    weight: {weight}
                }})
            {{
                product {{
                    id
                    weight{{
                        value
                        unit
                    }}
                }}
                errors {{
                    message
                    field
                    code
                }}
            }}
        }}
    """
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_type_id = graphene.Node.to_global_id(
        "ProductType", product_type_without_variant.pk
    )
    variables = {
        "category": category_id,
        "productType": product_type_id,
        "name": "Test",
    }
    response = staff_api_client.post_graphql(
        query,
        variables,
        permissions=[permission_manage_products],
    )
    content = get_graphql_content(response)
    result_weight = content["data"]["productCreate"]["product"]["weight"]
    assert result_weight["value"] == expected_weight_value
    assert result_weight["unit"] == site_settings.default_weight_unit.upper()


def test_create_product_with_non_unique_external_reference(
    staff_api_client,
    product_type,
    category,
    product,
    permission_manage_products,
):
    # given
    query = CREATE_PRODUCT_MUTATION
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    ext_ref = "test-ext-ref"
    product.external_reference = ext_ref
    product.save(update_fields=["external_reference"])

    variables = {
        "input": {
            "productType": product_type_id,
            "category": category_id,
            "externalReference": ext_ref,
            "name": "test prod",
            "slug": "test-prod",
        }
    }

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)

    # then
    error = content["data"]["productCreate"]["errors"][0]
    assert error["field"] == "externalReference"
    assert error["code"] == ProductErrorCode.UNIQUE.name
    assert error["message"] == "Product with this External reference already exists."


PRODUCT_CREATE_WITH_REFERENCES_MUTATION = """
    mutation createProduct($input: ProductCreateInput!) {
        productCreate(input: $input) {
            product {
                id
                category {
                    id
                }
                collections {
                    id
                }
            }
            errors {
                field
                code
                message
            }
        }
    }
"""


def test_create_with_category_and_collection_external_references(
    staff_api_client,
    product_type,
    category,
    collection_list,
    permission_manage_products,
):
    # given
    category.external_reference = "category-ext-ref"
    category.save(update_fields=["external_reference"])
    for index, collection in enumerate(collection_list):
        collection.external_reference = f"collection-ext-ref-{index}"
    Collection.objects.bulk_update(collection_list, ["external_reference"])
    assigned_collections = collection_list[:2]
    name = "Product with references"
    variables = {
        "input": {
            "productType": graphene.Node.to_global_id("ProductType", product_type.pk),
            "name": name,
            "categoryExternalReference": category.external_reference,
            "collectionExternalReferences": [
                collection.external_reference for collection in assigned_collections
            ],
        }
    }

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_CREATE_WITH_REFERENCES_MUTATION,
        variables,
        permissions=[permission_manage_products],
    )

    # then
    data = get_graphql_content(response)["data"]["productCreate"]
    assert data["errors"] == []
    product = Product.objects.get(name=name)
    assert product.category_id == category.pk
    assert set(product.collections.all()) == set(assigned_collections)
    assert data["product"]["category"] == {
        "id": graphene.Node.to_global_id("Category", category.pk)
    }
    assert sorted(
        collection["id"] for collection in data["product"]["collections"]
    ) == sorted(
        graphene.Node.to_global_id("Collection", collection.pk)
        for collection in assigned_collections
    )


@pytest.mark.parametrize(
    ("_case", "references_input", "error_field", "error_code", "messages"),
    [
        (
            "category_both",
            {"category": True, "categoryExternalReference": "category-ext-ref"},
            "categoryExternalReference",
            ProductErrorCode.INVALID,
            ["Argument 'category' cannot be combined with 'categoryExternalReference'"],
        ),
        (
            "category_not_found",
            {"categoryExternalReference": "missing-category"},
            "categoryExternalReference",
            ProductErrorCode.NOT_FOUND,
            ["Couldn't resolve to a node: missing-category"],
        ),
        (
            "collections_both",
            {
                "collections": True,
                "collectionExternalReferences": ["collection-ext-ref"],
            },
            "collectionExternalReferences",
            ProductErrorCode.INVALID,
            [
                "Argument 'collections' cannot be combined with "
                "'collectionExternalReferences'"
            ],
        ),
        (
            "collections_not_found",
            {
                "collectionExternalReferences": [
                    "collection-ext-ref",
                    "missing-1",
                    "missing-2",
                ]
            },
            "collectionExternalReferences",
            ProductErrorCode.NOT_FOUND,
            [
                "Couldn't resolve to a node: missing-1",
                "Couldn't resolve to a node: missing-2",
            ],
        ),
    ],
)
def test_create_with_invalid_category_or_collection_external_references(
    _case,
    references_input,
    error_field,
    error_code,
    messages,
    staff_api_client,
    product_type,
    category,
    collection,
    permission_manage_products,
):
    # given
    category.external_reference = "category-ext-ref"
    category.save(update_fields=["external_reference"])
    collection.external_reference = "collection-ext-ref"
    collection.save(update_fields=["external_reference"])
    product_input = dict(references_input)
    if product_input.get("category") is True:
        product_input["category"] = graphene.Node.to_global_id("Category", category.pk)
    if product_input.get("collections") is True:
        product_input["collections"] = [
            graphene.Node.to_global_id("Collection", collection.pk)
        ]
    name = "Product with invalid references"
    variables = {
        "input": {
            "productType": graphene.Node.to_global_id("ProductType", product_type.pk),
            "name": name,
            **product_input,
        }
    }

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_CREATE_WITH_REFERENCES_MUTATION,
        variables,
        permissions=[permission_manage_products],
    )

    # then
    data = get_graphql_content(response)["data"]["productCreate"]
    assert data["product"] is None
    assert data["errors"] == [
        {"field": error_field, "code": error_code.name, "message": message}
        for message in messages
    ]
    assert Product.objects.filter(name=name).exists() is False
