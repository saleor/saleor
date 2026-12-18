import datetime
from decimal import Decimal

import graphene
import pytest
from django.utils.dateparse import parse_datetime

from .....attribute.tests.model_helpers import get_product_attributes
from .....core.postgres import FlatConcatSearchVector
from .....product.models import (
    Product,
    ProductChannelListing,
    ProductVariant,
    ProductVariantChannelListing,
)
from .....product.search import prepare_product_search_vector_value
from ....core.connection import from_global_cursor
from ....tests.utils import get_graphql_content

QUERY_FETCH_ALL_PRODUCTS = """
    query ($channel:String){
        products(first: 10, channel: $channel) {
            totalCount
            edges {
                node {
                    id
                    name
                    variants {
                        id
                    }
                }
            }
        }
    }
"""


def test_fetch_all_products_available_as_staff_user(
    staff_api_client, permission_manage_products, product, channel_USD
):
    variables = {"channel": channel_USD.slug}
    response = staff_api_client.post_graphql(
        QUERY_FETCH_ALL_PRODUCTS,
        variables,
        permissions=(permission_manage_products,),
        check_no_permissions=False,
    )
    content = get_graphql_content(response)
    num_products = Product.objects.count()
    assert content["data"]["products"]["totalCount"] == num_products
    assert len(content["data"]["products"]["edges"]) == num_products


def test_fetch_all_product_variants_available_as_staff_user_with_channel(
    staff_api_client, permission_manage_products, product_variant_list, channel_USD
):
    variables = {"channel": channel_USD.slug}
    response = staff_api_client.post_graphql(
        QUERY_FETCH_ALL_PRODUCTS,
        variables,
        permissions=(permission_manage_products,),
        check_no_permissions=False,
    )
    num_products = Product.objects.count()
    num_variants = ProductVariant.objects.count()
    assert num_variants > 1

    content = get_graphql_content(response)
    products = content["data"]["products"]
    variants = products["edges"][0]["node"]["variants"]

    assert products["totalCount"] == num_products
    assert len(products["edges"]) == num_products
    assert len(variants) == num_variants - 1


def test_fetch_all_product_variants_available_as_staff_user_without_channel(
    staff_api_client, permission_manage_products, product_variant_list, channel_USD
):
    response = staff_api_client.post_graphql(
        QUERY_FETCH_ALL_PRODUCTS,
        permissions=(permission_manage_products,),
        check_no_permissions=False,
    )

    num_products = Product.objects.count()
    num_variants = ProductVariant.objects.count()
    assert num_variants > 1

    content = get_graphql_content(response)
    products = content["data"]["products"]
    variants = products["edges"][0]["node"]["variants"]

    assert products["totalCount"] == num_products
    assert len(products["edges"]) == num_products
    assert len(variants) == num_variants


def test_fetch_all_products_not_available_as_staff_user(
    staff_api_client, permission_manage_products, product, channel_USD
):
    variables = {"channel": channel_USD.slug}
    ProductChannelListing.objects.filter(product=product, channel=channel_USD).update(
        is_published=False
    )

    response = staff_api_client.post_graphql(
        QUERY_FETCH_ALL_PRODUCTS,
        variables,
        permissions=(permission_manage_products,),
        check_no_permissions=False,
    )
    content = get_graphql_content(response)
    num_products = Product.objects.count()
    assert content["data"]["products"]["totalCount"] == num_products
    assert len(content["data"]["products"]["edges"]) == num_products


def test_fetch_all_products_not_existing_in_channel_as_staff_user(
    staff_api_client, permission_manage_products, channel_USD, product_list
):
    variables = {"channel": channel_USD.slug}
    ProductChannelListing.objects.filter(
        product=product_list[0], channel=channel_USD
    ).delete()

    response = staff_api_client.post_graphql(
        QUERY_FETCH_ALL_PRODUCTS,
        variables,
        permissions=(permission_manage_products,),
        check_no_permissions=False,
    )
    content = get_graphql_content(response)

    # if channel slug is provided we return all products related to this channel
    num_products = Product.objects.count() - 1

    assert content["data"]["products"]["totalCount"] == num_products
    assert len(content["data"]["products"]["edges"]) == num_products


def test_fetch_all_products_as_staff_user_without_channel_slug(
    staff_api_client, permission_manage_products, product_list, channel_USD
):
    ProductChannelListing.objects.filter(
        product=product_list[0], channel=channel_USD
    ).delete()

    response = staff_api_client.post_graphql(
        QUERY_FETCH_ALL_PRODUCTS,
        permissions=(permission_manage_products,),
        check_no_permissions=False,
    )
    content = get_graphql_content(response)
    num_products = Product.objects.count()
    assert content["data"]["products"]["totalCount"] == num_products
    assert len(content["data"]["products"]["edges"]) == num_products


def test_fetch_all_products_available_as_app(
    app_api_client, permission_manage_products, product, channel_USD
):
    variables = {"channel": channel_USD.slug}
    response = app_api_client.post_graphql(
        QUERY_FETCH_ALL_PRODUCTS,
        variables,
        permissions=(permission_manage_products,),
        check_no_permissions=False,
    )
    content = get_graphql_content(response)
    num_products = Product.objects.count()
    assert content["data"]["products"]["totalCount"] == num_products
    assert len(content["data"]["products"]["edges"]) == num_products


def test_fetch_all_products_not_available_as_app(
    app_api_client, permission_manage_products, product, channel_USD
):
    variables = {"channel": channel_USD.slug}
    ProductChannelListing.objects.filter(product=product, channel=channel_USD).update(
        is_published=False
    )

    response = app_api_client.post_graphql(
        QUERY_FETCH_ALL_PRODUCTS,
        variables,
        permissions=(permission_manage_products,),
        check_no_permissions=False,
    )
    content = get_graphql_content(response)
    num_products = Product.objects.count()
    assert content["data"]["products"]["totalCount"] == num_products
    assert len(content["data"]["products"]["edges"]) == num_products


def test_fetch_all_products_not_existing_in_channel_as_app(
    app_api_client, permission_manage_products, product_list, channel_USD
):
    variables = {"channel": channel_USD.slug}
    ProductChannelListing.objects.filter(
        product=product_list[0], channel=channel_USD
    ).delete()

    response = app_api_client.post_graphql(
        QUERY_FETCH_ALL_PRODUCTS,
        variables,
        permissions=(permission_manage_products,),
        check_no_permissions=False,
    )
    content = get_graphql_content(response)
    # if channel slug is provided we return all products related to this channel

    num_products = Product.objects.count() - 1
    assert content["data"]["products"]["totalCount"] == num_products
    assert len(content["data"]["products"]["edges"]) == num_products


def test_fetch_all_products_as_app_without_channel_slug(
    app_api_client, permission_manage_products, product_list, channel_USD
):
    ProductChannelListing.objects.filter(
        product=product_list[0], channel=channel_USD
    ).delete()

    response = app_api_client.post_graphql(
        QUERY_FETCH_ALL_PRODUCTS,
        permissions=(permission_manage_products,),
        check_no_permissions=False,
    )
    content = get_graphql_content(response)
    num_products = Product.objects.count()
    assert content["data"]["products"]["totalCount"] == num_products
    assert len(content["data"]["products"]["edges"]) == num_products


def test_fetch_all_products_available_as_customer(
    user_api_client, product, channel_USD
):
    variables = {"channel": channel_USD.slug}
    response = user_api_client.post_graphql(QUERY_FETCH_ALL_PRODUCTS, variables)
    content = get_graphql_content(response)
    num_products = Product.objects.count()
    assert content["data"]["products"]["totalCount"] == num_products
    assert len(content["data"]["products"]["edges"]) == num_products


def test_fetch_all_products_not_available_as_customer(
    user_api_client, product, channel_USD
):
    variables = {"channel": channel_USD.slug}
    ProductChannelListing.objects.filter(product=product, channel=channel_USD).update(
        is_published=False
    )

    response = user_api_client.post_graphql(
        QUERY_FETCH_ALL_PRODUCTS,
        variables,
    )
    content = get_graphql_content(response)
    assert content["data"]["products"]["totalCount"] == 0
    assert not content["data"]["products"]["edges"]


def test_fetch_all_products_not_existing_in_channel_as_customer(
    user_api_client, product, channel_USD
):
    variables = {"channel": channel_USD.slug}
    ProductChannelListing.objects.filter(product=product, channel=channel_USD).delete()

    response = user_api_client.post_graphql(QUERY_FETCH_ALL_PRODUCTS, variables)
    content = get_graphql_content(response)
    assert content["data"]["products"]["totalCount"] == 0
    assert not content["data"]["products"]["edges"]


def test_fetch_all_products_available_as_anonymous(api_client, product, channel_USD):
    variables = {"channel": channel_USD.slug}
    response = api_client.post_graphql(QUERY_FETCH_ALL_PRODUCTS, variables)
    content = get_graphql_content(response)
    num_products = Product.objects.count()
    assert content["data"]["products"]["totalCount"] == num_products
    assert len(content["data"]["products"]["edges"]) == num_products


def test_fetch_all_products_not_available_as_anonymous(
    api_client, product, channel_USD
):
    variables = {"channel": channel_USD.slug}
    ProductChannelListing.objects.filter(product=product, channel=channel_USD).update(
        is_published=False
    )

    response = api_client.post_graphql(
        QUERY_FETCH_ALL_PRODUCTS,
        variables,
    )
    content = get_graphql_content(response)
    assert content["data"]["products"]["totalCount"] == 0
    assert not content["data"]["products"]["edges"]


def test_fetch_all_products_not_existing_in_channel_as_anonymous(
    api_client, product, channel_USD
):
    variables = {"channel": channel_USD.slug}
    ProductChannelListing.objects.filter(product=product, channel=channel_USD).delete()

    response = api_client.post_graphql(QUERY_FETCH_ALL_PRODUCTS, variables)
    content = get_graphql_content(response)
    assert content["data"]["products"]["totalCount"] == 0
    assert not content["data"]["products"]["edges"]


def test_fetch_all_products_visible_in_listings(
    user_api_client, product_list, permission_manage_products, channel_USD
):
    # given
    product_list[0].channel_listings.update(visible_in_listings=False)

    product_count = Product.objects.count()
    variables = {"channel": channel_USD.slug}

    # when
    response = user_api_client.post_graphql(QUERY_FETCH_ALL_PRODUCTS, variables)

    # then
    content = get_graphql_content(response)
    product_data = content["data"]["products"]["edges"]
    assert len(product_data) == product_count - 1
    products_ids = [product["node"]["id"] for product in product_data]
    assert graphene.Node.to_global_id("Product", product_list[0].pk) not in products_ids


def test_fetch_all_products_visible_in_listings_by_staff_with_perm(
    staff_api_client, product_list, permission_manage_products, channel_USD
):
    # given
    product_list[0].channel_listings.update(visible_in_listings=False)

    product_count = Product.objects.count()
    variables = {"channel": channel_USD.slug}

    # when
    response = staff_api_client.post_graphql(
        QUERY_FETCH_ALL_PRODUCTS,
        variables,
        permissions=[permission_manage_products],
        check_no_permissions=False,
    )

    # then
    content = get_graphql_content(response)
    product_data = content["data"]["products"]["edges"]
    assert len(product_data) == product_count


def test_fetch_all_products_visible_in_listings_by_staff_without_manage_products(
    staff_api_client, product_list, channel_USD
):
    # given
    product_list[0].channel_listings.update(visible_in_listings=False)

    product_count = Product.objects.count()
    variables = {"channel": channel_USD.slug}

    # when
    response = staff_api_client.post_graphql(QUERY_FETCH_ALL_PRODUCTS, variables)

    # then
    content = get_graphql_content(response)
    product_data = content["data"]["products"]["edges"]
    assert len(product_data) == product_count - 1  # invisible doesn't count


def test_fetch_all_products_visible_in_listings_by_app_with_perm(
    app_api_client, product_list, permission_manage_products, channel_USD
):
    # given
    product_list[0].channel_listings.update(visible_in_listings=False)

    product_count = Product.objects.count()
    variables = {"channel": channel_USD.slug}

    # when
    response = app_api_client.post_graphql(
        QUERY_FETCH_ALL_PRODUCTS,
        variables,
        permissions=[permission_manage_products],
        check_no_permissions=False,
    )

    # then
    content = get_graphql_content(response)
    product_data = content["data"]["products"]["edges"]
    assert len(product_data) == product_count


def test_fetch_all_products_visible_in_listings_by_app_without_manage_products(
    app_api_client, product_list, channel_USD
):
    # given
    product_list[0].channel_listings.update(visible_in_listings=False)

    product_count = Product.objects.count()
    variables = {"channel": channel_USD.slug}

    # when
    response = app_api_client.post_graphql(QUERY_FETCH_ALL_PRODUCTS, variables)

    # then
    content = get_graphql_content(response)
    product_data = content["data"]["products"]["edges"]
    assert len(product_data) == product_count - 1  # invisible doesn't count


def test_filter_products_by_wrong_attributes(user_api_client, product, channel_USD):
    product_attr = product.product_type.product_attributes.get(slug="color")
    attr_value = product.product_type.variant_attributes.get(slug="size").values.first()
    query = """
    query ($channel: String, $filter: ProductFilterInput){
        products(
            filter: $filter,
            first: 1,
            channel: $channel
        ) {
            edges {
                node {
                    name
                }
            }
        }
    }
    """

    variables = {
        "channel": channel_USD.slug,
        "filter": {
            "attributes": [{"slug": product_attr.slug, "values": [attr_value.slug]}]
        },
    }
    response = user_api_client.post_graphql(query, variables)
    content = get_graphql_content(response)
    products = content["data"]["products"]["edges"]

    assert products == []


def test_filter_products_with_unavailable_variants_attributes_as_user(
    user_api_client, product_list, channel_USD
):
    product_attr = product_list[0].product_type.product_attributes.first()
    attr_value = product_attr.values.first()

    query = """
    query Products($attributesFilter: [AttributeInput!], $channel: String) {
        products(
            first: 5,
            filter: {attributes: $attributesFilter},
            channel: $channel
        ) {
            edges {
                node {
                    id
                }
            }
        }
    }
    """
    second_product_id = graphene.Node.to_global_id("Product", product_list[1].id)
    third_product_id = graphene.Node.to_global_id("Product", product_list[2].id)
    variables = {
        "channel": channel_USD.slug,
        "attributesFilter": [
            {"slug": f"{product_attr.slug}", "values": [f"{attr_value.slug}"]}
        ],
    }
    product_list[0].variants.first().channel_listings.filter(
        channel=channel_USD
    ).update(price_amount=None)

    response = user_api_client.post_graphql(query, variables)
    content = get_graphql_content(response)
    products = content["data"]["products"]["edges"]

    assert len(products) == 2
    assert products[0]["node"]["id"] == second_product_id
    assert products[1]["node"]["id"] == third_product_id


def test_filter_products_with_unavailable_variants_attributes_as_staff(
    staff_api_client, product_list, channel_USD, permission_manage_products
):
    product_attr = product_list[0].product_type.product_attributes.first()
    attr_value = product_attr.values.first()
    staff_api_client.user.user_permissions.add(permission_manage_products)

    query = """
    query Products($attributesFilter: [AttributeInput!], $channel: String) {
        products(
            first: 5,
            filter: {attributes: $attributesFilter},
            channel: $channel
        ) {
            edges {
                node {
                    name
                }
            }
        }
    }
    """

    variables = {
        "channel": channel_USD.slug,
        "attributesFilter": [
            {"slug": f"{product_attr.slug}", "values": [f"{attr_value.slug}"]}
        ],
    }
    product_list[0].variants.first().channel_listings.filter(
        channel=channel_USD
    ).update(price_amount=None)

    response = staff_api_client.post_graphql(query, variables)
    content = get_graphql_content(response)
    products = content["data"]["products"]["edges"]

    assert len(products) == 3


SORT_PRODUCTS_QUERY = """
    query ($channel:String) {
        products (
            sortBy: %(sort_by_product_order)s, first: 3, channel: $channel
        ) {
            edges {
                node {
                    name
                    productType{
                        name
                    }
                    pricing {
                        priceRangeUndiscounted {
                            start {
                                gross {
                                    amount
                                }
                            }
                        }
                        priceRange {
                            start {
                                gross {
                                    amount
                                }
                            }
                        }
                    }
                    updatedAt
                }
            }
        }
    }
"""


def test_sort_products(user_api_client, product, channel_USD):
    product.updated_at = datetime.datetime.now(tz=datetime.UTC)
    product.save()

    product.pk = None
    product.slug = "second-product"
    product.updated_at = datetime.datetime.now(tz=datetime.UTC)
    product.save()
    ProductChannelListing.objects.create(
        product=product,
        channel=channel_USD,
        is_published=True,
        visible_in_listings=True,
    )
    variant = ProductVariant.objects.create(product=product, sku="1234")
    ProductVariantChannelListing.objects.create(
        variant=variant,
        channel=channel_USD,
        price_amount=Decimal(20),
        discounted_price_amount=Decimal(20),
        cost_price_amount=Decimal(2),
        currency=channel_USD.currency_code,
    )
    product.pk = None
    product.slug = "third-product"
    product.updated_at = datetime.datetime.now(tz=datetime.UTC)
    product.save()
    ProductChannelListing.objects.create(
        product=product,
        channel=channel_USD,
        is_published=True,
        visible_in_listings=True,
    )
    variant_second = ProductVariant.objects.create(product=product, sku="12345")
    ProductVariantChannelListing.objects.create(
        variant=variant_second,
        channel=channel_USD,
        currency=channel_USD.currency_code,
    )
    variables = {"channel": channel_USD.slug}
    query = SORT_PRODUCTS_QUERY

    # Test sorting by PRICE, ascending
    sort_by = "{field: PRICE, direction: ASC}"
    asc_price_query = query % {"sort_by_product_order": sort_by}
    response = user_api_client.post_graphql(asc_price_query, variables)
    content = get_graphql_content(response)
    edges = content["data"]["products"]["edges"]
    assert len(edges) == 2
    price1 = edges[0]["node"]["pricing"]["priceRangeUndiscounted"]["start"]["gross"][
        "amount"
    ]
    price2 = edges[1]["node"]["pricing"]["priceRangeUndiscounted"]["start"]["gross"][
        "amount"
    ]
    assert price1 < price2

    # Test sorting by PRICE, descending
    sort_by = "{field: PRICE, direction:DESC}"
    desc_price_query = query % {"sort_by_product_order": sort_by}
    response = user_api_client.post_graphql(desc_price_query, variables)
    content = get_graphql_content(response)
    edges = content["data"]["products"]["edges"]
    price1 = edges[0]["node"]["pricing"]["priceRangeUndiscounted"]["start"]["gross"][
        "amount"
    ]
    price2 = edges[1]["node"]["pricing"]["priceRangeUndiscounted"]["start"]["gross"][
        "amount"
    ]
    assert price1 > price2

    # Test sorting by MINIMAL_PRICE, ascending
    sort_by = "{field: MINIMAL_PRICE, direction:ASC}"
    asc_price_query = query % {"sort_by_product_order": sort_by}
    response = user_api_client.post_graphql(asc_price_query, variables)
    content = get_graphql_content(response)
    edges = content["data"]["products"]["edges"]
    price1 = edges[0]["node"]["pricing"]["priceRange"]["start"]["gross"]["amount"]
    price2 = edges[1]["node"]["pricing"]["priceRange"]["start"]["gross"]["amount"]
    assert price1 < price2

    # Test sorting by MINIMAL_PRICE, descending
    sort_by = "{field: MINIMAL_PRICE, direction:DESC}"
    desc_price_query = query % {"sort_by_product_order": sort_by}
    response = user_api_client.post_graphql(desc_price_query, variables)
    content = get_graphql_content(response)
    edges = content["data"]["products"]["edges"]
    price1 = edges[0]["node"]["pricing"]["priceRange"]["start"]["gross"]["amount"]
    price2 = edges[1]["node"]["pricing"]["priceRange"]["start"]["gross"]["amount"]
    assert price1 > price2

    # Test sorting by DATE, ascending
    asc_date_query = query % {"sort_by_product_order": "{field: DATE, direction:ASC}"}
    response = user_api_client.post_graphql(asc_date_query, variables)
    content = get_graphql_content(response)
    date_0 = content["data"]["products"]["edges"][0]["node"]["updatedAt"]
    date_1 = content["data"]["products"]["edges"][1]["node"]["updatedAt"]
    assert parse_datetime(date_0) < parse_datetime(date_1)

    # Test sorting by DATE, descending
    desc_date_query = query % {"sort_by_product_order": "{field: DATE, direction:DESC}"}
    response = user_api_client.post_graphql(desc_date_query, variables)
    content = get_graphql_content(response)
    date_0 = content["data"]["products"]["edges"][0]["node"]["updatedAt"]
    date_1 = content["data"]["products"]["edges"][1]["node"]["updatedAt"]
    assert parse_datetime(date_0) > parse_datetime(date_1)


def test_sort_products_by_price_as_staff(
    staff_api_client, product, channel_USD, permission_manage_products
):
    product.updated_at = datetime.datetime.now(tz=datetime.UTC)
    product.save()
    staff_api_client.user.user_permissions.add(permission_manage_products)

    product.pk = None
    product.slug = "second-product"
    product.updated_at = datetime.datetime.now(tz=datetime.UTC)
    product.save()
    ProductChannelListing.objects.create(
        product=product,
        channel=channel_USD,
        is_published=True,
        visible_in_listings=True,
    )
    variant = ProductVariant.objects.create(product=product, sku="1234")
    ProductVariantChannelListing.objects.create(
        variant=variant,
        channel=channel_USD,
        price_amount=Decimal(20),
        discounted_price_amount=Decimal(20),
        cost_price_amount=Decimal(2),
        currency=channel_USD.currency_code,
    )
    product.pk = None
    product.slug = "third-product"
    product.updated_at = datetime.datetime.now(tz=datetime.UTC)
    product.save()
    ProductChannelListing.objects.create(
        product=product,
        channel=channel_USD,
        is_published=True,
        visible_in_listings=True,
    )
    variant_second = ProductVariant.objects.create(product=product, sku="12345")
    ProductVariantChannelListing.objects.create(
        variant=variant_second,
        channel=channel_USD,
        currency=channel_USD.currency_code,
    )
    variables = {"channel": channel_USD.slug}
    query = SORT_PRODUCTS_QUERY

    # Test sorting by PRICE, ascending
    sort_by = "{field: PRICE, direction: ASC}"
    asc_price_query = query % {"sort_by_product_order": sort_by}
    response = staff_api_client.post_graphql(asc_price_query, variables)
    content = get_graphql_content(response)
    edges = content["data"]["products"]["edges"]
    assert len(edges) == 3
    price1 = edges[0]["node"]["pricing"]["priceRangeUndiscounted"]["start"]["gross"][
        "amount"
    ]
    price2 = edges[1]["node"]["pricing"]["priceRangeUndiscounted"]["start"]["gross"][
        "amount"
    ]
    assert edges[2]["node"]["pricing"] is None
    assert price1 < price2

    # Test sorting by PRICE, descending
    sort_by = "{field: PRICE, direction:DESC}"
    desc_price_query = query % {"sort_by_product_order": sort_by}
    response = staff_api_client.post_graphql(desc_price_query, variables)
    content = get_graphql_content(response)
    edges = content["data"]["products"]["edges"]
    price1 = edges[1]["node"]["pricing"]["priceRangeUndiscounted"]["start"]["gross"][
        "amount"
    ]
    price2 = edges[2]["node"]["pricing"]["priceRangeUndiscounted"]["start"]["gross"][
        "amount"
    ]
    assert edges[0]["node"]["pricing"] is None
    assert price1 > price2


def test_sort_products_product_type_name(
    user_api_client, product, product_with_default_variant, channel_USD
):
    variables = {"channel": channel_USD.slug}

    # Test sorting by TYPE, ascending
    asc_published_query = SORT_PRODUCTS_QUERY % {
        "sort_by_product_order": "{field: TYPE, direction:ASC}"
    }
    response = user_api_client.post_graphql(asc_published_query, variables)
    content = get_graphql_content(response)
    edges = content["data"]["products"]["edges"]
    product_type_name_0 = edges[0]["node"]["productType"]["name"]
    product_type_name_1 = edges[1]["node"]["productType"]["name"]
    assert product_type_name_0 < product_type_name_1

    # Test sorting by PUBLISHED, descending
    desc_published_query = SORT_PRODUCTS_QUERY % {
        "sort_by_product_order": "{field: TYPE, direction:DESC}"
    }
    response = user_api_client.post_graphql(desc_published_query, variables)
    content = get_graphql_content(response)
    product_type_name_0 = edges[0]["node"]["productType"]["name"]
    product_type_name_1 = edges[1]["node"]["productType"]["name"]
    assert product_type_name_0 < product_type_name_1


SEARCH_PRODUCTS_QUERY = """
    query Products(
        $filters: ProductFilterInput,
        $sortBy: ProductOrder,
        $channel: String,
        $after: String,
    ) {
        products(
            first: 5,
            filter: $filters,
            sortBy: $sortBy,
            channel: $channel,
            after: $after,
        ) {
            edges {
                node {
                    id
                    name
                }
                cursor
            }
        }
    }
"""


def test_search_product_by_description(user_api_client, product_list, channel_USD):
    variables = {"filters": {"search": "big"}, "channel": channel_USD.slug}
    response = user_api_client.post_graphql(SEARCH_PRODUCTS_QUERY, variables)
    content = get_graphql_content(response)
    assert len(content["data"]["products"]["edges"]) == 2

    variables = {"filters": {"search": "small"}, "channel": channel_USD.slug}
    response = user_api_client.post_graphql(SEARCH_PRODUCTS_QUERY, variables)
    content = get_graphql_content(response)

    assert len(content["data"]["products"]["edges"]) == 1


def test_search_product_by_description_and_name(
    user_api_client, product_list, product, channel_USD, category, product_type
):
    product.description_plaintext = "new big new product"

    product_2 = product_list[1]
    product_2.name = "new product"
    product_1 = product_list[0]
    product_1.description_plaintext = "some new product"
    product_3 = product_list[2]
    product_3.description_plaintext = "desc without searched word"

    product_list.append(product)
    for prod in product_list:
        prod.search_vector = FlatConcatSearchVector(
            *prepare_product_search_vector_value(prod)
        )

    Product.objects.bulk_update(
        product_list,
        ["search_document", "search_vector", "name", "description_plaintext"],
    )

    variables = {
        "filters": {
            "search": "new",
        },
        "channel": channel_USD.slug,
    }
    response = user_api_client.post_graphql(SEARCH_PRODUCTS_QUERY, variables)
    content = get_graphql_content(response)
    data = content["data"]["products"]["edges"]

    assert len(data) == 3
    assert {node["node"]["name"] for node in data} == {
        product.name,
        product_1.name,
        product_2.name,
    }


def test_sort_product_by_rank_without_search(
    user_api_client, product_list, channel_USD
):
    variables = {
        "sortBy": {"field": "RANK", "direction": "DESC"},
        "channel": channel_USD.slug,
    }
    response = user_api_client.post_graphql(SEARCH_PRODUCTS_QUERY, variables)
    content = get_graphql_content(response, ignore_errors=True)
    message = "Sorting by RANK is available only when using a search filter."
    assert "errors" in content
    assert content["errors"][0]["message"] == message


def test_products_query_by_rank_returns_error_with_filter_nontype_search(
    staff_api_client,
    channel_USD,
):
    # given
    variables = {
        "filters": {"search": None},
        "sortBy": {"field": "RANK", "direction": "DESC"},
        "channel": channel_USD.slug,
    }

    # when
    response = staff_api_client.post_graphql(
        SEARCH_PRODUCTS_QUERY,
        variables=variables,
    )

    # then
    content = get_graphql_content(response, ignore_errors=True)

    assert "errors" in content
    errors = content["errors"]
    expected_message = "Sorting by RANK is available only when using a search filter."
    assert len(errors) == 1
    assert errors[0]["message"] == expected_message


def test_products_query_by_rank_returns_error_with_nontype_search(
    staff_api_client,
    channel_USD,
):
    # given
    query = """
    query($search: String, $sortBy: ProductOrder, $channel: String) {
      products(first: 5, search: $search, sortBy: $sortBy, channel: $channel) {
        edges {
          node {
            name
            slug
          }
        }
      }
    }
    """

    variables = {
        "search": None,
        "sortBy": {"field": "RANK", "direction": "DESC"},
        "channel": channel_USD.slug,
    }

    # when
    response = staff_api_client.post_graphql(
        query,
        variables=variables,
    )

    # then
    content = get_graphql_content(response, ignore_errors=True)

    assert "errors" in content
    errors = content["errors"]
    expected_message = "Sorting by RANK is available only when using a search filter."
    assert len(errors) == 1
    assert errors[0]["message"] == expected_message


def test_search_product_by_description_and_name_without_sort_by(
    user_api_client, product_list, product, channel_USD
):
    product.description_plaintext = "new big new product"

    product_2 = product_list[1]
    product_2.name = "new product"
    product_1 = product_list[0]
    product_1.description_plaintext = "some new product"

    product_list.append(product)
    for prod in product_list:
        prod.search_vector = FlatConcatSearchVector(
            *prepare_product_search_vector_value(prod)
        )

    Product.objects.bulk_update(
        product_list,
        ["search_vector", "name", "description_plaintext"],
    )

    variables = {
        "filters": {
            "search": "new",
        },
        "channel": channel_USD.slug,
    }
    response = user_api_client.post_graphql(SEARCH_PRODUCTS_QUERY, variables)
    content = get_graphql_content(response)
    data = content["data"]["products"]["edges"]

    assert len(data) == 3
    assert {node["node"]["name"] for node in data} == {
        product.name,
        product_1.name,
        product_2.name,
    }


def test_search_product_by_description_and_name_and_use_cursor(
    user_api_client, product_list, product, channel_USD, category, product_type
):
    product.description_plaintext = "new big new product"

    product_2 = product_list[1]
    product_2.name = "new product"
    product_1 = product_list[0]
    product_1.description_plaintext = "some new product"

    product_list.append(product)
    for prod in product_list:
        prod.search_vector = FlatConcatSearchVector(
            *prepare_product_search_vector_value(prod)
        )

    Product.objects.bulk_update(
        product_list,
        ["search_vector", "name", "description_plaintext"],
    )

    variables = {
        "filters": {
            "search": "new",
        },
        "channel": channel_USD.slug,
    }
    response = user_api_client.post_graphql(SEARCH_PRODUCTS_QUERY, variables)
    content = get_graphql_content(response)
    cursor = content["data"]["products"]["edges"][0]["cursor"]

    variables = {
        "filters": {
            "search": "new",
        },
        "after": cursor,
        "channel": channel_USD.slug,
    }
    response = user_api_client.post_graphql(SEARCH_PRODUCTS_QUERY, variables)
    content = get_graphql_content(response)
    data = content["data"]["products"]["edges"]

    assert len(data) == 2


def test_hidden_product_access_with_proper_permissions(
    staff_api_client,
    product_list,
    channel_USD,
    permission_manage_products,
):
    hidden_product = product_list[0]
    hidden_product.channel_listings.all().update(is_published=False)

    variables = {
        "channel": channel_USD.slug,
    }

    response = staff_api_client.post_graphql(
        QUERY_FETCH_ALL_PRODUCTS,
        variables=variables,
        permissions=(permission_manage_products,),
        check_no_permissions=False,
    )
    content = get_graphql_content(response)
    total_count = content["data"]["products"]["totalCount"]
    assert total_count == 3


def test_hidden_product_access_with_permission_manage_orders(
    staff_api_client,
    product_list,
    channel_USD,
    permission_manage_orders,
):
    hidden_product = product_list[0]
    hidden_product.channel_listings.all().update(is_published=False)

    variables = {
        "channel": channel_USD.slug,
    }
    response = staff_api_client.post_graphql(
        QUERY_FETCH_ALL_PRODUCTS,
        variables=variables,
        permissions=(permission_manage_orders,),
        check_no_permissions=False,
    )
    content = get_graphql_content(response)
    total_count = content["data"]["products"]["totalCount"]
    assert total_count == 3


def test_hidden_product_access_with_permission_manage_discounts(
    staff_api_client,
    product_list,
    channel_USD,
    permission_manage_discounts,
):
    hidden_product = product_list[0]
    hidden_product.channel_listings.all().update(is_published=False)

    variables = {
        "channel": channel_USD.slug,
    }
    response = staff_api_client.post_graphql(
        QUERY_FETCH_ALL_PRODUCTS,
        variables=variables,
        permissions=(permission_manage_discounts,),
        check_no_permissions=False,
    )
    content = get_graphql_content(response)
    total_count = content["data"]["products"]["totalCount"]
    assert total_count == 3


def test_hidden_product_access_with_permission_manage_channels(
    staff_api_client,
    product_list,
    channel_USD,
    permission_manage_channels,
):
    hidden_product = product_list[0]
    hidden_product.channel_listings.all().update(is_published=False)

    variables = {
        "channel": channel_USD.slug,
    }
    response = staff_api_client.post_graphql(
        QUERY_FETCH_ALL_PRODUCTS,
        variables=variables,
        permissions=(permission_manage_channels,),
        check_no_permissions=False,
    )
    content = get_graphql_content(response)
    total_count = content["data"]["products"]["totalCount"]
    assert total_count == 2


def test_product_filter_by_attribute_values(
    user_api_client,
    permission_manage_products,
    color_attribute,
    pink_attribute_value,
    product_with_variant_with_two_attributes,
    channel_USD,
):
    query = """
    query Products($filters: ProductFilterInput, $channel: String) {
      products(first: 5, filter: $filters, channel: $channel) {
        edges {
        node {
          id
          name
          attributes {
            attribute {
              name
              slug
            }
            values {
              name
              slug
            }
          }
        }
        }
      }
    }
    """
    variables = {
        "attributes": [
            {"slug": color_attribute.slug, "values": [pink_attribute_value.slug]}
        ],
        "channel": channel_USD.slug,
    }
    response = user_api_client.post_graphql(query, variables)
    content = get_graphql_content(response)
    assert not content["data"]["products"]["edges"] == [
        {
            "node": {
                "attributes": [],
                "name": product_with_variant_with_two_attributes.name,
            }
        }
    ]


def test_products_with_variants_query_as_app(
    app_api_client,
    product_with_multiple_values_attributes,
    permission_manage_products,
):
    query = """
        query {
          products(first:5) {
            edges{
              node{
                id
                name
                assignedAttributes(limit:10) {
                    attribute {
                        slug
                    }
                }
                attributes {
                    attribute {
                        id
                    }
                }
              }
            }
          }
        }
    """
    product = product_with_multiple_values_attributes
    attribute = get_product_attributes(product).first()
    attribute.visible_in_storefront = False
    attribute.save()
    second_product = product
    second_product.id = None
    second_product.slug = "second-product"
    second_product.save()
    product.save()

    app_api_client.app.permissions.add(permission_manage_products)
    response = app_api_client.post_graphql(query)
    content = get_graphql_content(response)
    products = content["data"]["products"]["edges"]
    assert len(products) == 2
    attribute_id = graphene.Node.to_global_id("Attribute", attribute.id)
    for response_product in products:
        attrs = response_product["node"]["attributes"]
        assert len(attrs) == 1
        assert attrs[0]["attribute"]["id"] == attribute_id
        assigned_attribtues = response_product["node"]["assignedAttributes"]
        assert len(assigned_attribtues) == 1
        assert assigned_attribtues[0]["attribute"]["slug"] == attribute.slug


PRODUCT_SEARCH_QUERY = """
    query($search: String, $channel: String, $first: Int, $after: String, $sortBy: ProductOrder) {
      products(
        first: $first,
        search: $search,
        channel: $channel,
        after: $after,
        sortBy: $sortBy
      ) {
        pageInfo{
          endCursor
        }
        edges {
          cursor
          node {
            name
            slug
          }
        }
      }
    }
"""


@pytest.mark.parametrize(
    ("search", "indexes"),
    [
        ("small", [2]),
        ("big", [0, 1]),
        ("product", [0, 1, 2]),
        ("ABCD", []),
        (None, [0, 1, 2]),
        ("", [0, 1, 2]),
    ],
)
def test_search_products_on_root_level(
    search, indexes, api_client, product_list, channel_USD
):
    # given
    variables = {"search": search, "channel": channel_USD.slug, "first": 10}

    # when
    response = api_client.post_graphql(PRODUCT_SEARCH_QUERY, variables)

    # then
    data = get_graphql_content(response)
    nodes = data["data"]["products"]["edges"]
    assert len(nodes) == len(indexes)
    returned_attrs = {node["node"]["slug"] for node in nodes}
    assert returned_attrs == {product_list[index].slug for index in indexes}


@pytest.mark.parametrize(
    ("_case", "search", "expected_count"),
    [
        ("control", "tee", 1),
        ("quoted_word", '"tee\\"', 1),
        ("quoted_phrase", '"a b\\"', 1),
        ("unquoted_word", "tee\\", 1),
        ("prefix", "te\\", 1),
        ("only_backslash", "\\", 0),
        ("quoted_backslash", '"\\"', 0),
    ],
)
def test_search_products_with_backslashes(
    _case, search: str, expected_count: int, api_client, product, channel_USD
):
    """Search terms with special characters shouldn't crash + return correct results."""
    # given
    product.name = "tee a b"
    product.search_vector = FlatConcatSearchVector(
        *prepare_product_search_vector_value(product)
    )
    product.save(update_fields=("name", "search_vector"))
    variables = {"search": search, "channel": channel_USD.slug, "first": 5}

    # when
    response = api_client.post_graphql(PRODUCT_SEARCH_QUERY, variables)

    # then
    content = get_graphql_content(response)
    nodes = content["data"]["products"]["edges"]
    assert len(nodes) == expected_count
    assert [edge["node"] for edge in nodes] == [
        {"name": product.name, "slug": product.slug}
    ] * expected_count


def test_search_product_using_search_argument_with_sort_by(
    user_api_client, product_list, product, channel_USD
):
    product.description_plaintext = "new big new product"

    product_2 = product_list[1]
    product_2.name = "new product"
    product_1 = product_list[0]
    product_1.description_plaintext = "some new product"

    product_list.append(product)
    for prod in product_list:
        prod.search_vector = FlatConcatSearchVector(
            *prepare_product_search_vector_value(prod)
        )

    Product.objects.bulk_update(
        product_list,
        ["search_vector", "name", "description_plaintext"],
    )

    variables = {
        "search": "new",
        "sortBy": {"field": "RANK", "direction": "DESC"},
        "first": 10,
        "channel": channel_USD.slug,
    }
    response = user_api_client.post_graphql(PRODUCT_SEARCH_QUERY, variables)
    content = get_graphql_content(response)
    data = content["data"]["products"]["edges"]

    assert len(data) == 3
    assert {node["node"]["name"] for node in data} == {
        product.name,
        product_1.name,
        product_2.name,
    }


def test_products_search_sorted_by_rank_exact_match_prioritized(
    staff_api_client, permission_manage_products, product_type, category, channel_USD
):
    # given
    products = Product.objects.bulk_create(
        [
            Product(
                name="Authoring Tool",
                slug="authoring-tool",
                product_type=product_type,
                category=category,
            ),
            Product(
                name="Author",
                slug="author",
                product_type=product_type,
                category=category,
            ),
            Product(
                name="Unrelated Item",
                slug="unrelated-item",
                product_type=product_type,
                category=category,
            ),
            Product(
                name="Authority Badge",
                slug="authority-badge",
                product_type=product_type,
                category=category,
            ),
        ]
    )
    ProductChannelListing.objects.bulk_create(
        [
            ProductChannelListing(
                product=product,
                channel=channel_USD,
                is_published=True,
                visible_in_listings=True,
                discounted_price_amount=10,
                currency=channel_USD.currency_code,
                available_for_purchase_at=datetime.datetime(
                    1999, 1, 1, tzinfo=datetime.UTC
                ),
            )
            for product in products
        ]
    )
    for product in products:
        product.search_vector = FlatConcatSearchVector(
            *prepare_product_search_vector_value(product)
        )
    Product.objects.bulk_update(products, ["search_vector"])

    variables = {
        "search": "author",
        "sortBy": {"field": "RANK", "direction": "DESC"},
        "first": 10,
        "channel": channel_USD.slug,
    }

    staff_api_client.user.user_permissions.add(permission_manage_products)

    # when
    response = staff_api_client.post_graphql(PRODUCT_SEARCH_QUERY, variables)

    # then
    content = get_graphql_content(response)
    data = content["data"]["products"]["edges"]

    assert len(data) == 3
    # Exact name match "Author" should rank highest
    assert data[0]["node"]["name"] == "Author"
    # Unrelated item should not appear
    returned_names = {node["node"]["name"] for node in data}
    assert "Unrelated Item" not in returned_names
    assert "Authoring Tool" in returned_names
    assert "Authority Badge" in returned_names


@pytest.mark.parametrize(
    (
        "sort_order",
        "reversed",
    ),
    [
        (
            "ASC",
            False,
        ),
        ("DESC", True),
    ],
)
def test_search_product_with_similar_search_rank_and_cursor_usage(
    sort_order, reversed, user_api_client, product_list, channel_USD
):
    # given
    sorted_products = sorted(
        product_list, key=lambda product: product.id, reverse=reversed
    )
    product_1 = sorted_products[0]
    product_1.description_plaintext = "Orange"
    product_2 = sorted_products[1]
    product_2.description_plaintext = "Orange"
    product_3 = sorted_products[2]
    product_3.description_plaintext = "Orange"

    for product in product_list:
        product.search_vector = FlatConcatSearchVector(
            *prepare_product_search_vector_value(product)
        )

    Product.objects.bulk_update(
        product_list,
        ["search_vector", "description_plaintext"],
    )

    variables = {
        "search": "Orange",
        "sortBy": {"field": "RANK", "direction": sort_order},
        "first": 1,
        "channel": channel_USD.slug,
    }

    # when
    response = user_api_client.post_graphql(PRODUCT_SEARCH_QUERY, variables)
    content = get_graphql_content(response)
    data = content["data"]["products"]["edges"]

    assert len(data) == 1
    assert data[0]["node"]["name"] == product_1.name

    cursor = content["data"]["products"]["pageInfo"]["endCursor"]

    variables = {
        "search": "Orange",
        "sortBy": {"field": "RANK", "direction": sort_order},
        "first": 2,
        "channel": channel_USD.slug,
        "after": cursor,
    }
    response = user_api_client.post_graphql(PRODUCT_SEARCH_QUERY, variables)

    # then
    content = get_graphql_content(response)
    data = content["data"]["products"]["edges"]
    assert len(data) == 2
    assert data[0]["node"]["name"] == product_2.name
    assert data[1]["node"]["name"] == product_3.name


def test_search_product_sort_by_attribute_returns_correct_cursor(
    user_api_client, product, channel_USD
):
    # given
    attribute = product.product_type.product_attributes.first()
    attr_value = attribute.values.first()

    product.description_plaintext = "Orange"

    product.search_vector = FlatConcatSearchVector(
        *prepare_product_search_vector_value(product)
    )
    product.save()

    variables = {
        "search": "Orange",
        "sortBy": {
            "attributeId": graphene.Node.to_global_id("Attribute", attribute.id),
            "direction": "ASC",
        },
        "first": 1,
        "channel": channel_USD.slug,
    }

    # when
    response = user_api_client.post_graphql(PRODUCT_SEARCH_QUERY, variables)

    # then
    content = get_graphql_content(response)
    cursor = content["data"]["products"]["pageInfo"]["endCursor"]
    cursor_data = from_global_cursor(cursor)

    # Ref saleor.product.managers.ProductsQueryset.sort_by_attribute
    # First field stores the flag to determine if product has assigned attribute values
    # Second is the numeric value, set only for attributes of numeric input type
    # Third is the list of attribute values as string
    assert ["0", None, attr_value.name, product.name] == cursor_data
