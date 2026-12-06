"""Unit tests for student attendance history.

Database and UI checks use mocks so tests run without touching a .db file.
"""

from __future__ import annotations

import importlib
import inspect
import re
import sqlite3
import sys
import types
import unittest
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import attendance_calc
import attendance_db


class _SessionState(dict):
    """Dict + attribute-accessible stand-in for ``st.session_state``."""

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    def __setattr__(self, name: str, value: Any) -> None:
        self[name] = value

    def __delattr__(self, name: str) -> None:
        try:
            del self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


class _RerunSignal(Exception):
    """Sentinel raised by stubbed ``st.rerun()`` when requested."""


class _StopSignal(Exception):
    """Sentinel raised by stubbed ``st.stop()`` when requested."""


class _NullContext:
    def __enter__(self) -> "_NullContext":
        return self

    def __exit__(self, *args: Any) -> bool:
        return False


def _make_streamlit_stub(
    *,
    button_clicks: set[str] | None = None,
    raise_on_rerun: bool = False,
    raise_on_stop: bool = True,
) -> types.ModuleType:
    """Create a lightweight ``streamlit`` module stub capturing UI calls."""
    st = types.ModuleType("streamlit")
    st.session_state = _SessionState()
    st.recorded_markdowns: list[str] = []
    st.recorded_buttons: list[dict[str, Any]] = []
    st.recorded_containers: list[dict[str, Any]] = []
    st.rerun_calls: int = 0
    st.stop_calls: int = 0
    clicks = set(button_clicks or ())

    def set_page_config(**kwargs: Any) -> None:
        return None

    def cache_resource(*args: Any, **kwargs: Any):
        def decorator(fn):
            return fn

        if args and callable(args[0]) and not kwargs:
            return args[0]
        return decorator

    def dialog(*args: Any, **kwargs: Any):
        def decorator(fn):
            return fn

        return decorator

    def container(*args: Any, **kwargs: Any) -> _NullContext:
        st.recorded_containers.append({"args": args, "kwargs": kwargs})
        return _NullContext()

    def columns(spec: Any, **kwargs: Any) -> list[_NullContext]:
        count = spec if isinstance(spec, int) else len(spec)
        return [_NullContext() for _ in range(count)]

    def button(label: str, key: str | None = None, **kwargs: Any) -> bool:
        st.recorded_buttons.append({"label": label, "key": key, **kwargs})
        return key in clicks if key is not None else False

    def markdown(body: str, **kwargs: Any) -> None:
        st.recorded_markdowns.append(str(body))

    def text_input(*args: Any, **kwargs: Any) -> str:
        return ""

    def file_uploader(*args: Any, **kwargs: Any) -> None:
        return None

    def camera_input(*args: Any, **kwargs: Any) -> None:
        return None

    def form(*args: Any, **kwargs: Any) -> _NullContext:
        return _NullContext()

    def form_submit_button(*args: Any, **kwargs: Any) -> bool:
        return False

    def empty() -> Any:
        slot = MagicMock()
        slot.markdown = markdown
        return slot

    def rerun() -> None:
        st.rerun_calls += 1
        if raise_on_rerun:
            raise _RerunSignal()

    def stop() -> None:
        st.stop_calls += 1
        if raise_on_stop:
            raise _StopSignal()

    st.set_page_config = set_page_config
    st.cache_resource = cache_resource
    st.dialog = dialog
    st.container = container
    st.columns = columns
    st.button = button
    st.markdown = markdown
    st.text_input = text_input
    st.file_uploader = file_uploader
    st.camera_input = camera_input
    st.form = form
    st.form_submit_button = form_submit_button
    st.empty = empty
    st.rerun = rerun
    st.stop = stop
    st.sidebar = _NullContext()
    return st


def _make_bcrypt_stub() -> types.ModuleType:
    mod = types.ModuleType("bcrypt")
    mod.gensalt = lambda rounds=12: b"$2b$12$stubbedsalt00000000000"
    mod.hashpw = lambda pw, salt: b"$2b$12$stubbedhash000000000000000000000000000000"
    mod.checkpw = lambda pw, hashed: False
    return mod


@contextmanager
def _stubbed_ui_modules(
    *,
    button_clicks: set[str] | None = None,
    raise_on_rerun: bool = False,
):
    """Import UI modules cleanly under stubbed ``streamlit`` and ``bcrypt``."""
    # Pre-load C-extension packages before patch.dict(sys.modules, ...) snapshots
    # sys.modules, so patch.dict exit never evicts C extensions like numpy._core.
    for mod_name in ("numpy", "PIL", "PIL.Image", "PIL.ImageOps", "cv2"):
        try:
            importlib.import_module(mod_name)
        except Exception:
            pass

    st_stub = _make_streamlit_stub(
        button_clicks=button_clicks, raise_on_rerun=raise_on_rerun
    )
    bcrypt_stub = _make_bcrypt_stub()
    managed_modules = [
        "app",
        "db",
        "face_utils",
        "components",
        "components.cards",
        "components.mascot",
        "components.sidebar",
        "pages_",
        "pages_.attendance",
        "pages_.dashboard",
        "pages_.login",
        "pages_.student_history",
        "pages_.students",
    ]
    saved = {name: sys.modules.pop(name) for name in managed_modules if name in sys.modules}
    try:
        with patch.dict(sys.modules, {"streamlit": st_stub, "bcrypt": bcrypt_stub}):
            app_mod = importlib.import_module("app")
            cards_mod = importlib.import_module("components.cards")
            sidebar_mod = importlib.import_module("components.sidebar")
            students_mod = importlib.import_module("pages_.students")
            history_mod = importlib.import_module("pages_.student_history")
            db_mod = importlib.import_module("db")
            yield types.SimpleNamespace(
                st=st_stub,
                app=app_mod,
                cards=cards_mod,
                sidebar=sidebar_mod,
                students=students_mod,
                student_history=history_mod,
                db=db_mod,
            )
    finally:
        for name in managed_modules:
            sys.modules.pop(name, None)
        sys.modules.update(saved)


def _fake_row(mapping: dict[str, Any]) -> MagicMock:
    row = MagicMock()
    row.keys.return_value = list(mapping.keys())
    row.__getitem__.side_effect = mapping.__getitem__
    row.__iter__.side_effect = lambda: iter(mapping.items())
    return row


class TestAttendanceDb(unittest.TestCase):
    """Tests for read-only SQLite access in ``attendance_db.py``."""

    def test_module_does_not_import_db_or_sqlite_write_helpers(self) -> None:
        source = (PROJECT_ROOT / "attendance_db.py").read_text(encoding="utf-8")
        self.assertNotIn("import db", source)
        self.assertNotIn("from db import", source)
        self.assertNotIn("mkdir(", source)

    def test_build_readonly_uri_uses_mode_ro(self) -> None:
        sample = PROJECT_ROOT / "data" / "attendance.db"
        uri = attendance_db.build_readonly_uri(sample)
        self.assertTrue(uri.startswith("file:"))
        self.assertTrue(uri.endswith("?mode=ro"))

    def test_get_db_path_priority(self) -> None:
        explicit = Path("C:/custom/explicit.db")
        with patch.dict("os.environ", {"ATTENDANCE_DB_PATH": "C:/env/env.db"}):
            self.assertEqual(attendance_db.get_db_path(explicit), explicit)
            self.assertEqual(attendance_db.get_db_path(), Path("C:/env/env.db"))
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(attendance_db.get_db_path(), attendance_db.DEFAULT_DB_PATH)

    def test_open_readonly_connection_missing_file_never_calls_connect(self) -> None:
        fake_path = PROJECT_ROOT / "missing_attendance.db"
        with (
            patch.object(Path, "is_file", return_value=False),
            patch("attendance_db.sqlite3.connect") as mock_connect,
        ):
            with attendance_db.open_readonly_connection(fake_path) as conn:
                self.assertIsNone(conn)
        mock_connect.assert_not_called()

    def test_open_readonly_connection_sets_ro_uri_query_only_and_closes(self) -> None:
        fake_path = PROJECT_ROOT / "virtual_attendance.db"
        mock_conn = MagicMock(spec=sqlite3.Connection)
        with (
            patch.object(Path, "is_file", return_value=True),
            patch("attendance_db.sqlite3.connect", return_value=mock_conn) as mock_connect,
        ):
            with attendance_db.open_readonly_connection(fake_path) as conn:
                self.assertIs(conn, mock_conn)

        self.assertEqual(mock_connect.call_count, 1)
        called_uri = mock_connect.call_args.args[0]
        self.assertTrue(called_uri.endswith("?mode=ro"))
        self.assertTrue(mock_connect.call_args.kwargs.get("uri"))
        mock_conn.execute.assert_any_call("PRAGMA query_only = ON")
        mock_conn.close.assert_called_once()

    def test_connect_failure_never_falls_back_to_writable(self) -> None:
        fake_path = PROJECT_ROOT / "virtual_attendance.db"
        with (
            patch.object(Path, "is_file", return_value=True),
            patch(
                "attendance_db.sqlite3.connect",
                side_effect=sqlite3.OperationalError("unable to open database file"),
            ) as mock_connect,
        ):
            with attendance_db.open_readonly_connection(fake_path) as conn:
                self.assertIsNone(conn)

        self.assertEqual(mock_connect.call_count, 1)
        self.assertTrue(mock_connect.call_args.args[0].endswith("?mode=ro"))
        self.assertTrue(mock_connect.call_args.kwargs.get("uri"))

    def test_pragma_failure_closes_connection_yields_none_and_never_retries(self) -> None:
        fake_path = PROJECT_ROOT / "virtual_attendance.db"
        mock_conn = MagicMock(spec=sqlite3.Connection)
        mock_conn.execute.side_effect = sqlite3.OperationalError("pragma unsupported")
        with (
            patch.object(Path, "is_file", return_value=True),
            patch("attendance_db.sqlite3.connect", return_value=mock_conn) as mock_connect,
        ):
            with attendance_db.open_readonly_connection(fake_path) as conn:
                self.assertIsNone(conn)

        self.assertEqual(mock_connect.call_count, 1)
        mock_conn.close.assert_called_once()

    def test_fetch_helpers_handle_missing_db_gracefully(self) -> None:
        fake_path = PROJECT_ROOT / "missing_attendance.db"
        with (
            patch.object(Path, "is_file", return_value=False),
            patch("attendance_db.sqlite3.connect") as mock_connect,
        ):
            self.assertIsNone(attendance_db.fetch_student(1, fake_path))
            self.assertEqual(attendance_db.fetch_active_class_dates(fake_path), [])
            self.assertEqual(attendance_db.fetch_student_attendance_logs(1, fake_path), [])
            self.assertEqual(attendance_db.fetch_attendance_snapshot(1, fake_path), ([], []))
        mock_connect.assert_not_called()

    def test_fetch_helpers_handle_missing_tables_without_raising(self) -> None:
        fake_path = PROJECT_ROOT / "virtual_attendance.db"
        mock_conn = MagicMock(spec=sqlite3.Connection)

        def execute_side_effect(sql: str, params: tuple[Any, ...] = ()) -> MagicMock:
            if sql.startswith("PRAGMA"):
                return MagicMock()
            raise sqlite3.OperationalError("no such table: attendance_logs")

        mock_conn.execute.side_effect = execute_side_effect

        with (
            patch.object(Path, "is_file", return_value=True),
            patch("attendance_db.sqlite3.connect", return_value=mock_conn),
        ):
            self.assertIsNone(attendance_db.fetch_student(1, fake_path))
            self.assertEqual(attendance_db.fetch_active_class_dates(fake_path), [])
            self.assertEqual(attendance_db.fetch_student_attendance_logs(1, fake_path), [])
            self.assertEqual(attendance_db.fetch_attendance_snapshot(1, fake_path), ([], []))

    def test_fetch_helpers_handle_empty_tables_and_invalid_ids(self) -> None:
        fake_path = PROJECT_ROOT / "virtual_attendance.db"
        mock_conn = MagicMock(spec=sqlite3.Connection)
        cursor = MagicMock()
        cursor.fetchone.return_value = None
        cursor.fetchall.return_value = []
        mock_conn.execute.return_value = cursor

        with (
            patch.object(Path, "is_file", return_value=True),
            patch("attendance_db.sqlite3.connect", return_value=mock_conn),
        ):
            self.assertIsNone(attendance_db.fetch_student("not-an-id", fake_path))
            self.assertIsNone(attendance_db.fetch_student(True, fake_path))
            self.assertIsNone(attendance_db.fetch_student(999, fake_path))
            self.assertEqual(attendance_db.fetch_active_class_dates(fake_path), [])
            self.assertEqual(
                attendance_db.fetch_student_attendance_logs("abc", fake_path), []
            )
            self.assertEqual(
                attendance_db.fetch_student_attendance_logs(999, fake_path), []
            )
            self.assertEqual(
                attendance_db.fetch_attendance_snapshot("bad", fake_path), ([], [])
            )
            self.assertEqual(
                attendance_db.fetch_attendance_snapshot(999, fake_path), ([], [])
            )

    def test_fetch_snapshot_returns_dates_and_logs_on_single_connection(self) -> None:
        fake_path = PROJECT_ROOT / "virtual_attendance.db"
        mock_conn = MagicMock(spec=sqlite3.Connection)

        date_cursor = MagicMock()
        date_cursor.fetchall.return_value = [
            _fake_row({"date": "2026-12-04"}),
            _fake_row({"date": "2026-12-03"}),
        ]
        log_cursor = MagicMock()
        log_cursor.fetchall.return_value = [
            _fake_row(
                {
                    "id": 10,
                    "student_id": 7,
                    "date": "2026-12-04",
                    "time": "08:30:00",
                    "status": "present",
                }
            )
        ]

        def execute_side_effect(sql: str, params: tuple[Any, ...] = ()) -> MagicMock:
            if sql.startswith("PRAGMA"):
                return MagicMock()
            if "SELECT DISTINCT date" in sql:
                return date_cursor
            return log_cursor

        mock_conn.execute.side_effect = execute_side_effect

        with (
            patch.object(Path, "is_file", return_value=True),
            patch("attendance_db.sqlite3.connect", return_value=mock_conn) as mock_connect,
        ):
            dates, logs = attendance_db.fetch_attendance_snapshot("7", fake_path)

        self.assertEqual(mock_connect.call_count, 1)
        self.assertEqual(dates, ["2026-12-04", "2026-12-03"])
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0]["time"], "08:30:00")
        mock_conn.close.assert_called_once()


class TestAttendanceCalc(unittest.TestCase):
    """Tests for pure attendance calculations in ``attendance_calc.py``."""

    def test_module_isolation_and_no_exclude_weekends_parameter(self) -> None:
        source = (PROJECT_ROOT / "attendance_calc.py").read_text(encoding="utf-8")
        self.assertNotIn("sqlite3", source)
        self.assertNotIn("import db", source)
        self.assertNotIn("attendance_db", source)

        for name, obj in inspect.getmembers(attendance_calc, inspect.isfunction):
            params = inspect.signature(obj).parameters
            self.assertNotIn(
                "exclude_weekends",
                params,
                f"Function {name} must not expose exclude_weekends parameter",
            )

    def test_unconditional_weekend_exclusion_and_newest_first_sort(self) -> None:
        # 2026-12-05 is Saturday, 2026-12-06 is Sunday; 2026-12-02..04 are Wed..Fri
        active_dates = [
            "2026-12-02",
            "2026-12-05",
            "2026-12-06",
            "2026-12-04",
        ]
        student_logs = [
            {"date": "2026-12-05", "time": "09:00:00", "status": "present"},
            {"date": "2026-12-06", "time": "09:05:00", "status": "present"},
            {"date": "2026-12-03", "time": "08:45:00", "status": "present"},
            {"date": "2026-12-04", "time": "08:15:00", "status": "present"},
        ]

        history = attendance_calc.build_student_history(active_dates, student_logs)
        self.assertEqual(
            [row["date"] for row in history],
            ["2026-12-04", "2026-12-03", "2026-12-02"],
        )
        self.assertEqual(history[0], {"date": "2026-12-04", "status": "present", "time": "08:15:00"})
        self.assertEqual(history[1], {"date": "2026-12-03", "status": "present", "time": "08:45:00"})
        self.assertEqual(history[2], {"date": "2026-12-02", "status": "absent", "time": None})

        summary = attendance_calc.calculate_attendance_summary(history)
        self.assertEqual(summary, {"class_days": 3, "present": 2, "absent": 1, "rate": 66.7})

    def test_same_day_deduplication_keeps_earliest_non_empty_time(self) -> None:
        active_dates = ["2026-12-01"]
        student_logs = [
            {"date": "2026-12-01", "time": "", "status": "present"},
            {"date": "2026-12-01", "time": "09:10:00", "status": "present"},
            {"date": "2026-12-01", "time": "08:05:30", "status": "present"},
            {"date": "2026-12-01", "time": None, "status": "present"},
        ]
        history = attendance_calc.build_student_history(active_dates, student_logs)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["status"], "present")
        self.assertEqual(history[0]["time"], "08:05:30")

        summary = attendance_calc.calculate_attendance_summary(history)
        self.assertEqual(summary, {"class_days": 1, "present": 1, "absent": 0, "rate": 100.0})
        self.assertEqual(attendance_calc.format_attendance_rate(summary["rate"]), "100%")

    def test_zero_class_days_avoids_division_by_zero(self) -> None:
        # Weekend-only inputs also collapse to zero eligible class days.
        history = attendance_calc.build_student_history(
            ["2026-12-05", "2026-12-06"],
            [{"date": "2026-12-05", "time": "08:00:00", "status": "present"}],
        )
        self.assertEqual(history, [])
        summary = attendance_calc.calculate_attendance_summary(history)
        self.assertEqual(summary, {"class_days": 0, "present": 0, "absent": 0, "rate": None})
        self.assertEqual(attendance_calc.format_attendance_rate(summary["rate"]), "N/A")


class TestUiRoutingCardsAndCss(unittest.TestCase):
    """Tests for routing, sidebar highlight, pagination, cards, and CSS rules."""

    def test_app_routing_preserves_history_student_id_across_reruns(self) -> None:
        with _stubbed_ui_modules() as env:
            env.app._init_session()
            self.assertIsNone(env.st.session_state.history_student_id)
            self.assertEqual(env.st.session_state.history_page, 0)

            env.st.session_state.logged_in = True
            env.st.session_state.page = "student_history"
            env.st.session_state.history_student_id = 42

            with (
                patch.object(env.app, "_bootstrap_database", return_value=True) as mock_boot,
                patch.object(env.app.sidebar, "render") as mock_sidebar,
                patch.object(env.app.student_history, "render") as mock_hist_render,
            ):
                env.app.main()
                env.app.main()

            self.assertEqual(mock_boot.call_count, 2)
            self.assertEqual(mock_sidebar.call_count, 2)
            self.assertEqual(mock_hist_render.call_count, 2)
            self.assertEqual(env.st.session_state.page, "student_history")
            self.assertEqual(env.st.session_state.history_student_id, 42)

    def test_sidebar_highlights_students_on_student_history(self) -> None:
        with _stubbed_ui_modules() as env:
            env.st.session_state["page"] = "student_history"
            env.sidebar.render()

            nav_buttons = {
                btn["key"]: btn
                for btn in env.st.recorded_buttons
                if btn["key"] in {"nav_dashboard", "nav_students", "nav_attendance"}
            }
            self.assertEqual(nav_buttons["nav_dashboard"]["type"], "secondary")
            self.assertEqual(nav_buttons["nav_students"]["type"], "primary")
            self.assertEqual(nav_buttons["nav_attendance"]["type"], "secondary")

    def test_open_student_history_clears_dialogs_and_sets_state(self) -> None:
        with _stubbed_ui_modules(raise_on_rerun=True) as env:
            env.st.session_state["student_dialog"] = {"mode": "edit", "id": 5}
            env.st.session_state["delete_dialog"] = {"id": 5}
            env.st.session_state["history_page"] = 3

            with self.assertRaises(_RerunSignal):
                env.students._open_student_history(12)

            self.assertNotIn("student_dialog", env.st.session_state)
            self.assertNotIn("delete_dialog", env.st.session_state)
            self.assertEqual(env.st.session_state["history_student_id"], 12)
            self.assertEqual(env.st.session_state["history_page"], 0)
            self.assertEqual(env.st.session_state["page"], "student_history")
            self.assertEqual(env.st.rerun_calls, 1)

    def test_students_render_emits_history_button_per_card_and_navigates(self) -> None:
        roster = [
            {"id": 11, "name": "Ada Lovelace", "status": "present", "photo": None},
            {"id": 12, "name": "Alan Turing", "status": "absent", "photo": None},
        ]
        with _stubbed_ui_modules(
            button_clicks={"history_student_12"}, raise_on_rerun=True
        ) as env:
            with (
                patch.object(env.db, "count_students", return_value=2),
                patch.object(env.db, "today_iso", return_value="2026-12-04"),
                patch.object(env.db, "list_students_with_status", return_value=roster),
            ):
                with self.assertRaises(_RerunSignal):
                    env.students.render()

            history_keys = [
                b["key"]
                for b in env.st.recorded_buttons
                if str(b["key"]).startswith("history_student_")
            ]
            self.assertEqual(history_keys, ["history_student_11", "history_student_12"])
            self.assertEqual(env.st.session_state["history_student_id"], 12)
            self.assertEqual(env.st.session_state["history_page"], 0)
            self.assertEqual(env.st.session_state["page"], "student_history")

    def test_repeated_stubbed_ui_imports_do_not_reload_numpy_c_extension(self) -> None:
        """Regression: consecutive sys.modules stub scopes must not evict numpy."""
        for _ in range(2):
            with _stubbed_ui_modules() as env:
                self.assertTrue(hasattr(env.app, "main"))

    def test_student_history_back_button_rendered_when_id_missing_or_unknown(self) -> None:
        for bad_id in (None, True, 9999):
            with self.subTest(history_student_id=bad_id):
                with _stubbed_ui_modules() as env:
                    env.st.session_state["history_student_id"] = bad_id
                    with patch("attendance_db.fetch_student", return_value=None):
                        env.student_history.render()

                    back_buttons = [
                        b for b in env.st.recorded_buttons if b["key"] == "history_back_btn"
                    ]
                    self.assertEqual(len(back_buttons), 1)
                    self.assertEqual(back_buttons[0]["label"], "Back to Students")
                    combined = "\n".join(env.st.recorded_markdowns)
                    self.assertIn("inline-alert", combined)

    def test_student_history_back_button_navigates_to_students(self) -> None:
        with _stubbed_ui_modules(
            button_clicks={"history_back_btn"}, raise_on_rerun=True
        ) as env:
            env.st.session_state["page"] = "student_history"
            env.st.session_state["history_student_id"] = None
            with self.assertRaises(_RerunSignal):
                env.student_history.render()
            self.assertEqual(env.st.session_state["page"], "students")
            self.assertEqual(env.st.rerun_calls, 1)

    def test_student_history_pagination_and_clamping_with_25_weekdays(self) -> None:
        # Generate 25 valid weekdays (Mon-Fri)
        weekdays: list[str] = []
        day_num = 1
        from datetime import date, timedelta

        cursor_date = date(2026, 10, 1)
        while len(weekdays) < 25:
            if cursor_date.weekday() < 5:
                weekdays.append(cursor_date.isoformat())
            cursor_date += timedelta(days=1)
            day_num += 1

        logs = [
            {"id": idx + 1, "student_id": 7, "date": d, "time": "08:15:00", "status": "present"}
            for idx, d in enumerate(weekdays[:20])
        ]
        student_row = {
            "id": 7,
            "student_code": "STU-007",
            "name": "Ada <Lovelace>",
            "photo": None,
            "face_encoding": None,
            "created_at": "2026-10-01",
        }
        newest_first_dates = sorted(weekdays, reverse=True)

        # Verify pages 0, 1, 2 show 10, 10, 5 rows newest-first, and stale page 99 clamps to 2.
        expected_slices = [
            (0, 0, 10, 0),
            (1, 1, 10, 10),
            (99, 2, 5, 20),
            (-4, 0, 10, 0),
        ]
        for requested_page, expected_page, expected_count, slice_offset in expected_slices:
            with self.subTest(requested_page=requested_page):
                with _stubbed_ui_modules() as env:
                    self.assertEqual(env.student_history.HIST_PER_PAGE, 10)
                    env.st.session_state["history_student_id"] = 7
                    env.st.session_state["history_page"] = requested_page

                    with (
                        patch("attendance_db.fetch_student", return_value=student_row),
                        patch(
                            "attendance_db.fetch_attendance_snapshot",
                            return_value=(weekdays, logs),
                        ),
                    ):
                        env.student_history.render()

                    self.assertEqual(env.st.session_state["history_page"], expected_page)
                    combined_html = "\n".join(env.st.recorded_markdowns)
                    self.assertNotIn("exclude_weekends", combined_html.lower())
                    self.assertEqual(combined_html.count('class="history-row"'), expected_count)
                    self.assertIn(f"Page {expected_page + 1} of 3", combined_html)

                    first_expected = attendance_calc.format_date(
                        newest_first_dates[slice_offset]
                    )
                    last_expected = attendance_calc.format_date(
                        newest_first_dates[slice_offset + expected_count - 1]
                    )
                    self.assertIn(first_expected, combined_html)
                    self.assertIn(last_expected, combined_html)

        source = (PROJECT_ROOT / "pages_" / "student_history.py").read_text(encoding="utf-8")
        self.assertNotIn("exclude_weekends", source)

    def test_cards_escaping_formatting_and_empty_state(self) -> None:
        with _stubbed_ui_modules() as env:
            banner = env.cards.student_history_banner(
                {
                    "name": 'Grace <script>alert("x")</script>',
                    "student_code": "S&<01>",
                    "photo": None,
                }
            )
            self.assertNotIn("<script>", banner)
            self.assertIn("&lt;script&gt;", banner)
            self.assertIn("S&amp;&lt;01&gt;", banner)

            empty_table = env.cards.history_table_card([])
            self.assertIn("history-empty", empty_table)

            pop_table = env.cards.history_table_card(
                [
                    {"date": "2026-12-04", "status": "present", "time": "08:05:00"},
                    {"date": "2026-12-03", "status": "present", "time": None},
                    {"date": "2026-12-02", "status": "absent", "time": None},
                ]
            )
            self.assertIn("Fri, Dec 04, 2026", pop_table)
            self.assertIn("08:05 AM", pop_table)
            self.assertIn("Not recorded", pop_table)
            self.assertIn("status-pill--present", pop_table)
            self.assertIn("status-pill--absent", pop_table)

    def test_styles_css_card_history_button_selectors_and_a11y(self) -> None:
        css = (PROJECT_ROOT / "styles.css").read_text(encoding="utf-8")
        self.assertIn('div[class*="st-key-student_card_"]', css)
        self.assertIn('div[class*="st-key-history_student_"]', css)
        self.assertNotIn(".st-key-history_student_*", css)

        card_block = re.search(
            r'div\[class\*="st-key-student_card_"\]\s*\{([^}]*)\}', css
        )
        self.assertIsNotNone(card_block)
        assert card_block is not None
        self.assertIn("position: relative", card_block.group(1))
        self.assertIn("padding: 16px 16px 48px 16px", card_block.group(1))

        self.assertIn(
            'div[class*="st-key-student_card_"]:hover div[class*="st-key-history_student_"]',
            css,
        )
        self.assertIn(
            'div[class*="st-key-student_card_"]:focus-within div[class*="st-key-history_student_"]',
            css,
        )
        self.assertIn("@media (hover: none)", css)

        hover_section = css.split("@media (hover: hover)", 1)[1].split(
            "@media (hover: none)", 1
        )[0]
        self.assertIn("opacity: 0", hover_section)
        self.assertIn("pointer-events: none", hover_section)
        self.assertNotIn("display: none", hover_section)
        self.assertNotIn("visibility: hidden", hover_section)


class TestHistoryRenderIsolation(unittest.TestCase):
    """Verify history page call order and read-only DB isolation."""

    def test_student_history_render_call_order_and_no_db_writes(self) -> None:
        with _stubbed_ui_modules() as env:
            env.st.session_state["history_student_id"] = 7
            env.st.session_state["history_page"] = 0

            tracker = MagicMock()
            student_row = {
                "id": 7,
                "student_code": "STU-007",
                "name": "Ada Lovelace",
                "photo": None,
            }
            active_dates = ["2026-12-04", "2026-12-03"]
            student_logs = [
                {"id": 1, "student_id": 7, "date": "2026-12-04", "time": "08:10:00", "status": "present"}
            ]
            built_records = [
                {"date": "2026-12-04", "status": "present", "time": "08:10:00"},
                {"date": "2026-12-03", "status": "absent", "time": None},
            ]
            summary = {"class_days": 2, "present": 1, "absent": 1, "rate": 50.0}

            tracker.fetch_student.return_value = student_row
            tracker.fetch_attendance_snapshot.return_value = (active_dates, student_logs)
            tracker.build_student_history.return_value = built_records
            tracker.calculate_attendance_summary.return_value = summary

            with (
                patch("attendance_db.fetch_student", tracker.fetch_student),
                patch(
                    "attendance_db.fetch_attendance_snapshot",
                    tracker.fetch_attendance_snapshot,
                ),
                patch(
                    "attendance_calc.build_student_history",
                    tracker.build_student_history,
                ),
                patch(
                    "attendance_calc.calculate_attendance_summary",
                    tracker.calculate_attendance_summary,
                ),
                patch.object(env.db, "init_db") as mock_init_db,
                patch.object(env.db, "_connect") as mock_db_connect,
            ):
                env.student_history.render()

            trace = [call[0] for call in tracker.mock_calls]
            self.assertEqual(
                trace,
                [
                    "fetch_student",
                    "fetch_attendance_snapshot",
                    "build_student_history",
                    "calculate_attendance_summary",
                ],
            )
            mock_init_db.assert_not_called()
            mock_db_connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
