"""Unit tests for Phase 3: class schedule and automatic >15 min late detection."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import attendance_calc
import db
from tests.test_student_history import _stubbed_ui_modules


class TestScheduleAndLateDetection(unittest.TestCase):
    def test_schedule_save_get_and_csv_parsing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            temp_db = Path(tmpdir) / "attendance.db"
            with patch.object(db, "DB_PATH", temp_db):
                db.init_db()
                csv_bytes = (
                    b"day,start_time,late_after_minutes\n"
                    b"Monday,08:00,15\n"
                    b"Tue,09:30 AM,10\n"
                    b"4,13:15,\n"
                )
                parsed = db.parse_schedule_csv(csv_bytes)
                db.save_schedule(parsed)
                saved = db.get_schedule()
                self.assertEqual(
                    saved,
                    {
                        0: {"start_time": "08:00", "late_after_minutes": 15},
                        1: {"start_time": "09:30", "late_after_minutes": 10},
                        4: {"start_time": "13:15", "late_after_minutes": 15},
                    },
                )

                # Blank start_time deletes that day cleanly
                db.save_schedule({1: {"start_time": "", "late_after_minutes": 15}})
                self.assertNotIn(1, db.get_schedule())

                with self.assertRaises(ValueError):
                    db.parse_schedule_csv(b"Sunday,08:00,15\n")
                with self.assertRaises(ValueError):
                    db.parse_schedule_csv(b"Monday,25:99,15\n")

    def test_mark_attendance_late_boundary_and_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            temp_db = Path(tmpdir) / "attendance.db"
            with patch.object(db, "DB_PATH", temp_db):
                db.init_db()
                # 2026-12-07 is Monday (weekday 0), 2026-12-08 is Tuesday (weekday 1)
                db.save_schedule({0: {"start_time": "08:00", "late_after_minutes": 15}})

                s_early = db.add_student("Early", "S-1", None, None)
                s_edge = db.add_student("Edge", "S-2", None, None)
                s_late = db.add_student("Late", "S-3", None, None)

                # Before start -> present
                created, ts, status = db.mark_attendance(
                    s_early, "2026-12-07", timestamp="07:55:00"
                )
                self.assertEqual((created, ts, status), (True, "07:55:00", "present"))

                # Exactly start + 15:00 -> still present (strict >)
                created, ts, status = db.mark_attendance(
                    s_edge, "2026-12-07", timestamp="08:15:00"
                )
                self.assertEqual((created, ts, status), (True, "08:15:00", "present"))

                # Re-scan later does NOT overwrite original present status
                created2, ts2, status2 = db.mark_attendance(
                    s_edge, "2026-12-07", timestamp="08:45:00"
                )
                self.assertEqual((created2, ts2, status2), (False, "08:15:00", "present"))

                # start + 15:01 -> late
                created, ts, status = db.mark_attendance(
                    s_late, "2026-12-07", timestamp="08:15:01"
                )
                self.assertEqual((created, ts, status), (True, "08:15:01", "late"))

                # Unscheduled weekday (Tuesday) -> defaults safely to present
                created, ts, status = db.mark_attendance(
                    s_late, "2026-12-08", timestamp="11:30:00"
                )
                self.assertEqual((created, ts, status), (True, "11:30:00", "present"))

                # Dashboard metrics & student roster respect 'late' as attended
                metrics = db.dashboard_metrics("2026-12-07")
                self.assertEqual(metrics, {"total": 3, "present": 3, "absent": 0})
                roster = db.list_students_with_status("2026-12-07", limit=10)
                status_by_name = {r["name"]: r["status"] for r in roster}
                self.assertEqual(status_by_name["Late"], "late")
                self.assertEqual(status_by_name["Early"], "present")

    def test_late_status_in_history_calc_and_cards(self) -> None:
        history = attendance_calc.build_student_history(
            ["2026-12-07", "2026-12-08"],
            [{"date": "2026-12-07", "time": "08:20:00", "status": "late"}],
        )
        self.assertEqual(
            history,
            [
                {"date": "2026-12-08", "status": "absent", "time": None},
                {"date": "2026-12-07", "status": "late", "time": "08:20:00"},
            ],
        )
        summary = attendance_calc.calculate_attendance_summary(history)
        self.assertEqual(
            summary, {"class_days": 2, "present": 1, "absent": 1, "rate": 50.0}
        )

        with _stubbed_ui_modules() as env:
            html = env.cards.history_table_card(history)
            self.assertIn("status-pill--late", html)
            self.assertIn(">Late<", html)
            self.assertIn("08:20 AM", html)


if __name__ == "__main__":
    unittest.main()
