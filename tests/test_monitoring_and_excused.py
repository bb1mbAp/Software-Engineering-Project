"""Unit tests for Phase 4+5: consecutive-absence monitoring and excused notes."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import attendance_calc
import attendance_db
import db
from tests.test_student_history import _stubbed_ui_modules


class TestMonitoringAndExcusedAbsences(unittest.TestCase):
    def test_legacy_note_migration_mark_excused_and_readonly_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            temp_db = Path(tmpdir) / "attendance.db"
            # Seed a legacy DB without the `note` column on attendance_logs
            conn = sqlite3.connect(temp_db)
            conn.executescript(
                """
                CREATE TABLE students (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    student_code TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL,
                    photo BLOB,
                    face_encoding BLOB,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE attendance_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    student_id INTEGER NOT NULL,
                    date TEXT NOT NULL,
                    time TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'present',
                    UNIQUE (student_id, date)
                );
                INSERT INTO students (id, student_code, name, created_at)
                VALUES (1, 'S-01', 'Ada Lovelace', '2026-12-01 08:00:00');
                INSERT INTO attendance_logs (student_id, date, time, status)
                VALUES (1, '2026-12-07', '08:05:00', 'present');
                """
            )
            conn.commit()
            conn.close()

            # Read-only fetch gracefully handles legacy DB before migration
            dates_pre, logs_pre = attendance_db.fetch_attendance_snapshot(1, temp_db)
            self.assertEqual(dates_pre, ["2026-12-07"])
            self.assertEqual(logs_pre[0]["status"], "present")

            # init_db() auto-migrates note column and mark_excused() writes/validates
            with patch.object(db, "DB_PATH", temp_db):
                db.init_db()
                with self.assertRaises(ValueError):
                    db.mark_excused(1, "2026-12-08", "   ")  # empty note
                with self.assertRaises(ValueError):
                    db.mark_excused(1, "2026-12-06", "Sick")  # Sunday

                db.mark_excused(1, "2026-12-08", "Medical certificate")

            dates_post, logs_post = attendance_db.fetch_attendance_snapshot(1, temp_db)
            self.assertEqual(dates_post, ["2026-12-08", "2026-12-07"])
            excused_row = next(r for r in logs_post if r["date"] == "2026-12-08")
            self.assertEqual(excused_row["status"], "excused")
            self.assertEqual(excused_row["note"], "Medical certificate")

    def test_consecutive_absence_streak_and_interventions(self) -> None:
        # 5 weekdays: Mon Dec 7, Tue Dec 8, Wed Dec 9, Thu Dec 10, Fri Dec 11
        # Plus weekend Dec 5-6 which must be ignored
        dates = [
            "2026-12-11",
            "2026-12-10",
            "2026-12-09",
            "2026-12-08",
            "2026-12-07",
            "2026-12-06",
            "2026-12-05",
        ]

        # 2 absences -> no intervention
        hist_2 = attendance_calc.build_student_history(
            dates, [{"date": "2026-12-09", "time": "08:00:00", "status": "present"}]
        )
        self.assertEqual(attendance_calc.consecutive_absence_streak(hist_2), 2)
        self.assertIsNone(attendance_calc.intervention_suggestion(2))

        # 3 absences (late on Dec 8 breaks streak) -> warning
        hist_3 = attendance_calc.build_student_history(
            dates, [{"date": "2026-12-08", "time": "08:20:00", "status": "late"}]
        )
        streak_3 = attendance_calc.consecutive_absence_streak(hist_3)
        self.assertEqual(streak_3, 3)
        sugg_3 = attendance_calc.intervention_suggestion(streak_3)
        self.assertIsNotNone(sugg_3)
        assert sugg_3 is not None
        self.assertEqual(sugg_3["level"], "warning")

        # 5 absences -> high priority
        hist_5 = attendance_calc.build_student_history(dates, [])
        streak_5 = attendance_calc.consecutive_absence_streak(hist_5)
        self.assertEqual(streak_5, 5)
        sugg_5 = attendance_calc.intervention_suggestion(streak_5)
        self.assertIsNotNone(sugg_5)
        assert sugg_5 is not None
        self.assertEqual(sugg_5["level"], "high")

        # Enrolled mid-week on Dec 10 -> only Dec 10 & Dec 11 count (streak 2)
        self.assertEqual(
            attendance_calc.consecutive_absence_streak(
                hist_5, enrolled_date="2026-12-10 09:00:00"
            ),
            2,
        )

        # Excused on Dec 10 breaks streak -> streak 1
        hist_exc = attendance_calc.build_student_history(
            dates,
            [{"date": "2026-12-10", "time": "", "status": "excused", "note": "Flu"}],
        )
        self.assertEqual(attendance_calc.consecutive_absence_streak(hist_exc), 1)

    def test_excused_summary_card_and_db_intervention_query(self) -> None:
        records = attendance_calc.build_student_history(
            ["2026-12-07", "2026-12-08", "2026-12-09"],
            [
                {"date": "2026-12-07", "time": "08:00:00", "status": "present"},
                {
                    "date": "2026-12-08",
                    "time": "",
                    "status": "excused",
                    "note": "Clinic <visit>",
                },
            ],
        )
        # Excused does not inflate absent or penalize rate (1 present / (1 present + 1 absent))
        summary = attendance_calc.calculate_attendance_summary(records)
        self.assertEqual(
            summary, {"class_days": 3, "present": 1, "absent": 1, "rate": 50.0}
        )

        with _stubbed_ui_modules() as env:
            html = env.cards.history_table_card(records)
            self.assertIn("status-pill--excused", html)
            self.assertIn(">Excused<", html)
            self.assertIn("Note: Clinic &lt;visit&gt;", html)
            self.assertNotIn("<visit>", html)

        with tempfile.TemporaryDirectory() as tmpdir:
            temp_db = Path(tmpdir) / "attendance.db"
            with patch.object(db, "DB_PATH", temp_db):
                db.init_db()
                s1 = db.add_student("Ada", "S-1", None, None)
                s2 = db.add_student("Alan", "S-2", None, None)
                with db._connect() as conn:
                    conn.execute(
                        "UPDATE students SET created_at = '2026-12-01 08:00:00'"
                    )
                    for d in ("2026-12-07", "2026-12-08", "2026-12-09"):
                        conn.execute(
                            "INSERT INTO attendance_logs (student_id, date, time, status) VALUES (?, ?, '08:00:00', 'present')",
                            (s1, d),
                        )

                flagged = db.students_needing_intervention()
                self.assertEqual(len(flagged), 1)
                self.assertEqual(flagged[0]["name"], "Alan")
                self.assertEqual(flagged[0]["streak"], 3)

                # Excusing one of the 3 days clears the intervention flag
                db.mark_excused(s2, "2026-12-09", "Family emergency")
                self.assertEqual(db.students_needing_intervention(), [])

    def test_student_history_shows_intervention_without_db_writes(self) -> None:
        student_row = {
            "id": 7,
            "student_code": "S-07",
            "name": "Alan Turing",
            "photo": None,
            "face_encoding": None,
            "created_at": "2026-12-01 08:00:00",
        }
        dates = ["2026-12-09", "2026-12-08", "2026-12-07"]
        with _stubbed_ui_modules() as env:
            env.st.session_state["history_student_id"] = 7
            env.st.session_state["history_page"] = 0
            with (
                patch("attendance_db.fetch_student", return_value=student_row),
                patch(
                    "attendance_db.fetch_attendance_snapshot",
                    return_value=(dates, []),
                ),
                patch.object(env.db, "init_db") as mock_init,
                patch.object(env.db, "_connect") as mock_conn,
            ):
                env.student_history.render()
            mock_init.assert_not_called()
            mock_conn.assert_not_called()
            combined = "\n".join(env.st.recorded_markdowns)
            self.assertIn("Absent 3 consecutive class days", combined)

    def test_set_attendance_status_manual_edits(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            temp_db = Path(tmpdir) / "attendance.db"
            with patch.object(db, "DB_PATH", temp_db):
                db.init_db()
                sid = db.add_student("Grace Hopper", "S-10", None, None)

                # Invalid status & weekend rejected
                with self.assertRaises(ValueError):
                    db.set_attendance_status(sid, "2026-12-08", "invalid")
                with self.assertRaises(ValueError):
                    db.set_attendance_status(sid, "2026-12-06", "present")

                # Absent -> Present creates row with non-empty time
                db.set_attendance_status(sid, "2026-12-08", "present", timestamp="08:02:00")
                roster = db.list_students_with_status("2026-12-08", limit=10)
                self.assertEqual(roster[0]["status"], "present")
                self.assertEqual(roster[0]["marked_time"], "08:02:00")
                self.assertIn("note", roster[0])

                # Present -> Late with note preserves original timestamp
                db.set_attendance_status(sid, "2026-12-08", "late", note="Bus delay")
                roster = db.list_students_with_status("2026-12-08", limit=10)
                self.assertEqual(roster[0]["status"], "late")
                self.assertEqual(roster[0]["marked_time"], "08:02:00")
                self.assertEqual(roster[0]["note"], "Bus delay")

                # Late -> Excused requires non-empty note and clears time
                with self.assertRaises(ValueError):
                    db.set_attendance_status(sid, "2026-12-08", "excused", note="  ")
                db.set_attendance_status(sid, "2026-12-08", "excused", note="Clinic visit")
                roster = db.list_students_with_status("2026-12-08", limit=10)
                self.assertEqual(roster[0]["status"], "excused")
                self.assertEqual(roster[0]["marked_time"], "")
                self.assertEqual(roster[0]["note"], "Clinic visit")

                # Excused -> Absent deletes the row so webcam scan can record again
                db.set_attendance_status(sid, "2026-12-08", "absent")
                self.assertIsNone(db.get_attendance_for(sid, "2026-12-08"))
                roster = db.list_students_with_status("2026-12-08", limit=10)
                self.assertEqual(roster[0]["status"], "absent")
                created, _, _ = db.mark_attendance(sid, "2026-12-08", timestamp="08:05:00")
                self.assertTrue(created)


if __name__ == "__main__":
    unittest.main()
