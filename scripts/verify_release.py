"""Verify clean setup, upgrade, API behavior and PostgreSQL backup on disposable databases."""

from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
import os
import subprocess

from fastapi.testclient import TestClient
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from careerlens.api import app
from careerlens.migrate import migrate

MIGRATIONS = Path("db/migrations")
SAMPLE = Path("data/vacancies.sample.csv")


def inspect_schema(conn):
    return conn.execute("""
        SELECT table_name, column_name, udt_name, is_nullable
        FROM information_schema.columns WHERE table_schema = 'public'
        ORDER BY table_name, ordinal_position
    """).fetchall()


def records(conn):
    return {
        table: conn.execute(sql.SQL("SELECT to_jsonb(t) FROM {} AS t ORDER BY t.id").format(sql.Identifier(table))).fetchall()
        for table in ("vacancies", "applications", "application_events")
    }


def exercise_api(dsn):
    os.environ["DATABASE_URL"] = dsn
    with TestClient(app) as client:
        def call(method, route, expected=200, **kwargs):
            result = client.request(method, "/api/v1" + route, **kwargs)
            assert result.status_code == expected, (method, route, result.status_code, result.text)
            return result.json()

        initial = call("GET", "/vacancies")["total"]
        csv = b"title,company,url,track\nNew,Demo,https://example.test/ci,data_analyst\nBad,Demo,fail,data_analyst\n"
        headers = {"Content-Type": "text/csv"}
        preview = call("POST", "/import/preview", headers=headers, content=csv)
        assert preview["ready"] == 1 and len(preview["errors"]) == 1
        assert call("GET", "/vacancies")["total"] == initial
        call("POST", "/import", 409, headers={**headers, "X-CSV-Checksum": preview["checksum"]}, content=csv + b"\n")
        result = call("POST", "/import", headers={**headers, "X-CSV-Checksum": preview["checksum"]}, content=csv)
        assert result["created"] == 1 and len(result["errors"]) == 1
        preview = call("POST", "/import/preview", headers=headers, content=csv)
        assert preview["skipped"] == 1 and preview["duplicates"][0]["vacancy_id"]
        assert call("POST", "/import", headers=headers, content=csv)["skipped"] == 1
        vacancy = call("GET", "/vacancies/" + preview["duplicates"][0]["vacancy_id"])
        path = "/vacancies/" + vacancy["id"]
        payload = {key: vacancy[key] for key in ("title", "company", "url", "track")}
        call("POST", "/vacancies", 409, json=payload)
        assert call("PUT", path, json={**payload, "description": "Review SQL",
                                      "personal_note": "Private", "closing_date": "2027-01-01", "tags": [" SQL ", "sql"]})["tags"] == ["sql"]
        assert call("GET", "/vacancies", params={"search": "Review SQL"})["total"] == 1
        record = call("POST", "/applications", 201, json={"vacancy_id": vacancy["id"]})
        call("PATCH", "/applications/" + record["id"] + "/status", json={"status": "planned"})
        call("PATCH", path + "/flags", json={"favorite": True, "archived": True})
        assert call("GET", "/vacancies", params={"archive": "active"})["total"] == initial
        assert call("GET", "/vacancies", params={"archive": "archived", "favorite": True})["total"] == 1
        assert len(call("GET", "/applications/" + record["id"])["events"]) == 2
        call("PATCH", path + "/flags", json={"archived": False})
        assert call("GET", path)["favorite"] and call("GET", path)["archived_at"] is None
        assert call("GET", "/analytics/overview")["vacancies_count"] == initial + 1


def main():
    admin_dsn = os.environ["CAREERLENS_TEST_DSN"]
    databases = ["cl_verify_" + uuid4().hex for _ in range(3)]
    pg_bin = Path(os.environ.get("CAREERLENS_PG_BIN", "."))
    parameters = conninfo_to_dict(admin_dsn)
    pg_env = dict(os.environ)
    for key in ("host", "port", "user", "password", "sslmode"):
        if key in parameters:
            pg_env["PG" + key.upper()] = parameters[key]

    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        created = []
        try:
            for name in databases:
                admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
                created.append(name)
            fresh_dsn, legacy_dsn, restored_dsn = [make_conninfo(admin_dsn, dbname=name) for name in databases]
            with psycopg.connect(fresh_dsn, autocommit=True) as fresh, psycopg.connect(legacy_dsn, autocommit=True) as legacy:
                from careerlens.importer import import_csv

                assert len(migrate(fresh, MIGRATIONS)) >= 2
                legacy.execute((MIGRATIONS / "001_initial_schema.sql").read_text())
                assert import_csv(SAMPLE, legacy).created == 6
                legacy.execute(Path("data/demo-applications.sql").read_text())
                before = records(legacy)
                assert len(migrate(legacy, MIGRATIONS)) >= 2
                assert not migrate(legacy, MIGRATIONS)
                assert before["applications"] == records(legacy)["applications"]
                assert before["application_events"] == records(legacy)["application_events"]
                assert [row[0]["id"] for row in before["vacancies"]] == [
                    row[0]["id"] for row in records(legacy)["vacancies"]
                ]
                assert inspect_schema(fresh) == inspect_schema(legacy)
                exercise_api(legacy_dsn)
                with TemporaryDirectory() as temporary:
                    backup = Path(temporary) / "careerlens.dump"
                    subprocess.run([str(pg_bin.resolve() / "pg_dump") if pg_bin != Path(".") else "pg_dump",
                                    "-Fc", "-f", str(backup), databases[1]], env=pg_env, check=True)
                    subprocess.run([str(pg_bin.resolve() / "pg_restore") if pg_bin != Path(".") else "pg_restore",
                                    "--exit-on-error", "--no-owner", "-d", databases[2], str(backup)], env=pg_env, check=True)
                    with psycopg.connect(restored_dsn, autocommit=True) as restored:
                        assert records(restored) == records(legacy)
                        assert not migrate(restored, MIGRATIONS)
            print("Clean schema, upgrade, API, CSV preview, archive, favorite and backup restoration verified.")
        finally:
            for name in created:
                admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


if __name__ == "__main__":
    main()
