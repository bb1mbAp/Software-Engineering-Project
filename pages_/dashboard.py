"""Dashboard overview."""

from __future__ import annotations

from datetime import datetime

import streamlit as st

import db
from components import cards


@st.dialog("Class Schedule")
def _schedule_dialog() -> None:
    """Upload a CSV schedule or edit weekday start times and late grace minutes."""
    error_slot = st.empty()
    uploaded = st.file_uploader(
        "Upload schedule CSV (day,start_time,late_after_minutes)",
        type=["csv"],
        key="schedule_csv_upload",
    )
    if uploaded is not None and st.button(
        "Import CSV", key="import_schedule_csv", type="secondary"
    ):
        try:
            parsed = db.parse_schedule_csv(uploaded.getvalue())
            db.save_schedule(parsed)
            st.session_state["schedule_notice"] = "Class schedule imported."
            st.rerun()
        except ValueError as exc:
            error_slot.markdown(
                cards.inline_alert(str(exc)), unsafe_allow_html=True
            )
        except Exception:
            error_slot.markdown(
                cards.inline_alert("Couldn’t import that schedule CSV."),
                unsafe_allow_html=True,
            )

    current = db.get_schedule()
    with st.form("schedule_form"):
        draft: dict[int, dict[str, object]] = {}
        for day_index, day_name in enumerate(db.WEEKDAY_NAMES):
            existing = current.get(day_index, {})
            col_day, col_time, col_grace = st.columns([1.1, 1.2, 1.0], gap="small")
            with col_day:
                st.markdown(f"**{day_name}**")
            with col_time:
                start_val = st.text_input(
                    f"{day_name} start (HH:MM)",
                    value=str(existing.get("start_time", "")),
                    placeholder="08:00",
                    label_visibility="collapsed",
                    key=f"sched_start_{day_index}",
                )
            with col_grace:
                grace_val = st.number_input(
                    f"{day_name} grace (min)",
                    min_value=0,
                    max_value=180,
                    value=int(existing.get("late_after_minutes", 15)),
                    step=1,
                    label_visibility="collapsed",
                    key=f"sched_grace_{day_index}",
                )
            draft[day_index] = {
                "start_time": start_val,
                "late_after_minutes": int(grace_val),
            }

        if st.form_submit_button("Save Schedule", type="primary"):
            try:
                db.save_schedule(draft)
                st.session_state["schedule_notice"] = "Class schedule saved."
                st.rerun()
            except ValueError as exc:
                error_slot.markdown(
                    cards.inline_alert(str(exc)), unsafe_allow_html=True
                )
            except Exception:
                error_slot.markdown(
                    cards.inline_alert("Couldn’t save the schedule just now."),
                    unsafe_allow_html=True,
                )


def render() -> None:
    """Show today's attendance metrics and latest check-ins."""
    with st.container(key="dashboard_page"):
        now = datetime.now()
        schedule_note = ""
        try:
            today_sched = db.get_schedule().get(now.weekday())
            if today_sched:
                start_label = db.format_time(today_sched["start_time"])
                grace = int(today_sched["late_after_minutes"])
                schedule_note = f" · Starts {start_label} (late >{grace}m)"
        except Exception:
            today_sched = None

        st.markdown(
            cards.page_header(
                "Dashboard", f"{now.strftime('%m/%d/%y')}{schedule_note}"
            ),
            unsafe_allow_html=True,
        )

        notice = st.session_state.pop("schedule_notice", None)
        if notice:
            st.markdown(
                cards.inline_alert(notice, tone="info"), unsafe_allow_html=True
            )

        if st.button(
            "Class Schedule",
            key="open_schedule_btn",
            type="secondary",
            width="content",
        ):
            _schedule_dialog()

        try:
            metrics = db.dashboard_metrics()
            events = db.recent_activity(limit=12)
            alerts = db.students_needing_intervention()
        except Exception:
            metrics = {"total": 0, "present": 0, "absent": 0}
            events = []
            alerts = []
            st.markdown(
                cards.inline_alert(
                    "We couldn’t load today’s figures. Refresh the page to try again."
                ),
                unsafe_allow_html=True,
            )

        with st.container(key="dashboard_stats"):
            stat_columns = st.columns(3, gap="medium")
            values = (
                ("Total Students", metrics["total"]),
                ("Present Today", metrics["present"]),
                ("Absent Today", metrics["absent"]),
            )
            for column, (label, value) in zip(stat_columns, values):
                with column:
                    st.markdown(
                        cards.stat_card(label, cards.format_count(value)),
                        unsafe_allow_html=True,
                    )

        for alert in alerts[:5]:
            st.markdown(
                cards.inline_alert(
                    f"{alert['name']} ({alert['streak']} days): {alert['message']}",
                    tone="error" if alert["level"] == "high" else "info",
                ),
                unsafe_allow_html=True,
            )

        st.markdown(cards.activity_card(events), unsafe_allow_html=True)
