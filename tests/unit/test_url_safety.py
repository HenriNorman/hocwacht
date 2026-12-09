"""Destination URL SSRF validation tests."""

from __future__ import annotations

import asyncio

import pytest

from hocwacht.core.exceptions import UnsafeDestinationUrlError
from hocwacht.core.url_safety import validate_destination_url


def _validate(url: str, **kwargs: object) -> str:
    return asyncio.run(validate_destination_url(url, **kwargs))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "url",
    [
        "https://93.184.216.34/hook",
        "http://8.8.8.8:8080/path?x=1",
    ],
)
def test_public_addresses_are_accepted(url: str) -> None:
    assert _validate(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "ftp://93.184.216.34/hook",
        "javascript:alert(1)",
        "http://127.0.0.1/hook",
        "http://127.1.2.3/hook",
        "http://localhost/hook",
        "http://localhost.:8000/hook",
        "http://169.254.169.254/latest/meta-data",
        "http://10.0.0.5/hook",
        "http://172.16.0.5/hook",
        "http://192.168.1.5/hook",
        "http://100.64.0.1/hook",
        "http://[::1]/hook",
        "http://[::ffff:127.0.0.1]/hook",
        "http://0.0.0.0/hook",
        "http://user:pass@93.184.216.34/hook",
        "http:///no-host",
        "http://does-not-exist.invalid/hook",
        "http://93.184.216.34:99999/hook",
    ],
)
def test_unsafe_urls_are_rejected(url: str) -> None:
    with pytest.raises(UnsafeDestinationUrlError):
        _validate(url)


def test_allowlist_can_permit_a_private_target() -> None:
    url = "http://127.0.0.1:8000/hook"

    assert _validate(url, allow_hosts=frozenset({"127.0.0.1"})) == url


def test_allowlist_bypasses_resolution() -> None:
    url = "http://does-not-resolve.invalid/hook"

    assert _validate(url, allow_hosts=frozenset({"does-not-resolve.invalid"})) == url


def test_allow_private_escape_hatch() -> None:
    url = "http://127.0.0.1:8000/hook"

    assert _validate(url, allow_private=True) == url


def test_empty_url_is_rejected() -> None:
    with pytest.raises(UnsafeDestinationUrlError):
        _validate("   ")


def test_overlong_url_is_rejected() -> None:
    with pytest.raises(UnsafeDestinationUrlError):
        _validate("https://93.184.216.34/" + "a" * 2100)
