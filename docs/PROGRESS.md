# Roll Call — Project Progress & Work Tracker (`docs/PROGRESS.md`)

> **Snapshot (`2026-12-09`)**  
> **Active Integration Branch:** `feat/updates`  
> **Test Suite:** `49/49` passing (`tests/test_student_history.py` 26 + `tests/test_face_utils.py` 12 + `tests/test_phase1_ux.py` 3 + `tests/test_schedule_and_late.py` 3 + `tests/test_monitoring_and_excused.py` 5)  
> **Default Recognition Backend:** OpenCV fallback (`1844-D` HOG+LBP, `OPENCV_MATCH_TOLERANCE = 0.56`)

---

## 1. Live Status Board

### Done
| Workstream | Branch / Commit | Summary | Verification |
| --- | --- | --- | --- |
| Core Roll Call MVP | `main` (`fd7461e`) | Auth, dashboard, student CRUD, SQLite persistence, camera scanner, cream-and-navy UI | Baseline |
| Student Attendance History | `feat/student-attendance-history` (`7cff9fd`) | Read-only `attendance_db.py`, pure weekday `attendance_calc.py`, `student_history.py`, card History buttons | `26/26` unit tests |
| OpenCV Face Matching Diagnostics & Tuning | `test/opencv-face-tuning` (`ba2db77`) -> merged into `feat/updates` (`634d8b8`) | 3-pass CLAHE + gamma + `alt2` Haar detection, tight inner crop, `1844-D` Coarse+Medium HOG + Spatial Uniform LBP, 10-probe jitter+flip matching, `0.56` tolerance + env override, auto-re-encode on Edit->Save | `35/35` unit tests + **4/4** live webcam lighting scans |
| Project Documentation & Agent Setup | `feat/updates` | Added root `AGENTS.md`, full-system `docs/PROJECT.md`, and combined `docs/PROGRESS.md` | `35/35` unit tests; committed on `feat/updates` |
| Phase 1 — History & Activity UX | `feat/history-and-activity-ux` -> merged into `feat/updates` | Clickable student names opening attendance history (`student_name_{id}`) + multi-day Recent Activity on Dashboard | `38/38` unit tests + manual UI check |
| Phase 2 — Scan Accuracy % & Look-Alike Retry | `feat/scan-accuracy-and-retry` -> merged into `feat/updates` | `distance_to_confidence()`, runner-up `AMBIGUITY_MARGIN = 0.05`, pre-save ambiguity block + `"Retry Scan"` flow | `41/41` unit tests + manual webcam check |
| Phase 3 — Class Schedule & Auto Late Detection | `feat/schedule-and-late` -> merged into `feat/updates` | `class_schedule` table, CSV/manual dialog on Dashboard, `db.mark_attendance()` (>15m auto-late), `'late'` propagation | `44/44` unit tests + schedule dialog verified (live late scan deferred) |
| Phase 4 + 5 — Student Monitoring, Manual Attendance & Excused Notes | `feat/monitoring-and-excused` -> merged into `feat/updates` | `attendance_logs.note` migration, `db.set_attendance_status()` & `db.mark_excused()`, `db.students_needing_intervention()`, pure `consecutive_absence_streak()` & `intervention_suggestion()`, `"Edit Attendance"` daily editor dialog on Students (aligned with `"Add Student"`), intervention alerts on Dashboard & Student History | `49/49` unit tests + manual UI check |

### In Progress
None — all 5 roadmap phases merged into `feat/updates`.

### Backlog / Next Up
- [ ] **Streamline Attendance Camera Workflow (Flagged UX):** Reduce repeated clicks before reaching the camera on Attendance (e.g., auto-open camera or jump straight to camera on `"Scan Next"` like `"Retry Scan"`).
- [ ] **Live Impostor Separation Check:** Scan a second person (or photo of a different person) against enrolled student `Samiel` with `ATTENDANCE_DEBUG_SCANS=1` to confirm the real-world impostor distance floor vs. `OPENCV_MATCH_TOLERANCE = 0.56`.
- [ ] **Sync `README.md`:** Update `README.md` (currently mentions legacy `0.5` shared threshold and plain HOG) to document the tuned `1844-D` OpenCV pipeline, `0.56` tolerance, `ATTENDANCE_OPENCV_TOLERANCE`, and `ATTENDANCE_DEBUG_SCANS`.
- [ ] **Repo Hygiene (`.gitignore`):** Add `.codegraph/` to `.gitignore` so local CodeGraph index files don't clutter `git status`.
- [ ] **Remote Backup (`git push`):** Push `test/opencv-face-tuning` and `feat/updates` to `origin` once ready.
- [ ] **Future Features:** Plan and branch additional features off `feat/updates` as needed before compiling a release PR.

---

## 2. Branch Topology

| Branch | Head | Purpose | Status |
| --- | --- | --- | --- |
| `main` | `fd7461e` | Initial baseline (`origin/main`) | Protected — do not touch without approval |
| `feat/student-attendance-history` | `7cff9fd` | Student attendance history feature (`origin/feat/student-attendance-history`) | Untouched upstream base |
| `test/opencv-face-tuning` | `ba2db77` | OpenCV face pipeline tuning & unit tests | Local only; merged into `feat/updates` |
| `feat/updates` | `634d8b8` | Active integration branch compiling upcoming updates | **Current HEAD** (local only) |

---

## 3. Key Architectural & Engineering Decisions

| Date | Decision | Rationale |
| --- | --- | --- |
| `2026-12-08` | **Separate read-only `attendance_db.py` + pure `attendance_calc.py`** | Keeps history queries strictly read-only (`?mode=ro`, `PRAGMA query_only = ON`) and weekend-excluding math completely isolated from `db.py` writes. |
| `2026-12-08` | **Upgrade OpenCV descriptor from `1764-D` HOG to `1844-D` HOG+LBP with CLAHE & multi-probe matching** | Fixed side-light Haar detection failure, cut directional-lighting and horizontal-flip distances sharply, and ensured `1844 != 1764` and `1844 != 128` for automatic legacy-blob detection. |
| `2026-12-08` | **Backend-specific `OPENCV_MATCH_TOLERANCE = 0.56` (keeping dlib `FACE_MATCH_TOLERANCE = 0.5`)** | Gives `>= 0.092` genuine headroom across all 4 tested lighting conditions (`0.406`–`0.468`) while staying below the `~0.58+` non-match floor; runtime-overridable via `ATTENDANCE_OPENCV_TOLERANCE`. |
| `2026-12-08` | **Encode `prepared_photo` (800px) on upload + `is_encoding_compatible()` on Edit->Save** | Eliminates the `0.29` resolution mismatch between 1800px upload and 800px stored JPEG, and upgrades legacy `1764-D` encodings without requiring photo re-upload. |
| `2026-12-08` | **Git workflow: branch-per-task off `feat/updates`, Conventional Commits, explicit push/main gate** | Keeps `main` and `feat/student-attendance-history` safe while allowing multiple features to compile cleanly onto `feat/updates`. |
| `2026-12-08` | **Doc layout: root `AGENTS.md` + `docs/PROJECT.md` + `docs/PROGRESS.md`** | Keeps root uncluttered while ensuring agents immediately find operating rules, system spec, and live progress. |

---

## 4. OpenCV Calibration Metrics & Known Issues

### Live Webcam Lighting Benchmark (`Samiel`, `data/attendance.db`)

| Lighting Condition | Baseline (`1764-D` HOG, tol `0.50`/`0.60`) | Tuned (`1844-D` HOG+LBP + CLAHE + 10 probes, tol `0.56`) | Result |
| --- | ---: | ---: | --- |
| 1. Normal (dark bg, lit face) | `0.413` | `0.441` | Match (margin `0.119`) |
| 2. Light from below | `0.472` | `0.468` | Match (margin `0.092`) |
| 3. Light from side | **Not detected** | **`0.450`** | Detection fixed + match |
| 4. Light from above | **`0.524`** (failed `0.50`) | **`0.406`** | **`-0.118` improvement** |

### Known Issues / Open Items
- **Impostor Distance Confirmation:** Synthetic non-matching patterns measured `0.5866`–`0.6100`; real-world impostor distance with a second live face has not yet been recorded.
- **Untracked `.codegraph/`:** Local CodeGraph index currently shows as untracked in `git status` until added to `.gitignore`.
- **`README.md` Drift:** Still describes the pre-tuning `0.5` shared threshold and plain HOG descriptor.

### Diagnostic Lessons Learned
- **Unbuffered logs:** Use `.venv\Scripts\python.exe -u -m streamlit run app.py --server.port 8501 --server.headless true` with `ATTENDANCE_DEBUG_SCANS=1` when capturing live `Scan distances:` (piping `streamlit.exe` without `-u` buffers `stdout`).
- **SQLite encoding inspection:** `students.face_encoding` stores `.npy` float32 arrays (`allow_pickle=False`) — always deserialize via `face_utils.deserialize_encoding()`, never `pickle.loads`. Schema names: `students.student_code` and `attendance_logs`.
- **Descriptor upgrades:** After changing OpenCV descriptor dimensions (`1764` -> `1844`), trigger **Students -> Edit -> Save** to auto-re-encode from `existing["photo"]` via `face_utils.is_encoding_compatible()`.

---

## 5. Session Changelog

### `2026-12-08` — Project Setup Docs & OpenCV Face Tuning
- **Phase 4+5 Monitoring, Manual Attendance & Excused Notes (`feat/monitoring-and-excused` -> `feat/updates`):** Added `attendance_logs.note` auto-migration, `db.set_attendance_status()` (with `db.mark_excused()` wrapper), `db.students_needing_intervention()`, read-only `note` fallback in `attendance_db.py`, pure `consecutive_absence_streak()` + `intervention_suggestion()` (3–4 warning, 5+ high) in `attendance_calc.py`, `"Edit Attendance"` daily editor dialog on Students (aligned pill styling with `"Add Student"`), intervention banners on Dashboard & Student History (strictly read-only), `.status-pill--excused` + `.history-note`, unit tests in `tests/test_monitoring_and_excused.py` (`49/49` passing), and synced `docs/PROJECT.md`.
- **Phase 3 Schedule & Auto-Late (`feat/schedule-and-late` -> `feat/updates`):** Added `class_schedule` table, CSV importer + Mon–Fri dialog on Dashboard, strict `> grace` (`15` min default) automatic `'late'` detection in `db.mark_attendance()`, `'late'` status propagation across `dashboard_metrics`, `list_students_with_status`, `attendance_calc`, `history_table_card`, `pages_/attendance.py`, and `.status-pill--late`, plus unit tests in `tests/test_schedule_and_late.py` (`44/44` passing).
- **Phase 2 Scan Accuracy & Retry (`feat/scan-accuracy-and-retry` -> `feat/updates`):** Added `distance_to_confidence()`, `AMBIGUITY_MARGIN = 0.05` (`ATTENDANCE_AMBIGUITY_MARGIN`), and runner-up ambiguity detection in `face_utils.py`; surfaced `Recognition accuracy: <N>%`, blocked auto-save on ambiguous look-alike matches, and relabeled retry button to `"Retry Scan"` (opening camera immediately) in `pages_/attendance.py`; added unit tests in `tests/test_face_utils.py` (`41/41` passing). Flagged streamlined camera workflow in Backlog.
- **Phase 1 UX (`feat/history-and-activity-ux` -> `feat/updates`):** Made student names clickable on student cards (`student_name_{id}` -> `_open_student_history`, preserving `history_student_{id}` CSS/a11y contract), expanded `db.recent_activity()` and `cards.activity_card()` to display multi-day check-ins with dates and status-aware copy, and added 3 unit tests in `tests/test_phase1_ux.py` (`38/38` passing).
- **`/learn` pass (`feat/updates`):** Persisted `flash`/`flash_lite` read-only subagent delegation in global `~/.gemini/GEMINI.md` and logged OpenCV diagnostic lessons learned in `docs/PROGRESS.md`.
- **Docs (`feat/updates`):** Audited entire backend, UI/CSS, and test suite; created `AGENTS.md`, `docs/PROJECT.md`, and `docs/PROGRESS.md`.
- **Merge (`634d8b8` on `feat/updates`):** Created `feat/updates` from `feat/student-attendance-history` and merged `test/opencv-face-tuning` (`--no-ff`).
- **OpenCV Tuning (`ba2db77` on `test/opencv-face-tuning`):**
  - Replaced global `equalizeHist` + `+16%` outer margin + single rigid `1764-D` HOG with 3-pass CLAHE/gamma/`alt2` detection, `84% × 90%` inner-face crop, `1844-D` Coarse+Medium HOG + Spatial Uniform LBP, and 10-probe jitter+hflip matching (`match_face`).
  - Wired `match_face` into `pages_/attendance.py` and `prepared_photo` encoding + `is_encoding_compatible` auto-re-encoding into `pages_/students.py`.
  - Added 9 unit tests in `tests/test_face_utils.py` (`35/35` passing) and verified 4/4 live webcam lighting scans after re-saving `Samiel`.

### Earlier Milestones
- **`7cff9fd` (`feat/student-attendance-history`):** Added read-only student attendance history view (`attendance_db.py`, `attendance_calc.py`, `pages_/student_history.py`, card History buttons, and 26 unit tests in `tests/test_student_history.py`).
- **`fd7461e` (`main`):** Initial Roll Call MVP commit.
