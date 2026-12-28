import datetime

import graphene
import pytest
from django.utils import timezone

from .....discount import DiscountValueType, VoucherType
from .....discount.models import Voucher, VoucherChannelListing, VoucherCode
from ....core.enums import OrderDirection
from ....tests.utils import (
    assert_no_permission,
    get_graphql_content,
    get_graphql_content_from_response,
)
from ...enums import DiscountStatusEnum, VoucherDiscountType
from ...sorters import VoucherSortField

QUERY_VOUCHERS = """
    query Vouchers(
        $where: VoucherWhereInput
        $filter: VoucherFilterInput
        $search: String
        $channel: String
        $sortBy: VoucherSortingInput
    ) {
        vouchers(
            first: 10
            where: $where
            filter: $filter
            search: $search
            channel: $channel
            sortBy: $sortBy
        ) {
            totalCount
            edges {
                node {
                    id
                    name
                }
            }
        }
    }
"""

NOW = timezone.now()


@pytest.fixture
def vouchers_for_where(db, channel_USD, channel_PLN):
    """Create vouchers that differ in every field supported by the where input.

    | index | status    | discount type        | times used | channels |
    |-------|-----------|----------------------|------------|----------|
    | 0     | active    | fixed                | 3 (1 + 2)  | USD, PLN |
    | 1     | expired   | percentage           | 5          | USD      |
    | 2     | scheduled | fixed, for shipping  | 0          | PLN      |
    | 3     | active    | percentage           | no codes   | none     |
    """
    vouchers = Voucher.objects.bulk_create(
        [
            Voucher(
                name="Spring sale",
                external_reference="ref-0",
                metadata={"season": "spring", "tier": "gold"},
                start_date=NOW - datetime.timedelta(days=10),
                discount_value_type=DiscountValueType.FIXED,
            ),
            Voucher(
                name="Summer sale",
                external_reference="ref-1",
                metadata={"season": "summer"},
                start_date=NOW - datetime.timedelta(days=20),
                end_date=NOW - datetime.timedelta(days=5),
                discount_value_type=DiscountValueType.PERCENTAGE,
            ),
            Voucher(
                name="Free delivery",
                external_reference="ref-2",
                metadata={"tier": "gold"},
                start_date=NOW + datetime.timedelta(days=10),
                type=VoucherType.SHIPPING,
                discount_value_type=DiscountValueType.FIXED,
            ),
            Voucher(
                name="Without codes",
                start_date=NOW - datetime.timedelta(days=30),
                discount_value_type=DiscountValueType.PERCENTAGE,
            ),
        ]
    )
    VoucherCode.objects.bulk_create(
        [
            VoucherCode(code="SPRING-A", voucher=vouchers[0], used=1),
            VoucherCode(code="SPRING-B", voucher=vouchers[0], used=2),
            VoucherCode(code="SUMMER", voucher=vouchers[1], used=5),
            VoucherCode(code="DELIVERY", voucher=vouchers[2], used=0),
        ]
    )
    VoucherChannelListing.objects.bulk_create(
        [
            VoucherChannelListing(
                voucher=voucher,
                channel=channel,
                discount_value=10,
                currency=channel.currency_code,
            )
            for voucher, channel in [
                (vouchers[0], channel_USD),
                (vouchers[0], channel_PLN),
                (vouchers[1], channel_USD),
                (vouchers[2], channel_PLN),
            ]
        ]
    )
    return vouchers


def assert_vouchers_returned(response, vouchers, indexes):
    """Assert that exactly the vouchers under given indexes are returned."""
    data = get_graphql_content(response)["data"]["vouchers"]
    returned_ids = [edge["node"]["id"] for edge in data["edges"]]
    expected_ids = [
        graphene.Node.to_global_id("Voucher", vouchers[index].pk) for index in indexes
    ]
    assert sorted(returned_ids) == sorted(expected_ids)
    assert data["totalCount"] == len(expected_ids)


def test_filter_by_ids(
    vouchers_for_where, staff_api_client, permission_manage_discounts
):
    # given
    indexes = [0, 2]
    ids = [
        graphene.Node.to_global_id("Voucher", vouchers_for_where[index].pk)
        for index in indexes
    ]

    # when
    response = staff_api_client.post_graphql(
        QUERY_VOUCHERS,
        {"where": {"ids": ids}},
        permissions=[permission_manage_discounts],
    )

    # then
    assert_vouchers_returned(response, vouchers_for_where, indexes)


@pytest.mark.parametrize(("_case", "ids"), [("null", None), ("empty list", [])])
def test_filter_by_empty_ids(
    _case, ids, vouchers_for_where, staff_api_client, permission_manage_discounts
):
    # when
    response = staff_api_client.post_graphql(
        QUERY_VOUCHERS,
        {"where": {"ids": ids}},
        permissions=[permission_manage_discounts],
    )

    # then
    assert_vouchers_returned(response, vouchers_for_where, [])


@pytest.mark.parametrize(
    ("_case", "external_reference", "indexes"),
    [
        ("eq", {"eq": "ref-1"}, [1]),
        ("eq without match", {"eq": "non-existing"}, []),
        ("eq null returns vouchers without a reference", {"eq": None}, [3]),
        ("one of", {"oneOf": ["ref-0", "ref-2", "non-existing"]}, [0, 2]),
        ("empty one of", {"oneOf": []}, []),
        ("empty input", {}, []),
        ("null", None, []),
    ],
)
def test_filter_by_external_reference(
    _case,
    external_reference,
    indexes,
    vouchers_for_where,
    staff_api_client,
    permission_manage_discounts,
):
    # when
    response = staff_api_client.post_graphql(
        QUERY_VOUCHERS,
        {"where": {"externalReference": external_reference}},
        permissions=[permission_manage_discounts],
    )

    # then
    assert_vouchers_returned(response, vouchers_for_where, indexes)


@pytest.mark.parametrize(
    ("_case", "metadata", "indexes"),
    [
        ("key only", {"key": "season"}, [0, 1]),
        ("eq", {"key": "season", "value": {"eq": "summer"}}, [1]),
        (
            "one of",
            {"key": "season", "value": {"oneOf": ["spring", "summer"]}},
            [0, 1],
        ),
        ("value of another key", {"key": "tier", "value": {"eq": "summer"}}, []),
        ("unknown key", {"key": "non-existing"}, []),
        ("null", None, []),
    ],
)
def test_filter_by_metadata(
    _case,
    metadata,
    indexes,
    vouchers_for_where,
    staff_api_client,
    permission_manage_discounts,
):
    # when
    response = staff_api_client.post_graphql(
        QUERY_VOUCHERS,
        {"where": {"metadata": metadata}},
        permissions=[permission_manage_discounts],
    )

    # then
    assert_vouchers_returned(response, vouchers_for_where, indexes)


@pytest.mark.parametrize(
    ("_case", "status", "indexes"),
    [
        ("active", {"eq": DiscountStatusEnum.ACTIVE.name}, [0, 3]),
        ("expired", {"eq": DiscountStatusEnum.EXPIRED.name}, [1]),
        ("scheduled", {"eq": DiscountStatusEnum.SCHEDULED.name}, [2]),
        (
            "one of",
            {
                "oneOf": [
                    DiscountStatusEnum.EXPIRED.name,
                    DiscountStatusEnum.SCHEDULED.name,
                ]
            },
            [1, 2],
        ),
        ("eq null", {"eq": None}, []),
        ("empty one of", {"oneOf": []}, []),
        ("empty input", {}, []),
        ("null", None, []),
    ],
)
def test_filter_by_status(
    _case,
    status,
    indexes,
    vouchers_for_where,
    staff_api_client,
    permission_manage_discounts,
):
    # when
    response = staff_api_client.post_graphql(
        QUERY_VOUCHERS,
        {"where": {"status": status}},
        permissions=[permission_manage_discounts],
    )

    # then
    assert_vouchers_returned(response, vouchers_for_where, indexes)


@pytest.mark.parametrize(
    ("_case", "discount_type", "indexes"),
    [
        ("fixed", {"eq": VoucherDiscountType.FIXED.name}, [0, 2]),
        ("percentage", {"eq": VoucherDiscountType.PERCENTAGE.name}, [1, 3]),
        ("shipping", {"eq": VoucherDiscountType.SHIPPING.name}, [2]),
        (
            "one of",
            {
                "oneOf": [
                    VoucherDiscountType.PERCENTAGE.name,
                    VoucherDiscountType.SHIPPING.name,
                ]
            },
            [1, 2, 3],
        ),
        ("eq null", {"eq": None}, []),
        ("empty one of", {"oneOf": []}, []),
        ("empty input", {}, []),
        ("null", None, []),
    ],
)
def test_filter_by_discount_type(
    _case,
    discount_type,
    indexes,
    vouchers_for_where,
    staff_api_client,
    permission_manage_discounts,
):
    # when
    response = staff_api_client.post_graphql(
        QUERY_VOUCHERS,
        {"where": {"discountType": discount_type}},
        permissions=[permission_manage_discounts],
    )

    # then
    assert_vouchers_returned(response, vouchers_for_where, indexes)


@pytest.mark.parametrize(
    ("_case", "start_date", "indexes"),
    [
        (
            "eq",
            {"eq": (NOW - datetime.timedelta(days=10)).isoformat()},
            [0],
        ),
        (
            "one of",
            {
                "oneOf": [
                    (NOW - datetime.timedelta(days=10)).isoformat(),
                    (NOW - datetime.timedelta(days=20)).isoformat(),
                ]
            },
            [0, 1],
        ),
        ("gte", {"range": {"gte": NOW.isoformat()}}, [2]),
        (
            "lte",
            {"range": {"lte": (NOW - datetime.timedelta(days=15)).isoformat()}},
            [1, 3],
        ),
        (
            "gte and lte",
            {
                "range": {
                    "gte": (NOW - datetime.timedelta(days=25)).isoformat(),
                    "lte": NOW.isoformat(),
                }
            },
            [0, 1],
        ),
        ("empty range", {"range": {}}, []),
        ("eq null", {"eq": None}, []),
        ("empty input", {}, []),
        ("null", None, []),
    ],
)
def test_filter_by_start_date(
    _case,
    start_date,
    indexes,
    vouchers_for_where,
    staff_api_client,
    permission_manage_discounts,
):
    # when
    response = staff_api_client.post_graphql(
        QUERY_VOUCHERS,
        {"where": {"startDate": start_date}},
        permissions=[permission_manage_discounts],
    )

    # then
    assert_vouchers_returned(response, vouchers_for_where, indexes)


@pytest.mark.parametrize(
    ("_case", "times_used", "indexes"),
    [
        ("eq sums usage of all codes", {"eq": 3}, [0]),
        ("eq zero includes vouchers without codes", {"eq": 0}, [2, 3]),
        ("one of", {"oneOf": [3, 5]}, [0, 1]),
        ("gte", {"range": {"gte": 3}}, [0, 1]),
        ("lte", {"range": {"lte": 3}}, [0, 2, 3]),
        ("gte and lte", {"range": {"gte": 1, "lte": 4}}, [0]),
        ("empty range", {"range": {}}, []),
        ("eq null", {"eq": None}, []),
        ("empty input", {}, []),
        ("null", None, []),
    ],
)
def test_filter_by_times_used(
    _case,
    times_used,
    indexes,
    vouchers_for_where,
    staff_api_client,
    permission_manage_discounts,
):
    # when
    response = staff_api_client.post_graphql(
        QUERY_VOUCHERS,
        {"where": {"timesUsed": times_used}},
        permissions=[permission_manage_discounts],
    )

    # then
    assert_vouchers_returned(response, vouchers_for_where, indexes)


@pytest.mark.parametrize(
    ("_case", "where", "indexes"),
    [
        ("omitted fields return everything", {}, [0, 1, 2, 3]),
        (
            "multiple fields",
            {
                "timesUsed": {"range": {"gte": 3}},
                "discountType": {"eq": VoucherDiscountType.FIXED.name},
            },
            [0],
        ),
        (
            "AND",
            {
                "AND": [
                    {"metadata": {"key": "season"}},
                    {"metadata": {"key": "tier", "value": {"eq": "gold"}}},
                ]
            },
            [0],
        ),
        (
            "AND with usage and status",
            {
                "AND": [
                    {"timesUsed": {"range": {"gte": 3}}},
                    {"status": {"eq": DiscountStatusEnum.EXPIRED.name}},
                ]
            },
            [1],
        ),
        (
            "OR with usage, status and reference",
            {
                "OR": [
                    {"timesUsed": {"eq": 3}},
                    {"status": {"eq": DiscountStatusEnum.SCHEDULED.name}},
                    {"externalReference": {"eq": "ref-1"}},
                ]
            },
            [0, 1, 2],
        ),
        (
            "OR with a condition that never matches",
            {"OR": [{"timesUsed": None}, {"timesUsed": {"eq": 5}}]},
            [1],
        ),
        (
            "OR nested in AND",
            {
                "AND": [
                    {"metadata": {"key": "tier", "value": {"eq": "gold"}}},
                    {
                        "OR": [
                            {"timesUsed": {"range": {"gte": 5}}},
                            {"startDate": {"range": {"gte": NOW.isoformat()}}},
                        ]
                    },
                ]
            },
            [2],
        ),
    ],
)
def test_combine_conditions(
    _case,
    where,
    indexes,
    vouchers_for_where,
    staff_api_client,
    permission_manage_discounts,
):
    # when
    response = staff_api_client.post_graphql(
        QUERY_VOUCHERS,
        {"where": where},
        permissions=[permission_manage_discounts],
    )

    # then
    assert_vouchers_returned(response, vouchers_for_where, indexes)


@pytest.mark.parametrize(
    ("_case", "where", "indexes"),
    [
        ("single condition", {"timesUsed": {"range": {"gte": 0}}}, [0, 2]),
        (
            "OR",
            {
                "OR": [
                    {"status": {"eq": DiscountStatusEnum.ACTIVE.name}},
                    {"timesUsed": {"eq": 5}},
                    {"metadata": {"key": "tier"}},
                ]
            },
            [0, 2],
        ),
    ],
)
def test_with_channel(
    _case,
    where,
    indexes,
    vouchers_for_where,
    staff_api_client,
    permission_manage_discounts,
    channel_PLN,
):
    # when
    response = staff_api_client.post_graphql(
        QUERY_VOUCHERS,
        {"where": where, "channel": channel_PLN.slug},
        permissions=[permission_manage_discounts],
    )

    # then
    assert_vouchers_returned(response, vouchers_for_where, indexes)


def test_with_sorting(
    vouchers_for_where, staff_api_client, permission_manage_discounts
):
    # given
    variables = {
        "where": {
            "OR": [
                {"timesUsed": {"range": {"gte": 3}}},
                {"externalReference": {"eq": "ref-2"}},
            ]
        },
        "sortBy": {
            "field": VoucherSortField.START_DATE.name,
            "direction": OrderDirection.DESC.name,
        },
    }

    # when
    response = staff_api_client.post_graphql(
        QUERY_VOUCHERS, variables, permissions=[permission_manage_discounts]
    )

    # then
    data = get_graphql_content(response)["data"]["vouchers"]
    assert [edge["node"]["name"] for edge in data["edges"]] == [
        vouchers_for_where[2].name,
        vouchers_for_where[0].name,
        vouchers_for_where[1].name,
    ]


@pytest.mark.parametrize(
    ("_case", "search", "where", "indexes"),
    [
        ("name", "Summer sale", None, [1]),
        ("code", "SPRING-B", None, [0]),
        ("part of the name", "sale", None, [0, 1]),
        ("no match", "non-existing", None, []),
        ("empty", "", None, [0, 1, 2, 3]),
        ("null", None, None, [0, 1, 2, 3]),
        ("with where", "sale", {"timesUsed": {"eq": 5}}, [1]),
    ],
)
def test_search(
    _case,
    search,
    where,
    indexes,
    vouchers_for_where,
    staff_api_client,
    permission_manage_discounts,
):
    # when
    response = staff_api_client.post_graphql(
        QUERY_VOUCHERS,
        {"search": search, "where": where},
        permissions=[permission_manage_discounts],
    )

    # then
    assert_vouchers_returned(response, vouchers_for_where, indexes)


def test_with_filter_and_where(
    vouchers_for_where, staff_api_client, permission_manage_discounts
):
    # given
    variables = {
        "filter": {"search": "sale"},
        "where": {"externalReference": {"eq": "ref-0"}},
    }

    # when
    response = staff_api_client.post_graphql(
        QUERY_VOUCHERS, variables, permissions=[permission_manage_discounts]
    )

    # then
    content = get_graphql_content_from_response(response)
    assert len(content["errors"]) == 1
    assert content["errors"][0]["message"] == (
        "Only one filtering argument (filter or where) can be specified."
    )
    assert content["data"]["vouchers"] is None


@pytest.mark.parametrize(
    ("_case", "where"),
    [
        ("external reference", {"externalReference": {"eq": "a", "oneOf": ["b"]}}),
        (
            "status",
            {
                "status": {
                    "eq": DiscountStatusEnum.ACTIVE.name,
                    "oneOf": [DiscountStatusEnum.EXPIRED.name],
                }
            },
        ),
        ("times used", {"timesUsed": {"eq": 1, "range": {"gte": 2}}}),
    ],
)
def test_with_multiple_operators_for_one_field(
    _case, where, vouchers_for_where, staff_api_client, permission_manage_discounts
):
    # when
    response = staff_api_client.post_graphql(
        QUERY_VOUCHERS, {"where": where}, permissions=[permission_manage_discounts]
    )

    # then
    content = get_graphql_content_from_response(response)
    assert len(content["errors"]) == 1
    assert "Only one option can be specified." in content["errors"][0]["message"]
    assert content["data"]["vouchers"] is None


@pytest.mark.parametrize(
    ("_case", "client_fixture", "permission_fixture", "is_allowed"),
    [
        ("unauthenticated", "api_client", None, False),
        ("customer", "user_api_client", None, False),
        ("staff without permission", "staff_api_client", None, False),
        ("app without permission", "app_api_client", None, False),
        (
            "staff with permission",
            "staff_api_client",
            "permission_manage_discounts",
            True,
        ),
        ("app with permission", "app_api_client", "permission_manage_discounts", True),
    ],
)
def test_authorization(
    _case, client_fixture, permission_fixture, is_allowed, vouchers_for_where, request
):
    # given
    client = request.getfixturevalue(client_fixture)
    permissions = (
        [request.getfixturevalue(permission_fixture)] if permission_fixture else None
    )
    variables = {"where": {"externalReference": {"eq": "ref-0"}}}

    # when
    response = client.post_graphql(QUERY_VOUCHERS, variables, permissions=permissions)

    # then
    if is_allowed:
        assert_vouchers_returned(response, vouchers_for_where, [0])
    else:
        assert_no_permission(response)
        content = get_graphql_content_from_response(response)
        assert content["data"]["vouchers"] is None
