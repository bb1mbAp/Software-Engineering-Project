"""Individual student attendance history screen."""

from __future__ import annotations

import math

import streamlit as st

import attendance_calc
import attendance_db
from components import cards

HIST_PER_PAGE = 10


def render() -> None:
    """Render a student's attendance summary and paginated chronological log."""
    with st.container(key="history_page"):
        if st.button(
            "Back to Students",
            key="history_back_btn",
            type="secondary",
        ):
            st.session_state["page"] = "students"
            st.rerun()

        student_id = st.session_state.get("history_student_id")
        if student_id is None or isinstance(student_id, bool):
            st.markdown(
                cards.inline_alert(
                    "Select a student from the Students page to view their attendance history."
                ),
                unsafe_allow_html=True,
            )
            return

        student = attendance_db.fetch_student(student_id)
        if student is None:
            st.markdown(
                cards.inline_alert(
                    "We couldn’t find that student’s record. Return to Students and choose another student."
                ),
                unsafe_allow_html=True,
            )
            return

        active_dates, student_logs = attendance_db.fetch_attendance_snapshot(
            int(student["id"])
        )
        records = attendance_calc.build_student_history(
            active_dates, student_logs
        )
        summary = attendance_calc.calculate_attendance_summary(records)
        streak = attendance_calc.consecutive_absence_streak(
            records, enrolled_date=student.get("created_at")
        )
        suggestion = attendance_calc.intervention_suggestion(streak)

        st.markdown(
            cards.student_history_banner(student),
            unsafe_allow_html=True,
        )
        if suggestion is not None:
            st.markdown(
                cards.inline_alert(
                    suggestion["message"],
                    tone="error" if suggestion["level"] == "high" else "info",
                ),
                unsafe_allow_html=True,
            )

        with st.container(key="history_stats"):
            stat_columns = st.columns(4, gap="medium")
            metrics = (
                ("Class Days", cards.format_count(summary["class_days"])),
                ("Days Present", cards.format_count(summary["present"])),
                ("Days Absent", cards.format_count(summary["absent"])),
                (
                    "Attendance Rate",
                    attendance_calc.format_attendance_rate(summary["rate"]),
                ),
            )
            for column, (label, value) in zip(stat_columns, metrics):
                with column:
                    st.markdown(
                        cards.stat_card(label, value),
                        unsafe_allow_html=True,
                    )

        pages = max(1, math.ceil(len(records) / HIST_PER_PAGE))
        raw_page = st.session_state.get("history_page", 0)
        try:
            current_page = int(raw_page)
        except (TypeError, ValueError):
            current_page = 0
        page = min(max(current_page, 0), pages - 1)
        st.session_state["history_page"] = page

        start = page * HIST_PER_PAGE
        page_records = records[start : start + HIST_PER_PAGE]
        st.markdown(
            cards.history_table_card(page_records),
            unsafe_allow_html=True,
        )

        if pages > 1:
            prev_col, count_col, next_col = st.columns(
                [1, 2, 1], gap="small", vertical_alignment="center"
            )
            with prev_col:
                previous = st.button(
                    "Previous",
                    key="history_previous",
                    width="stretch",
                    type="secondary",
                    disabled=page == 0,
                )
            with count_col:
                st.markdown(
                    f'<div class="pagination-label">Page {page + 1} of {pages}</div>',
                    unsafe_allow_html=True,
                )
            with next_col:
                following = st.button(
                    "Next",
                    key="history_next",
                    width="stretch",
                    type="secondary",
                    disabled=page >= pages - 1,
                )
            if previous:
                st.session_state["history_page"] = page - 1
                st.rerun()
            if following:
                st.session_state["history_page"] = page + 1
                st.rerun()
