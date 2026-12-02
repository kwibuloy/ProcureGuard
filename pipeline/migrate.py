"""Apply pending SQL migrations from db/migrations/ in file-name order.

Run with: python -m pipeline.migrate            (local Docker database)
          python -m pipeline.migrate --hosted   (the deployed site's database,
                                                 through NEON_DATABASE_URL)

Each file runs once, in its own transaction, and is recorded in schema_migrations.
Migrations are forward-only: to change the schema, add a new numbered file.
"""

import argparse
import sys
from pathlib import Path

from pipeline import config
from pipeline.api_role import apply_grants, role_exists
from pipeline.db import connect

MIGRATIONS_DIR = config.ROOT / "db" / "migrations"


def pending(applied: set[str], directory: Path) -> list[Path]:
    return [path for path in sorted(directory.glob("*.sql")) if path.name not in applied]


def migrate(connection, directory: Path = MIGRATIONS_DIR) -> list[str]:
    with connection.transaction():
        connection.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "filename TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
    applied = {row[0] for row in connection.execute("SELECT filename FROM schema_migrations")}
    done = []
    for path in pending(applied, directory):
        with connection.transaction():
            connection.execute(path.read_text(encoding="utf-8"))
            connection.execute("INSERT INTO schema_migrations (filename) VALUES (%s)", [path.name])
        done.append(path.name)
    # A new table needs the API role's grants, or the deployed API gets
    # "permission denied" on it (db/roles/api_role.sql).
    if done and role_exists(connection):
        apply_grants(connection)
    return done


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--hosted",
        action="store_true",
        help="migrate the hosted database (NEON_DATABASE_URL) instead of the local one",
    )
    args = parser.parse_args(argv)
    with connect(hosted=args.hosted) as connection:
        done = migrate(connection)
    print("\n".join(f"applied  {name}" for name in done) if done else "Nothing to apply.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
