"""Small, presentation-only HTML building blocks used by the pages."""

from __future__ import annotations

import base64
import html
import textwrap
from typing import Any, Mapping, Sequence

from attendance_calc import format_date
from db import format_time, today_iso


def escape(value: Any) -> str:
    """Escape any value for safe interpolation into custom HTML."""
    return html.escape(str(value), quote=True)


def html_block(markup: str) -> str:
    """Normalise custom HTML for Streamlit's Markdown renderer.

    Markdown terminates a raw HTML block at a blank line, so removed blank
    lines keep the entire fragment in one HTML block.  Dedenting prevents a
    four-space indent from being interpreted as a code block.
    """
    dedented = textwrap.dedent(markup).strip()
    return "\n".join(line for line in dedented.splitlines() if line.strip())


def page_header(title: str, right_text: str | None = None) -> str:
    """Render the large page title and optional right-aligned meta text."""
    right = ""
    if right_text:
        right = f'<span class="page-header-meta">{escape(right_text)}</span>'
    return html_block(
        f"""
        <header class="page-header">
            <h1>{escape(title)}</h1>
            {right}
        </header>
        """
    )


def stat_card(label: str, value: int | str) -> str:
    """One of the light blue-grey dashboard statistics cards."""
    return html_block(
        f"""
        <section class="stat-card" aria-label="{escape(label)}: {escape(value)}">
            <div class="stat-label">{escape(label)}</div>
            <div class="stat-value">{escape(value)}</div>
        </section>
        """
    )


def _activity_action_text(status: Any) -> str:
    normalized = str(status or "present").strip().lower()
    if normalized == "late":
        return "marked late"
    if normalized == "excused":
        return "excused"
    return "marked present"


def _activity_timestamp(event: Mapping[str, Any], today: str) -> str:
    raw_date = event.get("date")
    time_label = format_time(event.get("time")) if event.get("time") else ""
    if raw_date:
        date_str = str(raw_date).strip()
        date_label = "Today" if date_str == today else (format_date(date_str) or date_str)
        return f"{date_label} · {time_label}" if time_label else date_label
    return time_label or format_time(event.get("time"))


def activity_card(events: Sequence[Mapping[str, Any]]) -> str:
    """Build the dashboard activity card with a friendly empty state."""
    if events:
        today = today_iso()
        rows = "".join(
            f"""
            <div class="activity-row">
                <div class="activity-copy">
                    <strong>{escape(event.get("name", "Unknown"))}</strong>
                    <span> {escape(_activity_action_text(event.get("status")))}</span>
                </div>
                <time class="activity-time">{escape(_activity_timestamp(event, today))}</time>
            </div>
            """
            for event in events
        )
        body = f'<div class="activity-list">{rows}</div>'
    else:
        body = """
        <div class="activity-empty">
            <span class="activity-empty-mark" aria-hidden="true">◎</span>
            <div class="activity-empty-title">No recent activity yet.</div>
            <span class="activity-empty-copy">Scan a student to start recording attendance.</span>
        </div>
        """

    return html_block(
        f"""
        <section class="activity-card" aria-labelledby="activity-title">
            <h2 id="activity-title">Activity</h2>
            {body}
        </section>
        """
    )


def photo_data_uri(photo: bytes | None) -> str | None:
    """Turn a stored photo into a safe data URI for an <img> tag."""
    if not photo:
        return None
    if photo.startswith(b"\x89PNG"):
        mime = "image/png"
    elif photo.startswith(b"GIF8"):
        mime = "image/gif"
    elif photo.startswith(b"RIFF") and photo[8:12] == b"WEBP":
        mime = "image/webp"
    else:
        mime = "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(photo).decode('ascii')}"


def student_card_photo(student: Mapping[str, Any]) -> str:
    """Markup for a student card's photo or initials fallback."""
    name = escape(student.get("name", "Student"))
    photo_uri = photo_data_uri(student.get("photo"))

    if photo_uri:
        photo = (
            f'<img src="{photo_uri}" alt="Photo of {name}" loading="lazy" />'
        )
    else:
        initials = "".join(
            part[0] for part in str(student.get("name", "")).split()[:2] if part
        ).upper()
        photo = (
            '<span class="student-photo-fallback" aria-hidden="true">'
            f"{escape(initials or '?')}</span>"
            '<span class="sr-only">No photo available</span>'
        )

    return html_block(f'<div class="student-photo">{photo}</div>')


def student_card_status(student: Mapping[str, Any]) -> str:
    """Markup for a student card's daily attendance status line."""
    status = str(student.get("status", "absent")).capitalize()
    return html_block(f'<div class="student-status">{escape(status)} today</div>')


def student_card_content(student: Mapping[str, Any]) -> str:
    """Markup for a student card's photo and copy.

    The edit and delete widgets are actual Streamlit buttons positioned over
    this markup by CSS, keeping keyboard controls real while preserving the
    exact card appearance.
    """
    name = escape(student.get("name", "Student"))
    return html_block(
        f"""
        <div class="student-card-content">
            {student_card_photo(student)}
            <div class="student-name">{name}</div>
            {student_card_status(student)}
        </div>
        """
    )


def inline_alert(message: str, tone: str = "error") -> str:
    """On-brand inline feedback; never Streamlit's default alert box."""
    safe_tone = "error" if tone == "error" else "info"
    return html_block(
        f"""
        <div class="inline-alert inline-alert--{safe_tone}" role="alert">
            <span class="inline-alert-dot" aria-hidden="true"></span>
            <span>{escape(message)}</span>
        </div>
        """
    )


def student_history_banner(student: Mapping[str, Any]) -> str:
    """Identity banner shown at the top of a student's attendance history."""
    raw_name = str(student.get("name") or "Student")
    name = escape(raw_name)
    code_raw = student.get("student_code")
    student_code = escape(code_raw if code_raw not in (None, "") else "—")
    photo_uri = photo_data_uri(student.get("photo"))

    if photo_uri:
        avatar = f'<img src="{photo_uri}" alt="Photo of {name}" />'
    else:
        initials = "".join(
            part[0] for part in raw_name.split()[:2] if part
        ).upper()
        avatar = (
            '<span class="student-photo-fallback" aria-hidden="true">'
            f"{escape(initials or '?')}</span>"
            '<span class="sr-only">No photo available</span>'
        )

    return html_block(
        f"""
        <section class="student-history-banner" aria-label="Student profile">
            <div class="history-avatar">{avatar}</div>
            <div class="history-identity">
                <h1 class="history-name">{name}</h1>
                <div class="history-code">ID: {student_code}</div>
            </div>
        </section>
        """
    )


def history_table_card(records: Sequence[Mapping[str, Any]]) -> str:
    """Render paginated chronological attendance rows or an empty state."""
    if records:
        rows_markup = []
        for record in records:
            raw_status = str(record.get("status", "absent")).strip().lower()
            is_attended = raw_status in {"present", "late"}
            if raw_status == "present":
                pill_class, status_label = "status-pill--present", "Present"
            elif raw_status == "late":
                pill_class, status_label = "status-pill--late", "Late"
            elif raw_status == "excused":
                pill_class, status_label = "status-pill--excused", "Excused"
            else:
                pill_class, status_label = "status-pill--absent", "Absent"
            formatted_date = format_date(record.get("date")) or "—"
            formatted_time = format_time(record.get("time"))
            if formatted_time:
                display_time = formatted_time
            elif is_attended:
                display_time = "Not recorded"
            else:
                display_time = "—"
            raw_note = record.get("note")
            note_markup = (
                f'<div class="history-note">Note: {escape(raw_note)}</div>'
                if raw_note and str(raw_note).strip()
                else ""
            )

            rows_markup.append(
                f"""
                <div class="history-row">
                    <div class="history-date">{escape(formatted_date)}{note_markup}</div>
                    <div class="history-status">
                        <span class="status-pill {pill_class}">{status_label}</span>
                    </div>
                    <time class="history-time">{escape(display_time)}</time>
                </div>
                """
            )
        body = f'<div class="history-list">{"".join(rows_markup)}</div>'
    else:
        body = """
        <div class="history-empty">
            <span class="activity-empty-mark" aria-hidden="true">◎</span>
            <div class="activity-empty-title">No attendance records yet.</div>
            <span class="activity-empty-copy">Recorded class days for this student will appear here.</span>
        </div>
        """

    return html_block(
        f"""
        <section class="history-card" aria-labelledby="history-log-title">
            <h2 id="history-log-title">Attendance History</h2>
            {body}
        </section>
        """
    )


def format_count(value: int | str) -> str:
    """Small formatter kept here so every metric uses the same locale style."""
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return str(value)
