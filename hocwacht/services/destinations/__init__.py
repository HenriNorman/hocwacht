"""Destinations service package."""

from __future__ import annotations

from hocwacht.services.destinations.destination_service import (
    decrypt_headers,
    encrypt_headers,
    header_names,
)

__all__ = ["decrypt_headers", "encrypt_headers", "header_names"]
