import logging
from unittest.mock import MagicMock

import graphene
import pytest
from django.core.files import File
from django.db import connection
from django.test.utils import CaptureQueriesContext

from .....product.models import Category, Product
from .....product.utils.costs import get_product_costs_data
from .....tests.utils import dummy_editorjs
from .....thumbnail.models import Thumbnail
from ....core.connection import to_global_cursor
from ....core.enums import LanguageCodeEnum, ThumbnailFormatEnum
from ....tests.utils import (
    get_graphql_content,
    get_graphql_content_from_response,
)

QUERY_CATEGORY_BY_EXTERNAL_REFERENCE = """
    query ($id: ID, $slug: String, $externalReference: String) {
        category(
            id: $id,
            slug: $slug,
            externalReference: $externalReference,
        ) {
            id
            name
            externalReference
        }
    }
    """


def test_category_query_by_external_reference(user_api_client, category):
    # given
    external_reference = "test-ext-ref"
    category.external_reference = external_reference
    category.save(update_fields=("external_reference",))
    variables = {"externalReference": external_reference}

    # when
    response = user_api_client.post_graphql(
        QUERY_CATEGORY_BY_EXTERNAL_REFERENCE, variables
    )

    # then
    content = get_graphql_content(response)
    assert content["data"] == {
        "category": {
            "id": graphene.Node.to_global_id("Category", category.pk),
            "name": category.name,
            "externalReference": external_reference,
        }
    }


def test_category_query_by_external_reference_not_found(user_api_client):
    # given
    variables = {"externalReference": "non-existing-ext-ref"}

    # when
    response = user_api_client.post_graphql(
        QUERY_CATEGORY_BY_EXTERNAL_REFERENCE, variables
    )

    # then
    content = get_graphql_content(response)
    assert content["data"] == {"category": None}


@pytest.mark.parametrize(
    ("_case", "identifier"),
    [("id", "id"), ("slug", "slug")],
)
def test_external_reference_conflicting_identifiers(
    _case, identifier, user_api_client, category
):
    # given
    variables = {
        identifier: (
            graphene.Node.to_global_id("Category", category.pk)
            if identifier == "id"
            else category.slug
        ),
        "externalReference": "category-reference",
    }

    # when
    response = user_api_client.post_graphql(
        QUERY_CATEGORY_BY_EXTERNAL_REFERENCE, variables
    )

    # then
    content = get_graphql_content(response, ignore_errors=True)
    assert content["data"] == {"category": None}
    assert len(content["errors"]) == 1
    assert content["errors"][0]["message"] == (
        f"Argument '{identifier}' cannot be combined with 'external_reference'"
    )
    assert content["errors"][0]["path"] == ["category"]


QUERY_CATEGORY = """
    query ($id: ID, $slug: String, $channel: String, $slugLanguageCode: LanguageCodeEnum){
        category(
            id: $id,
            slug: $slug,
            slugLanguageCode: $slugLanguageCode
        ) {
            id
            name
            ancestors(first: 20) {
                edges {
                    node {
                        name
                    }
                }
            }
            children(first: 20) {
                edges {
                    node {
                        name
                    }
                }
            }
            products(first: 10, channel: $channel) {
                edges {
                    node {
                        id
                    }
                }
            }
        }
    }
"""


def test_category_query_by_id(user_api_client, product, channel_USD):
    category = Category.objects.first()
    variables = {
        "id": graphene.Node.to_global_id("Category", category.pk),
        "channel": channel_USD.slug,
    }

    response = user_api_client.post_graphql(QUERY_CATEGORY, variables=variables)
    content = get_graphql_content(response)
    category_data = content["data"]["category"]
    assert category_data is not None
    assert category_data["name"] == category.name
    assert len(category_data["ancestors"]["edges"]) == category.get_ancestors().count()
    assert len(category_data["children"]["edges"]) == category.get_children().count()


def test_category_query_with_ancestors(user_api_client, product, channel_USD):
    # given
    category = Category.objects.first()
    child = Category.objects.create(
        name="Child Category", slug="child-category", parent=category
    )

    # when
    variables = {
        "id": graphene.Node.to_global_id("Category", child.pk),
        "channel": channel_USD.slug,
    }
    response = user_api_client.post_graphql(QUERY_CATEGORY, variables=variables)
    content = get_graphql_content(response)
    category_data = content["data"]["category"]

    # then
    assert category_data is not None
    assert len(category_data["ancestors"]["edges"]) == child.get_ancestors().count()
    assert len(category_data["children"]["edges"]) == child.get_children().count()


QUERY_CATEGORY_ANCESTORS = """
    query (
        $id: ID!, $first: Int, $last: Int, $after: String, $before: String
    ) {
        category(id: $id) {
            ancestors(first: $first, last: $last, after: $after, before: $before) {
                totalCount
                pageInfo {
                    hasNextPage
                    hasPreviousPage
                    startCursor
                    endCursor
                }
                edges {
                    cursor
                    node {
                        slug
                    }
                }
            }
        }
    }
"""


def _create_category_chain(prefix, depth):
    chain = []
    for level in range(depth):
        chain.append(
            Category.objects.create(
                name=f"{prefix} {level}",
                slug=f"{prefix}-{level}",
                parent=chain[-1] if chain else None,
            )
        )
    return chain


@pytest.mark.parametrize(
    ("_case", "page", "expected", "has_next", "has_previous"),
    [
        ("first_all", {"first": 10}, slice(0, 4), False, False),
        ("first_exact", {"first": 4}, slice(0, 4), False, False),
        ("first_partial", {"first": 2}, slice(0, 2), True, False),
        ("last_all", {"last": 10}, slice(0, 4), False, False),
        ("last_partial", {"last": 2}, slice(2, 4), False, True),
        ("after", {"first": 2, "after": 1}, slice(2, 4), False, True),
        ("before", {"last": 2, "before": 2}, slice(0, 2), True, False),
    ],
)
def test_category_ancestors_pagination(
    _case, page, expected, has_next, has_previous, user_api_client
):
    # given
    *ancestors, category = _create_category_chain("chain", 5)
    _create_category_chain("other", 5)
    Category.objects.create(name="Sibling", slug="sibling", parent=ancestors[-1])
    cursors = [to_global_cursor([ancestor.pk]) for ancestor in ancestors]
    variables = {
        "id": graphene.Node.to_global_id("Category", category.pk),
        **{
            name: cursors[value] if name in ("after", "before") else value
            for name, value in page.items()
        },
    }

    # when
    response = user_api_client.post_graphql(QUERY_CATEGORY_ANCESTORS, variables)

    # then
    data = get_graphql_content(response)["data"]["category"]["ancestors"]
    assert data == {
        "totalCount": len(ancestors),
        "pageInfo": {
            "hasNextPage": has_next,
            "hasPreviousPage": has_previous,
            "startCursor": cursors[expected][0],
            "endCursor": cursors[expected][-1],
        },
        "edges": [
            {"cursor": cursor, "node": {"slug": ancestor.slug}}
            for cursor, ancestor in zip(
                cursors[expected], ancestors[expected], strict=True
            )
        ],
    }


@pytest.mark.parametrize("page", [{}, {"first": 0}, {"last": 0}])
def test_category_ancestors_page_info_without_page_size(page, user_api_client):
    # given
    query = """
        query ($id: ID!, $first: Int, $last: Int) {
            category(id: $id) {
                ancestors(first: $first, last: $last) {
                    totalCount
                    pageInfo {
                        hasNextPage
                        hasPreviousPage
                        startCursor
                        endCursor
                    }
                }
            }
        }
    """
    *ancestors, category = _create_category_chain("chain", 4)
    variables = {"id": graphene.Node.to_global_id("Category", category.pk), **page}

    # when
    response = user_api_client.post_graphql(query, variables)

    # then
    data = get_graphql_content(response)["data"]["category"]["ancestors"]
    assert data == {
        "totalCount": len(ancestors),
        "pageInfo": {
            "hasNextPage": False,
            "hasPreviousPage": False,
            "startCursor": None,
            "endCursor": None,
        },
    }


def test_category_ancestors_of_root_category(user_api_client, category):
    # given
    variables = {
        "id": graphene.Node.to_global_id("Category", category.pk),
        "first": 10,
    }

    # when
    response = user_api_client.post_graphql(QUERY_CATEGORY_ANCESTORS, variables)

    # then
    data = get_graphql_content(response)["data"]["category"]["ancestors"]
    assert data["totalCount"] == 0
    assert data["edges"] == []


def test_category_ancestors_first_and_last_provided(user_api_client, category):
    # given
    variables = {
        "id": graphene.Node.to_global_id("Category", category.pk),
        "first": 1,
        "last": 1,
    }

    # when
    response = user_api_client.post_graphql(QUERY_CATEGORY_ANCESTORS, variables)

    # then
    content = get_graphql_content_from_response(response)
    assert len(content["errors"]) == 1
    assert (
        content["errors"][0]["message"]
        == "Argument `last` cannot be combined with `first`."
    )


def test_category_ancestors_of_moved_category_are_ordered_by_pk(user_api_client):
    # given
    category = Category.objects.create(name="Older", slug="older")
    leaf = Category.objects.create(name="Leaf", slug="leaf", parent=category)
    new_root = Category.objects.create(name="Newer", slug="newer")
    category.refresh_from_db()
    category.parent = new_root
    category.save()
    variables = {
        "id": graphene.Node.to_global_id("Category", leaf.pk),
        "first": 10,
    }

    # when
    response = user_api_client.post_graphql(QUERY_CATEGORY_ANCESTORS, variables)

    # then
    data = get_graphql_content(response)["data"]["category"]["ancestors"]
    assert [edge["node"]["slug"] for edge in data["edges"]] == [
        category.slug,
        new_root.slug,
    ]


def test_category_ancestors_request_finishes_when_parents_form_a_cycle(
    user_api_client,
):
    # given
    root, middle, leaf = _create_category_chain("cycle", 3)
    Category.objects.filter(pk=root.pk).update(parent=leaf)
    variables = {
        "id": graphene.Node.to_global_id("Category", leaf.pk),
        "first": 10,
    }

    # when
    # Without the loader's cycle guard this request never returns.
    response = user_api_client.post_graphql(QUERY_CATEGORY_ANCESTORS, variables)

    # then
    data = get_graphql_content(response)["data"]["category"]["ancestors"]
    assert [edge["node"]["slug"] for edge in data["edges"]] == [
        root.slug,
        middle.slug,
        leaf.slug,
    ]


def test_category_ancestors_of_categories_sharing_a_tree(user_api_client):
    # given
    query = """
        query {
            categories(first: 10) {
                edges {
                    node {
                        slug
                        ancestors(first: 10) {
                            edges {
                                node {
                                    slug
                                }
                            }
                        }
                    }
                }
            }
        }
    """
    root = Category.objects.create(name="Root", slug="root")
    parent = Category.objects.create(name="Parent", slug="parent", parent=root)
    Category.objects.create(name="Child", slug="child", parent=parent)
    uncle = Category.objects.create(name="Uncle", slug="uncle", parent=root)
    Category.objects.create(name="Cousin", slug="cousin", parent=uncle)

    # when
    response = user_api_client.post_graphql(query)

    # then
    categories = get_graphql_content(response)["data"]["categories"]["edges"]
    ancestors_by_category = {
        category["node"]["slug"]: [
            edge["node"]["slug"] for edge in category["node"]["ancestors"]["edges"]
        ]
        for category in categories
    }
    assert ancestors_by_category == {
        "root": [],
        "parent": ["root"],
        "child": ["root", "parent"],
        "uncle": ["root"],
        "cousin": ["root", "uncle"],
    }


def test_category_ancestors_query_count_does_not_grow_with_products(
    user_api_client, product_list, channel_USD
):
    # given
    query = """
        query ($first: Int!, $channel: String!) {
            products(first: $first, channel: $channel) {
                edges {
                    node {
                        category {
                            ancestors(first: 3) {
                                edges {
                                    node {
                                        slug
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    """
    expected = []
    for index, product in enumerate(product_list):
        *ancestors, category = _create_category_chain(f"tree-{index}", 3)
        product.category = category
        product.save(update_fields=["category"])
        expected.append([ancestor.slug for ancestor in ancestors])
    # Warm up per-process caches so only the product count differs.
    user_api_client.post_graphql(query, {"first": 1, "channel": channel_USD.slug})

    # when
    with CaptureQueriesContext(connection) as single_product_queries:
        user_api_client.post_graphql(query, {"first": 1, "channel": channel_USD.slug})
    with CaptureQueriesContext(connection) as all_products_queries:
        response = user_api_client.post_graphql(
            query, {"first": len(product_list), "channel": channel_USD.slug}
        )

    # then
    products = get_graphql_content(response)["data"]["products"]["edges"]
    ancestors_by_product = [
        [
            edge["node"]["slug"]
            for edge in product["node"]["category"]["ancestors"]["edges"]
        ]
        for product in products
    ]
    assert sorted(ancestors_by_product) == sorted(expected)
    assert len(all_products_queries) == len(single_product_queries)


def test_category_query_invalid_id(user_api_client, product, channel_USD):
    category_id = "'"
    variables = {
        "id": category_id,
        "channel": channel_USD.slug,
    }
    response = user_api_client.post_graphql(QUERY_CATEGORY, variables)
    content = get_graphql_content_from_response(response)
    assert len(content["errors"]) == 1
    assert (
        content["errors"][0]["message"]
        == f"Invalid ID: {category_id}. Expected: Category."
    )
    assert content["data"]["category"] is None


def test_category_query_object_with_given_id_does_not_exist(
    user_api_client, product, channel_USD
):
    category_id = graphene.Node.to_global_id("Category", -1)
    variables = {
        "id": category_id,
        "channel": channel_USD.slug,
    }
    response = user_api_client.post_graphql(QUERY_CATEGORY, variables)
    content = get_graphql_content(response)
    assert content["data"]["category"] is None


def test_category_query_object_with_invalid_object_type(
    user_api_client, product, channel_USD
):
    category = Category.objects.first()
    category_id = graphene.Node.to_global_id("Product", category.pk)
    variables = {
        "id": category_id,
        "channel": channel_USD.slug,
    }
    response = user_api_client.post_graphql(QUERY_CATEGORY, variables)
    content = get_graphql_content(response)
    assert content["data"]["category"] is None


def test_category_query_doesnt_show_not_available_products(
    user_api_client, product, channel_USD
):
    category = Category.objects.first()
    variant = product.variants.get()
    # Set product as not visible due to lack of price.
    variant.channel_listings.update(price_amount=None)

    variables = {
        "id": graphene.Node.to_global_id("Category", category.pk),
        "channel": channel_USD.slug,
    }

    response = user_api_client.post_graphql(QUERY_CATEGORY, variables=variables)
    content = get_graphql_content(response)
    category_data = content["data"]["category"]
    assert category_data is not None
    assert category_data["name"] == category.name
    assert not category_data["products"]["edges"]


def test_category_query_description(user_api_client, product, channel_USD):
    category = Category.objects.first()
    description = dummy_editorjs("Test description.", json_format=True)
    category.description = dummy_editorjs("Test description.")
    category.save()
    variables = {
        "id": graphene.Node.to_global_id("Category", category.pk),
        "channel": channel_USD.slug,
    }
    query = """
    query ($id: ID, $slug: String){
        category(
            id: $id,
            slug: $slug,
        ) {
            id
            name
            description
            descriptionJson
        }
    }
    """
    response = user_api_client.post_graphql(query, variables=variables)
    content = get_graphql_content(response)
    category_data = content["data"]["category"]
    assert category_data["description"] == description
    assert category_data["descriptionJson"] == description


def test_category_query_without_description(user_api_client, product, channel_USD):
    category = Category.objects.first()
    category.save()
    variables = {
        "id": graphene.Node.to_global_id("Category", category.pk),
        "channel": channel_USD.slug,
    }
    query = """
    query ($id: ID, $slug: String){
        category(
            id: $id,
            slug: $slug,
        ) {
            id
            name
            description
            descriptionJson
        }
    }
    """
    response = user_api_client.post_graphql(query, variables=variables)
    content = get_graphql_content(response)
    category_data = content["data"]["category"]
    assert category_data["description"] is None
    assert category_data["descriptionJson"] == "{}"


def test_category_query_by_slug(user_api_client, product, channel_USD):
    category = Category.objects.first()
    variables = {"slug": category.slug, "channel": channel_USD.slug}
    response = user_api_client.post_graphql(QUERY_CATEGORY, variables=variables)
    content = get_graphql_content(response)
    category_data = content["data"]["category"]
    assert category_data is not None
    assert category_data["name"] == category.name
    assert len(category_data["ancestors"]["edges"]) == category.get_ancestors().count()
    assert len(category_data["children"]["edges"]) == category.get_children().count()


def test_category_query_by_translated_slug(
    user_api_client, category, category_translation_with_slug_pl, channel_USD
):
    variables = {
        "slug": category_translation_with_slug_pl.slug,
        "channel": channel_USD.slug,
        "slugLanguageCode": LanguageCodeEnum.PL.name,
    }
    response = user_api_client.post_graphql(QUERY_CATEGORY, variables=variables)
    content = get_graphql_content(response)
    data = content["data"]["category"]
    assert data is not None
    assert data["name"] == category.name


def test_category_query_error_when_id_and_slug_provided(
    user_api_client, product, graphql_log_handler, channel_USD
):
    # given
    handled_errors_logger = logging.getLogger("saleor.graphql.errors.handled")
    handled_errors_logger.setLevel(logging.DEBUG)
    category = Category.objects.first()
    variables = {
        "id": graphene.Node.to_global_id("Category", category.pk),
        "slug": category.slug,
        "channel": channel_USD.slug,
    }

    # when
    response = user_api_client.post_graphql(QUERY_CATEGORY, variables=variables)

    # then
    assert graphql_log_handler.messages == [
        "saleor.graphql.errors.handled[DEBUG].GraphQLError"
    ]
    content = get_graphql_content(response, ignore_errors=True)
    assert len(content["errors"]) == 1


def test_category_query_error_when_no_param(
    user_api_client, product, graphql_log_handler
):
    # given
    handled_errors_logger = logging.getLogger("saleor.graphql.errors.handled")
    handled_errors_logger.setLevel(logging.DEBUG)
    variables = {}

    # when
    response = user_api_client.post_graphql(QUERY_CATEGORY, variables=variables)

    # then
    assert graphql_log_handler.messages == [
        "saleor.graphql.errors.handled[DEBUG].GraphQLError"
    ]
    content = get_graphql_content(response, ignore_errors=True)
    assert len(content["errors"]) == 1


def test_query_category_product_only_visible_in_listings_as_customer(
    user_api_client, product_list, channel_USD
):
    # given
    category = Category.objects.first()

    product_list[0].channel_listings.all().update(visible_in_listings=False)

    product_count = Product.objects.count()

    variables = {
        "id": graphene.Node.to_global_id("Category", category.pk),
        "channel": channel_USD.slug,
    }

    # when
    response = user_api_client.post_graphql(QUERY_CATEGORY, variables=variables)

    # then
    content = get_graphql_content(response, ignore_errors=True)
    assert len(content["data"]["category"]["products"]["edges"]) == product_count - 1


def test_query_category_product_visible_in_listings_as_staff_without_manage_products(
    staff_api_client, product_list, channel_USD
):
    # given
    category = Category.objects.first()

    product_list[0].channel_listings.all().update(visible_in_listings=False)

    product_count = Product.objects.count()

    variables = {
        "id": graphene.Node.to_global_id("Category", category.pk),
        "channel": channel_USD.slug,
    }

    # when
    response = staff_api_client.post_graphql(QUERY_CATEGORY, variables=variables)

    # then
    content = get_graphql_content(response, ignore_errors=True)
    assert (
        len(content["data"]["category"]["products"]["edges"]) == product_count - 1
    )  # invisible doesn't count


def test_query_category_product_only_visible_in_listings_as_staff_with_perm(
    staff_api_client, product_list, permission_manage_products
):
    # given
    staff_api_client.user.user_permissions.add(permission_manage_products)

    category = Category.objects.first()

    product_list[0].channel_listings.all().update(visible_in_listings=False)

    product_count = Product.objects.count()

    variables = {"id": graphene.Node.to_global_id("Category", category.pk)}

    # when
    response = staff_api_client.post_graphql(QUERY_CATEGORY, variables=variables)

    # then
    content = get_graphql_content(response, ignore_errors=True)
    assert len(content["data"]["category"]["products"]["edges"]) == product_count


def test_query_category_product_only_visible_in_listings_as_app_without_manage_products(
    app_api_client, product_list, channel_USD
):
    # given
    category = Category.objects.first()

    product_list[0].channel_listings.all().update(visible_in_listings=False)

    product_count = Product.objects.count()

    variables = {
        "id": graphene.Node.to_global_id("Category", category.pk),
        "channel": channel_USD.slug,
    }

    # when
    response = app_api_client.post_graphql(QUERY_CATEGORY, variables=variables)

    # then
    content = get_graphql_content(response, ignore_errors=True)
    assert (
        len(content["data"]["category"]["products"]["edges"]) == product_count - 1
    )  # invisible doesn't count


def test_query_category_product_only_visible_in_listings_as_app_with_perm(
    app_api_client, product_list, permission_manage_products
):
    # given
    app_api_client.app.permissions.add(permission_manage_products)

    category = Category.objects.first()

    product_list[0].channel_listings.all().update(visible_in_listings=False)

    product_count = Product.objects.count()

    variables = {"id": graphene.Node.to_global_id("Category", category.pk)}

    # when
    response = app_api_client.post_graphql(QUERY_CATEGORY, variables=variables)

    # then
    content = get_graphql_content(response, ignore_errors=True)
    assert len(content["data"]["category"]["products"]["edges"]) == product_count


FETCH_CATEGORY_IMAGE_QUERY = """
    query fetchCategory($id: ID!, $size: Int, $format: ThumbnailFormatEnum){
        category(id: $id) {
            name
            backgroundImage(size: $size, format: $format) {
                url
                alt
            }
        }
    }
    """


def test_category_image_query_with_size_and_format_proxy_url_returned(
    user_api_client, non_default_category, media_root
):
    # given
    alt_text = "Alt text for an image."
    category = non_default_category
    background_mock = MagicMock(spec=File)
    background_mock.name = "image.jpg"
    category.background_image = background_mock
    category.background_image_alt = alt_text
    category.save(update_fields=["background_image", "background_image_alt"])

    format = ThumbnailFormatEnum.WEBP.name

    category_id = graphene.Node.to_global_id("Category", category.pk)
    variables = {
        "id": category_id,
        "size": 120,
        "format": format,
    }

    # when
    response = user_api_client.post_graphql(FETCH_CATEGORY_IMAGE_QUERY, variables)

    # then
    content = get_graphql_content(response)

    data = content["data"]["category"]
    assert data["backgroundImage"]["alt"] == alt_text
    assert (
        data["backgroundImage"]["url"]
        == f"https://example.com/thumbnail/{category_id}/128/{format.lower()}/"
    )


def test_category_image_query_with_size_proxy_url_returned(
    user_api_client, non_default_category, media_root
):
    # given
    alt_text = "Alt text for an image."
    category = non_default_category
    background_mock = MagicMock(spec=File)
    background_mock.name = "image.jpg"
    category.background_image = background_mock
    category.background_image_alt = alt_text
    category.save(update_fields=["background_image", "background_image_alt"])

    size = 128
    category_id = graphene.Node.to_global_id("Category", category.pk)
    variables = {
        "id": category_id,
        "size": size,
    }

    # when
    response = user_api_client.post_graphql(FETCH_CATEGORY_IMAGE_QUERY, variables)

    # then
    content = get_graphql_content(response)

    data = content["data"]["category"]
    assert data["backgroundImage"]["alt"] == alt_text
    assert (
        data["backgroundImage"]["url"]
        == f"https://example.com/thumbnail/{category_id}/{size}/"
    )


def test_category_image_query_with_size_thumbnail_url_returned(
    user_api_client, non_default_category, media_root
):
    # given
    alt_text = "Alt text for an image."
    category = non_default_category
    background_mock = MagicMock(spec=File)
    background_mock.name = "image.jpg"
    category.background_image = background_mock
    category.background_image_alt = alt_text
    category.save(update_fields=["background_image", "background_image_alt"])

    size = 128
    thumbnail_mock = MagicMock(spec=File)
    thumbnail_mock.name = "thumbnail_image.jpg"
    Thumbnail.objects.create(category=category, size=size, image=thumbnail_mock)

    category_id = graphene.Node.to_global_id("Category", category.pk)
    variables = {
        "id": category_id,
        "size": 120,
    }

    # when
    response = user_api_client.post_graphql(FETCH_CATEGORY_IMAGE_QUERY, variables)

    # then
    content = get_graphql_content(response)

    data = content["data"]["category"]
    assert data["backgroundImage"]["alt"] == alt_text
    assert (
        data["backgroundImage"]["url"]
        == f"https://example.com/media/thumbnails/{thumbnail_mock.name}"
    )


def test_category_image_query_zero_size_custom_format_provided_original_image_returned(
    user_api_client, non_default_category, media_root
):
    # given
    alt_text = "Alt text for an image."
    category = non_default_category
    background_mock = MagicMock(spec=File)
    background_mock.name = "image.jpg"
    category.background_image = background_mock
    category.background_image_alt = alt_text
    category.save(update_fields=["background_image", "background_image_alt"])

    format = ThumbnailFormatEnum.WEBP.name

    category_id = graphene.Node.to_global_id("Category", category.pk)
    variables = {
        "id": category_id,
        "format": format,
        "size": 0,
    }

    # when
    response = user_api_client.post_graphql(FETCH_CATEGORY_IMAGE_QUERY, variables)

    # then
    content = get_graphql_content(response)

    data = content["data"]["category"]
    assert data["backgroundImage"]["alt"] == alt_text
    expected_url = (
        f"https://example.com/media/category-backgrounds/{background_mock.name}"
    )
    assert data["backgroundImage"]["url"] == expected_url


def test_category_image_query_zero_size_value_original_image_returned(
    user_api_client, non_default_category, media_root
):
    # given
    alt_text = "Alt text for an image."
    category = non_default_category
    background_mock = MagicMock(spec=File)
    background_mock.name = "image.jpg"
    category.background_image = background_mock
    category.background_image_alt = alt_text
    category.save(update_fields=["background_image", "background_image_alt"])

    category_id = graphene.Node.to_global_id("Category", category.pk)
    variables = {
        "id": category_id,
        "size": 0,
    }

    # when
    response = user_api_client.post_graphql(FETCH_CATEGORY_IMAGE_QUERY, variables)

    # then
    content = get_graphql_content(response)

    data = content["data"]["category"]
    assert data["backgroundImage"]["alt"] == alt_text
    expected_url = (
        f"https://example.com/media/category-backgrounds/{background_mock.name}"
    )
    assert data["backgroundImage"]["url"] == expected_url


def test_category_image_query_without_associated_file(
    user_api_client, non_default_category
):
    # given
    category = non_default_category
    category_id = graphene.Node.to_global_id("Category", category.pk)
    variables = {"id": category_id}

    # when
    response = user_api_client.post_graphql(FETCH_CATEGORY_IMAGE_QUERY, variables)

    # then
    content = get_graphql_content(response)
    data = content["data"]["category"]
    assert data["name"] == category.name
    assert data["backgroundImage"] is None


def test_query_category_for_federation(api_client, non_default_category):
    category_id = graphene.Node.to_global_id("Category", non_default_category.pk)
    variables = {
        "representations": [
            {
                "__typename": "Category",
                "id": category_id,
            },
        ],
    }
    query = """
      query GetCategoryInFederation($representations: [_Any!]!) {
        _entities(representations: $representations) {
          __typename
          ... on Category {
            id
            name
          }
        }
      }
    """

    response = api_client.post_graphql(query, variables)
    content = get_graphql_content(response)
    assert content["data"]["_entities"] == [
        {
            "__typename": "Category",
            "id": category_id,
            "name": non_default_category.name,
        }
    ]


def test_query_products_no_channel_shipping_zones(
    staff_api_client, product, permission_manage_products, stock, channel_USD
):
    channel_USD.shipping_zones.clear()
    category = Category.objects.first()
    product = category.products.first()
    query = """
    query CategoryProducts($id: ID, $channel: String, $address: AddressInput) {
        category(id: $id) {
            products(first: 20, channel: $channel) {
                edges {
                    node {
                        id
                        name
                        isAvailable(address: $address)
                    }
                }
            }
        }
    }
    """
    staff_api_client.user.user_permissions.add(permission_manage_products)
    variables = {
        "id": graphene.Node.to_global_id("Category", category.id),
        "channel": channel_USD.slug,
        "address": {"country": "US"},
    }
    response = staff_api_client.post_graphql(query, variables)
    content = get_graphql_content(response)
    assert content["data"]["category"] is not None
    product_edges_data = content["data"]["category"]["products"]["edges"]
    assert len(product_edges_data) == category.products.count()
    product_data = product_edges_data[0]["node"]
    assert product_data["name"] == product.name
    assert product_data["isAvailable"] is False


def test_fetch_product_from_category_query(
    staff_api_client, product, permission_manage_products, stock, channel_USD
):
    category = Category.objects.first()
    product = category.products.first()
    query = """
    query CategoryProducts($id: ID, $channel: String, $address: AddressInput) {
        category(id: $id) {
            products(first: 20, channel: $channel) {
                edges {
                    node {
                        id
                        name
                        slug
                        thumbnail{
                            url
                            alt
                        }
                        media {
                            url
                        }
                        variants {
                            name
                            channelListings {
                                costPrice {
                                    amount
                                }
                            }
                        }
                        channelListings {
                            purchaseCost {
                                start {
                                    amount
                                }
                                stop {
                                    amount
                                }
                            }
                            margin {
                                start
                                stop
                            }
                        }
                        isAvailable(address: $address)
                        pricing(address: $address) {
                            priceRange {
                                start {
                                    gross {
                                        amount
                                        currency
                                    }
                                    net {
                                        amount
                                        currency
                                    }
                                    currency
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    """
    staff_api_client.user.user_permissions.add(permission_manage_products)
    variables = {
        "id": graphene.Node.to_global_id("Category", category.id),
        "channel": channel_USD.slug,
        "address": {"country": "US"},
    }
    response = staff_api_client.post_graphql(query, variables)
    content = get_graphql_content(response)
    assert content["data"]["category"] is not None
    product_edges_data = content["data"]["category"]["products"]["edges"]
    assert len(product_edges_data) == category.products.count()
    product_data = product_edges_data[0]["node"]
    assert product_data["name"] == product.name
    assert product_data["slug"] == product.slug

    variant = product.variants.first()
    variant_channel_listing = variant.channel_listings.filter(channel_id=channel_USD.id)
    purchase_cost, margin = get_product_costs_data(
        variant_channel_listing, channel_USD.currency_code
    )
    cost_start = product_data["channelListings"][0]["purchaseCost"]["start"]["amount"]
    cost_stop = product_data["channelListings"][0]["purchaseCost"]["stop"]["amount"]

    assert purchase_cost.start.amount == cost_start
    assert purchase_cost.stop.amount == cost_stop
    assert product_data["isAvailable"] is True
    assert margin[0] == product_data["channelListings"][0]["margin"]["start"]
    assert margin[1] == product_data["channelListings"][0]["margin"]["stop"]

    variant = product.variants.first()
    variant_channel_listing = variant.channel_listings.get(channel_id=channel_USD.id)
    variant_channel_data = product_data["variants"][0]["channelListings"][0]
    variant_cost = variant_channel_data["costPrice"]["amount"]

    assert variant_channel_listing.cost_price.amount == variant_cost
