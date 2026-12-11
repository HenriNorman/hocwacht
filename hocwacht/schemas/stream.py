"""Live-stream response schemas."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class StreamToken(BaseModel):
    """A short-lived token for query-string SSE authentication."""

    token: str
    expires_at: datetime
    expires_in_seconds: int
