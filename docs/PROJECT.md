# Roll Call — Full System Technical Reference (`docs/PROJECT.md`)

**Roll Call — Student Attendance** is a classroom attendance web application built with **Streamlit**, **SQLite**, and a **dual-backend computer-vision face recognition pipeline** (`face_recognition`/dlib when installed, with a tuned zero-compilation OpenCV fallback by default). It ships with a custom cream-and-navy interface covering authentication, a live attendance dashboard, student roster CRUD, a camera scanner that marks attendance once per student per day, and a strictly read-only per-student attendance history view.

---

## 1. Repository Layout & Module Map

```text
Software-Engineering-Project/
├── AGENTS.md                   # Agent operating rules & invariants
├── README.md                   # Quick start & optional dlib install guide
├── requirements.txt            # Core deps (+ commented optional face_recognition)
├── app.py                      # Streamlit entry point, session defaults, routing
├── db.py                       # Read-write SQLite persistence & bcrypt auth
├── attendance_db.py            # Strictly read-only SQLite queries for history
├── attendance_calc.py          # Pure weekday-only history & summary calculations
├── face_utils.py               # Photo prep, dual-backend encoding & multi-probe matching
├── styles.css                  # Full cream-and-navy design system (1,955 lines)
├── .streamlit/
│   └── config.toml             # Theme, minimal toolbar, headless server settings
├── components/
│   ├── cards.py                # Escaped HTML builders (headers, stats, cards, alerts)
│   ├── mascot.py               # Inline SVG camera mascot (walking/standing/wave)
│   └── sidebar.py              # Fixed navy sidebar, logo, nav highlight, logout
├── pages_/                     # Underscore name disables Streamlit multipage auto-nav
│   ├── login.py                # Sign-in screen & bcrypt authentication
│   ├── dashboard.py            # Daily metrics & recent check-ins
│   ├── students.py             # Paginated roster, search, Add/Edit/Delete dialogs
│   ├── attendance.py           # 3-stage camera scanner (scan -> camera -> result)
│   └── student_history.py      # Read-only per-student weekday history & stats
├── docs/
│   ├── PROJECT.md              # This file — full system reference
│   └── PROGRESS.md             # Living status board, backlog, decisions, changelog
└── tests/
    ├── test_student_history.py # 26 tests: RO DB, calc, UI routing/cards/CSS, isolation
    └── test_face_utils.py      # 9 tests: OpenCV 1844-D descriptor, multi-probe, compat
```

### Module Responsibilities & Key Public APIs

| Module | Responsibility | Key Public API |
| --- | --- | --- |
| `app.py` | Page config, CSS injection, session init, cached DB bootstrap, auth gate, route dispatch | `main()` |
| `db.py` | Short-lived transactional SQLite R/W layer, schema bootstrap, admin seeding, bcrypt auth | `init_db`, `authenticate_user`, `count_students`, `list_students_with_status`, `get_student`, `add_student`, `update_student`, `delete_student`, `list_face_encodings`, `get_attendance_for`, `mark_present`, `dashboard_metrics`, `recent_activity`, `today_iso`, `current_time_iso`, `format_time`, `DuplicateStudentCode` |
| `attendance_db.py` | Decoupled, strictly read-only SQLite retrieval for student history | `get_db_path`, `build_readonly_uri`, `open_readonly_connection`, `fetch_student`, `fetch_active_class_dates`, `fetch_student_attendance_logs`, `fetch_attendance_snapshot` |
| `attendance_calc.py` | Pure, DB-independent weekday history & summary math | `is_valid_iso_date`, `is_weekend_iso`, `format_date`, `format_attendance_rate`, `build_student_history`, `calculate_attendance_summary` |
| `face_utils.py` | Image sanitization, OpenCV (`1844-D`) & dlib (`128-D`) encoding, multi-probe matching, caching | `recognition_backend`, `backend_label`, `opencv_match_tolerance`, `active_match_tolerance`, `expected_encoding_size`, `is_encoding_compatible`, `prepare_photo`, `compute_face_encoding`, `serialize_encoding`, `deserialize_encoding`, `load_known_faces`, `invalidate_known_faces`, `find_best_match`, `match_face`, `FaceMatch`, `FaceProcessingError` |
| `components/cards.py` | Escaped HTML markup builders (presentation-only) | `escape`, `html_block`, `page_header`, `stat_card`, `activity_card`, `photo_data_uri`, `student_card_content`, `inline_alert`, `student_history_banner`, `history_table_card`, `format_count` |
| `components/mascot.py` | Inline accessible SVG camera mascot | `mascot(size=260, pose="walking")` (`"walking" \| "standing" \| "wave"`) |
| `components/sidebar.py` | Fixed navy sidebar with brand logo/pill, active nav, and logout | `render()`, `NAV_ITEMS` |

---

## 2. Application Lifecycle, Session State & Routing (`app.py`)

### Session-State Keys (`_init_session`)

| Key | Default | Purpose |
| --- | --- | --- |
| `logged_in` | `False` | Authentication flag controlling access to main routes |
| `username` | `""` | Signed-in username |
| `page` | `"login"` | Active route: `"login"`, `"dashboard"`, `"students"`, `"attendance"`, `"student_history"` |
| `students_revision` | `0` | Cache-busting key passed to `face_utils.load_known_faces(revision)` |
| `attendance_stage` | `"scan"` | Scanner state machine: `"scan"`, `"camera"`, `"result"` |
| `student_page` | `0` | Zero-based pagination index for `pages_/students.py` |
| `history_student_id` | `None` | Target student ID for `pages_/student_history.py` |
| `history_page` | `0` | Zero-based pagination index for `pages_/student_history.py` |

### Startup & Dispatch Flow (`app.main()`)
1. Injects `styles.css` (`_inject_styles()`) and seeds session defaults (`_init_session()`).
2. Calls `@st.cache_resource` `_bootstrap_database()` (`db.init_db()`). On failure, renders `.fatal-card` and calls `st.stop()`.
3. **Auth Gate:** If `not st.session_state.logged_in`, sets `page = "login"`, injects CSS hiding Streamlit's sidebar & collapse controls, renders `pages_.login.render()`, and returns.
4. **Route Normalization:** If authenticated while `page == "login"`, redirects to `"dashboard"`. Any unrecognized `page` value resets to `"dashboard"`.
5. Renders `components.sidebar.render()` and dispatches to the active page renderer in `pages_/`.

---

## 3. Data Architecture & SQLite Schema

### Schema (`db.py`)

- **`users`**:
  - `id INTEGER PRIMARY KEY AUTOINCREMENT`
  - `username TEXT NOT NULL UNIQUE`
  - `password_hash TEXT NOT NULL` (bcrypt, `BCRYPT_ROUNDS = 12`, max 72 UTF-8 bytes)
- **`students`**:
  - `id INTEGER PRIMARY KEY AUTOINCREMENT`
  - `student_code TEXT NOT NULL UNIQUE`
  - `name TEXT NOT NULL`
  - `photo BLOB` (compact JPEG, max 800px edge)
  - `face_encoding BLOB` (`.npy` serialized `float32` vector via `np.save(..., allow_pickle=False)`)
  - `created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP`
- **`attendance_logs`**:
  - `id INTEGER PRIMARY KEY AUTOINCREMENT`
  - `student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE`
  - `date TEXT NOT NULL` (`YYYY-MM-DD`)
  - `time TEXT NOT NULL` (`HH:MM:SS`, empty for `'excused'`)
  - `status TEXT NOT NULL DEFAULT 'present'` (`'present'`, `'late'`, or `'excused'`)
  - `note TEXT` (optional instructor reason note for excused absences; auto-migrated via `ALTER TABLE` on legacy DBs)
  - `UNIQUE (student_id, date)` (enforces idempotent once-per-day check-in)
- **`class_schedule`**:
  - `day_of_week INTEGER PRIMARY KEY` (`0`=Mon .. `4`=Fri)
  - `start_time TEXT NOT NULL` (`HH:MM`, 24-hour)
  - `late_after_minutes INTEGER NOT NULL DEFAULT 15` (check-ins strictly after `start_time + grace` are marked `'late'`)
- **Indexes:**
  - `idx_attendance_date` on `attendance_logs (date, time)`
  - `idx_attendance_student` on `attendance_logs (student_id)`
- **Connection Settings (`db._connect`):**
  - Fresh short-lived connection per operation (`timeout=15`, `row_factory = sqlite3.Row`) for Streamlit multi-thread safety.
  - `PRAGMA foreign_keys = ON`, `PRAGMA journal_mode = WAL`.
- **Admin Seeding (`db.init_db`):**
  - Seeds `ATTENDANCE_ADMIN_USERNAME` (default `"admin"`) with `ATTENDANCE_ADMIN_PASSWORD` (default `"admin123"`) only if that username is not yet present in `users`.

### Read-Write vs. Read-Only Boundary

- **`db.py` (Read-Write):** Owns directory creation (`mkdir(parents=True, exist_ok=True)`), schema creation, seeding, authentication, student CRUD, and attendance marking.
- **`attendance_db.py` (Strictly Read-Only):** Completely decoupled from `db.py` and `attendance_calc.py`. Verifies `path.is_file()` before opening, connects exclusively via `file:...?mode=ro` (`uri=True`) + `PRAGMA query_only = ON`, never creates directories/files, never falls back to writable mode, and degrades cleanly to `None` / `[]` / `([], [])` on missing DB, invalid IDs, or `sqlite3.Error`/`OSError`.
- **`attendance_calc.py` (Pure Logic):** Zero DB imports. Unconditionally excludes Saturdays and Sundays (`weekday() >= 5`) and malformed dates, deduplicates same-day logs keeping the earliest non-empty time, sorts newest-first, and guards against zero-division when computing attendance rate.

---

## 4. Computer Vision & Face Recognition Pipeline (`face_utils.py`)

### Dual-Backend Auto-Selection
1. **`face_recognition` / dlib** (preferred if installed; commented out in `requirements.txt`): `128-D` `float32` embeddings, `FACE_MATCH_TOLERANCE = 0.5`.
2. **OpenCV fallback** (default via `opencv-python-headless>=4.10,<5.0`): `1844-D` L2-normalized `float32` composite descriptor, `OPENCV_MATCH_TOLERANCE = 0.56` (overridable via `ATTENDANCE_OPENCV_TOLERANCE`).
   - *Pin rationale:* OpenCV 5 removed `CascadeClassifier` and `HOGDescriptor` from the Python API, so `<5.0` is required.

### Photo Sanitization & Deterministic Enrollment
- `_decode_rgb()` opens JPG/PNG/WEBP via Pillow, applies `ImageOps.exif_transpose`, composites `RGBA`/`LA` onto `#F8F6EE`, converts to RGB, and caps edge at `MAX_ENCODING_EDGE = 1800`.
- `prepare_photo()` downscales to `MAX_SAVED_PHOTO_EDGE = 800` and encodes JPEG (`quality=88, optimize=True`).
- `pages_/students.py` runs `compute_face_encoding(prepared_photo)` on new uploads so enrollment and subsequent **Edit -> Save** re-encodings operate on identical 800px JPEGs.

### Tuned OpenCV Fallback Pipeline (`1844-D`)
1. **Multi-Pass CLAHE Face Detection (`_detect_opencv_face`):**
   - **Pass 1 (Primary):** CLAHE (`clipLimit=2.0`, `tileGridSize=(8, 8)`) + `haarcascade_frontalface_default.xml` (`scaleFactor=1.08`, `minNeighbors=6`, `minSize=(64, 64)`).
   - **Pass 2 (Dim / Side-Lit Fallback):** Gamma lift (`gamma=0.65`) + stronger CLAHE (`clipLimit=3.5`, `tileGridSize=(6, 6)`) + `haarcascade_frontalface_default.xml` (`scaleFactor=1.06`, `minNeighbors=4`, `minSize=(56, 56)`).
   - **Pass 3 (Last Resort):** CLAHE (`clipLimit=3.5`, `tileGridSize=(6, 6)`) + `haarcascade_frontalface_alt2.xml` (`scaleFactor=1.06`, `minNeighbors=4`, `minSize=(56, 56)`).
   - **Multi-Face Filter:** If >1 box is detected, raises `multiple_faces` only when the runner-up area is `>= 30%` of the largest box (suppresses small background false positives).
2. **Tight Inner-Face Crop (`_crop_inner_face`):**
   - Crops `84%` width × `90%` height *inside* the Haar box to exclude background, hair, and collar shadows.
3. **ROI Normalization & Composite Descriptor (`_describe_opencv_patch`):**
   - Resizes to `64×64` (`INTER_AREA`), applies `GaussianBlur((3, 3), sigma=0.6)`, then local CLAHE (`clipLimit=2.5`, `tileGridSize=(8, 8)`).
   - Extracts and independently L2-normalizes three complementary features:
     - **Coarse HOG** (`324-D`, `block=32×32`, `stride=16×16`, `cell=16×16`, `9` bins) — weight `0.45`
     - **Medium HOG** (`576-D`, `block=16×16`, `stride=16×16`, `cell=8×8`, `9` bins) — weight `0.25`
     - **4×4 Spatial Uniform LBP** (`944-D`, 59 uniform-pattern bins per cell) — weight `0.30`
   - Concatenates (`324 + 576 + 944 = 1844-D`) and L2-normalizes to unit length (`norm = 1.0`).
4. **Scan-Time Multi-Probe Matching (`match_face`, `_opencv_probe_encodings`):**
   - Detects the face box once and extracts **10 probes**: 7 spatial/scale jitter crops (`(0,0,1.0)`, `±4%` x/y shifts, `0.94`/`1.06` scale) + 3 horizontally flipped crops (`(0,0,1.0)`, `±4%` x shifts) to handle webcam mirroring and Haar box jitter.
   - Takes the minimum L2 distance across probes for each enrolled student.
   - **Empty-Roster Precedence:** Always decodes and detects/encodes the capture *before* returning `None` for an empty roster, ensuring `"No Face Found"` wins over `"Add the student first..."`.
5. **Compatibility & Auto-Re-Encoding:**
   - `expected_encoding_size()` returns `128` (`face_recognition`) or `1844` (`opencv`).
   - `is_encoding_compatible()` rejects `None`, empty blobs, and legacy `1764-D` blobs so **Edit -> Save** in `pages_/students.py` automatically re-encodes from `existing["photo"]` without re-uploading.
   - `load_known_faces(cache_revision)` caches enrolled encodings via `@st.cache_resource(show_spinner=False)`; `invalidate_known_faces()` clears the cache and increments `st.session_state.students_revision`.

---

## 5. UI, Pages & Design System

### Design Tokens (`styles.css` `:root` & `.streamlit/config.toml`)

| Token | Value | Usage |
| --- | --- | --- |
| `--cream` | `#f8f6ee` | App canvas background |
| `--navy` | `#1b3a5c` | Primary ink, sidebar background, mascot ink |
| `--navy-button` | `#264c73` | Primary CTA buttons |
| `--card` | `#c5d1d8` | Stat, activity, student, and history cards |
| `--input` | `#b8cbdc` | Pill inputs and secondary surfaces |
| `--slate` | `#5b7690` | Secondary labels and metadata |
| `--tile` | `#243746` | Dark photo/avatar tiles |
| `--line` | `#aabcc7` | Subtle dividers and search underline |
| `--lens` | `#e4edf1` | Mascot lens highlight |
| `--error` | `#8e3b31` | Error alerts and destructive delete confirmation |
| `--font` | `"Public Sans", "Segoe UI", Arial, sans-serif` | Global typography (Google Font weights `300`–`800`) |
| `--sidebar-width` | `208px` (`196px` ≤1180px, `184px` ≤940px) | Fixed left navigation bar |
| `--card-radius` | `24px` | Standard card corner radius |

- **Responsive Breakpoints:** `1180px`, `940px` (stacks login columns, wraps history stats), `680px` (stacks attendance stage, 2-col student grid, 2-col history rows).
- **Accessibility:** `3px solid #7f9fbc` `:focus-visible` outlines, `:focus-within` rings on inputs, `.sr-only` labels for missing photos, and keyboard-focusable card History buttons (`opacity`/`pointer-events` reveal on `:hover`/`:focus-within`, always visible on `@media (hover: none)`).

### Pages & User Flows (`pages_/`)

1. **`login.py` (`"login"`):** Two-column layout with speech-bubble mascot (`pose="standing"`) and `st.form("login_form")`. Validates non-empty credentials against `db.authenticate_user()` and redirects to `"dashboard"` on success.
2. **`dashboard.py` (`"dashboard"`):** Header with `MM/DD/YY` + today's class start summary, `"Class Schedule"` button/dialog (CSV upload + Mon–Fri form), 3 stat cards (`Total Students`, `Present Today`, `Absent Today`), intervention alerts for students with 3+ consecutive unexcused absences, and multi-day `Activity` card (up to 12 recent check-ins with dates & status-aware text).
3. **`students.py` (`"students"`):** Header + `"Edit Attendance"` daily editor dialog (update any student's status across `Present` / `Late` / `Excused` / `Absent` + optional note for any Mon–Fri date via `db.set_attendance_status()`) + `"Add Student"` CTA, underline search (`student_search`), 3-column grid (`PER_PAGE = 6`) with clickable student names (`student_name_{id}`) opening `student_history` alongside per-card `History` / `Edit` / `Delete` actions.
4. **`attendance.py` (`"attendance"`):** Mascot (`pose="walking"`) + 3-stage scanner panel (`"scan"` -> `"camera"` -> `"result"`): displays `{name} / Present | Late | Already Present | Already Marked Late / {time}` + `Recognition accuracy: <N>%`, blocks auto-save on ambiguous look-alike matches (`"Close Match — Retry Scan"`), and offers `"Retry Scan"` (re-opening camera immediately) or `"Scan Next"`.
5. **`student_history.py` (`"student_history"`):** Strictly read-only view with persistent `Back to Students` button, student identity banner, consecutive-absence intervention banner (3–4 warning, 5+ high), 4 summary stat cards (`Class Days`, `Days Present`, `Days Absent`, `Attendance Rate`), and 10-row paginated weekday log (`HIST_PER_PAGE = 10`) with `Present`, `Late`, `Excused` (+ reason note), and `Absent` pills.

---

## 6. Configuration & Environment Variables

| Variable | Default | Effect |
| --- | --- | --- |
| `ATTENDANCE_DB_PATH` | `<repo>/data/attendance.db` | Overrides SQLite database file path (read at import in `db.py`, dynamically per call in `attendance_db.py`) |
| `ATTENDANCE_ADMIN_USERNAME` | `"admin"` | Initial seeded admin username in `db.init_db()` |
| `ATTENDANCE_ADMIN_PASSWORD` | `"admin123"` | Initial seeded admin password (bcrypt-hashed on first launch) |
| `ATTENDANCE_OPENCV_TOLERANCE` | `0.56` | Runtime override for OpenCV L2 match tolerance (positive float) |
| `ATTENDANCE_AMBIGUITY_MARGIN` | `0.05` | Minimum best-vs-runner-up distance gap before flagging a look-alike match for `"Retry Scan"` |
| `ATTENDANCE_DEBUG_SCANS` | unset (`"0"`) | Set to `"1"` to print `Scan distances:` with `flush=True` during matching |

**`.streamlit/config.toml`:** Sets light cream/navy theme, `toolbarMode = "minimal"`, `showSidebarNavigation = false`, `showErrorDetails = false`, `gatherUsageStats = false`, and `headless = true`.

---

## 7. Testing & Verification Architecture (`tests/`)

Run the entire suite with `.venv\Scripts\python.exe -m unittest discover -s tests -v` (**35 tests** across **6 `TestCase` classes**):

- **`tests/test_student_history.py` (26 tests):**
  - `TestAttendanceDb` (11): `?mode=ro` URI, `PRAGMA query_only = ON`, missing DB/tables, invalid IDs, single-connection snapshot, no writable fallback.
  - `TestAttendanceCalc` (4): module isolation, no `exclude_weekends` parameter, weekend exclusion, newest-first sort, same-day deduplication, zero-division guard.
  - `TestUiRoutingCardsAndCss` (10): `app.main()` routing, sidebar highlight, card History button, C-extension reload regression, pagination/clamping (25 weekdays), HTML escaping, `styles.css` selector & a11y rules.
  - `TestHistoryRenderIsolation` (1): verifies exact read-only call order and asserts `db.init_db` / `db._connect` are never called.
- **`tests/test_face_utils.py` (9 tests):**
  - `TestOpenCVDescriptorAndCompatibility` (5): `1844-D` shape/dtype/unit norm, lighting resilience, inner-crop bounds, legacy `1764-D` & `128-D` compatibility, `ATTENDANCE_OPENCV_TOLERANCE` env parsing.
  - `TestMultiProbeMatching` (4): horizontal-flip probe match, `backend_mismatch` on legacy `1764-D` roster, empty-roster `no_face` precedence, empty-roster `None` return when face detected.
- **Stubbing Strategy:** `_stubbed_ui_modules()` preloads `numpy`, `PIL`, and `cv2` before `patch.dict(sys.modules, {"streamlit": st_stub, "bcrypt": bcrypt_stub})` so C extensions are never evicted between test scopes.

---

## 8. Operational Constraints & Known Gotchas

- **Webcam Origin Requirement:** Browsers block `st.camera_input` on non-localhost plain HTTP URLs; always test camera capture at `http://localhost:8501` (or behind HTTPS).
- **Re-Saving Photos After Descriptor/Backend Changes:** Switching between `opencv` (`1844-D`) and `face_recognition` (`128-D`), or upgrading legacy `1764-D` OpenCV rows, requires opening **Students -> Edit -> Save** (auto-re-encodes from stored photo without re-uploading).
- **OpenCV Version Pin:** Keep `opencv-python-headless<5.0` in `requirements.txt`.
- **Password Length:** `bcrypt` enforces a 72 UTF-8 byte ceiling (`db.py`).
- **Scope Disclaimer:** The OpenCV fallback (`1844-D` HOG+LBP) is calibrated for classroom demo convenience, not security-critical biometric authentication.
