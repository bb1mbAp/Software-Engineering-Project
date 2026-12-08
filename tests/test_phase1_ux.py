"""Unit tests for Phase 1 UX: clickable student names and multi-day activity."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import db
from tests.test_student_history import _RerunSignal, _stubbed_ui_modules


class TestPhase1MultiDayActivityAndClickableNames(unittest.TestCase):
    def test_recent_activity_returns_multi_day_newest_first_and_filters_by_date(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            temp_db = Path(tmpdir) / "attendance.db"
            with patch.object(db, "DB_PATH", temp_db):
                db.init_db()
                s1 = db.add_student("Ada Lovelace", "S-01", None, None)
                s2 = db.add_student("Alan Turing", "S-02", None, None)
                with db._connect() as conn:
                    conn.execute(
                        "INSERT INTO attendance_logs (student_id, date, time, status) VALUES (?, ?, ?, ?)",
                        (s1, "2026-12-06", "08:15:00", "present"),
                    )
                    conn.execute(
                        "INSERT INTO attendance_logs (student_id, date, time, status) VALUES (?, ?, ?, ?)",
                        (s2, "2026-12-07", "08:05:00", "late"),
                    )
                    conn.execute(
                        "INSERT INTO attendance_logs (student_id, date, time, status) VALUES (?, ?, ?, ?)",
                        (s1, "2026-12-08", "07:55:00", "present"),
                    )

                all_events = db.recent_activity(limit=10)
                self.assertEqual(
                    [(e["date"], e["name"], e["status"]) for e in all_events],
                    [
                        ("2026-12-08", "Ada Lovelace", "present"),
                        ("2026-12-07", "Alan Turing", "late"),
                        ("2026-12-06", "Ada Lovelace", "present"),
                    ],
                )

                day_only = db.recent_activity(attendance_date="2026-12-07", limit=10)
                self.assertEqual(len(day_only), 1)
                self.assertEqual(day_only[0]["name"], "Alan Turing")
                self.assertEqual(day_only[0]["date"], "2026-12-07")

    def test_activity_card_formats_today_previous_days_status_and_escaping(
        self,
    ) -> None:
        with _stubbed_ui_modules() as env:
            with patch.object(env.cards, "today_iso", return_value="2026-12-08"):
                html = env.cards.activity_card(
                    [
                        {
                            "name": "Ada <script>",
                            "date": "2026-12-08",
                            "time": "08:05:00",
                            "status": "present",
                        },
                        {
                            "name": "Alan Turing",
                            "date": "2026-12-07",
                            "time": "08:20:00",
                            "status": "late",
                        },
                        {
                            "name": "Grace Hopper",
                            "date": "2026-12-04",
                            "time": "",
                            "status": "excused",
                        },
                        {
                            "name": "Legacy Row",
                            "time": "09:00:00",
                            "status": "present",
                        },
                    ]
                )

            self.assertNotIn("<script>", html)
            self.assertIn("Ada &lt;script&gt;", html)
            self.assertIn("Today · 08:05 AM", html)
            self.assertIn("Mon, Dec 07, 2026 · 08:20 AM", html)
            self.assertIn("marked late", html)
            self.assertIn("excused", html)
            self.assertIn("Fri, Dec 04, 2026", html)
            self.assertIn("09:00 AM", html)

    def test_students_render_clickable_name_opens_history(self) -> None:
        roster = [
            {"id": 11, "name": "Ada Lovelace", "status": "present", "photo": None},
            {"id": 12, "name": "Alan Turing", "status": "absent", "photo": None},
        ]
        with _stubbed_ui_modules(
            button_clicks={"student_name_12"}, raise_on_rerun=True
        ) as env:
            with (
                patch.object(env.db, "count_students", return_value=2),
                patch.object(env.db, "today_iso", return_value="2026-12-08"),
                patch.object(env.db, "list_students_with_status", return_value=roster),
            ):
                with self.assertRaises(_RerunSignal):
                    env.students.render()

            name_buttons = [
                (b["key"], b["label"])
                for b in env.st.recorded_buttons
                if str(b["key"]).startswith("student_name_")
            ]
            self.assertEqual(
                name_buttons,
                [
                    ("student_name_11", "Ada Lovelace"),
                    ("student_name_12", "Alan Turing"),
                ],
            )
            self.assertEqual(env.st.session_state["history_student_id"], 12)
            self.assertEqual(env.st.session_state["history_page"], 0)
            self.assertEqual(env.st.session_state["page"], "student_history")


if __name__ == "__main__":
    unittest.main()
