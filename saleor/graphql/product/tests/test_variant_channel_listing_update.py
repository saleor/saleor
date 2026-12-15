import datetime
from unittest.mock import patch

import graphene
import pytest

from ....product.error_codes import ProductErrorCode
from ....product.models import ProductChannelListing
from ...tests.utils import (
    assert_negative_positive_decimal_value,
    assert_no_permission,
    get_graphql_content,
    get_graphql_content_from_response,
)

PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_MUTATION = """
mutation UpdateProductVariantChannelListing(
    $id: ID,
    $sku: String,
    $input: [ProductVariantChannelListingAddInput!]!
) {
    productVariantChannelListingUpdate(id: $id, sku: $sku, input: $input) {
        errors {
            field
            message
            code
            channels
        }
        variant {
            id
            channelListings {
                channel {
                    id
                    slug
                    currencyCode
                }
                price {
                    amount
                    currency
                }
                priorPrice {
                    amount
                    currency
                }
                costPrice {
                    amount
                    currency
                }
                margin
                preorderThreshold {
                    quantity
                }
            }
        }
    }
}
"""


def test_variant_channel_listing_update_duplicated_channel(
    staff_api_client, product, permission_manage_products, channel_USD
):
    # given
    variant = product.variants.get()
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.id)
    channel_id = graphene.Node.to_global_id("Channel", channel_USD.id)
    variables = {
        "id": variant_id,
        "input": [
            {"channelId": channel_id, "price": 1},
            {"channelId": channel_id, "price": 2},
        ],
    }

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_MUTATION,
        variables=variables,
        permissions=(permission_manage_products,),
    )
    content = get_graphql_content(response)

    # then
    errors = content["data"]["productVariantChannelListingUpdate"]["errors"]
    assert len(errors) == 1
    assert errors[0]["field"] == "channelId"
    assert errors[0]["code"] == ProductErrorCode.DUPLICATED_INPUT_ITEM.name
    assert errors[0]["channels"] == [channel_id]


def test_variant_channel_listing_update_with_empty_input(
    staff_api_client, product, permission_manage_products
):
    # given
    variant = product.variants.get()
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.id)
    variables = {
        "id": variant_id,
        "input": [],
    }

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_MUTATION,
        variables=variables,
        permissions=(permission_manage_products,),
    )
    content = get_graphql_content(response)

    # then
    errors = content["data"]["productVariantChannelListingUpdate"]["errors"]
    assert not errors


def test_variant_channel_listing_update_not_assigned_channel(
    staff_api_client, product, permission_manage_products, channel_PLN
):
    # given
    variant = product.variants.get()
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.id)
    channel_id = graphene.Node.to_global_id("Channel", channel_PLN.id)
    variables = {
        "id": variant_id,
        "input": [{"channelId": channel_id, "price": 1}],
    }

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_MUTATION,
        variables=variables,
        permissions=(permission_manage_products,),
    )
    content = get_graphql_content(response)

    # then
    errors = content["data"]["productVariantChannelListingUpdate"]["errors"]
    assert len(errors) == 1
    assert errors[0]["field"] == "input"
    assert errors[0]["code"] == ProductErrorCode.PRODUCT_NOT_ASSIGNED_TO_CHANNEL.name
    assert errors[0]["channels"] == [channel_id]


def test_variant_channel_listing_update_negative_price(
    staff_api_client, product, permission_manage_products, channel_USD
):
    # given
    staff_api_client.user.user_permissions.add(permission_manage_products)
    variant = product.variants.get()
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.id)
    channel_id = graphene.Node.to_global_id("Channel", channel_USD.id)
    variables = {
        "id": variant_id,
        "input": [{"channelId": channel_id, "price": -1}],
    }

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_MUTATION, variables=variables
    )

    # then
    assert_negative_positive_decimal_value(response)


def test_variant_channel_listing_update_with_too_many_decimal_places_in_price(
    staff_api_client, product, permission_manage_products, channel_USD
):
    # given
    variant = product.variants.get()
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.id)
    channel_id = graphene.Node.to_global_id("Channel", channel_USD.id)
    variables = {
        "id": variant_id,
        "input": [{"channelId": channel_id, "price": 1.1234}],
    }

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_MUTATION,
        variables=variables,
        permissions=(permission_manage_products,),
    )
    content = get_graphql_content(response)

    # then
    error = content["data"]["productVariantChannelListingUpdate"]["errors"][0]
    assert error["field"] == "price"
    assert error["code"] == ProductErrorCode.INVALID.name


def test_variant_channel_listing_update_as_staff_user(
    staff_api_client,
    product,
    permission_manage_products,
    channel_USD,
    channel_PLN,
):
    # given
    product_pln_channel_listing = ProductChannelListing.objects.create(
        product=product,
        channel=channel_PLN,
        is_published=True,
    )
    variant = product.variants.get()
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.id)
    channel_usd_id = graphene.Node.to_global_id("Channel", channel_USD.id)
    channel_pln_id = graphene.Node.to_global_id("Channel", channel_PLN.id)
    price = 1
    second_price = 20
    variables = {
        "id": variant_id,
        "input": [
            {"channelId": channel_usd_id, "price": price, "costPrice": price},
            {
                "channelId": channel_pln_id,
                "price": second_price,
                "costPrice": second_price,
            },
        ],
    }

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_MUTATION,
        variables=variables,
        permissions=(permission_manage_products,),
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["productVariantChannelListingUpdate"]
    variant_data = data["variant"]
    assert not data["errors"]
    assert variant_data["id"] == variant_id
    channel_usd_data = next(
        channel_data
        for channel_data in variant_data["channelListings"]
        if channel_data["channel"]["id"] == channel_usd_id
    )
    channel_pln_data = next(
        channel_data
        for channel_data in variant_data["channelListings"]
        if channel_data["channel"]["id"] == channel_pln_id
    )
    assert channel_usd_data["price"]["currency"] == "USD"
    assert channel_usd_data["price"]["amount"] == price
    assert channel_usd_data["costPrice"]["amount"] == price
    assert channel_usd_data["channel"]["slug"] == channel_USD.slug
    assert channel_pln_data["price"]["currency"] == "PLN"
    assert channel_pln_data["price"]["amount"] == second_price
    assert channel_pln_data["costPrice"]["amount"] == second_price
    assert channel_pln_data["channel"]["slug"] == channel_PLN.slug
    usd_channel_listing = variant.channel_listings.get(channel=channel_USD)
    pln_channel_listing = variant.channel_listings.get(channel=channel_PLN)
    assert usd_channel_listing.discounted_price_amount == price
    assert pln_channel_listing.discounted_price_amount == second_price
    product_pln_channel_listing.refresh_from_db()
    assert product_pln_channel_listing.discounted_price_dirty


def test_variant_channel_listing_update_by_sku(
    staff_api_client, product, permission_manage_products, channel_USD, channel_PLN
):
    # given
    ProductChannelListing.objects.create(
        product=product,
        channel=channel_PLN,
        is_published=True,
    )
    variant = product.variants.get()
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.id)
    channel_usd_id = graphene.Node.to_global_id("Channel", channel_USD.id)
    channel_pln_id = graphene.Node.to_global_id("Channel", channel_PLN.id)
    price = 1
    second_price = 20
    variables = {
        "sku": variant.sku,
        "input": [
            {"channelId": channel_usd_id, "price": price, "costPrice": price},
            {
                "channelId": channel_pln_id,
                "price": second_price,
                "costPrice": second_price,
            },
        ],
    }

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_MUTATION,
        variables=variables,
        permissions=(permission_manage_products,),
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["productVariantChannelListingUpdate"]
    variant_data = data["variant"]
    assert not data["errors"]
    assert variant_data["id"] == variant_id
    channel_usd_data = next(
        channel_data
        for channel_data in variant_data["channelListings"]
        if channel_data["channel"]["id"] == channel_usd_id
    )
    channel_pln_data = next(
        channel_data
        for channel_data in variant_data["channelListings"]
        if channel_data["channel"]["id"] == channel_pln_id
    )
    assert channel_usd_data["price"]["currency"] == "USD"
    assert channel_usd_data["price"]["amount"] == price
    assert channel_usd_data["costPrice"]["amount"] == price
    assert channel_usd_data["channel"]["slug"] == channel_USD.slug
    assert channel_pln_data["price"]["currency"] == "PLN"
    assert channel_pln_data["price"]["amount"] == second_price
    assert channel_pln_data["costPrice"]["amount"] == second_price
    assert channel_pln_data["channel"]["slug"] == channel_PLN.slug


@patch("saleor.plugins.manager.PluginsManager.product_variant_updated")
def test_variant_channel_listing_update_trigger_webhook_product_variant_updated(
    mock_product_variant_updated,
    staff_api_client,
    product,
    permission_manage_products,
    channel_USD,
    channel_PLN,
):
    # given
    ProductChannelListing.objects.create(
        product=product,
        channel=channel_PLN,
        is_published=True,
    )
    variant = product.variants.get()
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.id)
    channel_usd_id = graphene.Node.to_global_id("Channel", channel_USD.id)
    channel_pln_id = graphene.Node.to_global_id("Channel", channel_PLN.id)
    price = 1
    second_price = 20
    variables = {
        "id": variant_id,
        "input": [
            {"channelId": channel_usd_id, "price": price, "costPrice": price},
            {
                "channelId": channel_pln_id,
                "price": second_price,
                "costPrice": second_price,
            },
        ],
    }

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_MUTATION,
        variables=variables,
        permissions=(permission_manage_products,),
    )
    get_graphql_content(response)

    # then
    mock_product_variant_updated.assert_called_once_with(product.variants.last())


def test_variant_channel_listing_update_as_app(
    app_api_client, product, permission_manage_products, channel_USD, channel_PLN
):
    # given
    ProductChannelListing.objects.create(
        product=product,
        channel=channel_PLN,
        is_published=True,
    )
    variant = product.variants.get()
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.id)
    channel_usd_id = graphene.Node.to_global_id("Channel", channel_USD.id)
    channel_pln_id = graphene.Node.to_global_id("Channel", channel_PLN.id)
    variables = {
        "id": variant_id,
        "input": [
            {"channelId": channel_usd_id, "price": 1},
            {"channelId": channel_pln_id, "price": 20},
        ],
    }

    # when
    response = app_api_client.post_graphql(
        PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_MUTATION,
        variables=variables,
        permissions=(permission_manage_products,),
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["productVariantChannelListingUpdate"]
    variant_data = data["variant"]
    assert not data["errors"]
    assert variant_data["id"] == variant_id
    channel_usd_data = next(
        channel_data
        for channel_data in variant_data["channelListings"]
        if channel_data["channel"]["id"] == channel_usd_id
    )
    channel_pln_data = next(
        channel_data
        for channel_data in variant_data["channelListings"]
        if channel_data["channel"]["id"] == channel_pln_id
    )
    assert channel_usd_data["price"]["currency"] == "USD"
    assert channel_usd_data["price"]["amount"] == 1
    assert channel_usd_data["channel"]["slug"] == channel_USD.slug
    assert channel_pln_data["price"]["currency"] == "PLN"
    assert channel_pln_data["price"]["amount"] == 20
    assert channel_pln_data["channel"]["slug"] == channel_PLN.slug


def test_variant_channel_listing_update_as_customer(
    user_api_client, product, channel_USD, channel_PLN
):
    # given
    ProductChannelListing.objects.create(
        product=product,
        channel=channel_PLN,
        is_published=True,
    )
    variant = product.variants.get()
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.id)
    channel_usd_id = graphene.Node.to_global_id("Channel", channel_USD.id)
    channel_pln_id = graphene.Node.to_global_id("Channel", channel_PLN.id)
    variables = {
        "id": variant_id,
        "input": [
            {"channelId": channel_usd_id, "price": 1},
            {"channelId": channel_pln_id, "price": 20},
        ],
    }

    # when
    response = user_api_client.post_graphql(
        PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_MUTATION,
        variables=variables,
    )

    # then
    assert_no_permission(response)


def test_variant_channel_listing_update_as_anonymous(
    api_client, product, channel_USD, channel_PLN
):
    # given
    ProductChannelListing.objects.create(
        product=product,
        channel=channel_PLN,
        is_published=True,
    )
    variant = product.variants.get()
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.id)
    channel_usd_id = graphene.Node.to_global_id("Channel", channel_USD.id)
    channel_pln_id = graphene.Node.to_global_id("Channel", channel_PLN.id)
    variables = {
        "id": variant_id,
        "input": [
            {"channelId": channel_usd_id, "price": 1},
            {"channelId": channel_pln_id, "price": 20},
        ],
    }

    # when
    response = api_client.post_graphql(
        PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_MUTATION,
        variables=variables,
    )

    # then
    assert_no_permission(response)


def test_product_variant_channel_listing_update_remove_cost_price(
    staff_api_client,
    product,
    permission_manage_products,
    channel_USD,
):
    # given
    query = PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_MUTATION
    variant = product.variants.get()
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.id)
    channel_id = graphene.Node.to_global_id("Channel", channel_USD.id)
    variables = {
        "id": variant_id,
        "input": [{"channelId": channel_id, "price": 1, "costPrice": None}],
    }

    # when
    response = staff_api_client.post_graphql(
        query, variables, permissions=[permission_manage_products]
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["productVariantChannelListingUpdate"]
    variant_data = data["variant"]
    assert not data["errors"]
    assert variant_data["id"] == variant_id
    assert variant_data["channelListings"][0]["price"]["currency"] == "USD"
    assert variant_data["channelListings"][0]["price"]["amount"] == 1
    assert not variant_data["channelListings"][0]["costPrice"]
    assert variant_data["channelListings"][0]["channel"]["slug"] == channel_USD.slug


def test_product_channel_listing_update_too_many_decimal_places_in_cost_price(
    app_api_client, product, permission_manage_products, channel_USD
):
    # given
    variant = product.variants.get()
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.id)
    channel_usd_id = graphene.Node.to_global_id("Channel", channel_USD.id)
    variables = {
        "id": variant_id,
        "input": [{"channelId": channel_usd_id, "costPrice": 1.03321, "price": 1}],
    }

    # when
    response = app_api_client.post_graphql(
        PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_MUTATION,
        variables=variables,
        permissions=(permission_manage_products,),
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["productVariantChannelListingUpdate"]
    assert data["errors"][0]["field"] == "costPrice"
    assert data["errors"][0]["code"] == ProductErrorCode.INVALID.name


def test_product_channel_listing_update_invalid_cost_price(
    staff_api_client, product, permission_manage_products, channel_USD
):
    # given
    staff_api_client.user.user_permissions.add(permission_manage_products)
    variant = product.variants.get()
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.id)
    channel_id = graphene.Node.to_global_id("Channel", channel_USD.id)
    variables = {
        "id": variant_id,
        "input": [{"channelId": channel_id, "costPrice": -1, "price": 1}],
    }

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_MUTATION, variables=variables
    )

    # then
    assert_negative_positive_decimal_value(response)


def test_variant_channel_listing_update_preorder(
    staff_api_client, product, permission_manage_products, channel_USD, channel_PLN
):
    # given
    ProductChannelListing.objects.create(
        product=product,
        channel=channel_PLN,
        is_published=True,
    )
    variant = product.variants.get()
    variant.is_preorder = True
    variant.save(update_fields=["is_preorder"])
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.id)
    channel_usd_id = graphene.Node.to_global_id("Channel", channel_USD.id)
    channel_pln_id = graphene.Node.to_global_id("Channel", channel_PLN.id)
    preorder_threshold_channel_usd = 10
    preorder_threshold_channel_pln = 20
    variables = {
        "id": variant_id,
        "input": [
            {
                "channelId": channel_usd_id,
                "price": 1,
                "preorderThreshold": preorder_threshold_channel_usd,
            },
            {
                "channelId": channel_pln_id,
                "price": 20,
                "preorderThreshold": preorder_threshold_channel_pln,
            },
        ],
    }

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_MUTATION,
        variables=variables,
        permissions=(permission_manage_products,),
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["productVariantChannelListingUpdate"]
    variant_data = data["variant"]
    assert not data["errors"]
    assert variant_data["id"] == variant_id
    channel_usd_data = next(
        channel_data
        for channel_data in variant_data["channelListings"]
        if channel_data["channel"]["id"] == channel_usd_id
    )
    channel_pln_data = next(
        channel_data
        for channel_data in variant_data["channelListings"]
        if channel_data["channel"]["id"] == channel_pln_id
    )
    assert channel_usd_data["channel"]["slug"] == channel_USD.slug
    assert (
        channel_usd_data["preorderThreshold"]["quantity"]
        == preorder_threshold_channel_usd
    )
    assert channel_pln_data["channel"]["slug"] == channel_PLN.slug
    assert (
        channel_pln_data["preorderThreshold"]["quantity"]
        == preorder_threshold_channel_pln
    )


@pytest.mark.parametrize("prior_price", [1.5, 0])
def test_variant_channel_listing_update_with_prior_price(
    staff_api_client, product, permission_manage_products, channel_USD, prior_price
):
    # given
    price = 1.0
    variant = product.variants.get()
    variant_id = graphene.Node.to_global_id("ProductVariant", variant.id)
    channel_usd_id = graphene.Node.to_global_id("Channel", channel_USD.id)
    variables = {
        "id": variant_id,
        "input": [
            {"channelId": channel_usd_id, "priorPrice": prior_price, "price": price}
        ],
    }

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_MUTATION,
        variables=variables,
        permissions=(permission_manage_products,),
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["productVariantChannelListingUpdate"]
    variant_data = data["variant"]
    assert not data["errors"]
    assert variant_data["id"] == variant_id
    assert variant_data["channelListings"][0]["priorPrice"]["currency"] == "USD"
    assert variant_data["channelListings"][0]["priorPrice"]["amount"] == prior_price


@pytest.mark.parametrize(
    ("_case", "initial_availability", "availability_input"),
    [
        ("omitted on an available listing", True, {}),
        ("omitted on an unavailable listing", False, {}),
        (
            "explicit null on an available listing",
            True,
            {"isAvailableForPurchase": None},
        ),
        (
            "explicit null on an unavailable listing",
            False,
            {"isAvailableForPurchase": None},
        ),
    ],
)
def test_variant_channel_listing_update_keeps_availability(
    _case,
    initial_availability,
    availability_input,
    staff_api_client,
    product,
    permission_manage_products,
    channel_USD,
):
    # given
    new_price = 33
    variant = product.variants.get()
    listing = variant.channel_listings.get(channel=channel_USD)
    listing.is_available_for_purchase = initial_availability
    listing.save(update_fields=("is_available_for_purchase",))

    variables = {
        "id": graphene.Node.to_global_id("ProductVariant", variant.pk),
        "input": [
            {
                "channelId": graphene.Node.to_global_id("Channel", channel_USD.pk),
                "price": new_price,
                **availability_input,
            }
        ],
    }

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_MUTATION,
        variables=variables,
        permissions=(permission_manage_products,),
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["productVariantChannelListingUpdate"]
    assert data["errors"] == []

    listing.refresh_from_db(fields=("is_available_for_purchase", "price_amount"))
    assert listing.is_available_for_purchase is initial_availability
    assert listing.price_amount == new_price


def test_variant_channel_listing_update_sets_availability(
    staff_api_client, product, permission_manage_products, channel_USD
):
    # given
    new_price = 44
    variant = product.variants.get()
    listing = variant.channel_listings.get(channel=channel_USD)
    assert listing.is_available_for_purchase is True

    variables = {
        "id": graphene.Node.to_global_id("ProductVariant", variant.pk),
        "input": [
            {
                "channelId": graphene.Node.to_global_id("Channel", channel_USD.pk),
                "price": new_price,
                "isAvailableForPurchase": False,
            }
        ],
    }

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_MUTATION,
        variables=variables,
        permissions=(permission_manage_products,),
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["productVariantChannelListingUpdate"]
    assert data["errors"] == []

    listing.refresh_from_db(fields=("is_available_for_purchase", "price_amount"))
    assert listing.is_available_for_purchase is False
    assert listing.price_amount == new_price


PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_BY_EXTERNAL_REFERENCE_MUTATION = """
mutation UpdateProductVariantChannelListing(
    $id: ID,
    $sku: String,
    $externalReference: String,
    $input: [ProductVariantChannelListingAddInput!]!
) {
    productVariantChannelListingUpdate(
        id: $id, sku: $sku, externalReference: $externalReference, input: $input
    ) {
        errors {
            field
            message
            code
        }
        variant {
            id
            channelListings {
                channel {
                    slug
                }
                price {
                    amount
                }
            }
        }
    }
}
"""


def test_by_external_reference(
    staff_api_client, variant, permission_manage_products, channel_USD, mocker
):
    # given
    external_reference = "variant-ext-ref"
    variant.external_reference = external_reference
    variant.save(update_fields=["external_reference"])
    listing = variant.channel_listings.get(channel=channel_USD)
    price = 15
    assert listing.price_amount != price
    variant_updated = mocker.patch(
        "saleor.plugins.manager.PluginsManager.product_variant_updated"
    )
    variables = {
        "externalReference": external_reference,
        "input": [
            {
                "channelId": graphene.Node.to_global_id("Channel", channel_USD.pk),
                "price": price,
            }
        ],
    }

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_BY_EXTERNAL_REFERENCE_MUTATION,
        variables=variables,
        permissions=(permission_manage_products,),
    )
    content = get_graphql_content(response)

    # then
    data = content["data"]["productVariantChannelListingUpdate"]
    assert data["errors"] == []
    assert data["variant"] == {
        "id": graphene.Node.to_global_id("ProductVariant", variant.pk),
        "channelListings": [
            {"channel": {"slug": channel_USD.slug}, "price": {"amount": price}}
        ],
    }
    listing.refresh_from_db(fields=("price_amount",))
    assert listing.price_amount == price
    variant_updated.assert_called_once_with(variant)


@pytest.mark.parametrize(
    ("_case", "identifiers", "error_field", "error_code", "message"),
    [
        (
            "omitted",
            {},
            None,
            ProductErrorCode.GRAPHQL_ERROR,
            "At least one of arguments is required: 'id', 'sku', 'externalReference'.",
        ),
        (
            "null",
            {"id": None, "sku": None, "externalReference": None},
            None,
            ProductErrorCode.GRAPHQL_ERROR,
            "At least one of arguments is required: 'id', 'sku', 'externalReference'.",
        ),
        (
            "empty",
            {"externalReference": ""},
            None,
            ProductErrorCode.GRAPHQL_ERROR,
            "At least one of arguments is required: 'id', 'sku', 'externalReference'.",
        ),
        (
            "both",
            {"externalReference": "existing-reference"},
            None,
            ProductErrorCode.GRAPHQL_ERROR,
            "Argument 'id' cannot be combined with 'externalReference'",
        ),
        (
            "sku_and_external_reference",
            {"externalReference": "existing-reference"},
            None,
            ProductErrorCode.GRAPHQL_ERROR,
            "Argument 'sku' cannot be combined with 'externalReference'",
        ),
        (
            "not_found",
            {"externalReference": "missing-reference"},
            "externalReference",
            ProductErrorCode.NOT_FOUND,
            "Couldn't resolve to a node: missing-reference",
        ),
    ],
)
def test_external_reference_invalid_identifiers(
    _case,
    identifiers,
    error_field,
    error_code,
    message,
    staff_api_client,
    variant,
    permission_manage_products,
    channel_USD,
    mocker,
):
    # given
    variant.external_reference = "existing-reference"
    variant.save(update_fields=["external_reference"])
    listing = variant.channel_listings.get(channel=channel_USD)
    original_price = listing.price_amount
    variant_updated = mocker.patch(
        "saleor.plugins.manager.PluginsManager.product_variant_updated"
    )
    variables = dict(identifiers)
    if _case == "both":
        variables["id"] = graphene.Node.to_global_id("ProductVariant", variant.pk)
    elif _case == "sku_and_external_reference":
        variables["sku"] = variant.sku
    variables["input"] = [
        {
            "channelId": graphene.Node.to_global_id("Channel", channel_USD.pk),
            "price": 15,
        }
    ]

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_BY_EXTERNAL_REFERENCE_MUTATION,
        variables,
        permissions=(permission_manage_products,),
        check_no_permissions=False,
    )

    # then
    data = get_graphql_content(response)["data"]["productVariantChannelListingUpdate"]
    assert data["variant"] is None
    assert len(data["errors"]) == 1
    assert data["errors"][0] == {
        "field": error_field,
        "code": error_code.name,
        "message": message,
    }
    listing.refresh_from_db(fields=("price_amount",))
    assert listing.price_amount == original_price
    variant_updated.assert_not_called()


@pytest.mark.parametrize(
    ("_case", "client_fixture", "is_allowed"),
    [
        ("anonymous", "api_client", False),
        ("customer", "user_api_client", False),
        ("staff_without_permission", "staff_api_client", False),
        ("staff_with_permission", "staff_api_client", True),
        ("app_without_permission", "app_api_client", False),
        ("app_with_permission", "app_api_client", True),
    ],
)
def test_external_reference_authorization(
    _case,
    client_fixture,
    is_allowed,
    request,
    variant,
    permission_manage_products,
    channel_USD,
    mocker,
):
    # given
    client = request.getfixturevalue(client_fixture)
    external_reference = "existing-reference"
    variant.external_reference = external_reference
    variant.save(update_fields=["external_reference"])
    listing = variant.channel_listings.get(channel=channel_USD)
    original_price = listing.price_amount
    price = 15
    assert original_price != price
    variant_updated = mocker.patch(
        "saleor.plugins.manager.PluginsManager.product_variant_updated"
    )
    variables = {
        "externalReference": external_reference,
        "input": [
            {
                "channelId": graphene.Node.to_global_id("Channel", channel_USD.pk),
                "price": price,
            }
        ],
    }

    # when
    response = client.post_graphql(
        PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_BY_EXTERNAL_REFERENCE_MUTATION,
        variables,
        permissions=[permission_manage_products] if is_allowed else [],
        check_no_permissions=False,
    )

    # then
    listing.refresh_from_db(fields=("price_amount",))
    if is_allowed:
        data = get_graphql_content(response)["data"][
            "productVariantChannelListingUpdate"
        ]
        assert data["errors"] == []
        assert data["variant"]["id"] == graphene.Node.to_global_id(
            "ProductVariant", variant.pk
        )
        assert listing.price_amount == price
        variant_updated.assert_called_once_with(variant)
    else:
        assert_no_permission(response)
        content = get_graphql_content_from_response(response)
        assert content["data"] == {"productVariantChannelListingUpdate": None}
        assert len(content["errors"]) == 1
        assert content["errors"][0]["path"] == ["productVariantChannelListingUpdate"]
        assert content["errors"][0]["message"] == (
            "To access this path, you need one of the following permissions: "
            "MANAGE_PRODUCTS"
        )
        assert listing.price_amount == original_price
        variant_updated.assert_not_called()


PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_PUBLICATION_WINDOW_MUTATION = """
mutation UpdateProductVariantChannelListing(
    $id: ID!, $input: [ProductVariantChannelListingAddInput!]!
) {
    productVariantChannelListingUpdate(id: $id, input: $input) {
        errors {
            field
            message
            code
            channels
        }
        variant {
            channelListings {
                publishedAt
                unpublishedAt
            }
        }
    }
}
"""


def test_variant_channel_listing_update_sets_publication_window(
    staff_api_client, product, permission_manage_products, channel_USD
):
    # given
    variant = product.variants.get()
    listing = variant.channel_listings.get(channel=channel_USD)
    product_listing = product.channel_listings.get(channel=channel_USD)
    product_listing.discounted_price_dirty = False
    product_listing.save(update_fields=("discounted_price_dirty",))
    now = datetime.datetime.now(tz=datetime.UTC)
    published_at = now + datetime.timedelta(days=1)
    unpublished_at = now + datetime.timedelta(days=7)

    variables = {
        "id": graphene.Node.to_global_id("ProductVariant", variant.pk),
        "input": [
            {
                "channelId": graphene.Node.to_global_id("Channel", channel_USD.pk),
                "price": listing.price_amount,
                "publishedAt": published_at.isoformat(),
                "unpublishedAt": unpublished_at.isoformat(),
            }
        ],
    }

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_PUBLICATION_WINDOW_MUTATION,
        variables=variables,
        permissions=(permission_manage_products,),
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["productVariantChannelListingUpdate"]
    assert data["errors"] == []
    assert data["variant"]["channelListings"] == [
        {
            "publishedAt": published_at.isoformat(),
            "unpublishedAt": unpublished_at.isoformat(),
        }
    ]
    listing.refresh_from_db(fields=("published_at", "unpublished_at"))
    assert listing.published_at == published_at
    assert listing.unpublished_at == unpublished_at
    product_listing.refresh_from_db(fields=("discounted_price_dirty",))
    assert product_listing.discounted_price_dirty is True


@pytest.mark.parametrize(
    ("_case", "window_input", "expected_is_kept"),
    [
        ("omitted", {}, True),
        ("explicit null", {"publishedAt": None, "unpublishedAt": None}, False),
    ],
)
def test_variant_channel_listing_update_keeps_or_clears_publication_window(
    _case,
    window_input,
    expected_is_kept,
    staff_api_client,
    product,
    permission_manage_products,
    channel_USD,
):
    # given
    new_price = 33
    variant = product.variants.get()
    listing = variant.channel_listings.get(channel=channel_USD)
    now = datetime.datetime.now(tz=datetime.UTC)
    published_at = now - datetime.timedelta(days=1)
    unpublished_at = now + datetime.timedelta(days=1)
    listing.published_at = published_at
    listing.unpublished_at = unpublished_at
    listing.save(update_fields=("published_at", "unpublished_at"))

    variables = {
        "id": graphene.Node.to_global_id("ProductVariant", variant.pk),
        "input": [
            {
                "channelId": graphene.Node.to_global_id("Channel", channel_USD.pk),
                "price": new_price,
                **window_input,
            }
        ],
    }

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_PUBLICATION_WINDOW_MUTATION,
        variables=variables,
        permissions=(permission_manage_products,),
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["productVariantChannelListingUpdate"]
    assert data["errors"] == []
    listing.refresh_from_db(fields=("published_at", "unpublished_at", "price_amount"))
    assert listing.price_amount == new_price
    if expected_is_kept:
        assert listing.published_at == published_at
        assert listing.unpublished_at == unpublished_at
    else:
        assert listing.published_at is None
        assert listing.unpublished_at is None


@pytest.mark.parametrize(
    ("_case", "stored_published_at_days", "window_input_days"),
    [
        (
            "end before start, both in input",
            None,
            {"publishedAt": 2, "unpublishedAt": 1},
        ),
        (
            "end equal to start, both in input",
            None,
            {"publishedAt": 1, "unpublishedAt": 1},
        ),
        ("end before the stored start", 2, {"unpublishedAt": 1}),
    ],
)
def test_variant_channel_listing_update_invalid_publication_window(
    _case,
    stored_published_at_days,
    window_input_days,
    staff_api_client,
    product,
    permission_manage_products,
    channel_USD,
):
    # given
    variant = product.variants.get()
    listing = variant.channel_listings.get(channel=channel_USD)
    original_price = listing.price_amount
    now = datetime.datetime.now(tz=datetime.UTC)
    stored_published_at = (
        now + datetime.timedelta(days=stored_published_at_days)
        if stored_published_at_days is not None
        else None
    )
    listing.published_at = stored_published_at
    listing.save(update_fields=("published_at",))
    channel_id = graphene.Node.to_global_id("Channel", channel_USD.pk)

    variables = {
        "id": graphene.Node.to_global_id("ProductVariant", variant.pk),
        "input": [
            {
                "channelId": channel_id,
                "price": original_price + 10,
                **{
                    field: (now + datetime.timedelta(days=days)).isoformat()
                    for field, days in window_input_days.items()
                },
            }
        ],
    }

    # when
    response = staff_api_client.post_graphql(
        PRODUCT_VARIANT_CHANNEL_LISTING_UPDATE_PUBLICATION_WINDOW_MUTATION,
        variables=variables,
        permissions=(permission_manage_products,),
    )

    # then
    content = get_graphql_content(response)
    data = content["data"]["productVariantChannelListingUpdate"]
    assert data["variant"] is None
    assert len(data["errors"]) == 1
    assert data["errors"][0] == {
        "field": "unpublishedAt",
        "message": "The unpublishedAt date must be later than publishedAt.",
        "code": ProductErrorCode.INVALID.name,
        "channels": [channel_id],
    }
    listing.refresh_from_db(fields=("published_at", "unpublished_at", "price_amount"))
    assert listing.price_amount == original_price
    assert listing.published_at == stored_published_at
    assert listing.unpublished_at is None
