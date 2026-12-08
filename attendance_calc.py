"""Pure attendance history and summary calculations.

This module is completely independent of SQLite and database access.
Saturdays and Sundays are always excluded unconditionally.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, time as dt_time
from typing import Any


def is_valid_iso_date(date_value: str | None) -> bool:
    """Return ``True`` iff ``date_value`` is a valid ``YYYY-MM-DD`` date string."""
    if not isinstance(date_value, str):
        return False
    if len(date_value) != 10 or date_value[4] != "-" or date_value[7] != "-":
        return False
    try:
        datetime.strptime(date_value, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def is_weekend_iso(date_value: str | None) -> bool:
    """Return ``True`` when ``date_value`` is a valid Saturday or Sunday."""
    if not is_valid_iso_date(date_value):
        return False
    assert date_value is not None
    return datetime.strptime(date_value, "%Y-%m-%d").weekday() >= 5


def format_date(value: str | None) -> str:
    """Format ``YYYY-MM-DD`` as ``Mon, Dec 06, 2026`` or return unchanged."""
    if not value:
        return ""
    if not isinstance(value, str):
        return str(value)
    try:
        return datetime.strptime(value, "%Y-%m-%d").strftime("%a, %b %d, %Y")
    except ValueError:
        return value


def format_attendance_rate(rate: float | None) -> str:
    """Format an attendance percentage, or ``N/A`` when ``rate`` is ``None``."""
    if rate is None:
        return "N/A"
    rate_value = float(rate)
    if rate_value.is_integer():
        return f"{int(rate_value)}%"
    return f"{rate_value:.1f}%"


def _time_sort_key(time_str: str) -> tuple[int, dt_time | str]:
    for fmt in ("%H:%M:%S", "%H:%M", "%I:%M %p"):
        try:
            return (0, datetime.strptime(time_str, fmt).time())
        except ValueError:
            continue
    return (1, time_str)


_STATUS_PRIORITY: dict[str, int] = {"present": 3, "late": 2, "excused": 1}


def build_student_history(
    active_dates: Sequence[str],
    student_logs: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Build daily attendance history sorted newest first, excluding weekends."""
    eligible_dates: set[str] = set()
    for raw_date in active_dates:
        if is_valid_iso_date(raw_date) and not is_weekend_iso(raw_date):
            eligible_dates.add(raw_date)

    day_status: dict[str, str] = {}
    day_times: dict[str, list[str]] = {}
    day_notes: dict[str, str] = {}
    for row in student_logs:
        raw_date = row.get("date")
        if not is_valid_iso_date(raw_date) or is_weekend_iso(raw_date):
            continue
        assert isinstance(raw_date, str)
        eligible_dates.add(raw_date)

        status = str(row.get("status", "")).strip().lower()
        if status in _STATUS_PRIORITY:
            prev = day_status.get(raw_date)
            if prev is None or _STATUS_PRIORITY[status] > _STATUS_PRIORITY[prev]:
                day_status[raw_date] = status
            if status in {"present", "late"}:
                times_for_day = day_times.setdefault(raw_date, [])
                raw_time = row.get("time")
                if raw_time is not None:
                    cleaned_time = str(raw_time).strip()
                    if cleaned_time:
                        times_for_day.append(cleaned_time)
            raw_note = row.get("note")
            if raw_note is not None:
                cleaned_note = str(raw_note).strip()
                if cleaned_note:
                    day_notes[raw_date] = cleaned_note

    history: list[dict[str, Any]] = []
    for class_date in sorted(eligible_dates, reverse=True):
        if class_date in day_status:
            status = day_status[class_date]
            times_for_day = day_times.get(class_date, [])
            earliest_time = (
                min(times_for_day, key=_time_sort_key)
                if status in {"present", "late"} and times_for_day
                else None
            )
            entry: dict[str, Any] = {
                "date": class_date,
                "status": status,
                "time": earliest_time,
            }
            if class_date in day_notes:
                entry["note"] = day_notes[class_date]
            history.append(entry)
        else:
            history.append(
                {
                    "date": class_date,
                    "status": "absent",
                    "time": None,
                }
            )
    return history


def calculate_attendance_summary(
    records: Sequence[Mapping[str, Any]],
) -> dict[str, int | float | None]:
    """Compute ``class_days``, ``present``, ``absent``, and ``rate`` safely."""
    deduped_status: dict[str, str] = {}
    for row in records:
        raw_date = row.get("date")
        if not is_valid_iso_date(raw_date) or is_weekend_iso(raw_date):
            continue
        assert isinstance(raw_date, str)
        status = str(row.get("status", "")).strip().lower()
        normalized = (
            "present"
            if status in {"present", "late"}
            else ("excused" if status == "excused" else "absent")
        )
        prev = deduped_status.get(raw_date)
        if prev is None or (
            normalized == "present"
            or (normalized == "excused" and prev == "absent")
        ):
            deduped_status[raw_date] = normalized

    class_days = len(deduped_status)
    present = sum(1 for status in deduped_status.values() if status == "present")
    absent = sum(1 for status in deduped_status.values() if status == "absent")
    counted_days = present + absent
    rate = round((present / counted_days) * 100, 1) if counted_days > 0 else None
    return {
        "class_days": class_days,
        "present": present,
        "absent": absent,
        "rate": rate,
    }


def consecutive_absence_streak(
    records: Sequence[Mapping[str, Any]],
    enrolled_date: str | None = None,
) -> int:
    """Count consecutive unexcused weekday absences from the most recent class day."""
    cutoff: str | None = None
    if enrolled_date:
        candidate = str(enrolled_date).strip()[:10]
        if is_valid_iso_date(candidate):
            cutoff = candidate

    by_date: dict[str, str] = {}
    for row in records:
        raw_date = row.get("date")
        if not is_valid_iso_date(raw_date) or is_weekend_iso(raw_date):
            continue
        assert isinstance(raw_date, str)
        if cutoff is not None and raw_date < cutoff:
            continue
        status = str(row.get("status", "absent")).strip().lower()
        prev = by_date.get(raw_date)
        if prev is None or _STATUS_PRIORITY.get(status, 0) > _STATUS_PRIORITY.get(prev, 0):
            by_date[raw_date] = status

    streak = 0
    for class_date in sorted(by_date.keys(), reverse=True):
        if by_date[class_date] == "absent":
            streak += 1
        else:
            break
    return streak


def intervention_suggestion(streak: int) -> dict[str, str] | None:
    """Return an intervention recommendation when a student hits 3+ consecutive absences."""
    if streak < 3:
        return None
    if streak >= 5:
        return {
            "level": "high",
            "message": (
                f"Absent {streak} consecutive class days — schedule an adviser/guardian "
                "follow-up and document any excused reason."
            ),
        }
    return {
        "level": "warning",
        "message": (
            f"Absent {streak} consecutive class days — check in with the student "
            "or add an excused absence note if valid."
        ),
    }
