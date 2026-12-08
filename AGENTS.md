# AGENTS.md — Roll Call Agent Operating Guide

Operating rules and architectural invariants for AI coding agents working in `Software-Engineering-Project` (**Roll Call — Student Attendance**).

---

## 1. Required Reading Order

Before planning or editing code, read:
1. **`docs/PROJECT.md`** — Full-system technical reference (architecture, SQLite schema, face-recognition pipeline, design system, environment variables, testing harness).
2. **`docs/PROGRESS.md`** — Live status board, active branch map, backlog, engineering decisions, calibration metrics, and session changelog.

---

## 2. Git & Branching Guardrails

- **Integration Branch:** `feat/updates` is the active compilation branch for upcoming features and fixes.
- **Branch-per-Task:** Always create a dedicated branch off `feat/updates` for new work (`feat/<slug>`, `fix/<slug>`, `test/<slug>`, `docs/<slug>`, `refactor/<slug>`).
- **Conventional Commits:** Use `type(scope): summary` (`feat`, `fix`, `docs`, `test`, `refactor`, `chore`).
- **Protected Operations (Explicit User Approval Required):**
  - **NEVER** run `git push`, force-push, or rewrite shared history without explicit user approval.
  - **NEVER** commit directly to, merge into, or modify `main` or `feat/student-attendance-history` without explicit user approval.
- **Keep Untracked Local Artifacts Out of Git:** Never stage or commit `data/attendance.db`, `.venv/`, `.codegraph/`, or temporary scratch files.

---

## 3. Environment & Verification Commands

- **Python Virtual Environment:**
  - Windows (PowerShell): `.venv\Scripts\python.exe`
  - macOS / Linux: `.venv/bin/python`
- **Mandatory Verification Before Completing Any Code Change:**
  ```powershell
  .venv\Scripts\python.exe -m unittest discover -s tests -v
  ```
  All tests must pass (currently **35 tests** across `tests/test_student_history.py` and `tests/test_face_utils.py`).
- **Run the App Locally (Webcam Testing):**
  Browsers block `st.camera_input` on non-localhost plain HTTP LAN addresses — always test webcam scanning at `http://localhost:8501`:
  ```powershell
  .venv\Scripts\python.exe -u -m streamlit run app.py --server.port 8501 --server.headless true
  ```
- **Live Face-Scan Distance Diagnostics:**
  ```powershell
  $env:ATTENDANCE_DEBUG_SCANS = "1"
  .venv\Scripts\python.exe -u -m streamlit run app.py --server.port 8501 --server.headless true
  ```

---

## 4. Non-Negotiable Architectural & Test Invariants

These contracts are enforced by automated unit tests. Do not weaken or bypass them:

1. **Read-Only vs. Read-Write SQLite Boundary:**
   - `attendance_db.py` **MUST** remain strictly read-only (`file:...?mode=ro` URI + `PRAGMA query_only = ON`).
   - `attendance_db.py` **MUST NOT** import `db`, call `mkdir(`, create directories or DB files, or fall back to writable connections.
   - `pages_/student_history.py` **MUST NOT** import `db` or call `db.init_db` / `db._connect`.
2. **Pure Attendance Calculation Isolation:**
   - `attendance_calc.py` **MUST** remain free of `sqlite3`, `db`, and `attendance_db` imports.
   - Weekend exclusion (`weekday() >= 5`) is **unconditional** — do **not** introduce an `exclude_weekends` parameter in `attendance_calc.py` or `pages_/student_history.py`.
3. **Student History Page Contracts (`pages_/student_history.py`):**
   - Keep `HIST_PER_PAGE = 10`.
   - Preserve `history_student_id` and `history_page` across `app.main()` reruns.
   - Always render `history_back_btn` (`"Back to Students"`), even when `history_student_id` is missing or unknown.
   - Preserve the render call order: `fetch_student` -> `fetch_attendance_snapshot` -> `build_student_history` -> `calculate_attendance_summary`.
4. **Face Recognition & Empty-Roster Precedence (`face_utils.py`, `pages_/attendance.py`, `pages_/students.py`):**
   - Keep `face_utils.py`'s `streamlit` usage strictly limited to `@st.cache_resource(show_spinner=False)` and `st.session_state` so `_make_streamlit_stub` in `tests/test_student_history.py` continues to import it cleanly.
   - `face_utils.match_face()` **MUST** decode and run face detection/encoding **before** short-circuiting on empty `known_faces`, so `"No Face Found"` takes precedence over `"Add the student first..."`.
   - Any future change to the OpenCV descriptor length **MUST** remain distinct from `128` (dlib) and legacy `1764` (currently `1844`) so `is_encoding_compatible()` detects incompatible blobs and auto-re-encodes on **Edit -> Save** in `pages_/students.py`.
   - Keep `opencv-python-headless` pinned `<5.0` in `requirements.txt` (OpenCV 5 removes `CascadeClassifier` and `HOGDescriptor` from the Python API).
5. **Routing, Escaping & CSS Accessibility Contracts:**
   - Keep the `pages_/` directory name (trailing underscore disables Streamlit's built-in multipage nav alongside `.streamlit/config.toml` `showSidebarNavigation = false`).
   - Always HTML-escape user/DB strings with `components.cards.escape()`.
   - Keep `nav_students` highlighted (`type="primary"`) in `components/sidebar.py` on both `"students"` and `"student_history"`, and keep `history_student_{id}` emitted per student card in `pages_/students.py`.
   - In `styles.css`, preserve `div[class*="st-key-student_card_"]` (`position: relative`, `padding: 16px 16px 48px 16px`) and the attribute selector `div[class*="st-key-history_student_"]` (never `.st-key-history_student_*`). Reveal on `:hover` and `:focus-within` via `opacity` / `pointer-events` (never `display: none` or `visibility: hidden` under `@media (hover: hover)`), and keep it visible under `@media (hover: none)`.
6. **UI Stub & C-Extension Test Safety (`tests/test_student_history.py`):**
   - `_stubbed_ui_modules()` preloads `numpy`, `PIL`, `PIL.Image`, `PIL.ImageOps`, and `cv2` before `patch.dict(sys.modules, ...)` so C extensions are never evicted across test scopes.
   - If you introduce new `st.*` calls in `app.py`, `components/`, or `pages_/`, ensure `_make_streamlit_stub()` supports them.

---

## 5. Documentation Maintenance

- Update **`docs/PROGRESS.md`** whenever completing a feature, fix, tuning pass, benchmark, or architectural decision (status board, decisions log, and dated changelog entry).
- Update **`docs/PROJECT.md`** whenever the SQLite schema, routes, environment variables, face pipeline, or UI/testing architecture changes.
