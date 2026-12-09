"""Routing rule schemas."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ConditionOperator(StrEnum):
    """Supported condition operators."""

    EQ = "eq"
    NE = "ne"
    IN = "in"
    EXISTS = "exists"
    GT = "gt"
    LT = "lt"
    CONTAINS = "contains"


class RuleCondition(BaseModel):
    """One predicate evaluated against the canonical event payload."""

    model_config = ConfigDict(extra="forbid")

    field: str = Field(min_length=1, max_length=255)
    op: ConditionOperator
    value: Any = None

    @model_validator(mode="after")
    def _validate_value(self) -> RuleCondition:
        if self.op is ConditionOperator.IN and not isinstance(self.value, list):
            raise ValueError("'in' requires a list value")
        if (
            self.op is ConditionOperator.EXISTS
            and self.value is not None
            and not isinstance(self.value, bool)
        ):
            raise ValueError("'exists' requires a boolean or null value")
        if self.op in {ConditionOperator.GT, ConditionOperator.LT} and (
            isinstance(self.value, bool) or not isinstance(self.value, (int, float))
        ):
            raise ValueError(f"'{self.op.value}' requires a numeric value")
        return self


class RoutingRuleCreate(BaseModel):
    """Create a routing rule."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    source_id: UUID | None = None
    destination_id: UUID
    event_type_pattern: str = Field(default="*", max_length=255)
    conditions: list[RuleCondition] = Field(default_factory=list, max_length=50)
    priority: int = Field(default=0, ge=0, le=1_000_000)
    stop_on_match: bool = False
    enabled: bool = True


class RoutingRuleUpdate(BaseModel):
    """Patch a routing rule.  Omitted fields are left unchanged."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    source_id: UUID | None = None
    destination_id: UUID | None = None
    event_type_pattern: str | None = Field(default=None, max_length=255)
    conditions: list[RuleCondition] | None = Field(default=None, max_length=50)
    priority: int | None = Field(default=None, ge=0, le=1_000_000)
    stop_on_match: bool | None = None
    enabled: bool | None = None


class RoutingRuleRead(BaseModel):
    """Public routing rule representation."""

    id: UUID
    name: str
    source_id: UUID | None = None
    destination_id: UUID
    event_type_pattern: str
    conditions: list[dict[str, Any]]
    priority: int
    stop_on_match: bool
    enabled: bool
    version: int
    created_at: datetime
    updated_at: datetime


class RoutingRuleList(BaseModel):
    items: list[RoutingRuleRead]
    total: int
