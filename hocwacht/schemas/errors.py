"""Error response schemas shared by the OpenAPI document and the handlers.

The application uses one stable error envelope for every non-validation error
and a slightly wider envelope for ``422`` responses.  Declaring them as models
keeps the committed OpenAPI document honest about what clients receive.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class ValidationIssue(BaseModel):
    """One field-level validation problem."""

    type: str | None = None
    loc: list[str | int] | None = None
    msg: str | None = None


class ErrorEnvelope(BaseModel):
    """Stable error body returned by application and HTTP errors."""

    detail: Any
    code: str
    request_id: str | None = None
    details: Any | None = None


class ValidationErrorEnvelope(ErrorEnvelope):
    """Error body returned when request validation fails."""

    errors: list[ValidationIssue] = Field(default_factory=list)


__all__ = ["ErrorEnvelope", "ValidationErrorEnvelope", "ValidationIssue"]
