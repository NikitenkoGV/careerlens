"""CareerLens web interface and REST API."""

from __future__ import annotations

import csv
import logging
from dataclasses import asdict, fields
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_CEILING
from hashlib import sha256
from io import StringIO
from pathlib import Path
from statistics import median
from typing import Annotated, Literal
from uuid import UUID

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from psycopg import Connection, OperationalError, errors, sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from careerlens import reports, workspace
from careerlens.calendar import interview_download
from careerlens.exports import csv_download
from careerlens.importer import add_vacancy_skills, VacancyRow, connect, import_rows, insert_vacancy, parse_row, preview_rows, require_track

load_dotenv(Path.cwd() / ".env")
WEB = Path(__file__).with_name("web")
MAX_CSV_BYTES = 2 * 1024 * 1024

app = FastAPI(title="CareerLens", version="2.4.0", docs_url="/docs")
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]", "testserver"])
app.mount("/assets", StaticFiles(directory=WEB), name="assets")
app.include_router(workspace.router, prefix="/api/v1")

Track = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
Status = Literal["saved", "planned", "applied", "screening", "interview", "offer", "rejected", "withdrawn"]
TRANSITIONS = {
    "saved": ("planned", "withdrawn"),
    "planned": ("applied", "withdrawn"),
    "applied": ("screening", "interview", "offer", "rejected", "withdrawn"),
    "screening": ("interview", "offer", "rejected", "withdrawn"),
    "interview": ("offer", "rejected", "withdrawn"),
    "offer": (),
    "rejected": (),
    "withdrawn": (),
}

LATEST_ATTEMPT = """
LEFT JOIN LATERAL (
    SELECT id, status, applied_at FROM applications
    WHERE vacancy_id = v.id
    ORDER BY (status NOT IN ('offer','rejected','withdrawn')) DESC, created_at DESC, id DESC
    LIMIT 1
) a ON true
"""

VACANCY_DETAILS = """
SELECT v.*, a.id AS application_id, a.status AS application_status, a.applied_at,
       ARRAY(SELECT s.name FROM vacancy_skills vs JOIN skills s ON s.id = vs.skill_id
             WHERE vs.vacancy_id = v.id AND vs.requirement = 'required' ORDER BY s.name) AS required_skills,
       ARRAY(SELECT s.name FROM vacancy_skills vs JOIN skills s ON s.id = vs.skill_id
             WHERE vs.vacancy_id = v.id AND vs.requirement = 'preferred' ORDER BY s.name) AS preferred_skills
FROM vacancies v
""" + LATEST_ATTEMPT
VACANCY_FILTER = """
WHERE (%(track)s::text IS NULL OR v.track = %(track)s)
  AND (NOT %(favorite)s OR v.favorite)
  AND (%(archive)s = 'all' OR (v.archived_at IS NOT NULL) = (%(archive)s = 'archived'))
  AND (%(tag)s = '' OR lower(%(tag)s) = ANY(v.tags))
  AND (NOT %(tracked)s OR a.id IS NOT NULL)
  AND (%(status)s::application_status IS NULL OR a.status = %(status)s)
  AND (NOT %(has_salary)s OR v.salary_min IS NOT NULL OR v.salary_max IS NOT NULL)
  AND (%(skill)s = '' OR EXISTS (
      SELECT 1 FROM vacancy_skills vs JOIN skills s ON s.id = vs.skill_id
      WHERE vs.vacancy_id = v.id AND (s.name = lower(%(skill)s) OR EXISTS (
          SELECT 1 FROM skill_aliases WHERE alias = lower(%(skill)s) AND skill_id = s.id
      ))
  ))
  AND (strpos(lower(v.title), lower(%(search)s)) > 0
       OR strpos(lower(v.company), lower(%(search)s)) > 0
       OR strpos(lower(coalesce(v.location, '')), lower(%(search)s)) > 0
       OR strpos(lower(coalesce(v.description, '')), lower(%(search)s)) > 0)
"""


SalaryPeriod = Literal["hourly", "monthly", "yearly", "one_time", "unspecified"]


class VacancyExtras(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    description: str | None = Field(default=None, max_length=20000)
    personal_note: str | None = Field(default=None, max_length=5000)
    work_format: Literal["remote", "hybrid", "onsite"] | None = None
    employment_type: str | None = Field(default=None, max_length=60)
    seniority: str | None = Field(default=None, max_length=60)
    closing_date: date | None = None
    salary_period: Literal["hourly", "monthly", "yearly", "one_time"] | None = None
    tags: list[Annotated[str, Field(min_length=1, max_length=40)]] = Field(
        default_factory=list, max_length=20
    )


class VacancyFlags(BaseModel):
    favorite: bool | None = None
    archived: bool | None = None


class VacancyInput(VacancyExtras):
    model_config = ConfigDict(str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    company: str = Field(min_length=1, max_length=200)
    url: str = Field(min_length=1, max_length=2048)
    track: Track
    source: str = Field(default="manual", max_length=80)
    external_id: str | None = Field(default=None, max_length=200)
    location: str | None = Field(default=None, max_length=200)
    posted_at: str | None = Field(default=None, max_length=50)
    salary_min: str | float | None = None
    salary_max: str | float | None = None
    salary_currency: str | None = Field(default=None, max_length=3)
    required_skills: str | list[str] = ""
    preferred_skills: str | list[str] = ""

    def to_row(self):
        values = self.model_dump(include={field.name for field in fields(VacancyRow)})
        for key in ("required_skills", "preferred_skills"):
            if isinstance(values[key], list):
                values[key] = ";".join(values[key])
        for key in ("salary_min", "salary_max"):
            if values[key] is not None:
                values[key] = str(values[key])
        try:
            return parse_row(values)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


class NoteInput(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


class ApplicationInput(NoteInput):
    vacancy_id: UUID
    occurred_at: AwareDatetime | None = None


class StatusInput(NoteInput):
    status: Status
    occurred_at: AwareDatetime | None = None
    version: int | None = Field(default=None, ge=1)


class EventEdit(NoteInput):
    status: Status
    occurred_at: AwareDatetime
    version: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=500)
    model_config = ConfigDict(str_strip_whitespace=True)


class ApplicationProfile(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    contact: str | None = Field(default=None, max_length=2000)
    resume_label: str | None = Field(default=None, max_length=160)
    resume_version_id: UUID | None = None


class AgendaInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    kind: Literal["task", "interview", "note"]
    text: str = Field(min_length=1, max_length=2000)
    due_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def check_due_date(self):
        if (self.kind == "note") != (self.due_at is None):
            raise ValueError("У задачи и интервью должен быть срок, у заметки срока нет.")
        return self


class AgendaItem(AgendaInput):
    id: UUID
    application_id: UUID
    completed_at: datetime | None
    created_at: datetime


class AgendaCompletion(BaseModel):
    completed: bool


class AgendaListItem(AgendaItem):
    vacancy_id: UUID
    title: str
    company: str


class TodayPage(BaseModel):
    items: list[AgendaListItem]
    has_more: bool


class EventRevision(BaseModel):
    id: int
    event_id: int
    previous: dict
    replacement: dict
    reason: str
    recorded_at: datetime


class Health(BaseModel):
    status: Literal["ok"]
    database: Literal["ok"]


class VacancyOut(BaseModel):
    id: UUID
    title: str
    company: str
    url: str
    track: Track
    source: str
    external_id: str | None
    location: str | None
    description: str | None
    personal_note: str | None
    work_format: str | None
    employment_type: str | None
    seniority: str | None
    closing_date: date | None
    tags: list[str]
    favorite: bool
    archived_at: datetime | None
    posted_at: datetime | None
    salary_min: Decimal | None
    salary_max: Decimal | None
    salary_currency: str | None
    salary_period: SalaryPeriod | None
    created_at: datetime
    updated_at: datetime
    application_id: UUID | None
    application_status: Status | None
    applied_at: datetime | None
    required_skills: list[str]
    preferred_skills: list[str]


class VacancyPage(BaseModel):
    items: list[VacancyOut]
    total: int
    limit: int
    offset: int


class ApplicationOut(BaseModel):
    id: UUID
    version: int
    contact: str | None
    resume_label: str | None
    resume_version_id: UUID | None
    vacancy_id: UUID
    status: Status
    applied_at: datetime | None
    note: str | None
    created_at: datetime
    updated_at: datetime


class ApplicationEvent(BaseModel):
    id: int
    application_id: UUID
    from_status: Status | None
    to_status: Status
    changed_at: datetime
    recorded_at: datetime
    note: str | None


class AttemptListItem(ApplicationOut):
    title: str
    company: str
    track: Track
    next_due: datetime | None
    allowed_statuses: list[Status]


class ApplicationPage(BaseModel):
    items: list[AttemptListItem]
    total: int


class ApplicationHistory(ApplicationOut):
    resume: workspace.ResumeVersion | None
    items: list[AgendaItem]
    revisions: list[EventRevision]
    attempts: list[ApplicationOut]
    events: list[ApplicationEvent]
    allowed_statuses: list[Status]


class ImportResult(BaseModel):
    created: int
    skipped: int
    errors: list[tuple[int, str]]


class SkillCount(BaseModel):
    name: str
    mentions: int
    required: int
    preferred: int


class StatusCount(BaseModel):
    status: Status
    count: int


class ActivityPoint(BaseModel):
    start: date
    end: date
    vacancies: int
    applications: int


class DirectionSkill(BaseModel):
    name: str
    mentions: int


class DirectionBreakdown(BaseModel):
    code: str
    name: str
    vacancies: int
    with_salary: int
    applications: int
    responses: int
    interviews: int
    offers: int
    skills: list[DirectionSkill]


class SalaryCounts(BaseModel):
    vacancies: int
    full_ranges: int


class SalaryCurrency(SalaryCounts):
    currency: str
    periods: dict[str, SalaryCounts]


class SalaryBin(BaseModel):
    lower: float
    upper: float
    count: int


class SalaryReport(BaseModel):
    currencies: list[SalaryCurrency]
    currency: str | None
    period: SalaryPeriod | None
    median_midpoint: float | None
    bins: list[SalaryBin]


class AnalyticsOverview(BaseModel):
    vacancies_count: int
    salary_count: int
    applications_count: int
    responses_count: int
    interview_count: int
    offer_count: int
    response_rate: float | None
    interview_rate: float | None
    offer_rate: float | None
    directions: list[DirectionBreakdown]
    salary: SalaryReport
    median_response_hours: float | None
    skills: list[SkillCount]
    statuses: list[StatusCount]
    activity: list[ActivityPoint]


@app.middleware("http")
async def same_origin_writes(request: Request, call_next):
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        origin = request.headers.get("origin")
        expected = f"{request.url.scheme}://{request.headers.get('host')}"
        if (origin and origin != expected) or request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"detail": "Запрос должен исходить из CareerLens."}, status_code=403)
        if request.method != "DELETE":
            expected_type = "text/csv" if request.url.path in {"/api/v1/import", "/api/v1/import/preview"} else "application/json"
            if request.headers.get("content-type", "").split(";")[0].strip().lower() != expected_type:
                return JSONResponse({"detail": f"Ожидается Content-Type: {expected_type}."}, status_code=415)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(OperationalError)
@app.exception_handler(errors.UndefinedTable)
async def unavailable(_request: Request, exc: Exception):
    logging.getLogger(__name__).error("Database unavailable: %s", type(exc).__name__)
    return JSONResponse({"detail": "База недоступна. Проверьте запуск PostgreSQL и миграции."}, status_code=503)


@app.exception_handler(errors.DataError)
async def invalid_data(_request: Request, exc: Exception):
    return JSONResponse({"detail": "Некоторые значения выходят за допустимые пределы."}, status_code=422)


def database():
    with connect() as conn:
        yield conn


def select(conn, sql, params=()):
    return conn.cursor(row_factory=dict_row).execute(sql, params)


DB = Annotated[Connection, Depends(database)]
PREFIX = "/api/v1"


@app.get("/", include_in_schema=False)
def homepage():
    return FileResponse(WEB / "index.html")


@app.get(PREFIX + "/health", response_model=Health)
def health(conn: DB):
    conn.execute("SELECT id FROM vacancies LIMIT 0")
    return {"status": "ok", "database": "ok"}


def vacancy_query(track: Track | None = None, search: str = Query("", max_length=100),
                  tracked: bool = False, status: Status | None = None,
                  skill: str = Query("", max_length=100), has_salary: bool = False,
                  sort: Literal["recent", "oldest", "company"] = "recent",
                  favorite: bool = False, archive: Literal["active", "archived", "all"] = "all",
                  tag: str = Query("", max_length=40)):
    params = dict(track=track, search=search.strip(), tracked=tracked, status=status,
                  skill=skill.strip(), has_salary=has_salary, favorite=favorite, archive=archive, tag=tag.strip())
    order = {"recent": "v.created_at DESC", "oldest": "v.created_at", "company": "lower(v.company)"}[sort]
    return params, f" ORDER BY {order}, v.id"


VacancyQuery = Annotated[tuple, Depends(vacancy_query)]


@app.get(PREFIX + "/vacancies", response_model=VacancyPage)
def list_vacancies(conn: DB, query: VacancyQuery, limit: int = Query(25, ge=1, le=100),
                   offset: int = Query(0, ge=0)):
    params, order = query
    params.update(limit=limit, offset=offset)
    count_sql = "SELECT count(*) FROM vacancies v " + LATEST_ATTEMPT + VACANCY_FILTER
    listing_sql = VACANCY_DETAILS + VACANCY_FILTER + order + " LIMIT %(limit)s OFFSET %(offset)s"
    with conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        total = conn.execute(count_sql, params).fetchone()[0]
        items = select(conn, listing_sql, params).fetchall()
    return dict(items=items, total=total, limit=limit, offset=offset)


@app.get(PREFIX + "/vacancies/export", response_class=Response,
         responses={200: {"content": {"text/csv": {}}}})
def export_vacancies(conn: DB, query: VacancyQuery):
    params, order = query
    query_sql = """
        SELECT v.title, v.company, v.url, v.track, v.location, v.work_format,
               v.salary_min, v.salary_max, v.salary_currency, v.salary_period, v.created_at
        FROM vacancies v
    """
    data = conn.execute(query_sql + LATEST_ATTEMPT + VACANCY_FILTER + order, params)
    return csv_download("careerlens-vacancies.csv",
                        ("title", "company", "url", "track", "location", "work_format",
                         "salary_min", "salary_max", "salary_currency", "salary_period", "created_at"), data)


def vacancy_details(conn, vacancy_id):
    row = select(conn, VACANCY_DETAILS + " WHERE v.id = %s", (vacancy_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Вакансия не найдена.")
    return row


@app.get(PREFIX + "/vacancies/{vacancy_id}", response_model=VacancyOut)
def get_vacancy(vacancy_id: UUID, conn: DB):
    return vacancy_details(conn, vacancy_id)


@app.patch(PREFIX + "/vacancies/{vacancy_id}/flags", response_model=VacancyOut)
def update_vacancy_flags(vacancy_id: UUID, payload: VacancyFlags, conn: DB):
    with conn.transaction():
        updated = conn.execute(
            """UPDATE vacancies
               SET favorite = coalesce(%(favorite)s, favorite),
                   archived_at = CASE WHEN %(archived)s::boolean IS NULL THEN archived_at
                                      WHEN %(archived)s THEN coalesce(archived_at, now()) END,
                   updated_at = now()
               WHERE id = %(id)s RETURNING id""",
            {**payload.model_dump(), "id": vacancy_id},
        ).fetchone()
        if updated is None:
            raise HTTPException(404, "Вакансия не найдена.")
        return vacancy_details(conn, vacancy_id)


def save_vacancy_extras(conn, vacancy_id, payload: VacancyInput):
    fields = payload.model_dump(include=set(VacancyExtras.model_fields), exclude_unset=True)
    if "tags" in fields:
        fields["tags"] = list(dict.fromkeys(tag.strip().lower() for tag in fields["tags"] if tag.strip()))
        old_tags = conn.execute("SELECT tags FROM vacancies WHERE id=%s", (vacancy_id,)).fetchone()[0]
        for tag in sorted(fields["tags"]):
            conn.execute("INSERT INTO vacancy_tags(name) VALUES (%s) ON CONFLICT DO NOTHING", (tag,))
            archived = conn.execute("SELECT archived FROM vacancy_tags WHERE name=%s", (tag,)).fetchone()[0]
            if archived and tag not in old_tags:
                raise HTTPException(422, f"Метка «{tag}» архивирована.")
    if fields:
        assignments = sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(key)) for key in fields)
        conn.execute(sql.SQL("UPDATE vacancies SET {} WHERE id = %s").format(assignments),
                     (*fields.values(), vacancy_id))


def duplicate_vacancy(conn, vacancy, exclude=None):
    row = conn.execute(
        """SELECT id FROM vacancies
           WHERE (url = %(url)s OR (source = %(source)s AND external_id = %(external_id)s))
             AND (%(exclude)s::uuid IS NULL OR id <> %(exclude)s::uuid)
           ORDER BY (url = %(url)s) DESC LIMIT 1""",
        dict(url=vacancy.url, source=vacancy.source, external_id=vacancy.external_id, exclude=exclude),
    ).fetchone()
    return HTTPException(409, {
        "message": "Вакансия с этой ссылкой или внешним ID уже есть.",
        "vacancy_id": str(row[0]) if row else None,
    })


@app.post(PREFIX + "/vacancies", status_code=201, response_model=VacancyOut)
def create_vacancy(payload: VacancyInput, conn: DB):
    vacancy = payload.to_row()
    with conn.transaction():
        workspace.lock_tags(conn)
        try:
            inserted = insert_vacancy(conn, vacancy)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if not inserted:
            raise duplicate_vacancy(conn, vacancy)
        vacancy_id = conn.execute("SELECT id FROM vacancies WHERE url = %s", (vacancy.url,)).fetchone()[0]
        save_vacancy_extras(conn, vacancy_id, payload)
        return vacancy_details(conn, vacancy_id)


@app.put(PREFIX + "/vacancies/{vacancy_id}", response_model=VacancyOut)
def edit_vacancy(vacancy_id: UUID, payload: VacancyInput, conn: DB):
    vacancy = payload.to_row()
    try:
        with conn.transaction():
            workspace.lock_tags(conn)
            current = conn.execute("SELECT track FROM vacancies WHERE id=%s FOR UPDATE", (vacancy_id,)).fetchone()
            if current is None:
                raise HTTPException(404, "Вакансия не найдена.")
            try:
                require_track(conn, vacancy.track, retained=current[0])
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            updated = conn.execute(
                """UPDATE vacancies SET title=%(title)s, company=%(company)s, url=%(url)s,
                      track=%(track)s, location=%(location)s, source=%(source)s, external_id=%(external_id)s,
                      posted_at=%(posted_at)s, salary_min=%(salary_min)s, salary_max=%(salary_max)s,
                      salary_currency=%(salary_currency)s, updated_at=now()
                   WHERE id=%(id)s RETURNING id""",
                {**asdict(vacancy), "id": vacancy_id},
            ).fetchone()
            if updated is None:
                raise HTTPException(404, "Вакансия не найдена.")
            conn.execute("DELETE FROM vacancy_skills WHERE vacancy_id = %s", (vacancy_id,))
            add_vacancy_skills(conn, vacancy_id, vacancy)
            save_vacancy_extras(conn, vacancy_id, payload)
            return vacancy_details(conn, vacancy_id)
    except errors.UniqueViolation as exc:
        raise duplicate_vacancy(conn, vacancy, vacancy_id) from exc


@app.delete(PREFIX + "/vacancies/{vacancy_id}", status_code=204)
def delete_vacancy(vacancy_id: UUID, conn: DB):
    try:
        deleted = conn.execute("DELETE FROM vacancies WHERE id = %s RETURNING id", (vacancy_id,)).fetchone()
    except errors.ForeignKeyViolation as exc:
        raise HTTPException(409, "У вакансии есть отклик с историей.") from exc
    if deleted is None:
        raise HTTPException(404, "Вакансия не найдена.")
    return Response(status_code=204)


ATTEMPT_LIST = """
FROM applications a JOIN vacancies v ON v.id = a.vacancy_id
LEFT JOIN LATERAL (
    SELECT min(due_at) AS next_due FROM application_items
    WHERE application_id = a.id AND completed_at IS NULL
) next_action ON true
WHERE (%(track)s::text IS NULL OR v.track = %(track)s)
  AND (%(status)s::application_status IS NULL OR a.status = %(status)s)
  AND (strpos(lower(v.title), lower(%(search)s)) > 0 OR strpos(lower(v.company), lower(%(search)s)) > 0)
  AND (%(start)s::timestamptz IS NULL OR next_due >= %(start)s::timestamptz)
  AND (%(end)s::timestamptz IS NULL OR next_due < %(end)s::timestamptz)
"""


@app.get(PREFIX + "/applications", response_model=ApplicationPage)
def list_applications(conn: DB, track: Track | None = None, status: Status | None = None,
                      search: str = Query("", max_length=100), limit: int = Query(24, ge=1, le=100),
                      offset: int = Query(0, ge=0), due_from: AwareDatetime | None = None,
                      due_before: AwareDatetime | None = None):
    if due_from and due_before and due_from >= due_before:
        raise HTTPException(422, "Конец периода должен быть позже его начала.")
    params = dict(track=track, status=status, search=search.strip(), limit=limit, offset=offset,
                  start=due_from, end=due_before)
    with conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        total = conn.execute("SELECT count(*) " + ATTEMPT_LIST, params).fetchone()[0]
        rows = select(conn, "SELECT a.*, v.title, v.company, v.track, next_due " + ATTEMPT_LIST
                      + " ORDER BY next_due NULLS LAST, a.updated_at DESC, a.id LIMIT %(limit)s OFFSET %(offset)s",
                      params).fetchall()
    return dict(items=[{**row, "allowed_statuses": TRANSITIONS[row["status"]]} for row in rows], total=total)


def event_time(value: datetime | None) -> datetime:
    now = datetime.now(timezone.utc)
    if value is not None and value > now:
        raise HTTPException(422, "Фактическое событие не может быть в будущем.")
    return value or now


def lock_attempt(conn, application_id, version=None):
    item = select(conn, "SELECT * FROM applications WHERE id = %s FOR UPDATE", (application_id,)).fetchone()
    if item is None:
        raise HTTPException(404, "Отклик не найден.")
    if version is not None and item["version"] != version:
        raise HTTPException(409, "Отклик изменился. Откройте карточку заново.")
    return item


@app.post(PREFIX + "/applications", status_code=201, response_model=ApplicationOut)
def create_application(payload: ApplicationInput, conn: DB):
    changed_at = event_time(payload.occurred_at)
    try:
        with conn.transaction():
            item = select(
                conn, "INSERT INTO applications (vacancy_id, note) VALUES (%s, %s) RETURNING *",
                (payload.vacancy_id, payload.note),
            ).fetchone()
            conn.execute(
                "INSERT INTO application_events (application_id, to_status, note, changed_at) VALUES (%s, 'saved', %s, %s)",
                (item["id"], payload.note, changed_at),
            )
            return item
    except errors.ForeignKeyViolation as exc:
        raise HTTPException(404, "Вакансия не найдена.") from exc
    except errors.UniqueViolation as exc:
        raise HTTPException(409, "У этой вакансии уже есть открытый отклик.") from exc


@app.get(PREFIX + "/applications/{application_id}", response_model=ApplicationHistory)
def application_history(application_id: UUID, conn: DB):
    with conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        item = select(conn, "SELECT * FROM applications WHERE id = %s", (application_id,)).fetchone()
        if item is None:
            raise HTTPException(404, "Отклик не найден.")
        events = select(conn, "SELECT * FROM application_events WHERE application_id = %s ORDER BY changed_at DESC, id DESC",
                        (application_id,)).fetchall()
        items = select(conn, "SELECT * FROM application_items WHERE application_id = %s ORDER BY created_at DESC, id",
                       (application_id,)).fetchall()
        attempts = select(conn, "SELECT * FROM applications WHERE vacancy_id = %s ORDER BY created_at DESC, id",
                          (item["vacancy_id"],)).fetchall()
        revisions = select(conn, """SELECT r.* FROM application_event_revisions r
                           JOIN application_events e ON e.id = r.event_id
                           WHERE e.application_id = %s ORDER BY r.id DESC""", (application_id,)).fetchall()
        resume = None
        if item["resume_version_id"] is not None:
            resume = select(conn, "SELECT id, name, url, archived FROM resume_versions WHERE id=%s",
                            (item["resume_version_id"],)).fetchone()
        return {**item, "events": events, "allowed_statuses": TRANSITIONS[item["status"]],
                "items": items, "attempts": attempts, "revisions": revisions, "resume": resume}


@app.patch(PREFIX + "/applications/{application_id}/status", response_model=ApplicationOut)
def change_status(application_id: UUID, payload: StatusInput, conn: DB):
    with conn.transaction():
        item = lock_attempt(conn, application_id, payload.version)
        previous = item["status"]
        if payload.status not in TRANSITIONS[previous]:
            raise HTTPException(422, "Этот переход между статусами недоступен.")
        changed_at = event_time(payload.occurred_at)
        last_event = conn.execute("SELECT max(changed_at) FROM application_events WHERE application_id = %s",
                                  (application_id,)).fetchone()[0]
        if last_event is not None and changed_at < last_event:
            raise HTTPException(422, "Дата перехода не может быть раньше последнего события.")
        conn.execute(
            "INSERT INTO application_events (application_id, from_status, to_status, note, changed_at) VALUES (%s,%s,%s,%s,%s)",
            (application_id, previous, payload.status, payload.note, changed_at),
        )
        applied = changed_at if payload.status == "applied" else item["applied_at"]
        return write_status(conn, application_id, payload.status, applied)


def write_status(conn, application_id, status, applied_at):
    return select(
        conn, """UPDATE applications SET status=%s, applied_at=%s,
                      updated_at=clock_timestamp(), version=version+1 WHERE id=%s RETURNING *""",
        (status, applied_at, application_id),
    ).fetchone()


@app.patch(PREFIX + "/applications/{application_id}/events/{event_id}", response_model=ApplicationOut)
def correct_event(application_id: UUID, event_id: int, payload: EventEdit, conn: DB):
    try:
        with conn.transaction():
            lock_attempt(conn, application_id, payload.version)
            happened = event_time(payload.occurred_at)
            events = select(conn, "SELECT * FROM application_events WHERE application_id = %s",
                            (application_id,)).fetchall()
            target = next((event for event in events if event["id"] == event_id), None)
            if target is None:
                raise HTTPException(404, "Событие не найдено.")
            def snapshot(event):
                return dict(to_status=event["to_status"], from_status=event["from_status"],
                            changed_at=event["changed_at"].isoformat(), note=event["note"])
            previous = snapshot(target)
            target.update(to_status=payload.status, changed_at=happened, note=payload.note)
            state, applied = None, None
            for event in sorted(events, key=lambda row: (row["changed_at"], row["id"])):
                next_state = event["to_status"]
                if next_state not in (TRANSITIONS[state] if state else ("saved",)):
                    raise HTTPException(422, f"Нарушена последовательность: переход {state or 'начало'} → {next_state}.")
                if event is target or event["from_status"] != state:
                    conn.execute("""UPDATE application_events SET from_status=%s, to_status=%s,
                                    changed_at=%s, note=%s WHERE id=%s""",
                                 (state, next_state, event["changed_at"], event["note"], event["id"]))
                    event["from_status"] = state
                state = next_state
                if state == "applied":
                    applied = event["changed_at"]
            conn.execute("""INSERT INTO application_event_revisions (event_id, previous, replacement, reason)
                            VALUES (%s, %s, %s, %s)""",
                         (event_id, Jsonb(previous), Jsonb(snapshot(target)), payload.reason))
            return write_status(conn, application_id, state, applied)
    except errors.UniqueViolation as exc:
        raise HTTPException(409, "У вакансии уже есть другая открытая попытка.") from exc


@app.patch(PREFIX + "/applications/{application_id}/profile", response_model=ApplicationOut)
def set_application_profile(application_id: UUID, payload: ApplicationProfile, conn: DB):
    with conn.transaction():
        item = lock_attempt(conn, application_id)
        resume_id = item["resume_version_id"]
        if "resume_version_id" in payload.model_fields_set:
            resume_id = payload.resume_version_id
        if resume_id is not None and resume_id != item["resume_version_id"]:
            resume = conn.execute("SELECT archived FROM resume_versions WHERE id=%s FOR SHARE", (resume_id,)).fetchone()
            if resume is None:
                raise HTTPException(404, "Версия резюме не найдена.")
            if resume[0]:
                raise HTTPException(409, "Версия резюме в архиве. Выбери активную версию.")
        return select(conn, """UPDATE applications SET contact=%s, resume_label=%s, resume_version_id=%s
                               WHERE id=%s RETURNING *""",
                      (payload.contact, payload.resume_label, resume_id, application_id)).fetchone()


@app.post(PREFIX + "/applications/{application_id}/items", status_code=201, response_model=AgendaItem)
def add_agenda_item(application_id: UUID, payload: AgendaInput, conn: DB):
    with conn.transaction():
        lock_attempt(conn, application_id)
        return select(conn, """INSERT INTO application_items (application_id, kind, text, due_at)
                               VALUES (%s,%s,%s,%s) RETURNING *""",
                      (application_id, payload.kind, payload.text, payload.due_at)).fetchone()


@app.put(PREFIX + "/applications/{application_id}/items/{item_id}", response_model=AgendaItem)
def edit_agenda_item(application_id: UUID, item_id: UUID, payload: AgendaInput, conn: DB):
    saved = select(conn, """UPDATE application_items SET text=%s, due_at=%s
                       WHERE application_id=%s AND id=%s AND kind=%s RETURNING *""",
                   (payload.text, payload.due_at, application_id, item_id, payload.kind)).fetchone()
    if saved is None:
        raise HTTPException(404, "Запись не найдена или её тип изменился.")
    return saved


@app.patch(PREFIX + "/applications/{application_id}/items/{item_id}", response_model=AgendaItem)
def complete_agenda_item(application_id: UUID, item_id: UUID, payload: AgendaCompletion, conn: DB):
    saved = select(conn, """UPDATE application_items
        SET completed_at=CASE WHEN %s THEN coalesce(completed_at, now()) END
        WHERE application_id=%s AND id=%s AND kind <> 'note' RETURNING *""",
        (payload.completed, application_id, item_id)).fetchone()
    if saved is None:
        raise HTTPException(404, "Задача или интервью не найдены.")
    return saved


INTERVIEW_DOWNLOAD_RESPONSES = {
    200: {"content": {"text/calendar": {"schema": {"type": "string"}}}},
    404: {"description": "Открытых интервью для выгрузки нет."},
}
INTERVIEW_EXPORT_QUERY = """
    SELECT i.id, i.text, i.due_at, v.title, v.company
    FROM application_items i JOIN applications a ON a.id=i.application_id
    JOIN vacancies v ON v.id=a.vacancy_id
    WHERE i.kind='interview' AND i.completed_at IS NULL
"""


@app.get(
    PREFIX + "/applications/{application_id}/items/{item_id}/calendar.ics",
    response_class=Response,
    responses=INTERVIEW_DOWNLOAD_RESPONSES,
)
def export_interview(application_id: UUID, item_id: UUID, conn: DB):
    item = select(conn, INTERVIEW_EXPORT_QUERY + " AND i.application_id=%s AND i.id=%s",
                  (application_id, item_id)).fetchone()
    if item is None:
        raise HTTPException(404, "Открытое интервью не найдено.")
    return interview_download([item], filename="careerlens-interview.ics")


@app.get(PREFIX + "/today/interviews.ics", response_class=Response, responses=INTERVIEW_DOWNLOAD_RESPONSES)
def export_upcoming_interviews(conn: DB, before: AwareDatetime, reminder: Literal["15", "30", "60"] | None = None):
    items = select(conn, INTERVIEW_EXPORT_QUERY + """
        AND i.due_at >= now() AND i.due_at < %s ORDER BY i.due_at, i.id
    """, (before,)).fetchall()
    if not items:
        raise HTTPException(404, "В этом периоде нет предстоящих интервью.")
    return interview_download(items, filename="careerlens-interviews.ics",
                              reminder_minutes=int(reminder) if reminder else None)


@app.get(PREFIX + "/today", response_model=TodayPage)
def agenda_today(conn: DB, before: AwareDatetime):
    items = select(conn, """SELECT i.*, v.id AS vacancy_id, v.title, v.company
                   FROM application_items i JOIN applications a ON a.id=i.application_id
                   JOIN vacancies v ON v.id=a.vacancy_id
                   WHERE i.completed_at IS NULL AND i.due_at < %s
                   ORDER BY i.due_at, i.id LIMIT 201""", (before,)).fetchall()
    return dict(items=items[:200], has_more=len(items) > 200)


def read_import(raw: bytes, *, preview: bool):
    with connect() as conn:
        stream = StringIO(raw.decode("utf-8-sig"), newline="")
        if preview:
            return {**preview_rows(stream, conn), "checksum": sha256(raw).hexdigest()}
        return asdict(import_rows(stream, conn))


async def csv_body(request: Request) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_CSV_BYTES:
            raise HTTPException(413, "Размер CSV превышает 2 МБ.")
        data.extend(chunk)
    return bytes(data)


CSV_REQUEST = {"requestBody": {"required": True, "content": {"text/csv": {"schema": {"type": "string"}}}}}


class PreviewExample(BaseModel):
    row: int
    title: str
    company: str
    track: Track


class PreviewDuplicate(BaseModel):
    row: int
    title: str
    vacancy_id: UUID | None


class ImportPreview(BaseModel):
    ready: int
    skipped: int
    errors: list[tuple[int, str]]
    examples: list[PreviewExample]
    duplicates: list[PreviewDuplicate]
    checksum: str


@app.post(PREFIX + "/import/preview", response_model=ImportPreview, openapi_extra=CSV_REQUEST)
async def preview_csv(request: Request):
    try:
        return await run_in_threadpool(read_import, await csv_body(request), preview=True)
    except (ValueError, csv.Error) as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post(PREFIX + "/import", response_model=ImportResult, openapi_extra=CSV_REQUEST)
async def upload_csv(request: Request):
    data = await csv_body(request)
    checksum = request.headers.get("x-csv-checksum")
    if checksum is not None and checksum != sha256(data).hexdigest():
        raise HTTPException(409, "Файл изменился. Проверьте его заново.")
    try:
        return await run_in_threadpool(read_import, data, preview=False)
    except (ValueError, csv.Error) as exc:
        raise HTTPException(422, str(exc)) from exc


def analytics_scope(track: Track | None = None,
                    from_date: date | None = Query(None, alias="from"), to_date: date | None = Query(None, alias="to")):
    first = from_date or date(1, 1, 1)
    last = to_date or datetime.now(timezone.utc).date()
    if first > last or last == date.max:
        raise HTTPException(422, "Укажите допустимый диапазон дат.")
    params = dict(track=track, start=datetime.combine(first, time.min, timezone.utc),
                  end=datetime.combine(last + timedelta(days=1), time.min, timezone.utc))
    chart_day = from_date or date.fromordinal(max(1, last.toordinal() - 29))
    days = (last - chart_day).days + 1
    return dict(params, chart_day=chart_day, last=last, step=(days + 29) // 30,
                chart_start=datetime.combine(chart_day, time.min, timezone.utc))


AnalyticsScope = Annotated[dict, Depends(analytics_scope)]
Currency = Annotated[str, Query(pattern=r"^[A-Z]{3}$")]


def salary_report(conn, params, chosen_currency, chosen_period):
    currency_counts = {}
    for row in select(conn, reports.CURRENCIES, params):
        entry = currency_counts.setdefault(row["currency"], dict(currency=row["currency"], vacancies=0,
                                                                 full_ranges=0, periods={}))
        for key in ("vacancies", "full_ranges"):
            entry[key] += row[key]
        entry["periods"][row["period"]] = {key: row[key] for key in ("vacancies", "full_ranges")}
    currencies = sorted(currency_counts.values(), key=lambda entry: (-entry["vacancies"], entry["currency"]))
    supported = {row["currency"] for row in currencies}
    currency = chosen_currency if chosen_currency in supported else (currencies[0]["currency"] if currencies else None)
    if currency is None:
        return dict(currencies=currencies, currency=None, period=None, median_midpoint=None, bins=[])
    periods = currency_counts[currency]["periods"]
    period = chosen_period if chosen_period in periods else min(
        periods, key=lambda code: (-periods[code]["full_ranges"], -periods[code]["vacancies"], code)
    )
    samples = [row[0] for row in conn.execute(reports.SALARY_SAMPLES, dict(params, currency=currency, pay_period=period))]
    bins = []
    value = median(samples) if samples else None
    if samples:
        low, high = samples[0], samples[-1]
        width = max(Decimal(".01"), ((high - low) / 8).quantize(Decimal(".01"), rounding=ROUND_CEILING))
        if high == low:
            bins = [dict(lower=low, upper=high, count=len(samples))]
        else:
            bins = [dict(lower=low + i * width, upper=low + (i + 1) * width, count=0) for i in range(8)]
            for sample in samples:
                bins[min(7, int((sample - low) // width))]["count"] += 1
    return dict(currencies=currencies, currency=currency, period=period, median_midpoint=value, bins=bins)


@app.get(PREFIX + "/analytics/overview", response_model=AnalyticsOverview)
def overview(conn: DB, params: AnalyticsScope, currency: Currency | None = None, pay_period: SalaryPeriod | None = None):
    with conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        counts = select(conn, reports.COUNTS, params).fetchone()
        vacancies = select(conn, reports.VACANCY_COUNTS, params).fetchone()
        skills = select(conn, reports.SKILLS, params).fetchall()
        statuses = select(conn, reports.CURRENT_STATUSES, params).fetchall()
        activity = select(conn, reports.ACTIVITY, params).fetchall()
        directions = select(conn, reports.DIRECTIONS, params).fetchall()
        salaries = salary_report(conn, params, currency, pay_period)
    return dict(counts, **vacancies, skills=skills, statuses=statuses, activity=activity,
                directions=directions, salary=salaries)


Metric = Literal["vacancies", "salary", "sent", "response", "interview", "offer", "skill", "status"]


class DrillRow(BaseModel):
    id: UUID
    vacancy_id: UUID
    title: str
    company: str
    track: str
    created_at: datetime | None = None
    applied_at: datetime | None = None
    response_at: datetime | None = None
    response_hours: float | None = None
    salary_min: Decimal | None = None
    salary_max: Decimal | None = None
    salary_currency: str | None = None
    salary_period: SalaryPeriod | None = None
    status: Status | None = None


class DrillPage(BaseModel):
    items: list[DrillRow]
    has_more: bool


def drill_query(metric, skill, status):
    if metric == "status":
        if status is None:
            raise HTTPException(422, "Для детализации статусов укажите этап.")
        return """
            SELECT a.id, v.id AS vacancy_id, v.title, v.company, v.track, a.created_at, a.status
            FROM applications a JOIN vacancies v ON v.id=a.vacancy_id
            WHERE a.created_at >= %(start)s AND a.created_at < %(end)s
              AND (%(track)s::text IS NULL OR v.track=%(track)s) AND a.status=%(status)s
            ORDER BY a.created_at DESC, a.id
        """
    if metric in {"vacancies", "salary", "skill"}:
        condition = ""
        if metric == "salary":
            condition = " AND (v.salary_min IS NOT NULL OR v.salary_max IS NOT NULL)"
        if metric == "skill":
            if not skill:
                raise HTTPException(422, "Для детализации навыка укажите его название.")
            condition = """ AND EXISTS (SELECT 1 FROM vacancy_skills vs JOIN skills s ON s.id=vs.skill_id
                     WHERE vs.vacancy_id=v.id AND s.name=lower(%(skill)s))"""
        return reports.DRILL_VACANCIES + condition + " ORDER BY v.created_at DESC, v.id"
    condition = {"sent": "", "response": "WHERE m.response_at IS NOT NULL",
                 "interview": "WHERE m.interviewed", "offer": "WHERE m.offered"}[metric]
    return reports.DRILL_ATTEMPTS + condition + " ORDER BY c.applied_at DESC, c.id"


@app.get(PREFIX + "/analytics/details", response_model=DrillPage,
         responses={200: {"content": {"text/csv": {}}}})
def analytics_details(conn: DB, params: AnalyticsScope, metric: Metric,
                      skill: str | None = Query(None, max_length=100), status: Status | None = None,
                      limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0),
                      format: Literal["json", "csv"] = "json"):
    query = drill_query(metric, skill, status)
    args = dict(params, skill=skill, status=status, limit=limit + 1, offset=offset)
    if format == "csv":
        data = conn.execute(query, args)
        return csv_download("careerlens-details.csv", (col.name for col in data.description), data)
    data = select(conn, query + " LIMIT %(limit)s OFFSET %(offset)s", args).fetchall()
    return dict(items=data[:limit], has_more=len(data) > limit)


@app.get(PREFIX + "/analytics/export", response_class=Response,
         responses={200: {"content": {"text/csv": {}}}})
def export_report(conn: DB, params: AnalyticsScope, currency: Currency | None = None, pay_period: SalaryPeriod | None = None):
    report = overview(conn, params, currency, pay_period)

    def report_rows():
        for key in ("vacancies_count", "salary_count", "applications_count", "responses_count",
                    "interview_count", "offer_count", "response_rate", "interview_rate", "offer_rate",
                    "median_response_hours"):
            yield "summary", key, report[key]
        for direction in report["directions"]:
            for key in ("vacancies", "with_salary", "applications", "responses", "interviews", "offers"):
                yield "direction", direction["name"], direction[key], key
            for skill in direction["skills"]:
                yield "direction_skill", direction["name"], skill["mentions"], skill["name"]
        for skill in report["skills"]:
            yield "skill", skill["name"], skill["mentions"], skill["required"], skill["preferred"]
        for status in report["statuses"]:
            yield "status", status["status"], status["count"]
        for point in report["activity"]:
            yield "activity", point["start"], point["vacancies"], point["end"], point["applications"]
        for entry in report["salary"]["currencies"]:
            for period, counts in entry["periods"].items():
                yield "salary_sample", f"{entry['currency']} / {period}", counts["vacancies"], counts["full_ranges"]
        salary = report["salary"]
        label = f"{salary['currency']} / {salary['period']}" if salary["currency"] else ""
        yield "salary_median", label, salary["median_midpoint"]
        for bucket in report["salary"]["bins"]:
            yield "salary_range", label, bucket["count"], bucket["lower"], bucket["upper"]

    scope = (params["start"].date() if params["start"].year != 1 else "", params["last"], params["track"] or "")
    records = ((*row, *("" for _ in range(5 - len(row))), *scope) for row in report_rows())
    return csv_download("careerlens-analytics.csv",
                        ("section", "label", "value", "detail", "additional", "from_utc", "to_utc", "track"),
                        records)


@app.get(PREFIX + "/import/template", include_in_schema=False)
def import_template():
    return FileResponse(WEB / "template.csv", filename="vacancies.sample.csv", media_type="text/csv")
