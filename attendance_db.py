"""Read-only SQLite retrieval helpers for student attendance history.

This module is strictly decoupled from ``db.py`` and calculation logic.
It never creates directories or database files and never falls back to a
writable connection.
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "data" / "attendance.db"


def get_db_path(db_path: Path | str | None = None) -> Path:
    """Resolve the SQLite database path without creating any directories."""
    if db_path is not None:
        return Path(db_path).expanduser()
    env_path = os.environ.get("ATTENDANCE_DB_PATH")
    if env_path:
        return Path(env_path).expanduser()
    return DEFAULT_DB_PATH


def build_readonly_uri(path: Path) -> str:
    """Build a cross-platform SQLite read-only URI for ``path``."""
    return f"{path.resolve().as_uri()}?mode=ro"


@contextmanager
def open_readonly_connection(
    db_path: Path | str | None = None,
) -> Iterator[sqlite3.Connection | None]:
    """Yield a read-only SQLite connection or ``None`` if unavailable."""
    path = get_db_path(db_path)
    try:
        exists = path.is_file()
    except OSError:
        exists = False
    if not exists:
        yield None
        return

    connection: sqlite3.Connection | None = None
    try:
        uri = build_readonly_uri(path)
        connection = sqlite3.connect(uri, uri=True, timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only = ON")
    except (sqlite3.Error, OSError):
        if connection is not None:
            try:
                connection.close()
            except sqlite3.Error:
                pass
        yield None
        return

    try:
        yield connection
    finally:
        connection.close()


def _coerce_student_id(student_id: int | str | Any) -> int | None:
    if student_id is None or isinstance(student_id, bool):
        return None
    try:
        return int(student_id)
    except (ValueError, TypeError):
        return None


def _extract_date(row: Any) -> str | None:
    value = row["date"] if isinstance(row, sqlite3.Row) or hasattr(row, "keys") else row[0]
    if value is None:
        return None
    return str(value)


def fetch_student(
    student_id: int | str,
    db_path: Path | str | None = None,
) -> dict[str, Any] | None:
    """Fetch a single student record by ID, or ``None`` if missing/unavailable."""
    parsed_id = _coerce_student_id(student_id)
    if parsed_id is None:
        return None

    with open_readonly_connection(db_path) as connection:
        if connection is None:
            return None
        try:
            row = connection.execute(
                "SELECT id, student_code, name, photo, face_encoding, created_at "
                "FROM students WHERE id = ?",
                (parsed_id,),
            ).fetchone()
        except sqlite3.Error:
            return None
    return dict(row) if row is not None else None


def fetch_active_class_dates(db_path: Path | str | None = None) -> list[str]:
    """Return distinct stored attendance dates sorted descending."""
    with open_readonly_connection(db_path) as connection:
        if connection is None:
            return []
        try:
            rows = connection.execute(
                "SELECT DISTINCT date FROM attendance_logs "
                "WHERE date IS NOT NULL ORDER BY date DESC"
            ).fetchall()
        except sqlite3.Error:
            return []
    dates: list[str] = []
    for row in rows:
        value = _extract_date(row)
        if value is not None:
            dates.append(value)
    return dates


def fetch_student_attendance_logs(
    student_id: int | str,
    db_path: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Return raw attendance log rows for one student."""
    parsed_id = _coerce_student_id(student_id)
    if parsed_id is None:
        return []

    with open_readonly_connection(db_path) as connection:
        if connection is None:
            return []
        try:
            rows = connection.execute(
                "SELECT id, student_id, date, time, status, note FROM attendance_logs "
                "WHERE student_id = ? ORDER BY date DESC, time ASC, id ASC",
                (parsed_id,),
            ).fetchall()
        except sqlite3.OperationalError as exc:
            if "note" not in str(exc).lower():
                return []
            try:
                rows = connection.execute(
                    "SELECT id, student_id, date, time, status FROM attendance_logs "
                    "WHERE student_id = ? ORDER BY date DESC, time ASC, id ASC",
                    (parsed_id,),
                ).fetchall()
            except sqlite3.Error:
                return []
        except sqlite3.Error:
            return []
    return [dict(row) for row in rows]


def fetch_attendance_snapshot(
    student_id: int | str,
    db_path: Path | str | None = None,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Retrieve active class dates and student logs on a single read-only connection."""
    parsed_id = _coerce_student_id(student_id)
    if parsed_id is None:
        return ([], [])

    with open_readonly_connection(db_path) as connection:
        if connection is None:
            return ([], [])
        try:
            date_rows = connection.execute(
                "SELECT DISTINCT date FROM attendance_logs "
                "WHERE date IS NOT NULL ORDER BY date DESC"
            ).fetchall()
            try:
                log_rows = connection.execute(
                    "SELECT id, student_id, date, time, status, note FROM attendance_logs "
                    "WHERE student_id = ? ORDER BY date DESC, time ASC, id ASC",
                    (parsed_id,),
                ).fetchall()
            except sqlite3.OperationalError as exc:
                if "note" not in str(exc).lower():
                    raise
                log_rows = connection.execute(
                    "SELECT id, student_id, date, time, status FROM attendance_logs "
                    "WHERE student_id = ? ORDER BY date DESC, time ASC, id ASC",
                    (parsed_id,),
                ).fetchall()
        except sqlite3.Error:
            return ([], [])

    active_dates: list[str] = []
    for row in date_rows:
        value = _extract_date(row)
        if value is not None:
            active_dates.append(value)
    return (active_dates, [dict(row) for row in log_rows])
