"""Pure routing rule evaluation.

Rules are evaluated against the canonical event (``source_id``, ``event_type``,
and the stored JSON ``payload``), never against a provider-specific transformed
payload.  The functions here perform no I/O so they can be exhaustively tested
and reused by ingestion, replay, and dry-run tooling.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Any
from uuid import UUID

_MISSING = object()
_NUMERIC_TYPES = (int, float)


@dataclass(frozen=True, slots=True)
class EventView:
    """The canonical fields a rule may inspect."""

    source_id: UUID | None
    event_type: str
    payload: Any


def matches(rule: Any, event: EventView) -> bool:
    """Return whether ``rule`` matches ``event``.

    A malformed rule is treated as a non-match rather than an error so a single
    bad row can never fail webhook ingestion.
    """
    try:
        return _matches(rule, event)
    except Exception:  # noqa: BLE001 - one bad rule must not break ingestion
        return False


def select_matching_rules(rules: Sequence[Any], event: EventView) -> list[Any]:
    """Return matching rules in priority order, honouring ``stop_on_match``.

    Rules are sorted by ascending ``priority`` (lower numbers run first).  When
    a matching rule sets ``stop_on_match``, later rules are skipped.
    """
    selected: list[Any] = []
    for rule in sorted(rules, key=_priority):
        if not matches(rule, event):
            continue
        selected.append(rule)
        if bool(_get(rule, "stop_on_match", False)):
            break
    return selected


def _matches(rule: Any, event: EventView) -> bool:
    if not bool(_get(rule, "enabled", True)):
        return False

    rule_source = _get(rule, "source_id", None)
    if rule_source is not None and (
        event.source_id is None or str(rule_source) != str(event.source_id)
    ):
        return False

    pattern = _get(rule, "event_type_pattern", "*")
    if not _event_type_matches(pattern, event.event_type):
        return False

    return _conditions_match(_get(rule, "conditions", []), event.payload)


def _event_type_matches(pattern: Any, event_type: str) -> bool:
    if pattern is None:
        return True
    if not isinstance(pattern, str):
        return False
    candidate = pattern.strip()
    if not candidate or candidate == "*":
        return True
    return fnmatchcase(event_type, candidate)


def _conditions_match(conditions: Any, payload: Any) -> bool:
    if conditions is None:
        return False
    if not isinstance(conditions, list):
        return False
    for condition in conditions:
        if not _condition_matches(condition, payload):
            return False
    return True


def _condition_matches(condition: Any, payload: Any) -> bool:
    if not isinstance(condition, Mapping):
        return False

    field = condition.get("field")
    operator = condition.get("op")
    expected = condition.get("value")

    if not isinstance(field, str) or not field.strip():
        return False
    if not isinstance(operator, str):
        return False

    value = _resolve(payload, field.strip())
    normalised_operator = operator.strip().lower()

    if normalised_operator == "eq":
        return value is not _MISSING and value == expected
    if normalised_operator == "ne":
        return value is not _MISSING and value != expected
    if normalised_operator == "in":
        if not isinstance(expected, list):
            return False
        return value is not _MISSING and value in expected
    if normalised_operator == "exists":
        if expected is not None and not isinstance(expected, bool):
            return False
        present = value is not _MISSING and value is not None
        return present if expected is not False else not present
    if normalised_operator in {"gt", "lt"}:
        if not _is_number(expected) or not _is_number(value):
            return False
        return value > expected if normalised_operator == "gt" else value < expected
    if normalised_operator == "contains":
        return _contains(value, expected)

    return False


def _contains(value: Any, expected: Any) -> bool:
    if value is _MISSING or value is None:
        return False
    if isinstance(value, str):
        return isinstance(expected, str) and expected in value
    if isinstance(value, (list, tuple)):
        return expected in value
    if isinstance(value, Mapping):
        return expected in value
    return False


def _resolve(payload: Any, path: str) -> Any:
    current = payload
    for part in path.split("."):
        if isinstance(current, Mapping):
            if part not in current:
                return _MISSING
            current = current[part]
            continue
        if isinstance(current, (list, tuple)):
            try:
                index = int(part)
            except ValueError:
                return _MISSING
            if index < 0 or index >= len(current):
                return _MISSING
            current = current[index]
            continue
        return _MISSING
    return current


def _is_number(value: Any) -> bool:
    return isinstance(value, _NUMERIC_TYPES) and not isinstance(value, bool)


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _priority(rule: Any) -> int:
    value = _get(rule, "priority", 0)
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0
