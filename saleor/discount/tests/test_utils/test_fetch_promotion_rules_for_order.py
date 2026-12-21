from decimal import Decimal

import pytest
from django.conf import settings

from ... import RewardType, RewardValueType
from ...models import PromotionRule
from ...utils.promotion import fetch_promotion_rules_for_checkout_or_order


def test_fetch_promotion_rules_for_order(order, order_line_JPY, order_promotion_rule):
    # given
    rule = order_promotion_rule

    order.base_subtotal_amount = 100
    order.base_total_amount = 100
    order.save(update_fields=["base_subtotal_amount", "base_total_amount"])

    # when
    rules_per_promotion_id = fetch_promotion_rules_for_checkout_or_order(order)

    # then
    assert len(rules_per_promotion_id) == 1
    assert rules_per_promotion_id == [rule]


def test_fetch_promotion_rules_for_order_no_matching_rule(
    order,
    order_line_JPY,
    order_promotion_rule,
):
    # given
    order.base_subtotal_amount = 10
    order.base_total_amount = 10
    order.save(update_fields=["base_subtotal_amount", "base_total_amount"])

    # when
    rules_per_promotion_id = fetch_promotion_rules_for_checkout_or_order(order)

    # then
    assert not rules_per_promotion_id


def test_fetch_promotion_rules_for_order_relevant_channel_only(
    order, order_line_JPY, order_promotion_rule
):
    # given
    order_JPY = order_line_JPY.order
    promotion = order_promotion_rule.promotion
    order_predicate = {
        "discountedObjectPredicate": {"baseSubtotalPrice": {"range": {"gte": 0}}}
    }
    rule_1 = order_promotion_rule
    rule_1.order_predicate = order_predicate
    rule_1.save(update_fields=["order_predicate"])

    rule_2 = PromotionRule.objects.create(
        name="Another promotion rule",
        promotion=promotion,
        order_predicate=order_predicate,
        reward_value_type=RewardValueType.PERCENTAGE,
        reward_value=Decimal(10),
        reward_type=RewardType.SUBTOTAL_DISCOUNT,
    )
    rule_2.channels.add(order_JPY.channel)

    # when
    rules_per_promotion_id = fetch_promotion_rules_for_checkout_or_order(order_JPY)

    # then
    assert len(rules_per_promotion_id) == 1
    assert rules_per_promotion_id == [rule_2]


def test_fetch_promotion_rules_for_checkout_inner_or_operator(
    order, order_line_JPY, order_promotion_rule
):
    # given
    rule = order_promotion_rule
    rule.order_predicate = {
        "discountedObjectPredicate": {
            "OR": [
                {"baseTotalPrice": {"range": {"gte": "10"}}},
                {"baseSubtotalPrice": {"range": {"gte": "10"}}},
            ]
        }
    }
    rule.save(update_fields=["order_predicate"])

    order.base_subtotal_amount = 100
    order.base_total_amount = 100
    order.save(update_fields=["base_subtotal_amount", "base_total_amount"])

    # when
    rules_per_promotion_id = fetch_promotion_rules_for_checkout_or_order(order)

    # then
    assert len(rules_per_promotion_id) == 1
    assert rules_per_promotion_id == [rule]


@pytest.mark.parametrize(
    ("_case", "price_filter", "expects_rule"),
    [
        ("matching_range", {"range": {"gte": 20}}, True),
        ("not_matching_range", {"range": {"lte": 20}}, False),
        ("empty_range", {"range": {}}, False),
        ("range_without_bounds", {"range": {"gte": None, "lte": None}}, False),
    ],
)
def test_fetch_promotion_rules_for_order_using_replica(
    _case, price_filter, expects_rule, order, order_line_JPY, order_promotion_rule
):
    """Evaluate the order predicate on the replica, including filters matching nothing.

    A price filter that resolves to an empty queryset used to raise
    `ValueError: Subqueries aren't allowed across different databases`.
    """
    # given
    rule = order_promotion_rule
    rule.order_predicate = {
        "discountedObjectPredicate": {"baseSubtotalPrice": price_filter}
    }
    rule.save(update_fields=["order_predicate"])

    order.base_subtotal_amount = 100
    order.base_total_amount = 100
    order.save(update_fields=["base_subtotal_amount", "base_total_amount"])

    # when
    rules = fetch_promotion_rules_for_checkout_or_order(
        order, database_connection_name=settings.DATABASE_CONNECTION_REPLICA_NAME
    )

    # then
    assert rules == ([rule] if expects_rule else [])
