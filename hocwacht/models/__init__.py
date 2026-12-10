"""SQLAlchemy models.

Importing this package registers every model on ``Base.metadata`` so Alembic
and ``create_all`` see the complete schema.
"""

from __future__ import annotations

from hocwacht.models.api_key import ApiKey
from hocwacht.models.audit_log import AuditLog
from hocwacht.models.dead_letter_entry import DeadLetterEntry
from hocwacht.models.delivery import Delivery
from hocwacht.models.delivery_attempt import DeliveryAttempt
from hocwacht.models.destination import Destination
from hocwacht.models.event import Event
from hocwacht.models.organization import Organization
from hocwacht.models.outbox_event import OutboxEvent
from hocwacht.models.replay_request import ReplayRequest
from hocwacht.models.routing_rule import RoutingRule
from hocwacht.models.source import Source
from hocwacht.models.user import User

__all__ = [
    "ApiKey",
    "AuditLog",
    "DeadLetterEntry",
    "Delivery",
    "DeliveryAttempt",
    "Destination",
    "Event",
    "Organization",
    "OutboxEvent",
    "ReplayRequest",
    "RoutingRule",
    "Source",
    "User",
]
