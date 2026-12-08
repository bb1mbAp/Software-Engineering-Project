"""Face enrolment and matching helpers.

``face_recognition`` is used when it is available.  Because dlib (and therefore
``face_recognition``) is awkward to install on some machines, the module also
ships with a dependency-light OpenCV fallback.  The fallback is intentionally
simple: a Haar face detector plus a HOG descriptor.  It is suitable for a
classroom demo, not for security-critical identification.
"""

from __future__ import annotations

import io
import os
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import numpy as np
import streamlit as st
from PIL import Image, ImageOps, UnidentifiedImageError

import db

try:  # pragma: no cover - availability depends on the host machine
    import face_recognition as _face_recognition
except Exception:  # ImportError, dlib load failures, unsupported Python, ...
    _face_recognition = None

try:  # pragma: no cover - availability depends on the host machine
    import cv2 as _cv2
except Exception:
    _cv2 = None


FACE_MATCH_TOLERANCE = 0.5
OPENCV_MATCH_TOLERANCE = 0.56
OPENCV_TOLERANCE_ENV_VAR = "ATTENDANCE_OPENCV_TOLERANCE"
AMBIGUITY_MARGIN = 0.05
AMBIGUITY_MARGIN_ENV_VAR = "ATTENDANCE_AMBIGUITY_MARGIN"
FACE_RECOGNITION_ENCODING_SIZE = 128
OPENCV_ENCODING_SIZE = 1844
FACE_RECOGNITION_AVAILABLE = _face_recognition is not None
OPENCV_AVAILABLE = _cv2 is not None
MAX_ENCODING_EDGE = 1800
MAX_SAVED_PHOTO_EDGE = 800
_OPENCV_PROBE_OFFSETS: tuple[tuple[float, float, float], ...] = (
    (0.0, 0.0, 1.0),
    (-0.04, 0.0, 1.0),
    (0.04, 0.0, 1.0),
    (0.0, -0.04, 1.0),
    (0.0, 0.04, 1.0),
    (0.0, 0.0, 0.94),
    (0.0, 0.0, 1.06),
)
_OPENCV_FLIP_OFFSETS: tuple[tuple[float, float, float], ...] = (
    (0.0, 0.0, 1.0),
    (-0.04, 0.0, 1.0),
    (0.04, 0.0, 1.0),
)


class FaceProcessingError(Exception):
    """A user-safe face processing error with an on-brand message."""

    def __init__(self, message: str, code: str = "face_error") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


@dataclass(frozen=True)
class FaceMatch:
    """The closest enrolled student for a captured face."""

    student_id: int
    name: str
    distance: float
    confidence: int = 0
    ambiguous: bool = False
    runner_up_name: str | None = None
    runner_up_distance: float | None = None


def recognition_backend() -> str | None:
    """Return the active recognition backend identifier."""
    if FACE_RECOGNITION_AVAILABLE:
        return "face_recognition"
    if OPENCV_AVAILABLE:
        return "opencv"
    return None


def backend_label() -> str:
    """Human-friendly backend name for inline helper text."""
    labels = {
        "face_recognition": "face_recognition",
        "opencv": "OpenCV fallback",
        None: "unavailable",
    }
    return labels[recognition_backend()]


def opencv_match_tolerance() -> float:
    """Return the OpenCV match threshold, honouring an optional env override."""
    raw = os.getenv(OPENCV_TOLERANCE_ENV_VAR, "").strip()
    if raw:
        try:
            value = float(raw)
        except ValueError:
            return OPENCV_MATCH_TOLERANCE
        if value > 0:
            return value
    return OPENCV_MATCH_TOLERANCE


def ambiguity_margin() -> float:
    """Return the minimum best-vs-runner-up distance gap to treat a match as clear."""
    raw = os.getenv(AMBIGUITY_MARGIN_ENV_VAR, "").strip()
    if raw:
        try:
            value = float(raw)
        except ValueError:
            return AMBIGUITY_MARGIN
        if value >= 0:
            return value
    return AMBIGUITY_MARGIN


def distance_to_confidence(
    distance: float, backend: str | None = None
) -> int:
    """Convert an L2 embedding distance into a clamped 0-100 match confidence %."""
    active = recognition_backend() if backend is None else backend
    if active == "opencv":
        # Unit-normalised vectors: cosine similarity = 1 - d^2 / 2.
        score = 1.0 - (float(distance) * float(distance)) / 2.0
    else:
        score = 1.0 - float(distance)
    return int(round(max(0.0, min(1.0, score)) * 100))


def active_match_tolerance(backend: str | None = None) -> float:
    """Return the default L2 distance tolerance for the active backend."""
    active = recognition_backend() if backend is None else backend
    if active == "opencv":
        return opencv_match_tolerance()
    return FACE_MATCH_TOLERANCE


def expected_encoding_size(backend: str | None = None) -> int | None:
    """Return the expected 1-D vector length for ``backend``."""
    active = recognition_backend() if backend is None else backend
    if active == "face_recognition":
        return FACE_RECOGNITION_ENCODING_SIZE
    if active == "opencv":
        return OPENCV_ENCODING_SIZE
    return None


def is_encoding_compatible(
    blob: bytes | None, backend: str | None = None
) -> bool:
    """Return True when ``blob`` decodes to an embedding for the active backend."""
    encoding = deserialize_encoding(blob)
    if encoding is None or encoding.size == 0:
        return False
    expected = expected_encoding_size(backend)
    if expected is None:
        return True
    return int(encoding.size) == expected


def _decode_rgb(image_bytes: bytes) -> np.ndarray:
    """Open common image formats and return a sanitised RGB array."""
    if not image_bytes:
        raise FaceProcessingError(
            "We didn't receive an image. Please try again.", "no_image"
        )
    try:
        with Image.open(io.BytesIO(image_bytes)) as image:
            image = ImageOps.exif_transpose(image)
            if image.mode in {"RGBA", "LA"}:
                background = Image.new("RGB", image.size, (248, 246, 238))
                alpha = image.getchannel("A")
                background.paste(image.convert("RGB"), mask=alpha)
                image = background
            elif image.mode != "RGB":
                image = image.convert("RGB")

            if max(image.size) > MAX_ENCODING_EDGE:
                image.thumbnail((MAX_ENCODING_EDGE, MAX_ENCODING_EDGE))
            return np.asarray(image, dtype=np.uint8).copy()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise FaceProcessingError(
            "That image couldn't be opened. Please use a clear JPG or PNG photo.",
            "bad_image",
        ) from exc


def prepare_photo(image_bytes: bytes) -> tuple[np.ndarray, bytes]:
    """Return an RGB array and a compact JPEG suitable for the database."""
    rgb = _decode_rgb(image_bytes)
    try:
        image = Image.fromarray(rgb)
        image.thumbnail((MAX_SAVED_PHOTO_EDGE, MAX_SAVED_PHOTO_EDGE))
        output = io.BytesIO()
        image.save(output, format="JPEG", quality=88, optimize=True)
        return rgb, output.getvalue()
    except (OSError, ValueError) as exc:
        raise FaceProcessingError(
            "We couldn't prepare that photo. Please try another image.",
            "bad_image",
        ) from exc


def _face_recognition_encoding(rgb: np.ndarray) -> np.ndarray:
    """Extract a 128-D dlib embedding, rejecting zero or multiple faces."""
    assert _face_recognition is not None
    try:
        locations = _face_recognition.face_locations(
            rgb, number_of_times_to_upsample=1, model="hog"
        )
    except Exception as exc:
        raise FaceProcessingError(
            "Face detection couldn't start. Check the face_recognition/dlib installation.",
            "backend_error",
        ) from exc

    if not locations:
        raise FaceProcessingError(
            "We couldn't spot a face. Face the camera in even light and try again.",
            "no_face",
        )
    if len(locations) > 1:
        raise FaceProcessingError(
            "More than one face is in frame. Please scan one student at a time.",
            "multiple_faces",
        )

    try:
        encodings = _face_recognition.face_encodings(
            rgb, known_face_locations=locations, num_jitters=1, model="small"
        )
    except Exception as exc:
        raise FaceProcessingError(
            "We found a face but couldn't read it. Please try a clearer photo.",
            "encoding_failed",
        ) from exc

    if not encodings:
        raise FaceProcessingError(
            "We found a face but couldn't read it. Please try a clearer photo.",
            "encoding_failed",
        )
    return np.asarray(encodings[0], dtype=np.float32)


@lru_cache(maxsize=4)
def _haar_cascade(
    filename: str = "haarcascade_frontalface_default.xml",
) -> Any:
    if _cv2 is None:
        return None
    path = _cv2.data.haarcascades + filename
    cascade = _cv2.CascadeClassifier(path)
    return None if cascade.empty() else cascade


@lru_cache(maxsize=1)
def _uniform_lbp_lut() -> np.ndarray:
    """Map each 8-bit LBP code to one of 59 uniform-pattern bins."""
    lut = np.full(256, 58, dtype=np.uint8)
    bin_index = 0
    for code in range(256):
        bits = [(code >> shift) & 1 for shift in range(8)]
        transitions = sum(bits[i] != bits[(i + 1) % 8] for i in range(8))
        if transitions <= 2:
            lut[code] = bin_index
            bin_index += 1
    return lut


@lru_cache(maxsize=1)
def _gamma_lift_lut() -> np.ndarray:
    """Precomputed gamma=0.65 table to lift shadows on dim/side-lit frames."""
    return np.array(
        [min(255, int(((value / 255.0) ** 0.65) * 255)) for value in range(256)],
        dtype=np.uint8,
    )


def _spatial_uniform_lbp(face_64: np.ndarray) -> np.ndarray:
    """Compute an L2-normalised 4x4 spatial grid of 59-bin uniform LBP histograms."""
    center = face_64[1:-1, 1:-1]
    code = (
        ((face_64[0:-2, 0:-2] >= center).astype(np.uint8) << 7)
        | ((face_64[0:-2, 1:-1] >= center).astype(np.uint8) << 6)
        | ((face_64[0:-2, 2:] >= center).astype(np.uint8) << 5)
        | ((face_64[1:-1, 2:] >= center).astype(np.uint8) << 4)
        | ((face_64[2:, 2:] >= center).astype(np.uint8) << 3)
        | ((face_64[2:, 1:-1] >= center).astype(np.uint8) << 2)
        | ((face_64[2:, 0:-2] >= center).astype(np.uint8) << 1)
        | ((face_64[1:-1, 0:-2] >= center).astype(np.uint8) << 0)
    )
    mapped = _uniform_lbp_lut()[code]
    ys = np.linspace(0, mapped.shape[0], 5, dtype=int)
    xs = np.linspace(0, mapped.shape[1], 5, dtype=int)
    cells: list[np.ndarray] = []
    for row in range(4):
        for col in range(4):
            patch = mapped[ys[row] : ys[row + 1], xs[col] : xs[col + 1]]
            hist = np.bincount(patch.ravel(), minlength=59).astype(np.float32)
            hist /= float(np.linalg.norm(hist)) + 1e-6
            cells.append(hist)
    descriptor = np.concatenate(cells)
    return descriptor / (float(np.linalg.norm(descriptor)) + 1e-8)


def _detect_opencv_face(gray: np.ndarray) -> tuple[int, int, int, int]:
    """Detect a single face with CLAHE + multi-pass Haar fallbacks."""
    if _cv2 is None:
        raise FaceProcessingError(
            "Face recognition isn't available. Install face_recognition or OpenCV.",
            "backend_unavailable",
        )
    primary = _haar_cascade("haarcascade_frontalface_default.xml")
    if primary is None:
        raise FaceProcessingError(
            "The OpenCV face model couldn't load. Reinstall opencv-python-headless.",
            "backend_error",
        )

    try:
        clahe_primary = _cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        faces = primary.detectMultiScale(
            clahe_primary.apply(gray),
            scaleFactor=1.08,
            minNeighbors=6,
            minSize=(64, 64),
        )
        if len(faces) == 0:
            clahe_strong = _cv2.createCLAHE(clipLimit=3.5, tileGridSize=(6, 6))
            lifted = _cv2.LUT(gray, _gamma_lift_lut())
            faces = primary.detectMultiScale(
                clahe_strong.apply(lifted),
                scaleFactor=1.06,
                minNeighbors=4,
                minSize=(56, 56),
            )
        if len(faces) == 0:
            alt_cascade = _haar_cascade("haarcascade_frontalface_alt2.xml")
            if alt_cascade is not None:
                clahe_strong = _cv2.createCLAHE(
                    clipLimit=3.5, tileGridSize=(6, 6)
                )
                faces = alt_cascade.detectMultiScale(
                    clahe_strong.apply(gray),
                    scaleFactor=1.06,
                    minNeighbors=4,
                    minSize=(56, 56),
                )
    except Exception as exc:
        raise FaceProcessingError(
            "Face detection couldn't start. Please try again.", "backend_error"
        ) from exc

    if len(faces) == 0:
        raise FaceProcessingError(
            "We couldn't spot a face. Face the camera in even light and try again.",
            "no_face",
        )
    if len(faces) > 1:
        # Haar occasionally reports a small false positive in a portrait (a
        # hand, a pattern on clothing, a face in a poster).  Only treat the
        # capture as a group photo when the runner-up face is large enough to
        # be a real person standing beside the student.
        ranked = sorted(
            faces, key=lambda box: int(box[2]) * int(box[3]), reverse=True
        )
        largest_area = int(ranked[0][2]) * int(ranked[0][3])
        second_area = int(ranked[1][2]) * int(ranked[1][3])
        if second_area >= largest_area * 0.3:
            raise FaceProcessingError(
                "More than one face is in frame. Please scan one student at a time.",
                "multiple_faces",
            )
        faces = [ranked[0]]

    x, y, width, height = (int(value) for value in faces[0])
    return x, y, width, height


def _crop_inner_face(
    gray: np.ndarray,
    box: tuple[int, int, int, int],
    *,
    dx: float = 0.0,
    dy: float = 0.0,
    scale: float = 1.0,
) -> np.ndarray:
    """Crop tightly inside the Haar face box to exclude hair and background."""
    x, y, width, height = box
    center_x = x + width * 0.5 + dx * width
    center_y = y + height * 0.5 + dy * height
    crop_w = max(8.0, width * 0.84 * scale)
    crop_h = max(8.0, height * 0.90 * scale)
    x0 = max(0, int(round(center_x - crop_w * 0.5)))
    y0 = max(0, int(round(center_y - crop_h * 0.5)))
    x1 = min(gray.shape[1], int(round(center_x + crop_w * 0.5)))
    y1 = min(gray.shape[0], int(round(center_y + crop_h * 0.5)))
    if x1 <= x0 or y1 <= y0:
        return gray[y : y + height, x : x + width]
    return gray[y0:y1, x0:x1]


def _describe_opencv_patch(patch: np.ndarray) -> np.ndarray:
    """Build a lighting-resilient 1844-D HOG + spatial uniform LBP descriptor."""
    assert _cv2 is not None
    resized = _cv2.resize(patch, (64, 64), interpolation=_cv2.INTER_AREA)
    smoothed = _cv2.GaussianBlur(resized, (3, 3), 0.6)
    clahe = _cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8))
    face = clahe.apply(smoothed)

    hog_coarse = _cv2.HOGDescriptor((64, 64), (32, 32), (16, 16), (16, 16), 9)
    hog_medium = _cv2.HOGDescriptor((64, 64), (16, 16), (16, 16), (8, 8), 9)
    coarse = np.asarray(hog_coarse.compute(face), dtype=np.float32).reshape(-1)
    medium = np.asarray(hog_medium.compute(face), dtype=np.float32).reshape(-1)

    coarse_norm = float(np.linalg.norm(coarse))
    medium_norm = float(np.linalg.norm(medium))
    if coarse_norm < 1e-8 or medium_norm < 1e-8:
        raise FaceProcessingError(
            "That face wasn't clear enough. Please try another photo.",
            "encoding_failed",
        )
    coarse = coarse / coarse_norm
    medium = medium / medium_norm
    lbp = _spatial_uniform_lbp(face)

    combined = np.concatenate(
        [0.45 * coarse, 0.25 * medium, 0.30 * lbp]
    ).astype(np.float32)
    norm = float(np.linalg.norm(combined))
    if norm < 1e-8:
        raise FaceProcessingError(
            "That face wasn't clear enough. Please try another photo.",
            "encoding_failed",
        )
    return combined / norm


def _opencv_encoding(rgb: np.ndarray) -> np.ndarray:
    """Create a normalised composite descriptor from one detected face."""
    if _cv2 is None:
        raise FaceProcessingError(
            "Face recognition isn't available. Install face_recognition or OpenCV.",
            "backend_unavailable",
        )
    gray = _cv2.cvtColor(rgb, _cv2.COLOR_RGB2GRAY)
    box = _detect_opencv_face(gray)
    return _describe_opencv_patch(_crop_inner_face(gray, box))


def _opencv_probe_encodings(rgb: np.ndarray) -> list[np.ndarray]:
    """Extract multi-probe jitter + horizontal-flip descriptors for scanning."""
    if _cv2 is None:
        raise FaceProcessingError(
            "Face recognition isn't available. Install face_recognition or OpenCV.",
            "backend_unavailable",
        )
    gray = _cv2.cvtColor(rgb, _cv2.COLOR_RGB2GRAY)
    box = _detect_opencv_face(gray)
    probes = [
        _describe_opencv_patch(_crop_inner_face(gray, box, dx=dx, dy=dy, scale=scale))
        for dx, dy, scale in _OPENCV_PROBE_OFFSETS
    ]
    for dx, dy, scale in _OPENCV_FLIP_OFFSETS:
        patch = _crop_inner_face(gray, box, dx=dx, dy=dy, scale=scale)
        probes.append(_describe_opencv_patch(_cv2.flip(patch, 1)))
    return probes


def compute_face_encoding(image_bytes: bytes) -> np.ndarray:
    """Detect exactly one face and return its embedding.

    Raises :class:`FaceProcessingError` with a friendly explanation for the
    common cases: no face, multiple faces, an unreadable image, or no backend.
    """
    rgb = _decode_rgb(image_bytes)
    backend = recognition_backend()
    if backend == "face_recognition":
        return _face_recognition_encoding(rgb)
    if backend == "opencv":
        return _opencv_encoding(rgb)
    raise FaceProcessingError(
        "Face recognition isn't available. Install face_recognition or OpenCV, then restart the app.",
        "backend_unavailable",
    )


def serialize_encoding(encoding: np.ndarray) -> bytes:
    """Serialise a numpy embedding for the BLOB column."""
    buffer = io.BytesIO()
    np.save(buffer, np.asarray(encoding, dtype=np.float32), allow_pickle=False)
    return buffer.getvalue()


def deserialize_encoding(blob: bytes | None) -> np.ndarray | None:
    """Restore an embedding, tolerating legacy raw-array blobs."""
    if not blob:
        return None
    try:
        return np.asarray(
            np.load(io.BytesIO(blob), allow_pickle=False), dtype=np.float32
        ).reshape(-1)
    except (ValueError, OSError):
        try:
            return np.frombuffer(blob, dtype=np.float32).copy()
        except (ValueError, TypeError):
            return None


@st.cache_resource(show_spinner=False)
def load_known_faces(cache_revision: int) -> list[dict[str, Any]]:
    """Cache enrolled embeddings until the student roster changes."""
    del cache_revision  # Only used as part of the cache key.
    known: list[dict[str, Any]] = []
    for row in db.list_face_encodings():
        encoding = deserialize_encoding(row.get("face_encoding"))
        if encoding is not None and encoding.size:
            known.append(
                {
                    "id": int(row["id"]),
                    "name": str(row["name"]),
                    "encoding": encoding,
                }
            )
    return known


def invalidate_known_faces() -> None:
    """Clear the resource cache and move the session cache key forward."""
    load_known_faces.clear()
    revision = int(st.session_state.get("students_revision", 0))
    st.session_state.students_revision = revision + 1


def _find_best_match_probes(
    probes: list[np.ndarray],
    known_faces: list[dict[str, Any]],
    tolerance: float,
) -> FaceMatch | None:
    """Return the nearest enrolled face across one or more probe descriptors."""
    if not known_faces or not probes:
        return None

    probe_size = int(probes[0].size)
    compatible = [
        face
        for face in known_faces
        if int(face["encoding"].size) == probe_size
    ]
    if not compatible:
        raise FaceProcessingError(
            "This roster uses a different face-recognition backend. Re-save the student photos to re-enrol them.",
            "backend_mismatch",
        )

    distances = np.array(
        [
            min(
                float(np.linalg.norm(face["encoding"] - probe))
                for probe in probes
            )
            for face in compatible
        ]
    )
    if os.getenv("ATTENDANCE_DEBUG_SCANS") == "1":
        print(
            "Scan distances:",
            [(f["name"], round(float(d), 3)) for f, d in zip(compatible, distances)],
            "| tolerance:",
            tolerance,
            flush=True,
        )
    order = np.argsort(distances)
    best_index = int(order[0])
    best_distance = float(distances[best_index])
    if best_distance > tolerance:
        return None

    inferred_backend = (
        "opencv"
        if probe_size == OPENCV_ENCODING_SIZE
        else (
            "face_recognition"
            if probe_size == FACE_RECOGNITION_ENCODING_SIZE
            else recognition_backend()
        )
    )
    confidence = distance_to_confidence(best_distance, backend=inferred_backend)

    is_ambiguous = False
    runner_up_name: str | None = None
    runner_up_distance: float | None = None
    if len(compatible) >= 2:
        second_index = int(order[1])
        second_distance = float(distances[second_index])
        # ponytail: flat distance-margin heuristic; swap for calibrated classifier if roster grows large
        if (second_distance - best_distance) < ambiguity_margin():
            is_ambiguous = True
            runner_up_name = str(compatible[second_index]["name"])
            runner_up_distance = second_distance

    best = compatible[best_index]
    return FaceMatch(
        student_id=int(best["id"]),
        name=str(best["name"]),
        distance=best_distance,
        confidence=confidence,
        ambiguous=is_ambiguous,
        runner_up_name=runner_up_name,
        runner_up_distance=runner_up_distance,
    )


def find_best_match(
    encoding: np.ndarray,
    known_faces: list[dict[str, Any]],
    tolerance: float = FACE_MATCH_TOLERANCE,
) -> FaceMatch | None:
    """Return the nearest enrolled face inside the tolerance window."""
    return _find_best_match_probes([encoding], known_faces, tolerance=tolerance)


def match_face(
    image_bytes: bytes,
    known_faces: list[dict[str, Any]],
    tolerance: float | None = None,
) -> FaceMatch | None:
    """Detect one face and match it against ``known_faces`` using backend defaults.

    Detection always runs before short-circuiting on an empty roster so
    ``no_face`` / ``multiple_faces`` take precedence over an unknown result.
    """
    rgb = _decode_rgb(image_bytes)
    backend = recognition_backend()
    if backend == "face_recognition":
        probes = [_face_recognition_encoding(rgb)]
        threshold = FACE_MATCH_TOLERANCE if tolerance is None else tolerance
    elif backend == "opencv":
        probes = _opencv_probe_encodings(rgb)
        threshold = opencv_match_tolerance() if tolerance is None else tolerance
    else:
        raise FaceProcessingError(
            "Face recognition isn't available. Install face_recognition or OpenCV, then restart the app.",
            "backend_unavailable",
        )

    if not known_faces:
        return None
    return _find_best_match_probes(probes, known_faces, tolerance=threshold)
