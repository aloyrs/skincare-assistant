"""Apply database migrations in order.

Usage:  python -m skincare_db.migrate      (reads DATABASE_URL)
        make migrate                       (same, with .env loaded)

Each file in migrations/ is named NNNN_description.sql and runs exactly once,
inside its own transaction. The schema_migrations table records which files
have run and a checksum of each, so:

- running again applies only new files;
- a failed migration leaves nothing half-done and is not recorded;
- editing a file that already ran is refused: add a new migration instead.
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import psycopg

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
FILENAME_PATTERN = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")

# Any fixed number works: every migration run asks Postgres for the lock with
# this id, so two runs at once (e.g. two terminals) take turns instead of
# colliding.
ADVISORY_LOCK_ID = 7_310_003


class MigrationError(Exception):
    """The migrations folder or the database's migration history is inconsistent."""


@dataclass(frozen=True)
class Migration:
    version: str  # file name without .sql, e.g. "0002_products"
    sql: str
    checksum: str  # sha256 of the file's text


def load_migrations(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    """Read every .sql file in name order, checking names and numbering."""
    migrations: list[Migration] = []
    seen_numbers: set[str] = set()
    for path in sorted(directory.glob("*.sql")):
        match = FILENAME_PATTERN.match(path.name)
        if not match:
            raise MigrationError(f"Bad migration file name {path.name!r}: use NNNN_name.sql")
        number = match.group(1)
        if number in seen_numbers:
            raise MigrationError(f"Two migrations share the number {number}")
        seen_numbers.add(number)

        sql = path.read_text(encoding="utf-8")
        checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
        migrations.append(Migration(version=path.stem, sql=sql, checksum=checksum))
    return migrations


def migrate(conninfo: str, directory: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply pending migrations. Returns the versions applied by this run."""
    migrations = load_migrations(directory)
    applied_now: list[str] = []

    # autocommit: we open one explicit transaction per migration below.
    with psycopg.connect(conninfo, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (ADVISORY_LOCK_ID,))
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version    text PRIMARY KEY,
                    checksum   text NOT NULL,
                    applied_at timestamptz NOT NULL DEFAULT now()
                )
                """
            )
            rows = conn.execute("SELECT version, checksum FROM schema_migrations").fetchall()
            already_applied = dict(rows)

            _check_history(migrations, already_applied)

            for migration in migrations:
                if migration.version in already_applied:
                    continue
                # Everything inside this block commits together or not at all.
                with conn.transaction():
                    # No parameters, so one file may hold several statements.
                    conn.execute(migration.sql)
                    conn.execute(
                        "INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                        (migration.version, migration.checksum),
                    )
                applied_now.append(migration.version)
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (ADVISORY_LOCK_ID,))

    return applied_now


def _check_history(migrations: list[Migration], already_applied: dict[str, str]) -> None:
    """Refuse to run if files that already ran were edited or deleted."""
    files = {m.version: m.checksum for m in migrations}
    for version, checksum in already_applied.items():
        if version not in files:
            raise MigrationError(f"{version} was applied but its file is missing")
        if files[version] != checksum:
            raise MigrationError(
                f"{version}.sql changed after it was applied. "
                "Never edit an applied migration: add a new numbered file instead."
            )


def main() -> int:
    conninfo = os.environ.get("DATABASE_URL")
    if not conninfo:
        print("DATABASE_URL is not set. Copy .env.example to .env first.", file=sys.stderr)
        return 1
    try:
        applied = migrate(conninfo)
    except (MigrationError, psycopg.Error) as exc:
        print(f"Migration failed: {exc}", file=sys.stderr)
        return 1

    if applied:
        for version in applied:
            print(f"applied {version}")
    else:
        print("Database is up to date: nothing to apply.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
