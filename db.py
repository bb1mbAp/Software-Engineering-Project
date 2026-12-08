"""SQLite persistence for the student attendance app.

The module deliberately keeps every query small and parameterised.  A fresh
connection is opened for each operation because Streamlit may rerun a script
from any of several threads.
"""

from __future__ import annotations

import csv
import io
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator, Mapping

import bcrypt

APP_DIR = Path(__file__).resolve().parent
DEFAULT_DB_PATH = APP_DIR / "data" / "attendance.db"
DB_PATH = Path(os.environ.get("ATTENDANCE_DB_PATH", str(DEFAULT_DB_PATH))).expanduser()

BCRYPT_ROUNDS = 12
WEEKDAY_NAMES: tuple[str, ...] = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
)
_WEEKDAY_ALIASES: dict[str, int] = {
    "0": 0, "mon": 0, "monday": 0,
    "1": 1, "tue": 1, "tues": 1, "tuesday": 1,
    "2": 2, "wed": 2, "wednesday": 2,
    "3": 3, "thu": 3, "thur": 3, "thurs": 3, "thursday": 3,
    "4": 4, "fri": 4, "friday": 4,
}


class DuplicateStudentCode(Exception):
    """Raised when a student code has already been enrolled."""


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    """Yield a transactional connection and always close it afterwards."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH, timeout=15)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def init_db() -> None:
    """Create the schema and seed the requested default administrator once."""
    with _connect() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS students (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                photo BLOB,
                face_encoding BLOB,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS attendance_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER NOT NULL,
                date TEXT NOT NULL,
                time TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'present',
                note TEXT,
                FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
                UNIQUE (student_id, date)
            );

            CREATE INDEX IF NOT EXISTS idx_attendance_date
                ON attendance_logs (date, time);
            CREATE INDEX IF NOT EXISTS idx_attendance_student
                ON attendance_logs (student_id);

            -- ponytail: single-class weekday schedule; add subject/section key if multi-class is needed
            CREATE TABLE IF NOT EXISTS class_schedule (
                day_of_week INTEGER PRIMARY KEY,
                start_time TEXT NOT NULL,
                late_after_minutes INTEGER NOT NULL DEFAULT 15
            );
            """
        )

        log_cols = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(attendance_logs)").fetchall()
        }
        if "note" not in log_cols:
            connection.execute("ALTER TABLE attendance_logs ADD COLUMN note TEXT")

        admin_exists = connection.execute(
            "SELECT 1 FROM users WHERE username = ?",
            (os.environ.get("ATTENDANCE_ADMIN_USERNAME", "admin"),),
        ).fetchone()
        if not admin_exists:
            username = os.environ.get("ATTENDANCE_ADMIN_USERNAME", "admin")
            password = os.environ.get("ATTENDANCE_ADMIN_PASSWORD", "admin123")
            connection.execute(
                "INSERT INTO users (username, password_hash) VALUES (?, ?)",
                (username, _hash_password(password)),
            )


# ---------------------------------------------------------------------------
# Small shared helpers
# ---------------------------------------------------------------------------


def _hash_password(password: str) -> str:
    password_bytes = password.encode("utf-8")
    if len(password_bytes) > 72:
        raise ValueError("bcrypt accepts passwords of at most 72 UTF-8 bytes.")
    return bcrypt.hashpw(password_bytes, bcrypt.gensalt(rounds=BCRYPT_ROUNDS)).decode(
        "utf-8"
    )


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def today_iso() -> str:
    """Return the local calendar date in ISO format."""
    return datetime.now().date().isoformat()


def current_time_iso() -> str:
    """Return the local wall-clock time ready for display or storage."""
    return datetime.now().strftime("%H:%M:%S")


def format_time(value: str | None) -> str:
    """Render a stored ``HH:MM:SS`` value as ``08:32 AM``."""
    if not value:
        return ""
    try:
        return datetime.strptime(value, "%H:%M:%S").strftime("%I:%M %p")
    except ValueError:
        return value


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------


def authenticate_user(username: str, password: str) -> dict[str, Any] | None:
    """Return the matching user, or ``None`` for invalid credentials."""
    username = username.strip()
    if not username or not password:
        return None
    with _connect() as connection:
        row = connection.execute(
            "SELECT id, username, password_hash FROM users WHERE username = ?",
            (username,),
        ).fetchone()
    if row is None:
        return None
    try:
        valid = bcrypt.checkpw(
            password.encode("utf-8"), row["password_hash"].encode("utf-8")
        )
    except (ValueError, TypeError):
        return None
    if not valid:
        return None
    return {"id": row["id"], "username": row["username"]}


# ---------------------------------------------------------------------------
# Students
# ---------------------------------------------------------------------------


def count_students(search: str = "") -> int:
    """Count students, optionally narrowing the result by name or code."""
    query = "SELECT COUNT(*) AS total FROM students"
    params: tuple[Any, ...] = ()
    if search.strip():
        query += " WHERE name LIKE ? COLLATE NOCASE OR student_code LIKE ? COLLATE NOCASE"
        pattern = f"%{search.strip()}%"
        params = (pattern, pattern)
    with _connect() as connection:
        row = connection.execute(query, params).fetchone()
    return int(row["total"]) if row else 0


def list_students_with_status(
    attendance_date: str,
    search: str = "",
    limit: int = 6,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Return one page of students together with today's attendance state."""
    query = """
        SELECT
            s.id,
            s.student_code,
            s.name,
            s.photo,
            s.created_at,
            COALESCE(a.status, 'absent') AS status,
            a.time AS marked_time,
            a.note AS note
        FROM students AS s
        LEFT JOIN attendance_logs AS a
            ON a.student_id = s.id AND a.date = ?
    """
    params: list[Any] = [attendance_date]
    if search.strip():
        query += " WHERE s.name LIKE ? COLLATE NOCASE OR s.student_code LIKE ? COLLATE NOCASE"
        pattern = f"%{search.strip()}%"
        params.extend([pattern, pattern])
    query += " ORDER BY s.name COLLATE NOCASE, s.id LIMIT ? OFFSET ?"
    params.extend([max(1, limit), max(0, offset)])

    with _connect() as connection:
        rows = connection.execute(query, tuple(params)).fetchall()
    return [dict(row) for row in rows]


def get_student(student_id: int) -> dict[str, Any] | None:
    """Fetch all editable fields for an individual student."""
    with _connect() as connection:
        row = connection.execute(
            """
            SELECT id, student_code, name, photo, face_encoding, created_at
            FROM students
            WHERE id = ?
            """,
            (int(student_id),),
        ).fetchone()
    return _row_to_dict(row)


def add_student(
    name: str,
    student_code: str,
    photo: bytes | None,
    face_encoding: bytes | None,
) -> int:
    """Insert a student and return the new primary key."""
    try:
        with _connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO students (student_code, name, photo, face_encoding)
                VALUES (?, ?, ?, ?)
                """,
                (student_code.strip(), name.strip(), photo, face_encoding),
            )
            return int(cursor.lastrowid)
    except sqlite3.IntegrityError as exc:
        if "student_code" in str(exc).lower() or "unique" in str(exc).lower():
            raise DuplicateStudentCode(student_code) from exc
        raise


def update_student(
    student_id: int,
    name: str,
    student_code: str,
    photo: bytes | None,
    face_encoding: bytes | None,
) -> bool:
    """Update student details.  Photo and encoding are replaced together."""
    try:
        with _connect() as connection:
            cursor = connection.execute(
                """
                UPDATE students
                SET name = ?, student_code = ?, photo = ?, face_encoding = ?
                WHERE id = ?
                """,
                (
                    name.strip(),
                    student_code.strip(),
                    photo,
                    face_encoding,
                    int(student_id),
                ),
            )
            return cursor.rowcount > 0
    except sqlite3.IntegrityError as exc:
        if "student_code" in str(exc).lower() or "unique" in str(exc).lower():
            raise DuplicateStudentCode(student_code) from exc
        raise


def delete_student(student_id: int) -> bool:
    """Remove a student and, through the FK cascade, their attendance logs."""
    with _connect() as connection:
        cursor = connection.execute("DELETE FROM students WHERE id = ?", (int(student_id),))
        return cursor.rowcount > 0


def list_face_encodings() -> list[dict[str, Any]]:
    """Return only the columns needed by the recognition cache."""
    with _connect() as connection:
        rows = connection.execute(
            """
            SELECT id, name, face_encoding
            FROM students
            WHERE face_encoding IS NOT NULL
            ORDER BY id
            """
        ).fetchall()
    return [dict(row) for row in rows]


# ---------------------------------------------------------------------------
# Attendance
# ---------------------------------------------------------------------------


def get_attendance_for(student_id: int, attendance_date: str) -> dict[str, Any] | None:
    """Return a student's attendance row for a given day, if it exists."""
    with _connect() as connection:
        row = connection.execute(
            """
            SELECT id, student_id, date, time, status
            FROM attendance_logs
            WHERE student_id = ? AND date = ?
            """,
            (int(student_id), attendance_date),
        ).fetchone()
    return _row_to_dict(row)


def _normalize_schedule_time(value: str) -> str:
    """Parse common 24-hour or AM/PM time strings into ``HH:MM``."""
    cleaned = str(value or "").strip()
    for fmt in ("%H:%M", "%H:%M:%S", "%I:%M %p", "%I:%M:%S %p"):
        try:
            return datetime.strptime(cleaned, fmt).strftime("%H:%M")
        except ValueError:
            continue
    raise ValueError(f"Invalid time '{cleaned}'. Use HH:MM (e.g. 08:00).")


def get_schedule() -> dict[int, dict[str, Any]]:
    """Return configured weekday schedules keyed by ``0`` (Mon) .. ``4`` (Fri)."""
    with _connect() as connection:
        rows = connection.execute(
            """
            SELECT day_of_week, start_time, late_after_minutes
            FROM class_schedule
            ORDER BY day_of_week
            """
        ).fetchall()
    return {
        int(row["day_of_week"]): {
            "start_time": str(row["start_time"]),
            "late_after_minutes": int(row["late_after_minutes"]),
        }
        for row in rows
    }


def save_schedule(entries: Mapping[int, Mapping[str, Any]]) -> None:
    """Validate and persist weekday class start times and late grace windows."""
    to_upsert: list[tuple[int, str, int]] = []
    to_delete: list[int] = []
    for raw_day, entry in entries.items():
        day = int(raw_day)
        if day not in range(5):
            raise ValueError(f"Invalid weekday index: {day}")
        raw_start = str(entry.get("start_time", "") or "").strip()
        if not raw_start:
            to_delete.append(day)
            continue
        start_time = _normalize_schedule_time(raw_start)
        grace = int(entry.get("late_after_minutes", 15))
        if grace < 0:
            raise ValueError("Late threshold must be 0 minutes or more.")
        to_upsert.append((day, start_time, grace))

    with _connect() as connection:
        for day in to_delete:
            connection.execute(
                "DELETE FROM class_schedule WHERE day_of_week = ?", (day,)
            )
        for day, start_time, grace in to_upsert:
            connection.execute(
                """
                INSERT INTO class_schedule (day_of_week, start_time, late_after_minutes)
                VALUES (?, ?, ?)
                ON CONFLICT(day_of_week) DO UPDATE SET
                    start_time = excluded.start_time,
                    late_after_minutes = excluded.late_after_minutes
                """,
                (day, start_time, grace),
            )


def parse_schedule_csv(raw_bytes: bytes) -> dict[int, dict[str, Any]]:
    """Parse ``day,start_time[,late_after_minutes]`` CSV bytes into schedule entries."""
    if not raw_bytes:
        raise ValueError("Schedule CSV is empty.")
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    parsed: dict[int, dict[str, Any]] = {}
    for line_no, row in enumerate(csv.reader(io.StringIO(text)), start=1):
        cells = [cell.strip() for cell in row]
        if not any(cells):
            continue
        if line_no == 1 and cells[0].lower() in {"day", "weekday", "day_of_week"}:
            continue
        if len(cells) < 2:
            raise ValueError(
                f"Row {line_no}: expected 'day,start_time[,late_after_minutes]'."
            )
        day = _WEEKDAY_ALIASES.get(cells[0].lower())
        if day is None:
            raise ValueError(
                f"Row {line_no}: unknown weekday '{cells[0]}'. Use Monday–Friday."
            )
        start_time = _normalize_schedule_time(cells[1])
        grace = 15
        if len(cells) >= 3 and cells[2]:
            try:
                grace = int(cells[2])
            except ValueError as exc:
                raise ValueError(
                    f"Row {line_no}: late_after_minutes must be a whole number."
                ) from exc
            if grace < 0:
                raise ValueError(
                    f"Row {line_no}: late_after_minutes must be 0 or more."
                )
        parsed[day] = {"start_time": start_time, "late_after_minutes": grace}
    if not parsed:
        raise ValueError("No schedule rows found in CSV.")
    return parsed


def resolve_attendance_status(
    timestamp: str, attendance_date: str | None = None
) -> str:
    """Return ``'late'`` if ``timestamp`` is strictly after start + grace, else ``'present'``."""
    date_str = attendance_date or today_iso()
    try:
        weekday = datetime.strptime(date_str, "%Y-%m-%d").weekday()
    except ValueError:
        return "present"
    if weekday not in range(5):
        return "present"

    with _connect() as connection:
        row = connection.execute(
            """
            SELECT start_time, late_after_minutes
            FROM class_schedule
            WHERE day_of_week = ?
            """,
            (weekday,),
        ).fetchone()
    if row is None:
        return "present"

    checkin_dt: datetime | None = None
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            checkin_dt = datetime.strptime(timestamp.strip(), fmt)
            break
        except ValueError:
            continue
    if checkin_dt is None:
        return "present"

    start_dt = datetime.strptime(str(row["start_time"]), "%H:%M")
    cutoff = start_dt + timedelta(minutes=int(row["late_after_minutes"]))
    return "late" if checkin_dt > cutoff else "present"


def mark_attendance(
    student_id: int,
    attendance_date: str | None = None,
    *,
    timestamp: str | None = None,
) -> tuple[bool, str, str]:
    """Mark a student present or late once per day.

    Returns ``(created, time, status)``. Existing rows are never overwritten.
    """
    attendance_date = attendance_date or today_iso()
    existing = get_attendance_for(student_id, attendance_date)
    if existing:
        return False, existing["time"], str(existing.get("status") or "present")

    ts = timestamp or current_time_iso()
    status = resolve_attendance_status(ts, attendance_date)
    try:
        with _connect() as connection:
            connection.execute(
                """
                INSERT INTO attendance_logs (student_id, date, time, status)
                VALUES (?, ?, ?, ?)
                """,
                (int(student_id), attendance_date, ts, status),
            )
        return True, ts, status
    except sqlite3.IntegrityError:
        existing = get_attendance_for(student_id, attendance_date)
        if existing:
            return False, existing["time"], str(existing.get("status") or "present")
        raise


def mark_present(student_id: int, attendance_date: str | None = None) -> tuple[bool, str]:
    """Mark a student attended once per day (thin wrapper over ``mark_attendance``)."""
    created, timestamp, _ = mark_attendance(student_id, attendance_date)
    return created, timestamp


VALID_ATTENDANCE_STATUSES = ("present", "late", "excused", "absent")


def set_attendance_status(
    student_id: int,
    attendance_date: str,
    status: str,
    *,
    note: str = "",
    timestamp: str | None = None,
) -> None:
    """Manually set or clear a student's attendance status for a weekday."""
    date_str = str(attendance_date or "").strip()
    try:
        parsed_date = datetime.strptime(date_str, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("Please choose a valid date (YYYY-MM-DD).") from exc
    if parsed_date.weekday() >= 5:
        raise ValueError("Attendance can only be edited for weekdays (Mon–Fri).")

    clean_status = str(status or "").strip().lower()
    if clean_status not in VALID_ATTENDANCE_STATUSES:
        raise ValueError(f"Invalid attendance status '{status}'.")

    clean_note = str(note or "").strip()

    with _connect() as connection:
        if clean_status == "absent":
            connection.execute(
                "DELETE FROM attendance_logs WHERE student_id = ? AND date = ?",
                (int(student_id), date_str),
            )
            return

        if clean_status == "excused":
            if not clean_note:
                raise ValueError("Please enter a short reason for the excused absence.")
            connection.execute(
                """
                INSERT INTO attendance_logs (student_id, date, time, status, note)
                VALUES (?, ?, '', 'excused', ?)
                ON CONFLICT(student_id, date) DO UPDATE SET
                    status = 'excused',
                    time = '',
                    note = excluded.note
                """,
                (int(student_id), date_str, clean_note),
            )
            return

        ts = timestamp if timestamp is not None else current_time_iso()
        stored_note = clean_note or None
        if timestamp is not None:
            connection.execute(
                """
                INSERT INTO attendance_logs (student_id, date, time, status, note)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(student_id, date) DO UPDATE SET
                    status = excluded.status,
                    time = excluded.time,
                    note = excluded.note
                """,
                (int(student_id), date_str, ts, clean_status, stored_note),
            )
        else:
            connection.execute(
                """
                INSERT INTO attendance_logs (student_id, date, time, status, note)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(student_id, date) DO UPDATE SET
                    status = excluded.status,
                    time = CASE
                        WHEN attendance_logs.time != '' THEN attendance_logs.time
                        ELSE excluded.time
                    END,
                    note = excluded.note
                """,
                (int(student_id), date_str, ts, clean_status, stored_note),
            )


def mark_excused(student_id: int, attendance_date: str, note: str) -> None:
    """Record or update an excused absence with an instructor reason note."""
    set_attendance_status(student_id, attendance_date, "excused", note=note)


def students_needing_intervention() -> list[dict[str, Any]]:
    """Return students with 3+ consecutive unexcused weekday absences."""
    import attendance_calc

    # ponytail: full-table scan for classroom-sized rosters; move to SQL window query if roster exceeds ~500 students
    with _connect() as connection:
        date_rows = connection.execute(
            "SELECT DISTINCT date FROM attendance_logs WHERE date IS NOT NULL ORDER BY date DESC"
        ).fetchall()
        student_rows = connection.execute(
            "SELECT id, name, student_code, created_at FROM students ORDER BY name COLLATE NOCASE, id"
        ).fetchall()
        try:
            log_rows = connection.execute(
                "SELECT student_id, date, time, status, note FROM attendance_logs"
            ).fetchall()
        except sqlite3.OperationalError:
            log_rows = connection.execute(
                "SELECT student_id, date, time, status FROM attendance_logs"
            ).fetchall()

    active_dates = [str(row["date"]) for row in date_rows if row["date"]]
    if not active_dates or not student_rows:
        return []

    logs_by_student: dict[int, list[dict[str, Any]]] = {}
    for row in log_rows:
        logs_by_student.setdefault(int(row["student_id"]), []).append(dict(row))

    flagged: list[dict[str, Any]] = []
    for student in student_rows:
        sid = int(student["id"])
        records = attendance_calc.build_student_history(
            active_dates, logs_by_student.get(sid, [])
        )
        streak = attendance_calc.consecutive_absence_streak(
            records, enrolled_date=student["created_at"]
        )
        suggestion = attendance_calc.intervention_suggestion(streak)
        if suggestion is not None:
            flagged.append(
                {
                    "id": sid,
                    "name": str(student["name"]),
                    "student_code": str(student["student_code"]),
                    "streak": streak,
                    "level": suggestion["level"],
                    "message": suggestion["message"],
                }
            )
    flagged.sort(key=lambda item: (-int(item["streak"]), item["name"].lower()))
    return flagged


def dashboard_metrics(attendance_date: str | None = None) -> dict[str, int]:
    """Return the three values displayed on the dashboard."""
    attendance_date = attendance_date or today_iso()
    with _connect() as connection:
        row = connection.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM students) AS total,
                (
                    SELECT COUNT(DISTINCT student_id)
                    FROM attendance_logs
                    WHERE date = ? AND status IN ('present', 'late')
                ) AS present
            """,
            (attendance_date,),
        ).fetchone()
    total = int(row["total"]) if row else 0
    present = int(row["present"]) if row else 0
    return {
        "total": total,
        "present": present,
        "absent": max(total - present, 0),
    }


def recent_activity(
    attendance_date: str | None = None, limit: int = 8
) -> list[dict[str, Any]]:
    """Return recent check-ins across all days, or for one specific date."""
    with _connect() as connection:
        if attendance_date:
            rows = connection.execute(
                """
                SELECT s.name, a.date, a.time, a.status
                FROM attendance_logs AS a
                JOIN students AS s ON s.id = a.student_id
                WHERE a.date = ?
                ORDER BY a.time DESC, a.id DESC
                LIMIT ?
                """,
                (attendance_date, max(1, limit)),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT s.name, a.date, a.time, a.status
                FROM attendance_logs AS a
                JOIN students AS s ON s.id = a.student_id
                ORDER BY a.date DESC, a.time DESC, a.id DESC
                LIMIT ?
                """,
                (max(1, limit),),
            ).fetchall()
    return [dict(row) for row in rows]
