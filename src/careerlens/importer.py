"""Validate and import a CSV file of vacancies into PostgreSQL."""

from __future__ import annotations

import argparse
import csv
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TextIO
from urllib.parse import urlsplit

import psycopg
from dotenv import load_dotenv
from psycopg import errors

TRACK_CODE = re.compile(r"[a-z][a-z0-9_]{0,39}")
REQUIRED_COLUMNS = {"title", "company", "url", "track"}


@dataclass(frozen=True)
class VacancyRow:
    source: str
    external_id: str | None
    title: str
    company: str
    url: str
    location: str | None
    track: str
    posted_at: datetime | None
    salary_min: Decimal | None
    salary_max: Decimal | None
    salary_currency: str | None
    salary_period: str | None
    required_skills: tuple[str, ...]
    preferred_skills: tuple[str, ...]


@dataclass
class ImportSummary:
    created: int = 0
    skipped: int = 0
    errors: list[tuple[int, str]] = field(default_factory=list)


def clean(value: str | None) -> str:
    return (value or "").strip()


def parse_salary(value: str | None, field_name: str) -> Decimal | None:
    text = clean(value)
    if not text:
        return None
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"поле {field_name}: ожидалось число") from exc
    if not amount.is_finite() or amount < 0:
        raise ValueError(f"поле {field_name}: значение должно быть неотрицательным числом")
    if amount > Decimal("9999999999.99") or amount != amount.quantize(Decimal("0.01")):
        raise ValueError(f"поле {field_name}: максимум 9999999999.99 и два знака после точки")
    return amount


def parse_posted_at(value: str | None) -> datetime | None:
    text = clean(value)
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("поле posted_at: ожидается дата ISO 8601") from exc
    if parsed.tzinfo is None:
        raise ValueError("поле posted_at: укажите часовой пояс, например Z или +03:00")
    try:
        return parsed.astimezone(timezone.utc)
    except OverflowError as exc:
        raise ValueError("поле posted_at: дата вне допустимого диапазона") from exc


def parse_skills(value: str | None) -> tuple[str, ...]:
    normalized: list[str] = []
    for item in (value or "").split(";"):
        name = item.strip().lower()
        if len(name) > 100:
            raise ValueError("название навыка должно быть не длиннее 100 символов")
        if name and name not in normalized:
            normalized.append(name)
    return tuple(normalized)


def parse_row(row: dict[str, str | None]) -> VacancyRow:
    title = clean(row.get("title"))
    company = clean(row.get("company"))
    url = clean(row.get("url"))
    track = clean(row.get("track"))
    source = clean(row.get("source")) or "manual"

    for name, value in (("title", title), ("company", company), ("url", url), ("track", track)):
        if not value:
            raise ValueError(f"обязательное поле {name} не заполнено")

    bounded = {"source": (source, 80), "title": (title, 200), "company": (company, 200),
               "external_id": (clean(row.get("external_id")), 200), "location": (clean(row.get("location")), 200)}
    for field_name, (value, limit) in bounded.items():
        if len(value) > limit:
            raise ValueError(f"поле {field_name}: максимум {limit} символов")
    if any("\x00" in value for value in row.values() if value is not None):
        raise ValueError("запись содержит недопустимый нулевой символ")

    parsed_url = urlsplit(url)
    if (
        len(url) > 2048 or any(char.isspace() or ord(char) < 32 for char in url)
        or parsed_url.scheme not in {"http", "https"} or not parsed_url.hostname
        or parsed_url.username is not None or "\\" in url
    ):
        raise ValueError("поле url: укажите абсолютную ссылку HTTP или HTTPS")
    if not TRACK_CODE.fullmatch(track):
        raise ValueError("поле track: укажите код направления из справочника")

    salary_min = parse_salary(row.get("salary_min"), "salary_min")
    salary_max = parse_salary(row.get("salary_max"), "salary_max")
    if salary_min is not None and salary_max is not None and salary_min > salary_max:
        raise ValueError("salary_min не может быть больше salary_max")

    currency_text = clean(row.get("salary_currency")).upper()
    if currency_text and not re.fullmatch(r"[A-Z]{3}", currency_text):
        raise ValueError("поле salary_currency: укажите трёхбуквенный код валюты, например RUB")
    if (salary_min is not None or salary_max is not None) and not currency_text:
        raise ValueError("укажите salary_currency, если задана зарплата")

    pay_period = clean(row.get("salary_period"))
    if pay_period and pay_period not in {"hourly", "monthly", "yearly", "one_time"}:
        raise ValueError("поле salary_period: укажите hourly, monthly, yearly или one_time")

    return VacancyRow(
        source=source,
        external_id=clean(row.get("external_id")) or None,
        title=title,
        company=company,
        url=url,
        location=clean(row.get("location")) or None,
        track=track,
        posted_at=parse_posted_at(row.get("posted_at")),
        salary_min=salary_min,
        salary_max=salary_max,
        salary_currency=currency_text or None,
        salary_period=pay_period or None,
        required_skills=parse_skills(row.get("required_skills")),
        preferred_skills=parse_skills(row.get("preferred_skills")),
    )


def add_skill(conn: psycopg.Connection, name: str) -> int:
    alias = conn.execute("SELECT skill_id FROM skill_aliases WHERE alias=%s", (name,)).fetchone()
    if alias is not None:
        return alias[0]
    inserted = conn.execute(
        "INSERT INTO skills (name) VALUES (%s) "
        "ON CONFLICT (name) DO NOTHING RETURNING id",
        (name,),
    ).fetchone()
    if inserted is not None:
        return inserted[0]
    existing = conn.execute("SELECT id FROM skills WHERE name = %s", (name,)).fetchone()
    if existing is None:
        raise RuntimeError(f"не удалось получить ID навыка {name!r}")
    return existing[0]


def require_track(conn, track: str, retained: str | None = None):
    row = conn.execute("SELECT archived FROM career_tracks WHERE code=%s FOR SHARE", (track,)).fetchone()
    if row is None or (row[0] and track != retained):
        raise ValueError(f"Направление «{track}» отсутствует или архивировано.")


def insert_vacancy(conn: psycopg.Connection, vacancy: VacancyRow) -> bool:
    """Insert one vacancy and its skills in a single transaction.

    Return False when a uniqueness constraint identifies an existing vacancy.
    """
    with conn.transaction():
        require_track(conn, vacancy.track)
        inserted = conn.execute(
            """
            INSERT INTO vacancies (
                source, external_id, title, company, url, location, track,
                posted_at, salary_min, salary_max, salary_currency, salary_period
            ) VALUES (
                %(source)s, %(external_id)s, %(title)s, %(company)s, %(url)s,
                %(location)s, %(track)s, %(posted_at)s, %(salary_min)s,
                %(salary_max)s, %(salary_currency)s, %(salary_period)s
            )
            ON CONFLICT DO NOTHING
            RETURNING id
            """,
            {
                "source": vacancy.source,
                "external_id": vacancy.external_id,
                "title": vacancy.title,
                "company": vacancy.company,
                "url": vacancy.url,
                "location": vacancy.location,
                "track": vacancy.track,
                "posted_at": vacancy.posted_at,
                "salary_min": vacancy.salary_min,
                "salary_max": vacancy.salary_max,
                "salary_currency": vacancy.salary_currency,
                "salary_period": vacancy.salary_period,
            },
        ).fetchone()
        if inserted is None:
            return False

        vacancy_id = inserted[0]
        add_vacancy_skills(conn, vacancy_id, vacancy)
    return True


def add_vacancy_skills(conn: psycopg.Connection, vacancy_id, vacancy: VacancyRow) -> None:
    requirements = dict.fromkeys(vacancy.required_skills, "required")
    for name in vacancy.preferred_skills:
        requirements.setdefault(name, "preferred")

    by_id = {}
    for name, requirement in sorted(requirements.items()):
        skill_id = add_skill(conn, name)
        if requirement == "required" or skill_id not in by_id:
            by_id[skill_id] = requirement
    for skill_id, requirement in sorted(by_id.items()):
        conn.execute(
            """
            INSERT INTO vacancy_skills (vacancy_id, skill_id, requirement)
            VALUES (%s, %s, %s)
            """,
            (vacancy_id, skill_id, requirement),
        )


def connect() -> psycopg.Connection:
    dsn = os.getenv("DATABASE_URL")
    if dsn:
        return psycopg.connect(dsn, autocommit=True, connect_timeout=5)
    return psycopg.connect(
        dbname=os.getenv("POSTGRES_DB", "careerlens"),
        user=os.getenv("POSTGRES_USER", "careerlens_app"),
        password=os.getenv("POSTGRES_PASSWORD", "change-me-locally"),
        host=os.getenv("DB_HOST", "localhost"),
        port=os.getenv("POSTGRES_PORT", "5432"),
        autocommit=True,
        connect_timeout=5,
    )


def import_csv(path: Path, conn: psycopg.Connection) -> ImportSummary:
    with path.open("r", encoding="utf-8-sig", newline="") as csv_file:
        return import_rows(csv_file, conn)


def csv_records(csv_file: TextIO):
    reader = csv.DictReader(csv_file, strict=True)
    if not reader.fieldnames:
        raise ValueError("CSV-файл пуст или в нём нет строки заголовков")
    if len(reader.fieldnames) != len(set(reader.fieldnames)):
        raise ValueError("в строке заголовков есть повторяющиеся названия колонок")
    missing = REQUIRED_COLUMNS - set(reader.fieldnames)
    if missing:
        raise ValueError(f"в CSV не хватает колонок: {', '.join(sorted(missing))}")

    try:
        for record_number, row in enumerate(reader, start=2):
            if None in row or any(value is None for value in row.values()):
                yield record_number, "число полей не совпадает с заголовком"
            elif any(clean(value) for value in row.values()):
                try:
                    yield record_number, parse_row(row)
                except ValueError as exc:
                    yield record_number, str(exc)
    except csv.Error:
        yield reader.line_num, "повреждён CSV; чтение остановлено"


def import_rows(csv_file: TextIO, conn: psycopg.Connection) -> ImportSummary:
    summary = ImportSummary()
    for number, result in csv_records(csv_file):
        if isinstance(result, str):
            summary.errors.append((number, result))
            continue
        try:
            if insert_vacancy(conn, result):
                summary.created += 1
            else:
                summary.skipped += 1
        except ValueError as exc:
            summary.errors.append((number, str(exc)))
        except (errors.DataError, errors.IntegrityError) as exc:
            summary.errors.append((number, exc.diag.message_primary or "ошибка данных"))
    return summary


def preview_rows(csv_file: TextIO, conn: psycopg.Connection) -> dict:
    vacancies = []
    issues = []
    active = {row[0] for row in conn.execute("SELECT code FROM career_tracks WHERE NOT archived")}
    for number, result in csv_records(csv_file):
        if isinstance(result, str):
            issues.append((number, result))
        elif result.track not in active:
            issues.append((number, f"Направление «{result.track}» отсутствует или архивировано."))
        else:
            vacancies.append((number, result))
    urls = [row.url for _, row in vacancies]
    paired = [(row.source, row.external_id) for _, row in vacancies if row.external_id is not None]
    by_url, by_id = {}, {}
    for vacancy_id, url, source, external_id in conn.execute(
        """SELECT id, url, source, external_id FROM vacancies
           WHERE url = ANY(%s::text[]) OR (source, external_id) IN (
               SELECT * FROM unnest(%s::text[], %s::text[])
           )""",
        (urls, [source for source, _ in paired], [ext for _, ext in paired]),
    ):
        by_url[url] = vacancy_id
        if external_id is not None:
            by_id[source, external_id] = vacancy_id

    seen_urls, seen_ids = set(), set()
    examples, duplicates = [], []
    ready = skipped = 0
    for number, row in vacancies:
        key = (row.source, row.external_id)
        existing = by_url.get(row.url) or by_id.get(key)
        if existing or row.url in seen_urls or key in seen_ids:
            skipped += 1
            if len(duplicates) < 30:
                duplicates.append({"row": number, "title": row.title, "vacancy_id": existing})
            continue
        seen_urls.add(row.url)
        if row.external_id is not None:
            seen_ids.add(key)
        ready += 1
        if len(examples) < 30:
            examples.append({"row": number, "title": row.title, "company": row.company, "track": row.track})
    return dict(ready=ready, skipped=skipped, errors=issues, examples=examples, duplicates=duplicates)


def main() -> int:
    parser = argparse.ArgumentParser(description="Импортировать вакансии из CSV в CareerLens")
    parser.add_argument("csv_file", type=Path, help="путь к CSV-файлу")
    args = parser.parse_args()

    load_dotenv(Path.cwd() / ".env")
    if not args.csv_file.is_file():
        print(f"Файл не найден: {args.csv_file}", file=sys.stderr)
        return 2

    try:
        with connect() as conn:
            summary = import_csv(args.csv_file, conn)
    except (OSError, UnicodeError, csv.Error, ValueError, psycopg.Error) as exc:
        print(f"Импорт остановлен: {str(exc).strip()}", file=sys.stderr)
        return 2

    print(
        f"Импорт завершён: добавлено {summary.created}, "
        f"пропущено {summary.skipped}, ошибок {len(summary.errors)}"
    )
    for line_number, message in summary.errors:
        print(f"Строка {line_number}: ошибка — {message}", file=sys.stderr)
    return 1 if summary.errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
