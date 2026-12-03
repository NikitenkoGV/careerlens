"""Apply ordered SQL migrations to an empty or existing CareerLens database."""

from hashlib import sha256
from pathlib import Path
import re

from dotenv import load_dotenv

from careerlens.importer import connect

LEGACY_OBJECTS = (
    "vacancies", "skills", "vacancy_skills", "applications", "application_events",
    "career_track", "skill_requirement", "application_status",
)


def migrate(conn, directory: Path) -> list[str]:
    paths = sorted(directory.glob("*.sql"))
    versions = [path.name.split("_", 1)[0] for path in paths]
    if not paths or paths[0].name != "001_initial_schema.sql" or len(versions) != len(set(versions)):
        raise ValueError("Expected unique migrations starting at 001_initial_schema.sql")
    if any(not re.fullmatch(r"[0-9]{3}_[a-z0-9_]+\.sql", path.name) for path in paths):
        raise ValueError("Invalid migration filename")

    applied_now = []
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(72420102)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS careerlens_migrations (
                filename text PRIMARY KEY,
                checksum text NOT NULL,
                recorded_at timestamptz NOT NULL DEFAULT now()
            )
        """)
        history = dict(conn.execute("SELECT filename, checksum FROM careerlens_migrations").fetchall())
        if set(history) != {path.name for path in paths[:len(history)]}:
            raise ValueError("Migration history is not a prefix of the available migrations")

        legacy = False
        if not history:
            present = [conn.execute("SELECT to_regtype(%s) IS NOT NULL", (name,)).fetchone()[0]
                       for name in LEGACY_OBJECTS]
            if any(present) and not all(present):
                raise ValueError("Incomplete legacy schema. Restore a complete CareerLens database before migrating.")
            legacy = all(present)

        for index, path in enumerate(paths):
            script = path.read_text(encoding="utf-8")
            checksum = sha256(script.encode("utf-8")).hexdigest()
            if path.name in history:
                if history[path.name] != checksum:
                    raise ValueError(f"Applied migration was changed: {path.name}")
                continue
            if index != 0 or not legacy:
                conn.execute(script)
            conn.execute("INSERT INTO careerlens_migrations (filename, checksum) VALUES (%s, %s)",
                         (path.name, checksum))
            applied_now.append(path.name)
    return applied_now


def main():
    load_dotenv(Path.cwd() / ".env")
    with connect() as conn:
        for name in migrate(conn, Path("db/migrations")):
            print(f"Recorded migration: {name}")


if __name__ == "__main__":
    main()
