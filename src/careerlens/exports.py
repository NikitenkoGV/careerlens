"""Shared CSV serializer for exports intended for spreadsheet applications."""

import csv
from io import StringIO

from fastapi.responses import Response


def spreadsheet_cell(value):
    # A user-entered label or link must open as text in spreadsheet software.
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    if isinstance(value, str) and value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


def csv_download(filename, headers, rows):
    stream = StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(headers)
    writer.writerows(map(spreadsheet_cell, row) for row in rows)
    return Response(
        content="\ufeff" + stream.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
