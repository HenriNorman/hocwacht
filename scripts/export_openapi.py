"""Export the FastAPI OpenAPI schema to docs/openapi.json.

Usage:
    python scripts/export_openapi.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# Allow ``python scripts/export_openapi.py`` without installing the package.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hocwacht.main import create_app


def main() -> int:
    app = create_app()
    spec = app.openapi()
    output = Path(__file__).resolve().parents[1] / "docs" / "openapi.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {output} ({len(spec.get('paths', {}))} paths)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
