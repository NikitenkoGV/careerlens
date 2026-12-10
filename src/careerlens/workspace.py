"""Skills, vacancy comparison and user-managed reference data."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator
from psycopg import Connection, errors
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from careerlens.importer import add_skill, connect, parse_skills
from careerlens.skill_suggestions import SkillMatch, suggest_skills

router = APIRouter()
Level = Literal["learning", "practical", "confident"]


def connection():
    with connect() as conn:
        yield conn


DB = Annotated[Connection, Depends(connection)]


def rows(conn, query, params=()):
    return conn.cursor(row_factory=dict_row).execute(query, params)


def lock_tags(conn):
    conn.execute("SELECT pg_advisory_xact_lock(72420104)")


class Input(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)


class Profile(Input):
    level: Level
    note: str | None = Field(default=None, max_length=2000)


class Learning(Input):
    priority: Literal["low", "normal", "high"] = "normal"
    progress: Literal["planned", "active", "done"] = "planned"
    note: str | None = Field(default=None, max_length=2000)


class SkillName(Input):
    name: str = Field(min_length=1, max_length=100)


class ResumeVersionInput(Input):
    name: str = Field(min_length=1, max_length=160, pattern=r"^[^\x00]+$")
    url: HttpUrl

    @field_validator("url")
    @classmethod
    def reject_credentials(cls, url: HttpUrl) -> HttpUrl:
        if url.username is not None or url.password is not None:
            raise ValueError("Ссылка на резюме должна быть без имени пользователя и пароля.")
        if len(str(url)) > 2083:
            raise ValueError("Ссылка на резюме должна быть не длиннее 2083 символов.")
        return url


class ResumeVersionState(Input):
    archived: bool


class ResumeVersion(ResumeVersionInput, ResumeVersionState):
    id: UUID


@router.get("/resume-versions", response_model=list[ResumeVersion])
def resume_versions(conn: DB, include_archived: bool = True):
    return rows(conn, """
        SELECT id, name, url, archived FROM resume_versions
        WHERE %s OR NOT archived ORDER BY archived, name_key
    """, (include_archived,)).fetchall()


@router.post("/resume-versions", response_model=ResumeVersion, status_code=201)
def create_resume_version(payload: ResumeVersionInput, conn: DB):
    try:
        return rows(conn, """
            INSERT INTO resume_versions (name, name_key, url) VALUES (%s, %s, %s)
            RETURNING id, name, url, archived
        """, (payload.name, payload.name.casefold(), str(payload.url))).fetchone()
    except errors.UniqueViolation as exc:
        raise HTTPException(409, "Версия резюме с таким названием уже есть.") from exc


@router.patch("/resume-versions/{resume_id}", response_model=ResumeVersion)
def archive_resume_version(resume_id: UUID, payload: ResumeVersionState, conn: DB):
    result = rows(conn, "UPDATE resume_versions SET archived=%s WHERE id=%s RETURNING id, name, url, archived",
                  (payload.archived, resume_id)).fetchone()
    if result is None:
        raise HTTPException(404, "Версия резюме не найдена.")
    return result


class SkillOut(BaseModel):
    id: int
    name: str
    category: str | None
    aliases: list[str]
    profile_level: Level | None
    profile_note: str | None
    priority: Literal["low", "normal", "high"] | None
    progress: Literal["planned", "active", "done"] | None
    learning_note: str | None


CATALOG = """
SELECT s.id, s.name, s.category, p.level AS profile_level, p.note AS profile_note,
       l.priority, l.progress, l.note AS learning_note,
       ARRAY(SELECT alias FROM skill_aliases sa WHERE sa.skill_id=s.id ORDER BY alias) AS aliases
FROM skills s LEFT JOIN skill_profile p ON s.id=p.skill_id LEFT JOIN learning_plan l ON s.id=l.skill_id
"""


@router.get("/skills", response_model=list[SkillOut])
def skills(conn: DB):
    return rows(conn, CATALOG + " ORDER BY s.name").fetchall()


class SkillSuggestionInput(Input):
    description: str = Field(min_length=1, max_length=20000)


@router.post("/skills/suggestions", response_model=list[SkillMatch])
def skill_suggestions(payload: SkillSuggestionInput, conn: DB):
    catalog = conn.execute("""
        SELECT s.id, s.name, ARRAY(SELECT alias FROM skill_aliases WHERE skill_id = s.id ORDER BY alias)
        FROM skills s ORDER BY s.id
    """).fetchall()
    return suggest_skills(payload.description, catalog)


@router.post("/skills", response_model=SkillOut, status_code=201)
def create_skill(payload: SkillName, conn: DB):
    try:
        names = parse_skills(payload.name)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if len(names) != 1 or ";" in payload.name:
        raise HTTPException(422, "Введи один навык без точки с запятой.")
    with conn.transaction():
        skill_id = add_skill(conn, names[0])
        return rows(conn, CATALOG + " WHERE s.id=%s", (skill_id,)).fetchone()


@router.put("/skills/{skill_id}/profile", response_model=Profile)
def set_profile(skill_id: int, payload: Profile, conn: DB):
    try:
        conn.execute("""INSERT INTO skill_profile VALUES (%s,%s,%s)
                        ON CONFLICT(skill_id) DO UPDATE SET level=excluded.level, note=excluded.note""",
                     (skill_id, payload.level, payload.note))
    except errors.ForeignKeyViolation as exc:
        raise HTTPException(404, "Навык не найден.") from exc
    return payload


@router.delete("/skills/{skill_id}/profile", status_code=204)
def clear_profile(skill_id: int, conn: DB):
    conn.execute("DELETE FROM skill_profile WHERE skill_id=%s", (skill_id,))
    return Response(status_code=204)


@router.put("/skills/{skill_id}/learning", response_model=Learning)
def set_learning(skill_id: int, payload: Learning, conn: DB):
    try:
        conn.execute("""INSERT INTO learning_plan VALUES (%s,%s,%s,%s)
                        ON CONFLICT(skill_id) DO UPDATE SET priority=excluded.priority,
                            progress=excluded.progress, note=excluded.note""",
                     (skill_id, payload.priority, payload.progress, payload.note))
    except errors.ForeignKeyViolation as exc:
        raise HTTPException(404, "Навык не найден.") from exc
    return payload


@router.delete("/skills/{skill_id}/learning", status_code=204)
def clear_learning(skill_id: int, conn: DB):
    conn.execute("DELETE FROM learning_plan WHERE skill_id=%s", (skill_id,))
    return Response(status_code=204)


class VacancyRef(BaseModel):
    id: UUID
    title: str
    company: str


class Gap(BaseModel):
    skill_id: int
    name: str
    required_count: int
    total: int
    vacancies: list[VacancyRef]


@router.get("/skills/gaps", response_model=list[Gap])
def gaps(conn: DB, track: str | None = Query(None, max_length=40)):
    return rows(conn, """
        SELECT s.id AS skill_id, s.name, count(*) AS total,
            count(*) FILTER (WHERE vs.requirement='required') AS required_count,
            jsonb_agg(jsonb_build_object('id', v.id, 'title', v.title, 'company', v.company)
                      ORDER BY v.created_at DESC, v.id) AS vacancies
        FROM vacancy_skills vs JOIN skills s ON s.id=vs.skill_id JOIN vacancies v ON v.id=vs.vacancy_id
        LEFT JOIN skill_profile p ON p.skill_id=s.id
        WHERE v.archived_at IS NULL AND (p.level IS NULL OR p.level='learning')
            AND (%(track)s::text IS NULL OR v.track=%(track)s)
        GROUP BY s.id ORDER BY required_count DESC, total DESC, s.name
    """, {"track": track}).fetchall()


class Requirement(BaseModel):
    skill_id: int
    name: str
    requirement: Literal["required", "preferred"]
    level: Level | None


class Coverage(BaseModel):
    matched: int
    total: int
    percent: float | None


class ComparisonRow(VacancyRef):
    track: str
    location: str | None
    work_format: str | None
    salary_min: float | None
    salary_max: float | None
    salary_currency: str | None
    salary_period: str | None
    skills: list[Requirement]
    required: Coverage
    preferred: Coverage


@router.get("/comparison", response_model=list[ComparisonRow])
def comparison(conn: DB, ids: Annotated[list[UUID], Query(min_length=1, max_length=5)]):
    if len(ids) != len(set(ids)):
        raise HTTPException(422, "Выбери разные вакансии.")
    selected = rows(conn, """
        SELECT v.id, v.title, v.company, v.track, v.location, v.work_format,
               v.salary_min, v.salary_max, v.salary_currency, v.salary_period,
               coalesce(jsonb_agg(jsonb_build_object('skill_id', s.id, 'name', s.name,
                     'requirement', vs.requirement, 'level', p.level) ORDER BY s.name)
                     FILTER (WHERE s.id IS NOT NULL), '[]'::jsonb) AS skills
        FROM vacancies v LEFT JOIN vacancy_skills vs ON vs.vacancy_id=v.id
        LEFT JOIN skills s ON s.id=vs.skill_id LEFT JOIN skill_profile p ON p.skill_id=s.id
        WHERE v.id = ANY(%s) GROUP BY v.id
    """, (ids,)).fetchall()
    by_id = {row["id"]: row for row in selected}
    if len(by_id) != len(ids):
        raise HTTPException(404, "Одна из вакансий больше не доступна.")
    result = []
    for vacancy_id in ids:
        vacancy = by_id[vacancy_id]
        for kind in ("required", "preferred"):
            entries = [item for item in vacancy["skills"] if item["requirement"] == kind]
            matched = sum(item["level"] in {"practical", "confident"} for item in entries)
            vacancy[kind] = dict(matched=matched, total=len(entries),
                                 percent=round(100 * matched / len(entries), 1) if entries else None)
        result.append(vacancy)
    return result


class TrackInput(Input):
    name: str = Field(min_length=1, max_length=100)
    archived: bool = False


class TrackOut(TrackInput):
    code: str


class TagInput(Input):
    name: str = Field(min_length=1, max_length=40, pattern=r"^[^;]+$")
    archived: bool = False


@router.get("/tracks", response_model=list[TrackOut])
def tracks(conn: DB):
    return rows(conn, "SELECT * FROM career_tracks ORDER BY archived, name, code").fetchall()


@router.put("/tracks/{code}", response_model=TrackOut)
def put_track(code: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")], payload: TrackInput, conn: DB):
    return rows(conn, """INSERT INTO career_tracks(code,name,archived) VALUES (%s,%s,%s)
                         ON CONFLICT(code) DO UPDATE SET name=excluded.name, archived=excluded.archived
                         RETURNING *""", (code, payload.name, payload.archived)).fetchone()


@router.get("/tags", response_model=list[TagInput])
def tags(conn: DB):
    return rows(conn, "SELECT name, archived FROM vacancy_tags ORDER BY archived, name").fetchall()


@router.put("/tags", response_model=TagInput)
def save_tag(payload: TagInput, conn: DB, previous: str | None = Query(None, max_length=40)):
    name = payload.name.lower()
    with conn.transaction():
        lock_tags(conn)
        if previous is None:
            result = rows(conn, """INSERT INTO vacancy_tags VALUES (%s,%s)
                                   ON CONFLICT DO NOTHING RETURNING *""", (name, payload.archived)).fetchone()
            if result is None:
                raise HTTPException(409, "Метка с таким названием уже есть.")
            return result
        try:
            result = rows(conn, "UPDATE vacancy_tags SET name=%s, archived=%s WHERE name=%s RETURNING *",
                          (name, payload.archived, previous)).fetchone()
        except errors.UniqueViolation as exc:
            raise HTTPException(409, "Метка с таким названием уже есть.") from exc
        if result is None:
            raise HTTPException(404, "Метка не найдена.")
        if name != previous:
            conn.execute("UPDATE vacancies SET tags=array_replace(tags,%s,%s) WHERE %s=ANY(tags)",
                         (previous, name, previous))
            conn.execute("""UPDATE saved_views SET filters=jsonb_set(filters, '{tag}', to_jsonb(%s::text))
                            WHERE filters ->> 'tag' = %s""", (name, previous))
        return result


class WorkspaceFilters(Input):
    search: str = Field(default="", max_length=100)
    track: str = Field(default="", max_length=40)
    skill: str = Field(default="", max_length=100)
    tag: str = Field(default="", max_length=40)
    sort: Literal["recent", "oldest", "company"] = "recent"
    archive: Literal["active", "archived", "all"] = "active"
    favorite: bool = False
    has_salary: bool = False
    layout: Literal["cards", "table"] = "cards"


class SavedView(Input):
    name: str = Field(min_length=1, max_length=80)
    filters: WorkspaceFilters


class SavedViewOut(SavedView):
    id: UUID


@router.get("/saved-views", response_model=list[SavedViewOut])
def saved_views(conn: DB):
    return rows(conn, "SELECT * FROM saved_views ORDER BY lower(name), id").fetchall()


@router.post("/saved-views", response_model=SavedViewOut, status_code=201)
def create_view(payload: SavedView, conn: DB):
    try:
        return rows(conn, "INSERT INTO saved_views(name,filters) VALUES (%s,%s) RETURNING *",
                    (payload.name, Jsonb(payload.filters.model_dump()))).fetchone()
    except errors.UniqueViolation as exc:
        raise HTTPException(409, "Подборка с таким названием уже есть.") from exc


@router.delete("/saved-views/{view_id}", status_code=204)
def delete_view(view_id: UUID, conn: DB):
    conn.execute("DELETE FROM saved_views WHERE id=%s", (view_id,))
    return Response(status_code=204)
