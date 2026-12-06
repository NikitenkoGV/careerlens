"""iCalendar export for an individual interview."""

from datetime import datetime, timezone

from fastapi.responses import Response


def _text(value: str) -> str:
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    return value.replace("\\", "\\\\").replace(",", "\\,").replace(";", "\\;").replace("\n", "\\n")


def _utc_stamp(value: datetime) -> str:
    utc = value.astimezone(timezone.utc).isoformat(timespec="seconds")
    return utc.removesuffix("+00:00").replace("-", "").replace(":", "") + "Z"


def _fold(line: str) -> str:
    # RFC 5545 counts bytes, including the space that starts a continuation.
    parts = []
    start = 0
    width = 0
    for index, character in enumerate(line):
        size = len(character.encode("utf-8"))
        if width + size > 75:
            parts.append(line[start:index])
            start = index
            width = 1
        width += size
    parts.append(line[start:])
    return "\r\n ".join(parts)


def interview_download(item) -> Response:
    lines = (
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//CareerLens//Interview Calendar//EN",
        "BEGIN:VEVENT",
        f"UID:interview-{item['id']}@careerlens",
        f"DTSTAMP:{_utc_stamp(datetime.now(timezone.utc))}",
        f"DTSTART:{_utc_stamp(item['due_at'])}",
        "SUMMARY:" + _text(f"Интервью: {item['title']} · {item['company']}"),
        "DESCRIPTION:" + _text(item["text"]),
        "END:VEVENT",
        "END:VCALENDAR",
    )
    return Response(
        content="\r\n".join(map(_fold, lines)) + "\r\n",
        media_type="text/calendar",
        headers={
            "Content-Disposition": 'attachment; filename="careerlens-interview.ics"',
            "Cache-Control": "no-store",
        },
    )
