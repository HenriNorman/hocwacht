"""Routing rule evaluator tests.

The evaluator is a pure function: it receives a rule and an event view and
returns a boolean.  Nothing here touches the database or the network.
"""

from __future__ import annotations

from typing import ClassVar
from uuid import UUID, uuid4

import pytest

from hocwacht.services.routing.routing_rule_evaluator import (
    EventView,
    matches,
    select_matching_rules,
)

SOURCE_ID = uuid4()
OTHER_SOURCE_ID = uuid4()
DESTINATION_ID = uuid4()

PAYLOAD = {
    "data": {
        "status": "paid",
        "amount": 100,
        "tags": ["a", "b"],
        "meta": {"k": "v"},
    },
    "text": "hello world",
    "items": [{"sku": "A"}, {"sku": "B"}],
}


def _event(
    *,
    event_type: str = "payment.succeeded",
    source_id: UUID = SOURCE_ID,
    payload: object = PAYLOAD,
) -> EventView:
    return EventView(source_id=source_id, event_type=event_type, payload=payload)


def _rule(
    *,
    source_id: UUID | None = None,
    event_type_pattern: str | None = "*",
    conditions: list[dict[str, object]] | None = None,
    priority: int = 0,
    stop_on_match: bool = False,
    enabled: bool = True,
    destination_id: UUID = DESTINATION_ID,
) -> dict[str, object]:
    return {
        "id": uuid4(),
        "source_id": source_id,
        "destination_id": destination_id,
        "event_type_pattern": event_type_pattern,
        "conditions": conditions or [],
        "priority": priority,
        "stop_on_match": stop_on_match,
        "enabled": enabled,
    }


@pytest.mark.parametrize(
    ("operator", "field", "value", "expected"),
    [
        ("eq", "data.status", "paid", True),
        ("eq", "data.status", "failed", False),
        ("eq", "data.amount", 100, True),
        ("eq", "data.missing", None, False),
        ("ne", "data.status", "failed", True),
        ("ne", "data.status", "paid", False),
        ("ne", "data.missing", "x", False),
        ("in", "data.status", ["paid", "refunded"], True),
        ("in", "data.status", ["failed", "refunded"], False),
        ("in", "data.missing", ["paid"], False),
        ("exists", "data.meta", None, True),
        ("exists", "data.missing", None, False),
        ("exists", "data.meta", False, False),
        ("exists", "data.missing", False, True),
        ("gt", "data.amount", 50, True),
        ("gt", "data.amount", 150, False),
        ("gt", "data.status", 1, False),
        ("lt", "data.amount", 150, True),
        ("lt", "data.amount", 50, False),
        ("lt", "data.status", 1, False),
        ("contains", "data.tags", "a", True),
        ("contains", "data.tags", "z", False),
        ("contains", "text", "world", True),
        ("contains", "text", "mars", False),
        ("contains", "data.meta", "k", True),
        ("contains", "data.meta", "nope", False),
        ("contains", "data.missing", "x", False),
    ],
)
def test_every_operator(
    operator: str, field: str, value: object, expected: bool
) -> None:
    rule = _rule(conditions=[{"field": field, "op": operator, "value": value}])

    assert matches(rule, _event()) is expected


def test_multiple_conditions_are_combined_with_and() -> None:
    matching = _rule(
        conditions=[
            {"field": "data.status", "op": "eq", "value": "paid"},
            {"field": "data.amount", "op": "gt", "value": 50},
        ]
    )
    failing = _rule(
        conditions=[
            {"field": "data.status", "op": "eq", "value": "paid"},
            {"field": "data.amount", "op": "gt", "value": 500},
        ]
    )

    assert matches(matching, _event()) is True
    assert matches(failing, _event()) is False


def test_an_empty_condition_list_matches_every_payload() -> None:
    assert matches(_rule(conditions=[]), _event()) is True


def test_nested_list_indexes_are_addressable() -> None:
    rule = _rule(conditions=[{"field": "items.0.sku", "op": "eq", "value": "A"}])

    assert matches(rule, _event()) is True


@pytest.mark.parametrize(
    ("pattern", "event_type", "expected"),
    [
        ("push", "push", True),
        ("push", "pull", False),
        ("payment.*", "payment.succeeded", True),
        ("payment.*", "invoice.paid", False),
        ("*", "anything", True),
        (None, "anything", True),
        ("", "anything", True),
        ("Push", "push", False),
    ],
)
def test_event_type_patterns(
    pattern: str | None, event_type: str, expected: bool
) -> None:
    assert (
        matches(_rule(event_type_pattern=pattern), _event(event_type=event_type))
        is expected
    )


def test_a_null_source_on_a_rule_matches_any_source() -> None:
    assert matches(_rule(source_id=None), _event(source_id=OTHER_SOURCE_ID)) is True


def test_a_specific_source_must_match() -> None:
    assert matches(_rule(source_id=SOURCE_ID), _event(source_id=SOURCE_ID)) is True
    assert (
        matches(_rule(source_id=OTHER_SOURCE_ID), _event(source_id=SOURCE_ID)) is False
    )


def test_disabled_rules_never_match() -> None:
    assert matches(_rule(enabled=False), _event()) is False


def test_unknown_operator_is_not_a_match_and_does_not_raise() -> None:
    rule = _rule(conditions=[{"field": "data.status", "op": "regex", "value": ".*"}])

    assert matches(rule, _event()) is False


@pytest.mark.parametrize(
    "conditions",
    [
        None,
        {"field": "data.status", "op": "eq", "value": "paid"},
        [{"field": "data.status", "value": "paid"}],
        [{"op": "eq", "value": "paid"}],
        [{"field": "data.status", "op": "in", "value": "paid"}],
    ],
)
def test_malformed_conditions_do_not_match(conditions: object) -> None:
    rule = _rule()
    rule["conditions"] = conditions

    assert matches(rule, _event()) is False


def test_non_mapping_payloads_only_match_rules_without_conditions() -> None:
    assert matches(_rule(), _event(payload=[1, 2, 3])) is True
    assert (
        matches(
            _rule(conditions=[{"field": "data.status", "op": "eq", "value": "paid"}]),
            _event(payload=[1, 2, 3]),
        )
        is False
    )


def test_select_orders_by_ascending_priority() -> None:
    low = _rule(priority=20)
    high = _rule(priority=10)

    selected = select_matching_rules([low, high], _event())

    assert [rule["priority"] for rule in selected] == [10, 20]


def test_stop_on_match_prevents_later_rules_from_firing() -> None:
    first = _rule(priority=1, stop_on_match=True)
    second = _rule(priority=2)

    selected = select_matching_rules([second, first], _event())

    assert selected == [first]


def test_select_skips_non_matching_and_disabled_rules() -> None:
    matching = _rule(priority=1)
    disabled = _rule(priority=2, enabled=False)
    wrong_source = _rule(priority=3, source_id=OTHER_SOURCE_ID)
    wrong_type = _rule(priority=4, event_type_pattern="invoice.paid")

    selected = select_matching_rules(
        [matching, disabled, wrong_source, wrong_type], _event()
    )

    assert selected == [matching]


def test_select_accepts_orm_like_objects() -> None:
    class Rule:
        id = uuid4()
        source_id = None
        destination_id = DESTINATION_ID
        event_type_pattern = "*"
        conditions: ClassVar[list[dict[str, object]]] = [
            {"field": "data.status", "op": "eq", "value": "paid"}
        ]
        priority = 0
        stop_on_match = False
        enabled = True

    assert matches(Rule(), _event()) is True
    assert select_matching_rules([Rule()], _event())
