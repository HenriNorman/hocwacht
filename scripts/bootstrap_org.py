"""Bootstrap a tenant.

Creates one organization, one owner user, and one API key in a single
transaction, then prints the raw key exactly once.  This is intentionally a
script rather than a public endpoint.

Usage::

    python scripts/bootstrap_org.py \
        --org-name "Acme" --org-slug acme --email owner@acme.test

Inside Docker::

    docker compose exec api python scripts/bootstrap_org.py ...
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import timedelta
from pathlib import Path

# Allow ``python scripts/bootstrap_org.py`` without installing the package.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hocwacht.core.config import get_settings
from hocwacht.core.exceptions import HocwachtError
from hocwacht.core.security import Role
from hocwacht.db.session import build_engine, build_session_factory
from hocwacht.services.tenancy.bootstrap_service import bootstrap_organization
from hocwacht.utils.time import utcnow


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Create an organization, an owner user, and an API key."
    )
    parser.add_argument("--org-name", required=True, help="Display name")
    parser.add_argument("--org-slug", required=True, help="Unique URL slug")
    parser.add_argument("--email", required=True, help="Owner user email")
    parser.add_argument("--user-name", default=None, help="Owner display name")
    parser.add_argument(
        "--role",
        default=Role.OWNER.value,
        choices=[role.value for role in Role],
        help="Role for the bootstrap user (default: owner)",
    )
    parser.add_argument(
        "--key-name", default="bootstrap", help="Label for the first API key"
    )
    parser.add_argument(
        "--scopes",
        nargs="*",
        default=None,
        help="Scopes for the key (default: all permissions of the role)",
    )
    parser.add_argument(
        "--expires-days",
        type=int,
        default=None,
        help="Optional key lifetime in days",
    )
    return parser


async def run_bootstrap(args: argparse.Namespace) -> int:
    settings = get_settings()
    engine = build_engine(settings)
    factory = build_session_factory(engine)
    expires_at = (
        utcnow() + timedelta(days=args.expires_days)
        if args.expires_days is not None
        else None
    )

    try:
        async with factory() as session:
            try:
                result = await bootstrap_organization(
                    session,
                    org_name=args.org_name,
                    org_slug=args.org_slug,
                    email=args.email,
                    user_name=args.user_name,
                    role=Role(args.role),
                    key_name=args.key_name,
                    scopes=args.scopes,
                    expires_at=expires_at,
                )
                await session.commit()
            except Exception:
                await session.rollback()
                raise
    finally:
        await engine.dispose()

    print(f"Organization: {result.organization.slug} ({result.organization.id})")
    print(f"User:         {result.user.email} ({result.user.id})")
    print(f"API key:      {result.raw_key}")
    print(f"Prefix:       {result.api_key.prefix}")
    print("Store this key now; it cannot be recovered.")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return asyncio.run(run_bootstrap(args))
    except HocwachtError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
