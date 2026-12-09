"""Source slug generation tests."""

from __future__ import annotations

from hocwacht.services.sources.source_service import slugify, unique_slug


def test_slugify_basic() -> None:
    assert slugify("Stripe Events") == "stripe-events"


def test_slugify_accents_and_punctuation() -> None:
    assert slugify("Café / Webhooks!") == "cafe-webhooks"


def test_slugify_empty_has_a_fallback() -> None:
    assert slugify("   ") == "source"
    assert slugify("!!!") == "source"


def test_unique_slug_appends_a_counter() -> None:
    existing = {"stripe-events"}

    assert unique_slug("Stripe Events", existing) == "stripe-events-2"
    existing.add("stripe-events-2")
    assert unique_slug("Stripe Events", existing) == "stripe-events-3"


def test_unique_slug_truncates_long_names() -> None:
    name = "a" * 200
    slug = unique_slug(name, {slugify(name)})

    assert slug.endswith("-2")
    assert len(slug) <= 80
