import datetime
import json
import os
from io import BytesIO
from unittest.mock import Mock, patch
from uuid import uuid4

import graphene
import PIL
import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from measurement.measures import Weight
from requests import RequestException
from requests.exceptions import InvalidSchema
from requests_hardened.ip_filter import InvalidIPAddress

from .....attribute.tests.model_helpers import (
    get_product_attribute_values,
    get_product_attributes,
)
from .....core.exceptions import UnsupportedMediaProviderException
from .....discount.utils.promotion import get_active_catalogue_promotion_rules
from .....product import MEDIA_URL_CHAR_LIMIT
from .....product.error_codes import ProductBulkCreateErrorCode
from .....product.models import (
    Collection,
    Product,
    ProductVariantChannelListing,
)
from .....product.tests.utils import (
    create_image,
    create_image_without_extension,
    create_zip_file_with_image_ext,
)
from ....core.enums import ErrorPolicyEnum
from ....tests.utils import (
    get_graphql_content,
    get_graphql_content_from_response,
    get_multipart_request_body_with_multiple_files,
)

PRODUCT_BULK_CREATE_MUTATION = """
mutation ProductBulkCreate($products: [ProductBulkCreateInput!]!, $errorPolicy: ErrorPolicyEnum) {
  productBulkCreate(products: $products, errorPolicy: $errorPolicy) {
    results {
      errors {
        path
        code
        message
        warehouses
        channels
      }
      product {
        id
        name
        slug
        media {
          url
          alt
          type
          oembedData
        }
        category {
          name
        }
        collections {
          id
        }
        description
        attributes {
          attribute {
            slug
          }
          values {
            value
            reference
          }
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
        channelListings {
          id
          channel {
            name
          }
        }
        variants {
          name
          stocks {
            warehouse {
              slug
            }
            quantity
          }
        }
      }
    }
    count
  }
}
"""


def test_product_bulk_create_with_base_data(
    staff_api_client,
    product_type,
    collection,
    category,
    description_json,
    permission_manage_products,
):
    # given
    description_json_string = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    collection_id = graphene.Node.to_global_id("Collection", collection.pk)
    product_name_1 = "test name 1"
    product_name_2 = "test name 2"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "description": description_json_string,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "collections": [collection_id],
            "weight": 2,
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_2,
            "slug": f"{base_product_slug}-2",
            "description": description_json_string,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
        },
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION,
        {"products": products},
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    products = Product.objects.all()
    assert not data["results"][0]["errors"]
    assert not data["results"][1]["errors"]
    assert data["count"] == 2
    assert data["results"][0]["product"]["name"] == product_name_1
    assert data["results"][0]["product"]["slug"] == "test-name-1"
    assert data["results"][0]["product"]["description"] == description_json_string
    assert data["results"][0]["product"]["category"]["name"] == category.name
    assert data["results"][0]["product"]["collections"][0]["id"] == collection_id
    assert data["results"][1]["product"]["name"] == product_name_2
    assert data["results"][1]["product"]["description"] == description_json_string
    assert data["results"][1]["product"]["category"]["name"] == category.name
    assert len(products) == 2

    for product in products:
        assert product.description == description_json
        assert product.category == category
        assert product.product_type == product_type

    for rule in get_active_catalogue_promotion_rules():
        assert rule.variants_dirty is True


def test_product_bulk_create_with_description_as_json_object_does_not_crash(
    staff_api_client,
    product_type,
    category,
    permission_manage_products,
):
    """Ensure Saleor properly handles invalid JSON inputs in rich text inputs.

    Regression for Sentry SALEOR-CORE-845: a client sending the `description`
    JSONString variable as a JSON object (dict) instead of a JSON-encoded
    string used to raise TypeError from graphene's `parse_value` and surface
    as an unhandled 500-style error. After the fix, the invalid value is
    rejected as a normal GraphQL validation error.
    """

    # given
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    product_name = "test name"
    # Expects a JSON string (`str`), but we pass an object instead (invalid)
    description = {"foo": "bar"}

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "description": description,
        },
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION,
        {"products": products},
    )

    # then
    content = get_graphql_content_from_response(response)
    input_dump = json.dumps(
        [
            {
                "category": category_id,
                "description": description,
                "name": product_name,
                "productType": product_type_id,
            }
        ],
        sort_keys=True,
    )
    description_dump = json.dumps(description, sort_keys=True)
    expected_message = (
        f'Variable "$products" got invalid value {input_dump}.\n'
        f'In element #0: In field "description": '
        f'Expected type "JSONString", found {description_dump}.'
    )
    assert "errors" in content
    assert len(content["errors"]) == 1
    assert content["errors"][0]["message"] == expected_message
    assert not Product.objects.filter(name=product_name).exists()


def test_product_bulk_create_with_base_data_and_collections(
    staff_api_client,
    product_type,
    collection_list,
    category,
    description_json,
    permission_manage_products,
):
    # given
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    collection_ids = [
        graphene.Node.to_global_id("Collection", collection.pk)
        for collection in collection_list
    ]
    product_name_1 = "test name 1"
    product_name_2 = "test name 2"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "collections": collection_ids,
            "weight": 2,
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_2,
            "collections": [collection_ids[0]],
            "slug": f"{base_product_slug}-2",
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
        },
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION,
        {"products": products},
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    products = Product.objects.all()
    assert not data["results"][0]["errors"]
    assert not data["results"][1]["errors"]
    assert data["count"] == 2
    assert data["results"][0]["product"]["name"] == product_name_1
    assert len(data["results"][0]["product"]["collections"]) == len(collection_ids)
    for collection in data["results"][0]["product"]["collections"]:
        assert collection["id"] in collection_ids
    assert data["results"][1]["product"]["name"] == product_name_2
    assert len(data["results"][1]["product"]["collections"]) == 1
    assert data["results"][1]["product"]["collections"][0]["id"] == collection_ids[0]
    assert len(products) == 2


def test_product_bulk_create_with_no_slug_and_name_with_unslugify_characters(
    staff_api_client,
    product_type,
    category,
    permission_manage_products,
):
    # given
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name = "-->"

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
        },
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION,
        {"products": products},
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    products = Product.objects.all()
    assert not data["results"][0]["errors"]
    assert not data["results"][1]["errors"]
    assert data["count"] == 2
    assert data["results"][0]["product"]["name"] == product_name
    assert data["results"][0]["product"]["slug"] == "-"
    assert data["results"][1]["product"]["name"] == product_name
    assert data["results"][1]["product"]["slug"] == "--2"
    assert len(products) == 2


@patch("saleor.plugins.manager.PluginsManager.product_created")
def test_product_bulk_create_send_product_created_webhook(
    created_webhook_mock,
    staff_api_client,
    product_type,
    category,
    description_json,
    permission_manage_products,
):
    # given
    description_json_string = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    product_name_2 = "test name 2"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json_string,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_2,
            "slug": f"{base_product_slug}-2",
            "description": description_json_string,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
        },
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION,
        {"products": products},
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    assert not data["results"][0]["errors"]
    assert not data["results"][1]["errors"]
    assert data["count"] == 2
    assert created_webhook_mock.call_count == 2
    for call in created_webhook_mock.call_args_list:
        assert isinstance(call.args[0], Product)


def test_product_bulk_create_with_same_name_and_no_slug(
    staff_api_client,
    product_type,
    category,
    description_json,
    permission_manage_products,
):
    # given
    description_json_string = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name = "test name"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "description": description_json_string,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "description": description_json_string,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
        },
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION,
        {"products": products},
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    assert not data["results"][0]["errors"]
    assert not data["results"][1]["errors"]
    assert data["count"] == 2
    assert data["results"][0]["product"]["name"] == product_name
    assert data["results"][0]["product"]["slug"] == "test-name"
    assert data["results"][1]["product"]["name"] == product_name
    assert data["results"][1]["product"]["slug"] == "test-name-2"


def test_product_bulk_create_with_invalid_attributes(
    staff_api_client,
    product_type,
    category,
    description_json,
    permission_manage_products,
):
    # given
    description_json_string = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    product_name_2 = "test name 2"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json_string,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "attributes": [
                {"id": "invalidID", "values": ["invalidValue"]},
            ],
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_2,
            "slug": f"{base_product_slug}-2",
            "description": description_json_string,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
        },
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION,
        {"products": products},
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    assert data["count"] == 0
    assert data["results"][0]["errors"]
    error = data["results"][0]["errors"][0]
    assert error["path"] == "attributes"
    assert error["message"] == "Invalid ID: invalidID. Expected: Attribute."


def test_product_bulk_create_without_value_required_attribute(
    staff_api_client,
    product_type_with_value_required_attributes,
    category,
    description_json,
    permission_manage_products,
):
    # given
    product_type = product_type_with_value_required_attributes
    description_json_string = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    color_attr = product_type.product_attributes.get(name="Color")
    color_attr_id = graphene.Node.to_global_id("Attribute", color_attr.id)

    product_name_1 = "test name 1"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json_string,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "attributes": [
                {"id": color_attr_id, "values": ["Green"]},
            ],
        }
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION,
        {"products": products},
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    assert data["count"] == 0
    assert data["results"][0]["errors"]
    error = data["results"][0]["errors"][0]
    assert error["path"] == "attributes"
    assert (
        error["message"]
        == "All attributes flagged as having a value required must be supplied."
    )


def test_product_bulk_create_with_media(
    staff_api_client,
    product_type,
    category,
    description_json,
    permission_manage_products,
    media_root,
):
    # given
    description_json_string = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    product_name_2 = "test name 2"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    image_file_1, image_name_1 = create_image(image_name="prod1")
    image_file_2, image_name_2 = create_image(image_name="prod2")
    image_file_3, image_name_3 = create_image(image_name="prod3")

    media_1 = {
        "alt": "",
        "image": image_name_1,
    }

    media_2 = {
        "alt": "",
        "image": image_name_2,
    }

    media_3 = {
        "alt": "",
        "image": image_name_3,
    }

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json_string,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "media": [media_1, media_2],
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_2,
            "slug": f"{base_product_slug}-2",
            "description": description_json_string,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "media": [media_3],
        },
    ]

    files = [image_file_1, image_file_2, image_file_3]

    map_dict = {
        0: ["variables.products.0.media.0.image"],
        1: ["variables.products.0.media.1.image"],
        2: ["variables.products.1.media.0.image"],
    }

    # when
    body = get_multipart_request_body_with_multiple_files(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}, files, map_dict
    )

    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_multipart(body)

    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]
    products = Product.objects.all()

    product_1_media = products[0].media.all()
    product_2_media = products[1].media.all()

    # then
    assert not data["results"][0]["errors"]
    assert not data["results"][1]["errors"]
    assert data["count"] == 2
    assert len(product_1_media) == 2
    assert len(product_2_media) == 1

    assert data["results"][0]["product"]["media"][0]["type"] == "IMAGE"
    assert data["results"][0]["product"]["media"][1]["type"] == "IMAGE"
    assert data["results"][1]["product"]["media"][0]["type"] == "IMAGE"

    assert product_1_media[0].image.file
    img_1_name, format = os.path.splitext(image_file_1._name)
    file_1_name = product_1_media[0].image.name
    assert file_1_name != image_file_1._name
    assert file_1_name.startswith(f"products/{img_1_name}")
    assert file_1_name.endswith(format)

    assert product_2_media[0].image.file
    img_3_name, format = os.path.splitext(image_file_3._name)
    file_3_name = product_2_media[0].image.name
    assert file_3_name != image_file_3._name
    assert file_3_name.startswith(f"products/{img_3_name}")
    assert file_3_name.endswith(format)


def test_product_bulk_create_with_media_invalid_extension(
    staff_api_client,
    product_type,
    category,
    description_json,
    permission_manage_products,
    media_root,
):
    # given
    description_json_string = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    product_name_2 = "test name 2"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    image_file_1, image_name_1 = create_image(image_name="prod1_img1")
    image_file_2, image_name_2 = create_image(image_name="prod1_img2")
    invalid_image_file, invalid_image_name = create_image_without_extension(
        image_name="prod2_img1_invalid"
    )

    media_1 = {
        "alt": "",
        "image": image_name_1,
    }

    media_2 = {
        "alt": "",
        "image": image_name_2,
    }

    media_3 = {
        "alt": "",
        "image": invalid_image_name,
    }

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json_string,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "media": [media_1, media_2],
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_2,
            "slug": f"{base_product_slug}-2",
            "description": description_json_string,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "media": [media_3],
        },
    ]

    files = [image_file_1, image_file_2, invalid_image_file]

    map_dict = {
        0: ["variables.products.0.media.0.image"],
        1: ["variables.products.0.media.1.image"],
        2: ["variables.products.1.media.0.image"],
    }

    # when
    body = get_multipart_request_body_with_multiple_files(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}, files, map_dict
    )

    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_multipart(body)

    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    assert data["count"] == 0
    # Check in first product we have no errors
    error_1 = data["results"][0]["errors"]
    assert not error_1
    # Check in second product we have error related to invalid image extension
    error_2 = data["results"][1]["errors"]
    assert error_2[0]["code"] == ProductBulkCreateErrorCode.INVALID.name
    assert error_2[0]["path"] == "media.0.image"
    assert error_2[0]["message"] == "Lack of file extension."
    assert len(error_2) == 1


def test_product_bulk_create_with_media_file_size_exceeds_limit(
    staff_api_client,
    product_type,
    category,
    description_json,
    permission_manage_products,
    media_root,
    settings,
):
    # given
    settings.MAX_IMAGE_FILE_SIZE = 1
    description_json_string = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name = "test name"
    base_product_slug = "product-test-slug"

    image_file, image_name = create_image(image_name="prod_img")

    media = {
        "alt": "",
        "image": image_name,
    }

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": f"{base_product_slug}-1",
            "description": description_json_string,
            "media": [media],
        },
    ]

    files = [image_file]
    map_dict = {
        0: ["variables.products.0.media.0.image"],
    }

    # when
    body = get_multipart_request_body_with_multiple_files(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}, files, map_dict
    )

    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_multipart(body)
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    assert data["count"] == 0
    errors = data["results"][0]["errors"]
    assert len(errors) == 1
    assert errors[0]["code"] == ProductBulkCreateErrorCode.FILE_SIZE_LIMIT_EXCEEDED.name
    assert errors[0]["path"] == "media.0.image"
    assert "File size exceeds the maximum allowed size" in errors[0]["message"]


def test_product_bulk_create_with_media_invalid_media_type(
    staff_api_client,
    product_type,
    category,
    description_json,
    permission_manage_products,
    media_root,
):
    # given
    description_json_string = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    product_name_2 = "test name 2"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    image_file_1, image_name_1 = create_image(image_name="prod1_img1")
    image_file_2, image_name_2 = create_image(image_name="prod1_img2")
    invalid_image_file, invalid_image_name = create_zip_file_with_image_ext()

    media_1 = {
        "alt": "",
        "image": image_name_1,
    }

    media_2 = {
        "alt": "",
        "image": image_name_2,
    }

    media_3 = {
        "alt": "",
        "image": invalid_image_name,
    }

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json_string,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "media": [media_1, media_2],
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_2,
            "slug": f"{base_product_slug}-2",
            "description": description_json_string,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "media": [media_3],
        },
    ]

    files = [image_file_1, image_file_2, invalid_image_file]

    map_dict = {
        0: ["variables.products.0.media.0.image"],
        1: ["variables.products.0.media.1.image"],
        2: ["variables.products.1.media.0.image"],
    }

    # when
    body = get_multipart_request_body_with_multiple_files(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}, files, map_dict
    )

    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_multipart(body)

    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    assert data["count"] == 0
    # Check in first product we have no errors
    error_1 = data["results"][0]["errors"]
    assert not error_1
    # Check in second product we have error related to invalid image extension
    error_2 = data["results"][1]["errors"]
    assert error_2[0]["code"] == ProductBulkCreateErrorCode.INVALID.name
    assert error_2[0]["path"] == "media.0.image"
    assert error_2[0]["message"] == "Invalid file type."
    assert len(error_2) == 1


@patch("saleor.graphql.core.validators.file.Image.open")
def test_product_bulk_create_with_media_image_with_invalid_exif(
    mocked_image_open,
    staff_api_client,
    product_type,
    category,
    description_json,
    permission_manage_products,
    media_root,
):
    # given
    description_json_string = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    image_file_1, image_name_1 = create_image(image_name="img_with_invalid_exif")

    def open_image_side_effect(img_file, *args, **kwargs):
        img = PIL.Image.open(img_file)
        img.getexif = Mock(side_effect=PIL.UnidentifiedImageError)
        return img

    mocked_image_open.return_value = open_image_side_effect

    media_1 = {
        "alt": "",
        "image": image_name_1,
    }

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json_string,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "media": [media_1],
        },
    ]

    files = [image_file_1]

    map_dict = {
        0: ["variables.products.0.media.0.image"],
    }

    # when
    body = get_multipart_request_body_with_multiple_files(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}, files, map_dict
    )

    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_multipart(body)

    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    assert data["count"] == 0
    error_1 = data["results"][0]["errors"]
    assert error_1[0]["code"] == ProductBulkCreateErrorCode.INVALID.name
    assert error_1[0]["path"] == "media.0.image"
    assert error_1[0]["message"].startswith(
        "Invalid file. The following error was raised during the attempt"
    )
    assert len(error_1) == 1


@patch("saleor.graphql.product.utils.HTTPClient")
@pytest.mark.vcr
def test_product_bulk_create_with_media_with_media_url(
    mock_HTTPClient,
    staff_api_client,
    product_type,
    category,
    description_json,
    permission_manage_products,
    media_root,
):
    # given
    mock_response = Mock()
    mock_response.headers.get = Mock(return_value="text/html; charset=utf-8")
    mock_HTTPClient.send_request.return_value.__enter__.return_value = mock_response
    description_json_string = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    product_name_2 = "test name 2"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    alt = "Rick Astley - Never Gonna Give You Up (Official Music Video)"
    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"

    media_1 = {
        "alt": "",
        "mediaUrl": url,
    }

    media_2 = {
        "alt": "",
        "mediaUrl": url,
    }

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json_string,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "media": [media_1],
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_2,
            "slug": f"{base_product_slug}-2",
            "description": description_json_string,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "media": [media_2],
        },
    ]

    # when
    body = get_multipart_request_body_with_multiple_files(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}, [], {}
    )

    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_multipart(body)

    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]
    products = Product.objects.all()

    product_1_media = products[0].media.all()
    product_2_media = products[1].media.all()

    # then
    assert not data["results"][0]["errors"]
    assert not data["results"][1]["errors"]
    assert data["count"] == 2
    assert len(product_1_media) == 1
    assert len(product_2_media) == 1
    assert data["results"][0]["product"]["media"][0]["type"] == "VIDEO"
    assert data["results"][0]["product"]["media"][0]["alt"] == alt
    assert data["results"][0]["product"]["media"][0]["url"] == url
    assert data["results"][1]["product"]["media"][0]["type"] == "VIDEO"
    assert data["results"][1]["product"]["media"][0]["alt"] == alt
    assert data["results"][1]["product"]["media"][0]["url"] == url

    oembed_data = json.loads(data["results"][0]["product"]["media"][0]["oembedData"])
    assert oembed_data["url"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert oembed_data["type"] == "video"
    assert oembed_data["html"] is not None
    assert oembed_data["thumbnail_url"] == (
        "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg"
    )


@patch("saleor.graphql.product.utils.HTTPClient")
@patch(
    "saleor.graphql.product.utils.get_oembed_data",
)
def test_product_bulk_create_with_media_with_media_url_invalid_provider(
    mocked_get_oembed_data,
    mock_HTTPClient,
    staff_api_client,
    product_type,
    permission_manage_products,
):
    # given
    mock_response = Mock()
    mock_response.headers.get = Mock(return_value="text/plain")
    mock_HTTPClient.send_request.return_value.__enter__.return_value = mock_response
    mocked_get_oembed_data.side_effect = UnsupportedMediaProviderException()

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    product_name_1 = "test name 1"
    product_name_2 = "test name 2"

    alt = "Invalid_image"
    url = "https://www.example.com/image.webp"

    media = {
        "alt": alt,
        "mediaUrl": url,
    }

    products = [
        {
            "productType": product_type_id,
            "name": product_name_1,
        },
        {
            "productType": product_type_id,
            "name": product_name_2,
            "media": [media],
        },
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION,
        {"products": products, "errorPolicy": ErrorPolicyEnum.REJECT_FAILED_ROWS.name},
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    # Only first product should be created to respect REJECT_FAILED_ROWS policy
    assert data["count"] == 1
    # Second product should have error related to unsupported media provider
    errors = data["results"][1]["errors"]
    assert (
        errors[0]["code"] == ProductBulkCreateErrorCode.UNSUPPORTED_MEDIA_PROVIDER.name
    )
    assert errors[0]["path"] == "media.0.mediaUrl"
    assert errors[0]["message"] == "Unsupported media provider or incorrect URL."
    assert len(errors) == 1


def test_product_bulk_create_with_media_url_character_limit(
    staff_api_client,
    product_type,
    permission_manage_products,
):
    # given
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    product_name_1 = "test name 1"
    product_name_2 = "test name 2"

    too_long_url = "https://example.com/" + "a" * MEDIA_URL_CHAR_LIMIT
    media = {
        "alt": "",
        "mediaUrl": too_long_url,
    }

    products = [
        {
            "productType": product_type_id,
            "name": product_name_1,
        },
        {
            "productType": product_type_id,
            "name": product_name_2,
            "media": [media],
        },
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION,
        {"products": products, "errorPolicy": ErrorPolicyEnum.REJECT_FAILED_ROWS.name},
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    assert data["count"] == 1
    errors = data["results"][1]["errors"]
    assert len(errors) == 1
    assert errors[0]["code"] == ProductBulkCreateErrorCode.INVALID.name
    assert errors[0]["path"] == "media.0.mediaUrl"
    assert errors[0]["message"] == (
        f"URL field exceeds the character limit of {MEDIA_URL_CHAR_LIMIT}."
    )


@patch(
    "saleor.graphql.core.validators.file.is_supported_image_mimetype",
    return_value=False,
)
@patch(
    "saleor.graphql.product.utils.HTTPClient",
)
def test_product_bulk_create_with_media_with_media_url_invalid_image_type(
    mocked_http_client,
    mocked_is_supported_image_mimetype,
    staff_api_client,
    product_type,
    category,
    description_json,
    permission_manage_products,
    media_root,
):
    # given
    description_json_string = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    alt = "Invalid_image"
    url = "https://www.example.com/image.png"

    media_1 = {
        "alt": alt,
        "mediaUrl": url,
    }

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json_string,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "media": [media_1],
        },
    ]

    # when
    body = get_multipart_request_body_with_multiple_files(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}, [], {}
    )

    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_multipart(body)

    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    assert data["count"] == 0
    error_1 = data["results"][0]["errors"]
    assert error_1[0]["code"] == ProductBulkCreateErrorCode.INVALID.name
    assert error_1[0]["path"] == "media.0.mediaUrl"
    assert error_1[0]["message"] == "Invalid file type."
    assert len(error_1) == 1


@patch("saleor.graphql.product.utils.HTTPClient")
def test_product_bulk_create_with_media_invalid_image_file_fetch_only_header(
    mock_HTTPClient,
    staff_api_client,
    product_type,
    category,
    permission_manage_products,
):
    # given
    mock_response = Mock()
    mock_response.headers = Mock()
    mock_response.headers.get = Mock(return_value="image/not-supported")
    mock_response.raw = Mock()
    mock_response.raw.read = Mock(return_value=b"fake_image_data")
    mock_HTTPClient.send_request.return_value.__enter__.return_value = mock_response

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"

    alt = "Invalid_image"
    url = "https://saleor.io/invalid.png"

    media_1 = {
        "alt": alt,
        "mediaUrl": url,
    }

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "media": [media_1],
        },
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["productBulkCreate"]
    assert data["count"] == 0
    error_1 = data["results"][0]["errors"]
    assert error_1[0]["code"] == ProductBulkCreateErrorCode.INVALID.name
    assert error_1[0]["path"] == "media.0.mediaUrl"
    assert error_1[0]["message"] == "Invalid file type."
    assert len(error_1) == 1


@patch(
    "saleor.graphql.product.bulk_mutations.product_bulk_create.fetch_product_media_image_task.delay"
)
@pytest.mark.vcr
def test_product_bulk_create_with_media_image_file_is_fetched_only_once(
    mock_fetch_product_media_image_task,
    staff_api_client,
    product_type,
    category,
    permission_manage_products,
    media_root,
):
    # given
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"

    alt = "Invalid_image"
    expected_file_name = "icon-dark.png"
    url = f"https://saleor.io/{expected_file_name}"

    media_1 = {
        "alt": alt,
        "mediaUrl": url,
    }

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "media": [media_1],
        },
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["productBulkCreate"]
    assert data["count"] == 1
    assert not data["results"][0]["errors"]
    assert data["results"][0]["product"]["media"][0]["type"] == "IMAGE"
    assert data["results"][0]["product"]["media"][0]["alt"] == alt
    assert data["results"][0]["product"]["media"][0]["url"] != url

    product = Product.objects.first()
    product_image = product.media.last()

    assert bool(product_image.image) is False
    assert product_image.external_url is not None
    mock_fetch_product_media_image_task.assert_called_once_with(product_image.pk)


@patch(
    "saleor.graphql.product.bulk_mutations.product_bulk_create.fetch_product_media_image_task.delay"
)
@patch("saleor.graphql.product.utils.HTTPClient")
def test_product_bulk_create_with_no_extension_media_url(
    mock_HTTPClient,
    mock_fetch_product_media_image_task,
    staff_api_client,
    product_type,
    category,
    permission_manage_products,
    media_root,
):
    # given
    mock_response = Mock()
    mock_response.headers.get = Mock(return_value="image/png")
    # generate PNG image content
    image_content = BytesIO()
    PIL.Image.new("RGB", size=(100, 100)).save(image_content, format="PNG")
    image_content = image_content.read()
    mock_response.content = image_content
    mock_HTTPClient.send_request.return_value.__enter__.return_value = mock_response
    variables = [
        {
            "productType": graphene.Node.to_global_id("ProductType", product_type.pk),
            "category": graphene.Node.to_global_id("Category", category.pk),
            "name": "test name 1",
            "media": [
                {
                    "mediaUrl": "https://saleor.io/image-path",
                }
            ],
        },
    ]

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION,
        variables={"products": variables},
        permissions=[permission_manage_products],
    )
    content = get_graphql_content(response)["data"]["productBulkCreate"]

    # then
    assert not content["results"][0]["errors"]
    _, product_id = graphene.Node.from_global_id(content["results"][0]["product"]["id"])
    product_image = Product.objects.get(id=product_id).media.first()

    assert bool(product_image.image) is False
    assert product_image.external_url is not None
    mock_fetch_product_media_image_task.assert_called_once_with(product_image.pk)


def test_product_bulk_create_with_attributes(
    staff_api_client,
    product_type,
    category,
    size_attribute,
    description_json,
    permission_manage_products,
):
    # given
    description_json = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    product_name_2 = "test name 2"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    # Default attribute defined in product_type fixture
    color_attr = product_type.product_attributes.get(name="Color")
    color_value_name = color_attr.values.first().name
    color_attr_id = graphene.Node.to_global_id("Attribute", color_attr.id)

    # Add second attribute
    product_type.product_attributes.add(size_attribute)
    size_attr_id = graphene.Node.to_global_id("Attribute", size_attribute.id)
    non_existent_attr_value = "The cake is a lie"

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "attributes": [
                {
                    "externalReference": color_attr.external_reference,
                    "values": [color_value_name],
                },
                {"id": size_attr_id, "values": [non_existent_attr_value]},
            ],
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_2,
            "slug": f"{base_product_slug}-2",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "attributes": [
                {"id": color_attr_id, "values": [color_value_name]},
                {"id": size_attr_id, "values": [non_existent_attr_value]},
            ],
        },
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    products = Product.objects.all()

    assert not data["results"][0]["errors"]
    assert not data["results"][1]["errors"]
    assert data["count"] == 2
    assert (
        data["results"][0]["product"]["attributes"][0]["attribute"]["slug"]
        == color_attr.slug
    )
    assert (
        data["results"][1]["product"]["attributes"][0]["attribute"]["slug"]
        == color_attr.slug
    )

    first_p_assigned_attributes = data["results"][0]["product"]["assignedAttributes"]
    assert len(first_p_assigned_attributes) == 2
    assert first_p_assigned_attributes[0]["choice"]["name"] == color_value_name
    assert first_p_assigned_attributes[1]["choice"]["name"] == non_existent_attr_value

    second_p_assigned_attributes = data["results"][1]["product"]["assignedAttributes"]
    assert len(second_p_assigned_attributes) == 2
    assert second_p_assigned_attributes[0]["choice"]["name"] == color_value_name
    assert second_p_assigned_attributes[1]["choice"]["name"] == non_existent_attr_value

    for product in products:
        product_attributes = get_product_attributes(product)
        assert len(product_attributes) == 2
        assert product_attributes[0] == color_attr
        assert get_product_attribute_values(product, color_attr).count() == 1


def test_product_bulk_create_with_single_reference_attributes(
    staff_api_client,
    product_type,
    category,
    page,
    product_type_page_single_reference_attribute,
    description_json,
    permission_manage_products,
):
    # given
    description_json = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    product_name_2 = "test name 2"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    attribute = product_type_page_single_reference_attribute
    product_type.product_attributes.clear()
    product_type.product_attributes.add(attribute)
    attr_id = graphene.Node.to_global_id("Attribute", attribute.id)
    reference = graphene.Node.to_global_id("Page", page.pk)

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "attributes": [
                {"id": attr_id, "reference": reference},
            ],
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_2,
            "slug": f"{base_product_slug}-2",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "attributes": [
                {"id": attr_id, "reference": reference},
            ],
        },
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    products = Product.objects.all()

    assert not data["results"][0]["errors"]
    assert not data["results"][1]["errors"]
    assert data["count"] == 2
    assert (
        data["results"][0]["product"]["attributes"][0]["attribute"]["slug"]
        == attribute.slug
    )
    assert (
        data["results"][1]["product"]["attributes"][0]["attribute"]["slug"]
        == attribute.slug
    )

    first_p_assigned_attributes = data["results"][0]["product"]["assignedAttributes"]
    second_p_assigned_attributes = data["results"][1]["product"]["assignedAttributes"]

    expected_assigned_page_attribute = {
        "attribute": {"slug": product_type_page_single_reference_attribute.slug},
        "page": {"slug": page.slug},
    }
    assert expected_assigned_page_attribute in first_p_assigned_attributes
    assert expected_assigned_page_attribute in second_p_assigned_attributes


def test_product_bulk_create_with_reference_attributes_and_reference_types_defined(
    staff_api_client,
    product_type,
    product_type_page_single_reference_attribute,
    product_type_product_reference_attribute,
    product_type_variant_reference_attribute,
    page,
    product,
    variant,
    category,
    permission_manage_products,
):
    # given
    product_type.product_attributes.clear()
    product_type.product_attributes.add(
        product_type_page_single_reference_attribute,
        product_type_product_reference_attribute,
        product_type_variant_reference_attribute,
    )

    product_type_page_single_reference_attribute.reference_page_types.add(
        page.page_type
    )
    product_type_product_reference_attribute.reference_product_types.add(
        product.product_type
    )
    product_type_variant_reference_attribute.reference_product_types.add(
        variant.product.product_type
    )

    page_ref_attr_id = graphene.Node.to_global_id(
        "Attribute", product_type_page_single_reference_attribute.id
    )
    product_ref_attr_id = graphene.Node.to_global_id(
        "Attribute", product_type_product_reference_attribute.id
    )
    variant_ref_attr_id = graphene.Node.to_global_id(
        "Attribute", product_type_variant_reference_attribute.id
    )
    page_ref = graphene.Node.to_global_id("Page", page.pk)
    product_ref = graphene.Node.to_global_id("Product", product.pk)
    variant_ref = graphene.Node.to_global_id("ProductVariant", variant.pk)

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    product_name_2 = "test name 2"
    base_product_slug = "product-test-slug"

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "attributes": [{"id": page_ref_attr_id, "reference": page_ref}],
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_2,
            "slug": f"{base_product_slug}-2",
            "attributes": [{"id": product_ref_attr_id, "references": [product_ref]}],
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": "test name 3",
            "slug": f"{base_product_slug}-3",
            "attributes": [{"id": variant_ref_attr_id, "references": [variant_ref]}],
        },
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    assert not data["results"][0]["errors"]
    assert not data["results"][1]["errors"]
    assert not data["results"][2]["errors"]
    assert data["count"] == 3

    expected_attributes = [
        {
            "attribute": {"slug": product_type_page_single_reference_attribute.slug},
            "values": [{"reference": page_ref, "value": ""}],
        },
        {
            "attribute": {"slug": product_type_product_reference_attribute.slug},
            "values": [{"reference": product_ref, "value": ""}],
        },
        {
            "attribute": {"slug": product_type_variant_reference_attribute.slug},
            "values": [{"reference": variant_ref, "value": ""}],
        },
    ]
    expected_assigned_attributes = [
        {
            "attribute": {"slug": product_type_page_single_reference_attribute.slug},
            "page": {"slug": page.slug},
        },
        {
            "attribute": {"slug": product_type_product_reference_attribute.slug},
            "products": [{"slug": product.slug}],
        },
        {
            "attribute": {"slug": product_type_variant_reference_attribute.slug},
            "variants": [{"sku": variant.sku}],
        },
    ]

    for i, result in enumerate(data["results"]):
        assert expected_attributes[i] in result["product"]["attributes"]
        assert (
            expected_assigned_attributes[i] in result["product"]["assignedAttributes"]
        )


def test_product_bulk_create_with_reference_attributes_refs_not_in_available_choices(
    staff_api_client,
    product_type,
    product_type_page_reference_attribute,
    product_type_product_single_reference_attribute,
    product_type_variant_reference_attribute,
    page,
    product,
    variant,
    category,
    permission_manage_products,
    product_type_with_variant_attributes,
    page_type_list,
):
    # given
    product_type.product_attributes.clear()
    product_type.product_attributes.add(
        product_type_page_reference_attribute,
        product_type_product_single_reference_attribute,
        product_type_variant_reference_attribute,
    )

    product_type_page_reference_attribute.reference_page_types.add(page_type_list[1])
    product_type_product_single_reference_attribute.reference_product_types.add(
        product_type_with_variant_attributes
    )
    product_type_variant_reference_attribute.reference_product_types.add(
        product_type_with_variant_attributes
    )

    page_ref_attr_id = graphene.Node.to_global_id(
        "Attribute", product_type_page_reference_attribute.id
    )
    product_ref_attr_id = graphene.Node.to_global_id(
        "Attribute", product_type_product_single_reference_attribute.id
    )
    variant_ref_attr_id = graphene.Node.to_global_id(
        "Attribute", product_type_variant_reference_attribute.id
    )
    page_ref = graphene.Node.to_global_id("Page", page.pk)
    product_ref = graphene.Node.to_global_id("Product", product.pk)
    variant_ref = graphene.Node.to_global_id("ProductVariant", variant.pk)

    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    product_name_2 = "test name 2"
    base_product_slug = "product-test-slug"

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "attributes": [{"id": page_ref_attr_id, "references": [page_ref]}],
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_2,
            "slug": f"{base_product_slug}-2",
            "attributes": [{"id": product_ref_attr_id, "reference": product_ref}],
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": "test name 3",
            "slug": f"{base_product_slug}-3",
            "attributes": [{"id": variant_ref_attr_id, "references": [variant_ref]}],
        },
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    assert len(data["results"][0]["errors"]) == 1
    assert len(data["results"][1]["errors"]) == 1
    assert len(data["results"][2]["errors"]) == 1
    assert data["count"] == 0

    for result in data["results"]:
        assert len(result["errors"]) == 1
        assert result["errors"][0]["code"] == ProductBulkCreateErrorCode.INVALID.name
        assert result["errors"][0]["path"] == "attributes"


def test_product_bulk_create_with_attributes_using_external_refs(
    staff_api_client,
    product_type,
    category,
    size_attribute,
    description_json,
    permission_manage_products,
    media_root,
    channel_USD,
):
    # given
    description_json = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    # Default attribute defined in product_type fixture
    color_attr = product_type.product_attributes.get(name="Color")
    color_value = color_attr.values.first()
    color_value_external_reference = color_value.external_reference

    # Add second attribute
    product_type.product_attributes.add(size_attribute)
    size_attr_id = graphene.Node.to_global_id("Attribute", size_attribute.id)
    non_existent_attr_value = "The cake is a lie"

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "attributes": [
                {
                    "externalReference": color_attr.external_reference,
                    "dropdown": {"externalReference": color_value_external_reference},
                },
                {"id": size_attr_id, "values": [non_existent_attr_value]},
            ],
        }
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    products = Product.objects.all()

    assert not data["results"][0]["errors"]
    assert data["count"] == 1
    assert (
        data["results"][0]["product"]["attributes"][0]["attribute"]["slug"]
        == color_attr.slug
    )

    first_p_assigned_attributes = data["results"][0]["product"]["assignedAttributes"]
    assert len(first_p_assigned_attributes) == 2
    assert first_p_assigned_attributes[0]["choice"]["name"] == color_value.name
    assert first_p_assigned_attributes[1]["choice"]["name"] == non_existent_attr_value

    for product in products:
        attributes = get_product_attributes(product)
        first_attribute_assignment = attributes[0]
        assert len(attributes) == 2
        assert first_attribute_assignment == color_attr
        assert get_product_attribute_values(product, color_attr).count() == 1


def test_product_bulk_create_with_attributes_and_create_new_value_with_external_ref(
    staff_api_client,
    product_type,
    category,
    size_attribute,
    description_json,
    permission_manage_products,
    media_root,
    channel_USD,
):
    # given
    description_json = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    # Default attribute defined in product_type fixture
    color_attr = product_type.product_attributes.get(name="Color")
    color_attr_values_count = color_attr.values.count()
    color_value_external_reference = color_attr.values.first().external_reference

    new_value = "NewTestValue"
    new_external_ref = color_value_external_reference + "New"
    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "attributes": [
                {
                    "externalReference": color_attr.external_reference,
                    "dropdown": {
                        "externalReference": new_external_ref,
                        "value": new_value,
                    },
                },
            ],
        }
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    product = Product.objects.last()

    assert not data["results"][0]["errors"]
    assert data["count"] == 1
    assert (
        data["results"][0]["product"]["attributes"][0]["attribute"]["slug"]
        == color_attr.slug
    )

    first_p_assigned_attributes = data["results"][0]["product"]["assignedAttributes"]
    assert len(first_p_assigned_attributes) == 1
    assert first_p_assigned_attributes[0]["choice"]["name"] == new_value

    assert color_attr.values.count() == color_attr_values_count + 1
    attributes = get_product_attributes(product)
    first_attribute_assignment = attributes[0]
    assert len(attributes) == 1
    assert first_attribute_assignment == color_attr
    assert get_product_attribute_values(product, color_attr).count() == 1


def test_product_bulk_create_return_error_when_attribute_id_and_external_ref_provided(
    staff_api_client,
    product_type,
    category,
    description_json,
    permission_manage_products,
    media_root,
    channel_USD,
):
    # given
    description_json = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    # Default attribute defined in product_type fixture
    color_attr = product_type.product_attributes.get(name="Color")
    color_value_external_reference = color_attr.values.first().external_reference
    color_attr_id = graphene.Node.to_global_id("Attribute", color_attr.id)

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "attributes": [
                {
                    "id": color_attr_id,
                    "externalReference": color_attr.external_reference,
                    "dropdown": {"externalReference": color_value_external_reference},
                }
            ],
        }
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    assert data["results"][0]["errors"]
    error = data["results"][0]["errors"][0]
    assert error["path"] == "attributes"
    assert error["message"] == (
        "Argument 'id' cannot be combined with 'externalReference'"
    )


def test_product_bulk_create_with_meta_data(
    staff_api_client,
    product_type,
    category,
    size_attribute,
    description_json,
    permission_manage_products,
):
    # given

    description_json = json.dumps(description_json)
    metadata_key = "md key"
    metadata_value = "md value"
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    product_name_2 = "test name 2"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "metadata": [{"key": metadata_key, "value": metadata_value}],
            "privateMetadata": [{"key": metadata_key, "value": metadata_value}],
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_2,
            "slug": f"{base_product_slug}-2",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "metadata": [{"key": metadata_key, "value": metadata_value}],
            "privateMetadata": [{"key": metadata_key, "value": metadata_value}],
        },
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    products = Product.objects.all()

    assert not data["results"][0]["errors"]
    assert not data["results"][1]["errors"]
    assert data["count"] == 2
    assert len(products) == 2

    for product in products:
        assert product.metadata == {metadata_key: metadata_value}
        assert product.private_metadata == {metadata_key: metadata_value}


def test_product_bulk_create_with_channel_listings(
    staff_api_client,
    product_type,
    category,
    description_json,
    permission_manage_products,
    channel_USD,
):
    # given

    description_json = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    product_name_2 = "test name 2"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    channel_id = graphene.Node.to_global_id("Channel", channel_USD.id)
    publication_at = datetime.datetime.now(tz=datetime.UTC)

    channel_listings = [
        {
            "channelId": channel_id,
            "isPublished": True,
            "visibleInListings": True,
            "isAvailableForPurchase": True,
            "publishedAt": publication_at,
        }
    ]

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "channelListings": channel_listings,
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_2,
            "slug": f"{base_product_slug}-2",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "channelListings": channel_listings,
        },
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    assert not data["results"][0]["errors"]
    assert not data["results"][1]["errors"]
    assert data["count"] == 2
    assert (
        data["results"][0]["product"]["channelListings"][0]["channel"]["name"]
        == channel_USD.name
    )
    assert (
        data["results"][1]["product"]["channelListings"][0]["channel"]["name"]
        == channel_USD.name
    )
    assert Product.objects.count() == 2
    assert channel_USD.product_listings.count() == 2


def test_product_bulk_create_with_variants(
    staff_api_client,
    product_type,
    category,
    size_attribute,
    description_json,
    permission_manage_products,
):
    # given
    description_json = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    product_name_2 = "test name 2"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    product_type.product_attributes.add(size_attribute)
    size_attr_id = graphene.Node.to_global_id("Attribute", size_attribute.id)
    non_existent_attr_value = "The cake is a lie"

    track_inventory_prod_1 = True
    weight_prod_1 = 2.5
    quantity_limit_prod_1 = 5
    metadata_key = "md key"
    metadata_value_prod_1 = "md value prod 1"
    private_metadata_key = "private md key"
    private_metadata_value_prod_1 = "private md value prod 1"
    sku_1 = str(uuid4())[:12]
    variant_1_name = "new-variant-1-name"
    ext_ref_1 = "ext-ref-variant-1"

    sku_2 = str(uuid4())[:12]
    variant_2_name = "new-variant-2-name"
    ext_ref_2 = "ext-ref-variant-2"

    sku_3 = str(uuid4())[:12]
    variant_3_name = "new-variant-3-name"
    track_inventory_variant_3 = False
    weight_variant_3 = 3.0
    quantity_limit_variant_3 = 10
    metadata_value_variant_3 = "md value variant 3"
    private_metadata_value_variant_3 = "private md value variant 3"
    ext_ref_3 = "ext-ref-variant-3"

    variants_prod_1 = [
        {
            "sku": sku_1,
            "weight": weight_prod_1,
            "trackInventory": track_inventory_prod_1,
            "name": variant_1_name,
            "attributes": [{"id": size_attr_id, "values": [non_existent_attr_value]}],
            "quantityLimitPerCustomer": quantity_limit_prod_1,
            "externalReference": ext_ref_1,
            "metadata": [{"key": metadata_key, "value": metadata_value_prod_1}],
            "privateMetadata": [
                {"key": private_metadata_key, "value": private_metadata_value_prod_1}
            ],
        },
        {
            "sku": sku_2,
            "weight": weight_prod_1,
            "trackInventory": track_inventory_prod_1,
            "name": variant_2_name,
            "attributes": [{"id": size_attr_id, "values": [non_existent_attr_value]}],
            "quantityLimitPerCustomer": quantity_limit_prod_1,
            "externalReference": ext_ref_2,
            "metadata": [{"key": metadata_key, "value": metadata_value_prod_1}],
            "privateMetadata": [
                {"key": private_metadata_key, "value": private_metadata_value_prod_1}
            ],
        },
    ]

    variants_prod_2 = [
        {
            "sku": sku_3,
            "weight": weight_variant_3,
            "trackInventory": track_inventory_variant_3,
            "name": variant_3_name,
            "attributes": [{"id": size_attr_id, "values": [non_existent_attr_value]}],
            "quantityLimitPerCustomer": quantity_limit_variant_3,
            "externalReference": ext_ref_3,
            "metadata": [{"key": metadata_key, "value": metadata_value_variant_3}],
            "privateMetadata": [
                {
                    "key": private_metadata_key,
                    "value": private_metadata_value_variant_3,
                }
            ],
        }
    ]

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "variants": variants_prod_1,
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_2,
            "slug": f"{base_product_slug}-2",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "variants": variants_prod_2,
        },
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    products = Product.objects.all()
    product_1_variants = products[0].variants.all()
    product_2_variants = products[1].variants.all()

    assert not data["results"][0]["errors"]
    assert not data["results"][1]["errors"]
    assert data["count"] == 2
    assert data["results"][0]["product"]["variants"]
    assert data["results"][1]["product"]["variants"]
    assert len(products) == 2
    assert len(product_1_variants) == 2
    assert len(product_2_variants) == 1

    for variant in product_1_variants:
        assert variant.name in [variant_1_name, variant_2_name]
        assert variant.sku in [sku_1, sku_2]
        assert variant.track_inventory == track_inventory_prod_1
        assert variant.weight == Weight(kg=weight_prod_1)
        assert variant.quantity_limit_per_customer == quantity_limit_prod_1
        assert variant.external_reference in [ext_ref_1, ext_ref_2]
        assert variant.metadata == {metadata_key: metadata_value_prod_1}
        assert variant.private_metadata == {
            private_metadata_key: private_metadata_value_prod_1
        }
        attribute_assignment = variant.attributes.first()
        assert variant.attributes.count() == 1
        assert attribute_assignment.attribute == size_attribute
        assert attribute_assignment.values.count() == 1

    for variant in product_2_variants:
        assert variant.name == variant_3_name
        assert variant.sku == sku_3
        assert variant.track_inventory == track_inventory_variant_3
        assert variant.weight == Weight(kg=weight_variant_3)
        assert variant.quantity_limit_per_customer == quantity_limit_variant_3
        assert variant.external_reference == ext_ref_3
        assert variant.metadata == {metadata_key: metadata_value_variant_3}
        assert variant.private_metadata == {
            private_metadata_key: private_metadata_value_variant_3
        }
        attribute_assignment = variant.attributes.first()
        assert variant.attributes.count() == 1
        assert attribute_assignment.attribute == size_attribute
        assert attribute_assignment.values.count() == 1


def test_product_bulk_create_with_variants_and_attributes_by_external_reference(
    staff_api_client,
    product_type,
    category,
    size_attribute,
    description_json,
    permission_manage_products,
):
    # given
    description_json = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    product_name_2 = "test name 2"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    product_type.product_attributes.add(size_attribute)
    size_attr_id = graphene.Node.to_global_id("Attribute", size_attribute.id)
    attribute_external_ref = "size"
    size_attribute.external_reference = attribute_external_ref
    size_attribute.save(update_fields=["external_reference"])

    attribute_value = size_attribute.values.first()
    value_external_ref = "size-value-external-ref"
    attribute_value.external_reference = value_external_ref
    attribute_value.save(update_fields=["external_reference"])

    sku_1 = str(uuid4())[:12]
    variant_1_name = "new-variant-1-name"

    sku_2 = str(uuid4())[:12]
    variant_2_name = "new-variant-2-name"

    sku_3 = str(uuid4())[:12]
    variant_3_name = "new-variant-3-name"

    variants_prod_1 = [
        {
            "sku": sku_1,
            "weight": 2.5,
            "trackInventory": True,
            "name": variant_1_name,
            "attributes": [
                {
                    "id": size_attr_id,
                    "dropdown": {
                        "externalReference": value_external_ref,
                        "value": attribute_value.name,
                    },
                }
            ],
        },
        {
            "sku": sku_2,
            "weight": 2.5,
            "trackInventory": True,
            "name": variant_2_name,
            "attributes": [
                {
                    "externalReference": attribute_external_ref,
                    "dropdown": {
                        "externalReference": value_external_ref,
                        "value": attribute_value.name,
                    },
                }
            ],
        },
    ]

    variants_prod_2 = [
        {
            "sku": sku_3,
            "weight": 2.5,
            "trackInventory": True,
            "name": variant_3_name,
            "attributes": [
                {
                    "id": size_attr_id,
                    "dropdown": {
                        "externalReference": value_external_ref,
                        "value": attribute_value.name,
                    },
                }
            ],
        }
    ]

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "variants": variants_prod_1,
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_2,
            "slug": f"{base_product_slug}-2",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "variants": variants_prod_2,
        },
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    products = Product.objects.all()
    product_1_variants = products[0].variants.all()
    product_2_variants = products[1].variants.all()

    assert not data["results"][0]["errors"]
    assert not data["results"][1]["errors"]
    assert data["count"] == 2
    assert data["results"][0]["product"]["variants"]
    assert data["results"][1]["product"]["variants"]
    assert len(products) == 2
    assert len(product_1_variants) == 2
    assert len(product_2_variants) == 1

    for variant in product_1_variants:
        assert variant.name in [variant_1_name, variant_2_name]
        assert variant.sku in [sku_1, sku_2]
        attribute_assignment = variant.attributes.first()
        assert variant.attributes.count() == 1
        assert attribute_assignment.attribute == size_attribute
        assert attribute_assignment.values.count() == 1

    for variant in product_2_variants:
        assert variant.name == variant_3_name
        assert variant.sku == sku_3
        attribute_assignment = variant.attributes.first()
        assert variant.attributes.count() == 1
        assert attribute_assignment.attribute == size_attribute
        assert attribute_assignment.values.count() == 1


def test_product_bulk_create_with_variants_with_duplicated_sku(
    staff_api_client,
    product_type,
    category,
    size_attribute,
    description_json,
    permission_manage_products,
):
    # given
    description_json = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    product_name_2 = "test name 2"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    product_type.product_attributes.add(size_attribute)
    size_attr_id = graphene.Node.to_global_id("Attribute", size_attribute.id)
    non_existent_attr_value = "The cake is a lie"

    sku = str(uuid4())[:12]
    variant_1_name = "new-variant-1-name"
    variant_2_name = "new-variant-2-name"

    variants_prod_1 = [
        {
            "sku": sku,
            "weight": 2.5,
            "trackInventory": True,
            "name": variant_1_name,
            "attributes": [{"id": size_attr_id, "values": [non_existent_attr_value]}],
        }
    ]
    variants_prod_2 = [
        {
            "sku": sku,
            "weight": 2.5,
            "trackInventory": True,
            "name": variant_2_name,
            "attributes": [{"id": size_attr_id, "values": [non_existent_attr_value]}],
        }
    ]

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "variants": variants_prod_1,
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_2,
            "slug": f"{base_product_slug}-2",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "variants": variants_prod_2,
        },
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    prod_1_errors = data["results"][0]["errors"]
    prod_2_errors = data["results"][1]["errors"]
    assert prod_1_errors
    assert prod_2_errors
    assert data["count"] == 0
    assert prod_1_errors[0]["path"] == "variants.0.sku"
    assert prod_2_errors[0]["path"] == "variants.0.sku"
    assert prod_1_errors[0]["code"] == ProductBulkCreateErrorCode.UNIQUE.name
    assert prod_2_errors[0]["code"] == ProductBulkCreateErrorCode.UNIQUE.name


@patch(
    "saleor.graphql.product.bulk_mutations.product_bulk_create.get_webhooks_for_event"
)
@patch("saleor.plugins.manager.PluginsManager.product_variant_created")
@patch("saleor.plugins.manager.PluginsManager.product_created")
def test_product_bulk_create_with_variants_send_product_variant_created_event(
    product_created_webhook_mock,
    variant_created_webhook_mock,
    mocked_get_webhooks_for_event,
    staff_api_client,
    product_type,
    category,
    size_attribute,
    description_json,
    permission_manage_products,
    gift_card_expiry_date,
    any_webhook,
    settings,
):
    # given
    mocked_get_webhooks_for_event.return_value = [any_webhook]
    settings.PLUGINS = ["saleor.plugins.webhook.plugin.WebhookPlugin"]

    description_json = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    product_name_2 = "test name 2"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    product_type.product_attributes.add(size_attribute)
    size_attr_id = graphene.Node.to_global_id("Attribute", size_attribute.id)
    non_existent_attr_value = "The cake is a lie"

    sku_1 = str(uuid4())[:12]
    variant_1_name = "new-variant-1-name"

    sku_2 = str(uuid4())[:12]
    variant_2_name = "new-variant-2-name"

    sku_3 = str(uuid4())[:12]
    variant_3_name = "new-variant-3-name"

    variants_prod_1 = [
        {
            "sku": sku_1,
            "weight": 2.5,
            "trackInventory": True,
            "name": variant_1_name,
            "attributes": [{"id": size_attr_id, "values": [non_existent_attr_value]}],
        },
        {
            "sku": sku_2,
            "weight": 2.5,
            "trackInventory": True,
            "name": variant_2_name,
            "attributes": [{"id": size_attr_id, "values": [non_existent_attr_value]}],
        },
    ]

    variants_prod_2 = [
        {
            "sku": sku_3,
            "weight": 2.5,
            "trackInventory": True,
            "name": variant_3_name,
            "attributes": [{"id": size_attr_id, "values": [non_existent_attr_value]}],
        }
    ]

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "variants": variants_prod_1,
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_2,
            "slug": f"{base_product_slug}-2",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "variants": variants_prod_2,
        },
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    assert not data["results"][0]["errors"]
    assert not data["results"][1]["errors"]
    assert data["count"] == 2
    assert product_created_webhook_mock.call_count == 2
    assert variant_created_webhook_mock.call_count == 3


def test_product_bulk_create_with_variants_and_stocks(
    staff_api_client,
    product_type,
    size_attribute,
    category,
    description_json,
    permission_manage_products,
    warehouse,
):
    # given
    description_json = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    product_name_2 = "test name 2"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    product_type.product_attributes.add(size_attribute)
    size_attr_id = graphene.Node.to_global_id("Attribute", size_attribute.id)
    non_existent_attr_value = "The cake is a lie"

    sku_1 = str(uuid4())[:12]
    variant_1_name = "new-variant-1-name"

    sku_2 = str(uuid4())[:12]
    variant_2_name = "new-variant-2-name"

    quantity = 20
    stocks = [
        {
            "warehouse": graphene.Node.to_global_id("Warehouse", warehouse.pk),
            "quantity": quantity,
        }
    ]

    variants_prod_1 = [
        {
            "sku": sku_1,
            "weight": 2.5,
            "trackInventory": True,
            "name": variant_1_name,
            "stocks": stocks,
            "attributes": [{"id": size_attr_id, "values": [non_existent_attr_value]}],
        }
    ]

    variants_prod_2 = [
        {
            "sku": sku_2,
            "weight": 2.5,
            "trackInventory": True,
            "name": variant_2_name,
            "stocks": stocks,
            "attributes": [{"id": size_attr_id, "values": [non_existent_attr_value]}],
        }
    ]

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "variants": variants_prod_1,
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_2,
            "slug": f"{base_product_slug}-2",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "variants": variants_prod_2,
        },
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    products = Product.objects.all()
    product_1_variant = products[0].variants.last()
    product_2_variant = products[1].variants.last()

    variant_1_data = data["results"][0]["product"]["variants"][0]
    variant_2_data = data["results"][1]["product"]["variants"][0]

    assert not data["results"][0]["errors"]
    assert not data["results"][1]["errors"]
    assert data["count"] == 2
    assert variant_1_data["stocks"][0]["quantity"] == quantity
    assert variant_1_data["stocks"][0]["warehouse"]["slug"] == warehouse.slug
    assert variant_2_data["stocks"][0]["quantity"] == quantity
    assert variant_2_data["stocks"][0]["warehouse"]["slug"] == warehouse.slug
    assert len(products) == 2
    assert product_1_variant.stocks.count() == 1
    assert product_2_variant.stocks.count() == 1


def test_product_bulk_create_with_variants_and_invalid_stock(
    staff_api_client,
    product_type,
    size_attribute,
    category,
    description_json,
    permission_manage_products,
    warehouse,
):
    # given
    description_json = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name = "test name 1"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    product_type.product_attributes.add(size_attribute)
    size_attr_id = graphene.Node.to_global_id("Attribute", size_attribute.id)
    non_existent_attr_value = "The cake is a lie"

    sku_1 = str(uuid4())[:12]
    variant_1_name = "new-variant-1-name"

    sku_2 = str(uuid4())[:12]
    variant_2_name = "new-variant-2-name"

    quantity = 20
    stocks = [
        {
            "warehouse": graphene.Node.to_global_id("Warehouse", warehouse.pk),
            "quantity": quantity,
        }
    ]

    variants_prod_1 = [
        {
            "sku": sku_1,
            "weight": 2.5,
            "trackInventory": True,
            "name": variant_1_name,
            "stocks": stocks,
            "attributes": [{"id": size_attr_id, "values": [non_existent_attr_value]}],
        },
        {
            "sku": sku_2,
            "weight": 2.5,
            "trackInventory": True,
            "name": variant_2_name,
            "stocks": [
                {
                    "warehouse": "invalidId",
                    "quantity": quantity,
                }
            ],
            "attributes": [{"id": size_attr_id, "values": [non_existent_attr_value]}],
        },
    ]

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name,
            "slug": f"{base_product_slug}-1",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "variants": variants_prod_1,
        }
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    assert not data["results"][0]["product"]
    errors = data["results"][0]["errors"]
    assert errors
    assert errors[0]["path"] == "variants.1.stocks.0.warehouse"
    assert errors[0]["code"] == ProductBulkCreateErrorCode.NOT_FOUND.name
    assert data["count"] == 0


@patch(
    "saleor.graphql.product.bulk_mutations.product_bulk_create.get_webhooks_for_event"
)
@patch("saleor.plugins.manager.PluginsManager.product_created")
@patch("saleor.plugins.manager.PluginsManager.product_variant_created")
def test_product_bulk_create_with_variants_and_channel_listings(
    product_variant_created_mock,
    product_created_mock,
    mocked_get_webhooks_for_event,
    staff_api_client,
    product_type,
    category,
    size_attribute,
    description_json,
    permission_manage_products,
    channel_USD,
    any_webhook,
    settings,
):
    # given
    mocked_get_webhooks_for_event.return_value = [any_webhook]
    settings.PLUGINS = ["saleor.plugins.webhook.plugin.WebhookPlugin"]
    # given
    description_json = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    product_name_2 = "test name 2"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    product_type.product_attributes.add(size_attribute)
    size_attr_id = graphene.Node.to_global_id("Attribute", size_attribute.id)
    non_existent_attr_value = "The cake is a lie"

    sku_1 = str(uuid4())[:12]
    variant_1_name = "new-variant-1-name"

    sku_2 = str(uuid4())[:12]
    variant_2_name = "new-variant-2-name"

    channel_id = graphene.Node.to_global_id("Channel", channel_USD.id)
    publication_at = datetime.datetime.now(tz=datetime.UTC)

    product_channel_listings = [
        {
            "channelId": channel_id,
            "isPublished": True,
            "visibleInListings": True,
            "isAvailableForPurchase": True,
            "publishedAt": publication_at,
        }
    ]

    price = 10.0
    cost_price = 11.0
    variant_channel_listings = [
        {
            "price": price,
            "costPrice": cost_price,
            "channelId": channel_id,
        }
    ]

    variants_prod_1 = [
        {
            "sku": sku_1,
            "weight": 2.5,
            "trackInventory": True,
            "name": variant_1_name,
            "attributes": [{"id": size_attr_id, "values": [non_existent_attr_value]}],
            "channelListings": variant_channel_listings,
        },
    ]

    variants_prod_2 = [
        {
            "sku": sku_2,
            "weight": 2.5,
            "trackInventory": True,
            "name": variant_2_name,
            "attributes": [{"id": size_attr_id, "values": [non_existent_attr_value]}],
            "channelListings": variant_channel_listings,
        }
    ]

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "channelListings": product_channel_listings,
            "variants": variants_prod_1,
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_2,
            "slug": f"{base_product_slug}-2",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "channelListings": product_channel_listings,
            "variants": variants_prod_2,
        },
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    products = Product.objects.all()
    product_1_variant = products[0].variants.last()
    product_2_variant = products[1].variants.last()

    assert not data["results"][0]["errors"]
    assert not data["results"][1]["errors"]
    assert data["count"] == 2
    assert data["results"][0]["product"]["variants"]
    assert data["results"][1]["product"]["variants"]
    assert len(products) == 2

    assert product_1_variant.channel_listings.last().channel_id == channel_USD.id
    assert product_2_variant.channel_listings.last().channel_id == channel_USD.id

    assert product_variant_created_mock.called
    assert product_created_mock.called


def test_product_bulk_create_with_variants_and_channel_listings_with_wrong_price(
    staff_api_client,
    product_type,
    category,
    size_attribute,
    description_json,
    permission_manage_products,
    channel_USD,
):
    # given
    description_json = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)

    product_name_1 = "test name 1"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    product_type.product_attributes.add(size_attribute)
    size_attr_id = graphene.Node.to_global_id("Attribute", size_attribute.id)
    non_existent_attr_value = "The cake is a lie"

    sku_1 = str(uuid4())[:12]
    variant_1_name = "new-variant-1-name"

    channel_id = graphene.Node.to_global_id("Channel", channel_USD.id)
    publication_at = datetime.datetime.now(tz=datetime.UTC)

    product_channel_listings = [
        {
            "channelId": channel_id,
            "isPublished": True,
            "visibleInListings": True,
            "isAvailableForPurchase": True,
            "publishedAt": publication_at,
        }
    ]

    price = 10.000001
    cost_price = 11.0000001

    variant_channel_listings = [
        {
            "price": price,
            "costPrice": cost_price,
            "channelId": channel_id,
        }
    ]

    variants_prod_1 = [
        {
            "sku": sku_1,
            "weight": 2.5,
            "trackInventory": True,
            "name": variant_1_name,
            "attributes": [{"id": size_attr_id, "values": [non_existent_attr_value]}],
            "channelListings": variant_channel_listings,
        },
    ]

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "channelListings": product_channel_listings,
            "variants": variants_prod_1,
        }
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    assert data["count"] == 0
    assert not data["results"][0]["product"]
    errors = data["results"][0]["errors"]
    assert len(errors) == 2
    assert errors[0]["path"] == "variants.0.channelListings.0.price"
    assert errors[0]["code"] == ProductBulkCreateErrorCode.INVALID_PRICE.name
    assert errors[0]["channels"] == [channel_id]
    assert errors[1]["path"] == "variants.0.channelListings.0.costPrice"
    assert errors[1]["code"] == ProductBulkCreateErrorCode.INVALID_PRICE.name
    assert errors[1]["channels"] == [channel_id]


def test_product_bulk_create_with_variant_publication_window(
    staff_api_client,
    product_type,
    category,
    size_attribute,
    permission_manage_products,
    channel_USD,
):
    # given
    channel_id = graphene.Node.to_global_id("Channel", channel_USD.pk)
    now = datetime.datetime.now(tz=datetime.UTC)
    published_at = now + datetime.timedelta(days=1)
    unpublished_at = now + datetime.timedelta(days=7)
    sku = str(uuid4())[:12]
    products = [
        {
            "productType": graphene.Node.to_global_id("ProductType", product_type.pk),
            "category": graphene.Node.to_global_id("Category", category.pk),
            "name": "Product with a publication window",
            "channelListings": [{"channelId": channel_id, "isPublished": True}],
            "variants": [
                {
                    "sku": sku,
                    "attributes": [
                        {
                            "id": graphene.Node.to_global_id(
                                "Attribute", size_attribute.pk
                            ),
                            "values": ["Publication"],
                        }
                    ],
                    "channelListings": [
                        {
                            "price": 10.0,
                            "channelId": channel_id,
                            "publishedAt": published_at.isoformat(),
                            "unpublishedAt": unpublished_at.isoformat(),
                        }
                    ],
                }
            ],
        }
    ]
    staff_api_client.user.user_permissions.add(permission_manage_products)

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]
    assert data["results"][0]["errors"] == []
    assert data["count"] == 1
    listing = ProductVariantChannelListing.objects.get(
        variant__sku=sku, channel=channel_USD
    )
    assert listing.published_at == published_at
    assert listing.unpublished_at == unpublished_at


def test_product_bulk_create_with_invalid_variant_publication_window(
    staff_api_client,
    product_type,
    category,
    size_attribute,
    permission_manage_products,
    channel_USD,
):
    # given
    channel_id = graphene.Node.to_global_id("Channel", channel_USD.pk)
    now = datetime.datetime.now(tz=datetime.UTC)
    products = [
        {
            "productType": graphene.Node.to_global_id("ProductType", product_type.pk),
            "category": graphene.Node.to_global_id("Category", category.pk),
            "name": "Product with an invalid publication window",
            "channelListings": [{"channelId": channel_id, "isPublished": True}],
            "variants": [
                {
                    "sku": str(uuid4())[:12],
                    "attributes": [
                        {
                            "id": graphene.Node.to_global_id(
                                "Attribute", size_attribute.pk
                            ),
                            "values": ["Publication"],
                        }
                    ],
                    "channelListings": [
                        {
                            "price": 10.0,
                            "channelId": channel_id,
                            "publishedAt": (
                                now + datetime.timedelta(days=2)
                            ).isoformat(),
                            "unpublishedAt": (
                                now + datetime.timedelta(days=1)
                            ).isoformat(),
                        }
                    ],
                }
            ],
        }
    ]
    staff_api_client.user.user_permissions.add(permission_manage_products)

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]
    assert data["count"] == 0
    assert data["results"][0]["product"] is None
    errors = data["results"][0]["errors"]
    assert len(errors) == 1
    assert errors[0]["path"] == "variants.0.channelListings.0.unpublishedAt"
    assert errors[0]["code"] == ProductBulkCreateErrorCode.INVALID.name
    assert errors[0]["message"] == (
        "The unpublishedAt date must be later than publishedAt."
    )
    assert errors[0]["channels"] == [channel_id]
    assert Product.objects.exists() is False


def test_product_bulk_create_with_collections_and_invalid_product_data(
    staff_api_client,
    product_type,
    collection,
    category,
    description_json,
    permission_manage_products,
):
    # given
    description_json_string = json.dumps(description_json)
    invalid_product_type_id = graphene.Node.to_global_id("ProductType", -999)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    collection_id = graphene.Node.to_global_id("Collection", collection.pk)
    product_name_1 = "test name 1"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    products = [
        {
            "productType": invalid_product_type_id,
            "category": category_id,
            "name": product_name_1,
            "description": description_json_string,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "collections": [collection_id],
            "weight": 2,
        }
    ]

    # when
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION,
        {"products": products, "errorPolicy": ErrorPolicyEnum.REJECT_FAILED_ROWS.name},
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    assert data["count"] == 0
    assert data["results"][0]["errors"]
    error = data["results"][0]["errors"][0]
    assert error["code"] == ProductBulkCreateErrorCode.NOT_FOUND.name
    assert error["path"] == "productType"


def test_product_bulk_create_with_media_incorrect_alt(
    staff_api_client,
    product_type,
    category,
    description_json,
    permission_manage_products,
    media_root,
):
    # given
    description_json_string = json.dumps(description_json)
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    category_id = graphene.Node.to_global_id("Category", category.pk)
    alt_over_250 = """
    Lorem ipsum dolor sit amet, consectetuer adipiscing elit.
    Aenean commodo ligula eget dolor. Aenean massa. Cym sociis natoque penatibus et
    magnis dis parturient montes, nascetur ridiculus mus. Donec quam felis, ultricies
    nec, pellentesque eu, pretium quis, sem.
    """

    product_name_1 = "test name 1"
    product_name_2 = "test name 2"
    base_product_slug = "product-test-slug"
    product_charge_taxes = True
    product_tax_rate = "STANDARD"

    image_file_1, image_name_1 = create_image(image_name="prod1")
    image_file_2, image_name_2 = create_image(image_name="prod2")
    media_1 = {
        "alt": alt_over_250,
        "image": image_name_1,
    }
    media_2 = {
        "alt": alt_over_250,
        "image": image_name_2,
    }

    products = [
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_1,
            "slug": f"{base_product_slug}-1",
            "description": description_json_string,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "weight": 2,
            "media": [media_1, media_2],
        },
        {
            "productType": product_type_id,
            "category": category_id,
            "name": product_name_2,
            "slug": f"{base_product_slug}-2",
            "description": description_json_string,
            "chargeTaxes": product_charge_taxes,
            "taxCode": product_tax_rate,
            "media": [media_1],
        },
    ]

    files = [image_file_1, image_file_2]

    map_dict = {
        0: ["variables.products.0.media.0.image"],
        1: ["variables.products.0.media.1.image"],
        2: ["variables.products.1.media.0.image"],
    }

    # when
    body = get_multipart_request_body_with_multiple_files(
        PRODUCT_BULK_CREATE_MUTATION, {"products": products}, files, map_dict
    )

    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_multipart(body)

    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    error_1 = data["results"][0]["errors"]
    assert error_1
    assert len(error_1) == 2
    for index, error in enumerate(error_1):
        assert error["code"] == ProductBulkCreateErrorCode.INVALID.name
        assert error["path"] == f"media.{index}.alt"
    error_2 = data["results"][1]["errors"]
    assert error_2[0]["code"] == ProductBulkCreateErrorCode.INVALID.name
    assert error_2[0]["path"] == "media.0.alt"
    assert len(error_2) == 1
    assert data["count"] == 0


def test_product_bulk_create_with_media_when_alt_is_null(
    staff_api_client,
    product_type,
    category,
    permission_manage_products,
    media_root,
):
    # given
    image_file, image_name = create_image()
    variables = [
        {
            "productType": graphene.Node.to_global_id("ProductType", product_type.pk),
            "category": graphene.Node.to_global_id("Category", category.pk),
            "name": "test name 1",
            "media": [
                {
                    "alt": None,
                    "image": image_name,
                }
            ],
        },
    ]

    # when
    body = get_multipart_request_body_with_multiple_files(
        PRODUCT_BULK_CREATE_MUTATION,
        {"products": variables},
        [image_file],
        {0: ["variables.products.0.media.0.image"]},
    )
    staff_api_client.user.user_permissions.add(permission_manage_products)
    response = staff_api_client.post_multipart(body)
    content = get_graphql_content(response)["data"]["productBulkCreate"]

    # then
    assert not content["results"][0]["errors"]
    assert content["results"][0]["product"]["media"][0]["alt"] == ""


@patch("saleor.graphql.product.utils.HTTPClient")
def test_product_bulk_create_with_media_url_when_alt_is_null(
    mock_HTTPClient,
    staff_api_client,
    product_type,
    category,
    permission_manage_products,
    media_root,
):
    # given
    image_file, _ = create_image()
    mock_response = Mock()
    mock_response.headers.get.return_value = image_file.content_type
    mock_response.content = image_file.read()
    mock_HTTPClient.send_request.return_value.__enter__.return_value = mock_response
    variables = [
        {
            "productType": graphene.Node.to_global_id("ProductType", product_type.pk),
            "category": graphene.Node.to_global_id("Category", category.pk),
            "name": "test name 1",
            "media": [
                {
                    "alt": None,
                    "mediaUrl": "https://saleor.io/image-path",
                }
            ],
        },
    ]

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION,
        variables={"products": variables},
        permissions=[permission_manage_products],
    )
    content = get_graphql_content(response)["data"]["productBulkCreate"]

    # then
    assert not content["results"][0]["errors"]
    assert content["results"][0]["product"]["media"][0]["alt"] == ""


@pytest.mark.parametrize(
    "exception",
    [
        RequestException("Connection refused"),
        InvalidIPAddress("10.0.0.1"),
        InvalidSchema("No adapters found for url"),
    ],
)
@patch("saleor.graphql.product.utils.HTTPClient")
def test_product_bulk_create_with_media_url_request_exception(
    mock_HTTPClient,
    exception,
    staff_api_client,
    product_type,
    permission_manage_products,
):
    # given
    mock_HTTPClient.send_request.side_effect = exception
    products = [
        {
            "productType": graphene.Node.to_global_id("ProductType", product_type.pk),
            "name": "test name 1",
            "media": [
                {
                    "alt": "some media",
                    "mediaUrl": "https://www.example.com/image.jpg",
                }
            ],
        },
    ]

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_MUTATION,
        {"products": products},
        permissions=[permission_manage_products],
    )
    content = get_graphql_content(response)
    data = content["data"]["productBulkCreate"]

    # then
    assert data["count"] == 0
    assert len(data["results"][0]["errors"]) == 1
    error = data["results"][0]["errors"][0]
    assert error["code"] == ProductBulkCreateErrorCode.INVALID.name
    assert error["path"] == "media.0.mediaUrl"
    assert error["message"] == "Failed to fetch media from URL."


PRODUCT_BULK_CREATE_WITH_REFERENCES_MUTATION = """
    mutation ProductBulkCreate(
        $products: [ProductBulkCreateInput!]!, $errorPolicy: ErrorPolicyEnum
    ) {
        productBulkCreate(products: $products, errorPolicy: $errorPolicy) {
            count
            results {
                errors {
                    path
                    code
                    message
                }
                product {
                    name
                    category {
                        id
                    }
                    collections {
                        id
                    }
                }
            }
        }
    }
"""


def test_with_category_and_collection_external_references(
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
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    first_collections = collection_list[:2]
    second_collections = collection_list[1:]
    products = [
        {
            "productType": product_type_id,
            "name": "First product",
            "categoryExternalReference": category.external_reference,
            "collectionExternalReferences": [
                collection.external_reference for collection in first_collections
            ],
        },
        {
            "productType": product_type_id,
            "name": "Second product",
            "categoryExternalReference": category.external_reference,
            "collectionExternalReferences": [
                collection.external_reference for collection in second_collections
            ],
        },
    ]

    # when
    with CaptureQueriesContext(connection) as queries:
        response = staff_api_client.post_graphql(
            PRODUCT_BULK_CREATE_WITH_REFERENCES_MUTATION,
            {"products": products},
            permissions=[permission_manage_products],
        )

    # then
    data = get_graphql_content(response)["data"]["productBulkCreate"]
    assert data["count"] == len(products)
    assert [result["errors"] for result in data["results"]] == [[], []]
    first_product = Product.objects.get(name="First product")
    second_product = Product.objects.get(name="Second product")
    assert first_product.category_id == category.pk
    assert second_product.category_id == category.pk
    assert set(first_product.collections.all()) == set(first_collections)
    assert set(second_product.collections.all()) == set(second_collections)
    reference_lookups = [
        query["sql"]
        for query in queries.captured_queries
        if '"external_reference" IN' in query["sql"]
    ]
    assert len(reference_lookups) == 2


def test_with_invalid_external_references_rejects_failed_rows(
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
    product_type_id = graphene.Node.to_global_id("ProductType", product_type.pk)
    products = [
        {
            "productType": product_type_id,
            "name": "Valid product",
            "categoryExternalReference": category.external_reference,
            "collectionExternalReferences": [collection.external_reference],
        },
        {
            "productType": product_type_id,
            "name": "Missing references",
            "categoryExternalReference": "missing-category",
            "collectionExternalReferences": ["missing-collection"],
        },
        {
            "productType": product_type_id,
            "name": "Combined references",
            "category": graphene.Node.to_global_id("Category", category.pk),
            "categoryExternalReference": category.external_reference,
        },
    ]

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_BULK_CREATE_WITH_REFERENCES_MUTATION,
        {
            "products": products,
            "errorPolicy": ErrorPolicyEnum.REJECT_FAILED_ROWS.name,
        },
        permissions=[permission_manage_products],
    )

    # then
    data = get_graphql_content(response)["data"]["productBulkCreate"]
    assert data["count"] == 1
    valid_result, missing_result, combined_result = data["results"]
    assert valid_result["errors"] == []
    assert valid_result["product"]["name"] == "Valid product"
    assert missing_result["product"] is None
    assert missing_result["errors"] == [
        {
            "path": "categoryExternalReference",
            "code": ProductBulkCreateErrorCode.NOT_FOUND.name,
            "message": "Couldn't resolve to a node: missing-category",
        },
        {
            "path": "collectionExternalReferences",
            "code": ProductBulkCreateErrorCode.NOT_FOUND.name,
            "message": "Couldn't resolve to a node: missing-collection",
        },
    ]
    assert combined_result["product"] is None
    assert combined_result["errors"] == [
        {
            "path": "categoryExternalReference",
            "code": ProductBulkCreateErrorCode.INVALID.name,
            "message": (
                "Argument 'category' cannot be combined with "
                "'categoryExternalReference'"
            ),
        }
    ]
    assert (
        Product.objects.filter(
            name__in=["Missing references", "Combined references"]
        ).exists()
        is False
    )
