"""Create the local development secret env files (git-ignored) with fresh
random passwords. Never prints a secret. Refuses to overwrite existing files.

    python tools/dev/make_dev_secrets.py
"""

from __future__ import annotations

import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "secrets" / "dev"


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    pw = {k: secrets.token_urlsafe(24) for k in ("super", "owner", "app", "agent", "test")}
    files = {
        "postgres.env": (
            f"POSTGRES_PASSWORD={pw['super']}\n"
            f"THIRDEYE_OWNER_PASSWORD={pw['owner']}\n"
            f"THIRDEYE_APP_PASSWORD={pw['app']}\n"
            f"THIRDEYE_AGENT_PASSWORD={pw['agent']}\n"
        ),
        "app.env": f"THIRDEYE_DATABASE_URL=postgresql://thirdeye_app:{pw['app']}@postgres:5432/thirdeye\n",
        "migrate.env": (
            f"THIRDEYE_MIGRATION_DATABASE_URL=postgresql://thirdeye_owner:{pw['owner']}@postgres:5432/thirdeye\n"
            f"THIRDEYE_DATABASE_URL=postgresql://thirdeye_owner:{pw['owner']}@postgres:5432/thirdeye\n"
        ),
        "agent.env": f"THIRDEYE_DATABASE_URL=postgresql://thirdeye_agent:{pw['agent']}@postgres:5432/thirdeye_agent\n",
        "agent-migrate.env": (
            f"THIRDEYE_MIGRATION_DATABASE_URL=postgresql://thirdeye_owner:{pw['owner']}@postgres:5432/thirdeye_agent\n"
            f"THIRDEYE_DATABASE_URL=postgresql://thirdeye_owner:{pw['owner']}@postgres:5432/thirdeye_agent\n"
        ),
        "test-db.env": f"POSTGRES_PASSWORD={pw['test']}\n",
        "test.env": (
            f"THIRDEYE_TEST_ADMIN_DATABASE_URL=postgresql://postgres:{pw['test']}@test-db:5432/postgres\n"
        ),
        "test-host.env": (
            f"THIRDEYE_TEST_ADMIN_DATABASE_URL=postgresql://postgres:{pw['test']}@127.0.0.1:55432/postgres\n"
        ),
    }
    existing = [n for n in files if (OUT / n).exists()]
    if existing:
        print(f"refusing: already present in {OUT}: {', '.join(existing)}", file=sys.stderr)
        return 1
    for name, body in files.items():
        (OUT / name).write_text(body, encoding="utf-8", newline="\n")
    print(f"wrote {len(files)} files to {OUT} (values not shown)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
