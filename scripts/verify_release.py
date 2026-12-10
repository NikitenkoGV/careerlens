"""Verify clean setup, upgrade, API behavior and PostgreSQL backup on disposable databases."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from shutil import copy2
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
        table: conn.execute(sql.SQL("SELECT to_jsonb(t) FROM {} AS t ORDER BY to_jsonb(t)").format(sql.Identifier(table))).fetchall()
        for table in ("vacancies", "applications", "application_events", "application_items", "application_event_revisions",
                      "career_tracks", "vacancy_tags", "skill_profile", "learning_plan", "saved_views", "resume_versions")
        if conn.execute("SELECT to_regclass(%s)", (table,)).fetchone()[0] is not None
    }


def exercise_api(dsn):
    os.environ["DATABASE_URL"] = dsn
    with TestClient(app) as client:
        def call(method, route, expected=200, **kwargs):
            result = client.request(method, "/api/v1" + route, **kwargs)
            assert result.status_code == expected, (method, route, result.status_code, result.text)
            return result.json() if result.content else None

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
        now = datetime.now(timezone.utc)
        def occurred(hours):
            return (now + timedelta(hours=hours)).isoformat()
        record = call("POST", "/applications", 201, json={"vacancy_id": vacancy["id"], "occurred_at": occurred(-48)})
        attempt = "/applications/" + record["id"]
        call("POST", "/applications", 409, json={"vacancy_id": vacancy["id"]})
        planned = call("PATCH", attempt + "/status",
                       json={"status": "planned", "occurred_at": occurred(-36), "version": record["version"]})
        call("PATCH", attempt + "/status", 409, json={"status": "applied", "version": record["version"]})
        call("PATCH", attempt + "/status", 422, json={"status": "applied", "occurred_at": occurred(-40)})
        saved = call("PATCH", attempt + "/status",
                     json={"status": "applied", "occurred_at": occurred(-24), "version": planned["version"]})
        call("PATCH", attempt + "/status",
             json={"status": "rejected", "occurred_at": occurred(-1), "version": saved["version"]})
        history = call("GET", attempt)
        applied = next(event for event in history["events"] if event["to_status"] == "applied")
        event_path = attempt + "/events/" + str(applied["id"])
        correction = {"status": "applied", "occurred_at": occurred(-20),
                      "reason": "Уточнение письма", "version": history["version"]}
        call("PATCH", event_path, 422, json={**correction, "occurred_at": occurred(-40)})
        call("PATCH", event_path, json=correction)
        corrected = call("GET", attempt)
        assert len(corrected["revisions"]) == 1
        assert corrected["revisions"][0]["previous"]["changed_at"] != corrected["applied_at"]
        second = call("POST", "/applications", 201, json={"vacancy_id": vacancy["id"]})
        assert call("GET", path)["application_id"] == second["id"]
        assert call("GET", "/applications", params={"search": "New"})["total"] == 2
        second_path = "/applications/" + second["id"]
        task = call("POST", second_path + "/items", 201,
                    json={"kind": "task", "text": "Подготовить материалы", "due_at": occurred(-2)})
        note = call("POST", second_path + "/items", 201, json={"kind": "note", "text": "Независимая заметка"})
        interview = call("POST", second_path + "/items", 201,
                         json={"kind": "interview", "text": "Интервью", "due_at": occurred(36)})
        interview_path = second_path + "/items/" + interview["id"]
        calendar_path = interview_path + "/calendar.ics"
        original_calendar = client.get("/api/v1" + calendar_path)
        planned_at = (now + timedelta(hours=48)).astimezone(timezone(timedelta(hours=10)))
        interview_text = "Перенос, ссылка; " + "данные 🌏 " * 20 + "\\зал\r\nATTENDEE:example"
        call("PUT", interview_path,
             json={"kind": "interview", "text": interview_text, "due_at": planned_at.isoformat()})
        call("PATCH", second_path + "/profile", json={"contact": "HR", "resume_label": "rev-2"})
        calendar = client.get("/api/v1" + calendar_path)
        assert original_calendar.status_code == calendar.status_code == 200
        assert calendar.headers["content-type"] == "text/calendar; charset=utf-8"
        assert calendar.headers["content-disposition"] == 'attachment; filename="careerlens-interview.ics"'
        assert calendar.headers["cache-control"] == "no-store"
        assert all(len(line) <= 75 for line in calendar.content.split(b"\r\n"))
        unfolded = calendar.text.replace("\r\n ", "")
        uid = f"UID:interview-{interview['id']}@careerlens"
        assert uid in original_calendar.text and uid in unfolded
        assert f"DTSTART:{(now + timedelta(hours=48)):%Y%m%dT%H%M%SZ}\r\n" in unfolded
        assert f"DTSTART:{(now + timedelta(hours=36)):%Y%m%dT%H%M%SZ}\r\n" in original_calendar.text
        assert "SUMMARY:Интервью: New · Demo\r\n" in unfolded
        assert r"DESCRIPTION:Перенос\, ссылка\; " + "данные 🌏 " * 20 + r"\\зал\nATTENDEE:example" + "\r\n" in unfolded
        assert "\r\nATTENDEE:" not in unfolded and "rev-2" not in unfolded and "Private" not in unfolded
        for item_id in (task["id"], note["id"]):
            call("GET", second_path + "/items/" + item_id + "/calendar.ics", 404)
        call("GET", attempt + "/items/" + interview["id"] + "/calendar.ics", 404)
        assert call("GET", second_path)["contact"] == "HR"
        assert call("GET", second_path)["resume_label"] == "rev-2"
        resume_path = "/resume-versions"
        assert call("GET", resume_path) == []
        resume_data = {"name": "Аналитик · декабрь", "url": "https://example.test/resumes/december.pdf"}
        resume = call("POST", resume_path, 201, json=resume_data)
        call("POST", resume_path, 409, json={**resume_data, "name": resume_data["name"].upper()})
        for invalid in ("javascript:alert(1)", "https://user:pass@example.test/resume"):
            call("POST", resume_path, 422, json={**resume_data, "url": invalid})
        profile_path = second_path + "/profile"
        call("PATCH", profile_path, 404, json={"resume_version_id": str(uuid4())})
        assert call("GET", second_path)["contact"] == "HR"
        call("PATCH", profile_path, json={"contact": "HR", "resume_label": "rev-2", "resume_version_id": resume["id"]})
        assert call("GET", second_path)["resume"] == resume
        assert call("GET", attempt)["resume"] is None
        archived = call("PATCH", resume_path + "/" + resume["id"], json={"archived": True})
        assert call("GET", resume_path, params={"include_archived": False}) == []
        assert call("GET", second_path)["resume"] == archived
        call("PATCH", attempt + "/profile", 409, json={"resume_version_id": resume["id"]})
        updated = call("PATCH", profile_path, json={"contact": "HR", "resume_label": "rev-2"})
        assert updated["resume_version_id"] == resume["id"]
        call("PATCH", profile_path, json={"contact": "HR", "resume_label": "rev-2", "resume_version_id": None})
        assert call("GET", second_path)["resume"] is None
        assert call("GET", second_path)["resume_label"] == "rev-2"
        call("PATCH", resume_path + "/" + resume["id"], json={"archived": False})
        assert call("GET", resume_path, params={"include_archived": False}) == [resume]
        call("PATCH", profile_path, json={"contact": "HR", "resume_label": "rev-2", "resume_version_id": resume["id"]})
        assert len(call("GET", "/today", params={"before": occurred(24)})["items"]) == 1
        assert call("GET", "/applications", params={"due_before": occurred(24)})["total"] == 1
        call("PATCH", second_path + "/items/" + task["id"], json={"completed": True})
        assert not call("GET", "/today", params={"before": occurred(24)})["items"]
        assert len(call("GET", "/today", params={"before": occurred(72)})["items"]) == 1
        call("PATCH", interview_path, json={"completed": True})
        call("GET", calendar_path, 404)
        call("PATCH", interview_path, json={"completed": False})
        assert client.get("/api/v1" + calendar_path).status_code == 200
        items_path = second_path + "/items"
        earlier = call("POST", items_path, 201, json={"kind": "interview", "text": "Раннее интервью", "due_at": occurred(30)})
        excluded = []
        for kind, hours, text in (
            ("interview", 60, "На верхней границе"),
            ("interview", -6, "Просрочено"),
            ("interview", 20, "Завершено"),
            ("task", 22, "Задача без интервью"),
        ):
            item = call("POST", items_path, 201, json={"kind": kind, "text": text, "due_at": occurred(hours)})
            excluded.append(item["id"])
            if text == "Завершено":
                call("PATCH", items_path + "/" + item["id"], json={"completed": True})
        batch_path = "/today/interviews.ics"
        window = {"before": occurred(60)}
        batch = client.get("/api/v1" + batch_path, params={**window, "reminder": 30})
        assert batch.status_code == 200
        assert batch.headers["content-type"] == "text/calendar; charset=utf-8"
        assert batch.headers["content-disposition"] == 'attachment; filename="careerlens-interviews.ics"'
        assert batch.headers["cache-control"] == "no-store"
        assert all(len(line) <= 75 for line in batch.content.split(b"\r\n"))
        raw = batch.text.replace("\r\n ", "")
        assert raw.count("BEGIN:VCALENDAR\r\n") == 1
        assert raw.count("BEGIN:VEVENT\r\n") == raw.count("END:VEVENT\r\n") == 2
        assert raw.count("BEGIN:VALARM\r\nTRIGGER:-PT30M\r\nACTION:DISPLAY\r\n") == 2
        assert raw.index(f"UID:interview-{earlier['id']}@careerlens") < raw.index(uid)
        assert all(item_id not in raw for item_id in excluded)
        manual = client.get("/api/v1" + batch_path, params=window)
        assert manual.status_code == 200 and "BEGIN:VALARM" not in manual.text
        call("GET", batch_path, 404, params={"before": occurred(1)})
        call("GET", batch_path, 422, params={**window, "reminder": 45})
        call("GET", batch_path, 422, params={"before": "2027-01-02T00:00:00"})
        call("PATCH", path + "/flags", json={"favorite": True, "archived": True})
        assert call("GET", "/vacancies", params={"archive": "active"})["total"] == initial
        assert call("GET", "/vacancies", params={"archive": "archived", "favorite": True})["total"] == 1
        assert len(call("GET", attempt)["events"]) == 4
        call("PATCH", path + "/flags", json={"archived": False})
        assert call("GET", path)["favorite"] and call("GET", path)["archived_at"] is None
        assert call("GET", "/analytics/overview")["vacancies_count"] == initial + 1
        catalog = call("GET", "/skills")
        pg = next(item for item in catalog if item["name"] == "postgresql")
        assert "postgres" in pg["aliases"] and len(catalog) >= 347
        suggestions_path = "/skills/suggestions"
        description = "Нужны Postgres и POSTGRESQL.\nПлюс SQL  Server, C++, C# и PowerBI."
        suggestions = call("POST", suggestions_path, json={"description": description})
        assert [item["name"] for item in suggestions] == ["postgresql", "microsoft sql server", "c++", "c#", "power bi"]
        assert suggestions[0] == {
            "skill_id": pg["id"], "name": "postgresql", "mention": "Postgres",
            "context": "Нужны Postgres и POSTGRESQL.",
        }
        assert call("POST", suggestions_path, json={"description": "Use PostgreSQLAdmin or go home."}) == []
        assert call("POST", suggestions_path, json={"description": "Golang and R."})[0]["name"] == "go"
        for invalid in ("   ", "a" * 20001):
            call("POST", suggestions_path, 422, json={"description": invalid})
        assert call("GET", "/skills") == catalog
        assert call("GET", path)["required_skills"] == []
        assert call("GET", path)["preferred_skills"] == []
        assert call("POST", "/skills", 201, json={"name": "Postgres"})["id"] == pg["id"]
        call("PUT", "/tracks/qa", json={"name": "Тестирование"})
        call("PUT", path, json={**payload, "track": "qa", "required_skills": ["Postgres", "SQL"],
                               "preferred_skills": ["postgresql"], "tags": ["sql"]})
        assert call("GET", "/vacancies", params={"skill": "postgres", "track": "qa"})["total"] == 1
        assert call("GET", path)["preferred_skills"] == []
        call("PUT", "/tracks/qa", json={"name": "QA", "archived": True})
        assert call("GET", path)["track"] == "qa"
        call("POST", "/vacancies", 422, json={**payload, "url": "https://example.test/archived", "track": "qa"})
        assert call("PUT", "/tags", params={"previous": "sql"}, json={"name": "Базы"})["name"] == "базы"
        assert call("GET", path)["tags"] == ["базы"]
        assert call("GET", "/vacancies", params={"tag": "базы"})["total"] == 1
        call("PUT", f"/skills/{pg['id']}/profile", json={"level": "practical", "note": "Практика"})
        call("PUT", f"/skills/{pg['id']}/learning", json={"priority": "high", "progress": "active"})
        compare = call("GET", "/comparison", params={"ids": vacancy["id"]})[0]
        assert compare["required"] == {"matched": 1, "total": 2, "percent": 50}
        assert compare["preferred"]["percent"] is None
        call("DELETE", f"/skills/{pg['id']}/profile", 204)
        assert any(item["name"] == "postgresql" for item in call("GET", "/skills/gaps", params={"track": "qa"}))
        view = call("POST", "/saved-views", 201, json={"name": "SQL в QA", "filters": {"track": "qa", "layout": "table"}})
        assert call("GET", "/saved-views")[0] == view



def exercise_analytics(conn, dsn):
    os.environ["DATABASE_URL"] = dsn
    for index, (status, salary_min, salary_max, currency) in enumerate((
        ("interview", 100, 200, "USD"), ("rejected", 150, 250, "USD"),
        ("withdrawn", 50, None, "USD"), ("screening", 100, 300, "EUR"),
    ), start=1):
        vacancy = conn.execute("""INSERT INTO vacancies
            (title,company,url,track,created_at,salary_min,salary_max,salary_currency,salary_period,personal_note)
            VALUES (%s,'Demo',%s,'data_analyst','2024-01-02T00:00Z',%s,%s,%s,%s,'EXCLUDE-ME')
            RETURNING id""", ("=1+1" if index == 1 else f"Cohort {index}",
                             f"https://example.test/analytics-{index}", salary_min, salary_max, currency, "hourly" if index == 3 else "monthly")).fetchone()[0]
        attempt = conn.execute("""INSERT INTO applications (vacancy_id,status,applied_at,contact)
            VALUES (%s,%s,'2024-01-02T00:00Z','PRIVATE-CONTACT') RETURNING id""",
                               (vacancy, status)).fetchone()[0]
        event = ("2024-01-03T00:00Z","2024-01-05T00:00Z","2024-01-04T00:00Z","2024-02-01T00:00Z")[index-1]
        conn.execute("""INSERT INTO application_events (application_id,from_status,to_status,changed_at)
            VALUES (%s,'applied',%s,%s)""", (attempt, status, event))

    scope = {"from":"2024-01-01","to":"2024-01-31","track":"data_analyst"}
    with TestClient(app) as client:
        response = client.get("/api/v1/analytics/overview", params={**scope, "currency":"USD"})
        assert response.status_code == 200, response.text
        report = response.json()
        assert report["applications_count"] == 4 and report["responses_count"] == 2
        assert report["response_rate"] == .5 and report["interview_rate"] == .25 and report["offer_rate"] == 0
        assert report["median_response_hours"] == 48
        assert sum(point["applications"] for point in report["activity"]) == 4
        assert sum(point["vacancies"] for point in report["activity"]) == 4
        assert report["directions"][0]["with_salary"] == 4
        assert report["salary"]["median_midpoint"] == 175 and report["salary"]["period"] == "monthly"
        hourly = client.get("/api/v1/analytics/overview", params={**scope, "currency":"USD", "pay_period":"hourly"}).json()
        assert hourly["salary"]["median_midpoint"] is None and hourly["salary"]["period"] == "hourly"
        assert sum(item["count"] for item in report["salary"]["bins"]) == 2
        assert next(row for row in report["salary"]["currencies"] if row["currency"] == "USD")["vacancies"] == 3
        detail = client.get("/api/v1/analytics/details", params={**scope, "metric":"response", "limit":1}).json()
        assert len(detail["items"]) == 1 and detail["has_more"]
        for url, params in [
            ("/analytics/details", {**scope, "metric":"response", "format":"csv"}),
            ("/analytics/export", {**scope, "currency":"USD"}),
            ("/vacancies/export", {"track":"data_analyst","search":"=1+1"}),
        ]:
            download = client.get("/api/v1" + url, params=params)
            assert download.status_code == 200, download.text
            assert download.content.startswith(b"\xef\xbb\xbf")
            assert "PRIVATE-CONTACT" not in download.text and "EXCLUDE-ME" not in download.text
            assert "attachment" in download.headers["Content-Disposition"]
            if url != "/analytics/export":
                assert "'=1+1" in download.text
        detail_csv = client.get("/api/v1/analytics/details",
                                params={**scope, "metric":"response", "format":"csv", "limit":1}).text
        assert "Cohort 2" in detail_csv and "Cohort 4" not in detail_csv
        assert client.get("/api/v1/analytics/overview", params={"from":"2024-02-02","to":"2024-01-02"}).status_code == 422


def main():
    admin_dsn = os.environ["CAREERLENS_TEST_DSN"]
    databases = ["cl_verify_" + uuid4().hex for _ in range(4)]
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
            fresh_dsn, legacy_dsn, restored_dsn, v11_dsn = [make_conninfo(admin_dsn, dbname=name) for name in databases]
            with psycopg.connect(fresh_dsn, autocommit=True) as fresh, psycopg.connect(legacy_dsn, autocommit=True) as legacy:
                from careerlens.importer import csv_records

                assert len(migrate(fresh, MIGRATIONS)) >= 5
                with TemporaryDirectory() as baseline:
                    for migration in sorted(MIGRATIONS.glob("*.sql"))[:3]:
                        copy2(migration, baseline)
                    assert len(migrate(legacy, Path(baseline))) == 3
                with SAMPLE.open(encoding="utf-8") as fixture:
                    for _, row in csv_records(fixture):
                        legacy.execute("""INSERT INTO vacancies (title,company,url,track,source,tags)
                                          VALUES (%s,%s,%s,%s,%s,ARRAY['стажировка'])""",
                                       (row.title, row.company, row.url, row.track, row.source))
                legacy.execute("INSERT INTO skills(name) VALUES ('postgres'), ('postgresql')")
                legacy.execute("""INSERT INTO vacancy_skills(vacancy_id,skill_id,requirement)
                    SELECT vacancies.id, skills.id,
                      (CASE WHEN skills.name='postgres' THEN 'required' ELSE 'preferred' END)::skill_requirement
                    FROM vacancies CROSS JOIN skills WHERE vacancies.url LIKE '%da-001'""")
                legacy.execute(Path("data/demo-applications.sql").read_text())
                legacy.execute("UPDATE applications SET resume_label='Метка из старой версии'")
                before = records(legacy)
                assert migrate(legacy, MIGRATIONS) == ["004_skills_workspace.sql", "005_skill_catalog.sql",
                                                      "006_salary_period.sql", "007_resume_versions.sql"]
                assert legacy.execute("""SELECT s.name, vs.requirement FROM vacancy_skills vs
                    JOIN skills s ON s.id=vs.skill_id""").fetchall() == [("postgresql", "required")]
                assert not migrate(legacy, MIGRATIONS)
                after = records(legacy)
                for table in ("applications", "application_events"):
                    assert before[table] == [({key: row[0][key] for key in old[0]},)
                                             for old, row in zip(before[table], after[table])]
                    assert len(before[table]) == len(after[table])
                assert [row[0]["id"] for row in before["vacancies"]] == [
                    row[0]["id"] for row in records(legacy)["vacancies"]
                ]
                assert inspect_schema(fresh) == inspect_schema(legacy)
                exercise_api(legacy_dsn)
                exercise_analytics(fresh, fresh_dsn)
                with psycopg.connect(v11_dsn, autocommit=True) as old:
                    old.execute((MIGRATIONS / "001_initial_schema.sql").read_text())
                    original = old.execute("""INSERT INTO vacancies (title,company,url,track)
                        VALUES ('Legacy','Demo','https://legacy.invalid/','other') RETURNING id""").fetchone()[0]
                    assert len(migrate(old, MIGRATIONS)) == len(list(MIGRATIONS.glob("*.sql")))
                    assert old.execute("SELECT id, salary_period FROM vacancies").fetchone() == (original, None)
                    assert inspect_schema(old) == inspect_schema(fresh)
                with TemporaryDirectory() as temporary:
                    backup = Path(temporary) / "careerlens.dump"
                    subprocess.run([str(pg_bin.resolve() / "pg_dump") if pg_bin != Path(".") else "pg_dump",
                                    "-Fc", "-f", str(backup), databases[1]], env=pg_env, check=True)
                    subprocess.run([str(pg_bin.resolve() / "pg_restore") if pg_bin != Path(".") else "pg_restore",
                                    "--exit-on-error", "--no-owner", "-d", databases[2], str(backup)], env=pg_env, check=True)
                    with psycopg.connect(restored_dsn, autocommit=True) as restored:
                        assert records(restored) == records(legacy)
                        assert not migrate(restored, MIGRATIONS)
            print("Clean schema, upgrades, backup, resume versions, skill suggestions, reports and calendar export verified.")
        finally:
            for name in created:
                admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


if __name__ == "__main__":
    main()
