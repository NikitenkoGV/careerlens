"""Measure HTTP latency on a disposable, deterministic CareerLens fixture."""

from datetime import datetime
import os
from pathlib import Path
import platform
from statistics import quantiles
from time import perf_counter
from uuid import uuid4

from fastapi.testclient import TestClient
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from careerlens.api import app
from careerlens.migrate import migrate

FIXTURE = """
INSERT INTO vacancies (title, company, url, track, created_at, salary_min, salary_max, salary_currency)
SELECT 'Analyst ' || n, 'Firm ' || n%100, 'https://benchmark.invalid/' || n,
       (ARRAY['data_analyst','system_analyst','database_admin'])[n%3 + 1],
       '2024-01-02T00:00Z'::timestamptz + n%175 * interval '1 day',
       1500+n%3000, 2500+n%3000, (ARRAY['USD','EUR'])[n%2 + 1]
FROM generate_series(1,10000) n;

INSERT INTO vacancy_skills (vacancy_id,skill_id,requirement)
SELECT v.id,s.id, 'required' FROM vacancies v CROSS JOIN skills s
WHERE s.name IN ('sql','postgresql','bpmn');

INSERT INTO applications (vacancy_id,status,applied_at,created_at)
SELECT id,'interview',created_at + interval '1 day', created_at
FROM vacancies ORDER BY url LIMIT 5000;

-- Ten synthetic event rows per attempt are enough to exercise indexed history queries.
INSERT INTO application_events (application_id,from_status,to_status,changed_at)
SELECT id,'applied',
       (CASE WHEN n < 6 THEN 'screening' ELSE 'interview' END)::application_status,
       applied_at + n * interval '4 hours'
FROM applications CROSS JOIN generate_series(1,10) n;
"""

REQUESTS = (
    ("/vacancies", {"search": "Analyst", "track": "data_analyst", "skill": "postgres", "has_salary": True}),
    ("/applications", {"track": "system_analyst", "status": "interview"}),
    ("/analytics/overview", {"from": "2024-01-01", "to": "2024-06-30", "currency": "USD"}),
    ("/analytics/details", {"from": "2024-01-01", "to": "2024-06-30", "metric": "response"}),
)


def main():
    admin_dsn = os.environ["CAREERLENS_TEST_DSN"]
    database = "cl_perf_" + uuid4().hex
    with psycopg.connect(admin_dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
        try:
            dsn = make_conninfo(admin_dsn, dbname=database)
            with psycopg.connect(dsn, autocommit=True) as conn:
                version = conn.execute("SHOW server_version").fetchone()[0]
                migrate(conn, Path("db/migrations"))
                conn.execute(FIXTURE)
                conn.execute("ANALYZE")
            os.environ["DATABASE_URL"] = dsn
            print(f"{platform.platform()} | Python {platform.python_version()} | PostgreSQL {version} | "
                  f"{os.cpu_count()} logical CPU reported | {datetime.now().astimezone():%Y-%m-%d}")
            with TestClient(app) as client:
                for route, params in REQUESTS:
                    for _ in range(5):
                        assert client.get("/api/v1" + route, params=params).status_code == 200
                    measured = []
                    for _ in range(40):
                        started = perf_counter()
                        result = client.get("/api/v1" + route, params=params)
                        measured.append(perf_counter() - started)
                        assert result.status_code == 200, result.text
                    p95 = quantiles(measured, n=100, method="inclusive")[94]
                    print(f"{route}  p95={p95 * 1000:.1f} ms  {params}")
                    assert p95 <= 2, f"{route} exceeds the 2s target"
        finally:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(database)))


if __name__ == "__main__":
    main()
