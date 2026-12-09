"""API key format, hashing, and verification tests."""

from __future__ import annotations

import re

import pytest

from hocwacht.core.security import (
    KEY_PREFIX,
    generate_api_key,
    hash_api_key,
    parse_api_key,
    verify_api_key,
)

_HEX_16 = re.compile(r"^[0-9a-f]{16}$")
_HEX_64 = re.compile(r"^[0-9a-f]{64}$")


def test_generated_key_has_the_documented_shape() -> None:
    raw_key, prefix = generate_api_key()

    scheme, mode, parsed_prefix, secret = raw_key.split("_")

    assert f"{scheme}_{mode}" == KEY_PREFIX
    assert parsed_prefix == prefix
    assert _HEX_16.fullmatch(prefix)
    assert _HEX_64.fullmatch(secret)


def test_generated_keys_are_unique() -> None:
    keys = {generate_api_key()[0] for _ in range(100)}
    prefixes = {generate_api_key()[1] for _ in range(100)}

    assert len(keys) == 100
    assert len(prefixes) == 100


def test_parse_returns_the_prefix_and_secret() -> None:
    raw_key, prefix = generate_api_key()

    parsed = parse_api_key(raw_key)

    assert parsed is not None
    assert parsed.raw == raw_key
    assert parsed.prefix == prefix
    assert parsed.secret == raw_key.rsplit("_", 1)[1]


@pytest.mark.parametrize(
    "raw_key",
    [
        "",
        "not-a-key",
        "hoc_live_only-three-parts",
        "hoc_live_0011223344556677_short",
        "hoc_live_0011223344556677_" + "a" * 63 + "Z",
        "hoc_live_0011223344556677_" + "a" * 64 + "_extra",
        "hoc_live_ZZZZZZZZZZZZZZZZ_" + "a" * 64,
        "hoc_test_0011223344556677_" + "a" * 64,
        "hoc_live_00112233445566_" + "a" * 64,
        "hoc_live_" + "a" * 1000,
    ],
)
def test_parse_rejects_malformed_keys(raw_key: str) -> None:
    assert parse_api_key(raw_key) is None


def test_hash_is_deterministic_sha256_hex() -> None:
    raw_key, _ = generate_api_key()

    first = hash_api_key(raw_key)
    second = hash_api_key(raw_key)

    assert first == second
    assert _HEX_64.fullmatch(first)


def test_different_keys_hash_differently() -> None:
    first, _ = generate_api_key()
    second, _ = generate_api_key()

    assert hash_api_key(first) != hash_api_key(second)


def test_verify_accepts_the_matching_key() -> None:
    raw_key, _ = generate_api_key()

    assert verify_api_key(raw_key, hash_api_key(raw_key)) is True


def test_verify_rejects_a_different_key() -> None:
    raw_key, _ = generate_api_key()
    other_key, _ = generate_api_key()

    assert verify_api_key(other_key, hash_api_key(raw_key)) is False


def test_verify_rejects_an_empty_stored_hash() -> None:
    raw_key, _ = generate_api_key()

    assert verify_api_key(raw_key, "") is False
