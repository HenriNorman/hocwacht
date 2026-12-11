"""Fail when an OpenAPI change removes or tightens the public contract.

Usage:
    python scripts/check_openapi_compat.py --baseline old.json --current new.json

The checker is intentionally conservative.  It reports a breaking change when
a path or operation disappears, a parameter becomes required, a request body
gains a required property, or a response schema loses a property or changes a
type.  Additive changes pass.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

HTTP_METHODS = {"get", "put", "post", "delete", "patch", "head", "options", "trace"}


def _load(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def _resolve(spec: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    """Follow a local ``$ref`` one level at a time."""
    seen: set[str] = set()
    current = schema
    while isinstance(current, dict) and "$ref" in current:
        ref = current["$ref"]
        if not isinstance(ref, str) or not ref.startswith("#/") or ref in seen:
            break
        seen.add(ref)
        node: Any = spec
        for part in ref.lstrip("#/").split("/"):
            node = node.get(part, {}) if isinstance(node, dict) else {}
        current = node if isinstance(node, dict) else {}
    return current


def _schema_breaking(
    baseline_spec: dict[str, Any],
    current_spec: dict[str, Any],
    baseline: dict[str, Any],
    current: dict[str, Any],
    location: str,
) -> list[str]:
    """Compare two schemas from the perspective of an existing client."""
    problems: list[str] = []
    old = _resolve(baseline_spec, baseline)
    new = _resolve(current_spec, current)

    old_type = old.get("type")
    new_type = new.get("type")
    if old_type and new_type and old_type != new_type:
        problems.append(f"{location}: type changed from {old_type!r} to {new_type!r}")

    old_props = old.get("properties") or {}
    new_props = new.get("properties") or {}
    for name in old_props:
        if name not in new_props:
            problems.append(f"{location}: property {name!r} removed")

    old_required = set(old.get("required") or [])
    new_required = set(new.get("required") or [])
    for name in sorted(new_required - old_required):
        problems.append(f"{location}: property {name!r} became required")

    return problems


def compare(baseline: dict[str, Any], current: dict[str, Any]) -> list[str]:
    problems: list[str] = []

    old_paths = baseline.get("paths") or {}
    new_paths = current.get("paths") or {}
    for path, old_item in old_paths.items():
        if path not in new_paths:
            problems.append(f"path removed: {path}")
            continue
        new_item = new_paths[path]
        for method in old_item:
            if method not in HTTP_METHODS:
                continue
            if method not in new_item:
                problems.append(f"operation removed: {method.upper()} {path}")
                continue
            old_op = old_item[method]
            new_op = new_item[method]

            old_params = {
                (p.get("in"), p.get("name")): p for p in old_op.get("parameters") or []
            }
            new_params = {
                (p.get("in"), p.get("name")): p for p in new_op.get("parameters") or []
            }
            for key, old_param in old_params.items():
                if key not in new_params:
                    problems.append(
                        f"{method.upper()} {path}: parameter {key[0]}/{key[1]} removed"
                    )
                elif not old_param.get("required") and new_params[key].get("required"):
                    problems.append(
                        f"{method.upper()} {path}: parameter {key[0]}/{key[1]} "
                        "became required"
                    )

            old_body = old_op.get("requestBody", {}).get("content", {}) or {}
            new_body = new_op.get("requestBody", {}).get("content", {}) or {}
            for media_type, old_media in old_body.items():
                new_media = new_body.get(media_type)
                if new_media is None:
                    problems.append(
                        f"{method.upper()} {path}: request media type "
                        f"{media_type} removed"
                    )
                    continue
                problems.extend(
                    _schema_breaking(
                        baseline,
                        current,
                        old_media.get("schema", {}),
                        new_media.get("schema", {}),
                        f"{method.upper()} {path} request {media_type}",
                    )
                )

            old_responses = old_op.get("responses") or {}
            new_responses = new_op.get("responses") or {}
            for status, old_response in old_responses.items():
                new_response = new_responses.get(status)
                if new_response is None:
                    problems.append(
                        f"{method.upper()} {path}: response {status} removed"
                    )
                    continue
                old_content = old_response.get("content", {}) or {}
                new_content = new_response.get("content", {}) or {}
                for media_type, old_media in old_content.items():
                    new_media = new_content.get(media_type)
                    if new_media is None:
                        problems.append(
                            f"{method.upper()} {path}: response {status} media "
                            f"type {media_type} removed"
                        )
                        continue
                    problems.extend(
                        _schema_breaking(
                            baseline,
                            current,
                            old_media.get("schema", {}),
                            new_media.get("schema", {}),
                            f"{method.upper()} {path} response {status} {media_type}",
                        )
                    )

    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--current", required=True, type=Path)
    args = parser.parse_args()

    problems = compare(_load(args.baseline), _load(args.current))
    if problems:
        print("Breaking OpenAPI changes detected:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1

    print("OpenAPI contract is backward compatible")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
