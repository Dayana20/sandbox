"""Which schema revisions this release knows, and where a database stands.

Used by `GET /health/ready` and by the release tooling, which runs this module
inside a candidate image before replacing anything:

    python -m app.db.schema               # this release's revisions
    python -m app.db.schema --database    # and the revision of DATABASE_URL

Migrations are additive (docs/HW3-M2-DATABASE.md, section 3), so a release can
serve a database that is *ahead* of it, which is what happens after a rollback.
A database *behind* it cannot be served.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, inspect, text

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"

# States in which this release can serve requests.
SERVABLE = frozenset({"current", "ahead"})


def known_revisions() -> list[str]:
    """Oldest first; the last one is this release's head."""
    script = ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))
    return [revision.revision for revision in reversed(list(script.walk_revisions()))]


def database_revision(engine: Engine) -> str | None:
    """The applied revision, or None for a database no migration has touched."""
    with engine.connect() as connection:
        if not inspect(connection).has_table("alembic_version"):
            return None
        row = connection.execute(text("SELECT version_num FROM alembic_version")).first()
    return str(row[0]) if row else None


def schema_state(revision: str | None, known: list[str]) -> str:
    """`current`, `behind`, `ahead` (newer than this release) or `missing`."""
    if revision is None:
        return "missing"
    if revision == known[-1]:
        return "current"
    return "behind" if revision in known else "ahead"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--database", action="store_true", help="also read DATABASE_URL's revision")
    args = parser.parse_args(argv)

    known = known_revisions()
    report: dict[str, object] = {"head": known[-1], "revisions": known}
    if args.database:
        from app.db.session import get_engine

        try:
            revision = database_revision(get_engine())
        except Exception as exc:  # the message can contain the database URL
            print(json.dumps(report | {"error": type(exc).__name__}))
            return 1
        report |= {"database": revision, "state": schema_state(revision, known)}
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
