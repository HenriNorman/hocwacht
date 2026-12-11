"""Destination URL validation with SSRF protection.

A URL is accepted only when it uses HTTP(S), has no embedded credentials, and
every address it resolves to is globally routable.  That blocks loopback,
private, link-local, multicast, reserved, and cloud-metadata targets.

Validation happens when a destination is created or updated.  A delivery
executor must re-check at send time to close the DNS-rebinding window.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

from hocwacht.core.exceptions import UnsafeDestinationUrlError

_ALLOWED_SCHEMES = frozenset({"http", "https"})
_MAX_URL_LENGTH = 2048
_RESOLVE_TIMEOUT_SECONDS = 5.0
_PORT_BY_SCHEME = {"http": 80, "https": 443}


async def validate_destination_url(
    url: str,
    *,
    allow_hosts: frozenset[str] = frozenset(),
    allow_private: bool = False,
) -> str:
    """Return ``url`` unchanged when it is safe to deliver to.

    ``allow_hosts`` is an explicit escape hatch for local development.  A
    hostname in that set bypasses address checks.  ``allow_private`` disables
    the public-address check globally but still requires DNS resolution.
    """
    value = url.strip()
    if not value:
        raise UnsafeDestinationUrlError("Destination URL must not be empty")
    if len(value) > _MAX_URL_LENGTH:
        raise UnsafeDestinationUrlError("Destination URL is too long")

    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise UnsafeDestinationUrlError("Destination URL is malformed") from exc

    scheme = parsed.scheme.lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise UnsafeDestinationUrlError("Destination URL must use http or https")

    if parsed.username or parsed.password:
        raise UnsafeDestinationUrlError(
            "Destination URL must not contain embedded credentials"
        )

    host = (parsed.hostname or "").rstrip(".").lower()
    if not host:
        raise UnsafeDestinationUrlError("Destination URL must include a host")
    if "%" in host:
        raise UnsafeDestinationUrlError("Destination URL host is not allowed")

    if host in allow_hosts:
        return value

    port = port or _PORT_BY_SCHEME[scheme]
    addresses = await _resolve(host, port)

    if allow_private:
        return value

    for address in addresses:
        if not _is_globally_routable(address):
            raise UnsafeDestinationUrlError(
                f"Destination host resolves to a non-public address ({address})"
            )

    return value


def _is_globally_routable(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> bool:
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return address.is_global


async def _resolve(
    host: str, port: int
) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    try:
        infos = await asyncio.wait_for(
            asyncio.to_thread(
                socket.getaddrinfo,
                host,
                port,
                type=socket.SOCK_STREAM,
            ),
            timeout=_RESOLVE_TIMEOUT_SECONDS,
        )
    except (socket.gaierror, OSError, TimeoutError) as exc:
        raise UnsafeDestinationUrlError(
            "Destination host could not be resolved"
        ) from exc

    addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for info in infos:
        raw_address = str(info[4][0]).split("%", 1)[0]
        try:
            addresses.append(ipaddress.ip_address(raw_address))
        except ValueError:
            continue

    if not addresses:
        raise UnsafeDestinationUrlError(
            "Destination host did not resolve to an address"
        )
    return addresses
