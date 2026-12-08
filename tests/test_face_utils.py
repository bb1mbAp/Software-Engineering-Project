"""Unit tests for the tuned OpenCV face matching pipeline and compatibility hooks."""

from __future__ import annotations

import io
import os
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

import face_utils


def _encode_png(array: np.ndarray) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(array).save(buf, format="PNG")
    return buf.getvalue()


def _synthetic_face_patch(seed: int = 7) -> np.ndarray:
    """Create a deterministic textured 120x120 grayscale face-like patch."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:120, 0:120].astype(np.float32)
    base = (
        128.0
        + 40.0 * np.sin(xx / 9.0) * np.cos(yy / 11.0)
        + 25.0 * np.exp(-(((xx - 40.0) ** 2 + (yy - 42.0) ** 2) / 90.0))
        + 25.0 * np.exp(-(((xx - 80.0) ** 2 + (yy - 42.0) ** 2) / 90.0))
        - 30.0 * np.exp(-(((xx - 60.0) ** 2 + (yy - 82.0) ** 2) / 140.0))
        + rng.normal(0.0, 6.0, size=(120, 120))
    )
    return np.clip(base, 0, 255).astype(np.uint8)


class TestOpenCVDescriptorAndCompatibility(unittest.TestCase):
    def test_descriptor_shape_dtype_and_unit_norm(self) -> None:
        patch_gray = _synthetic_face_patch(1)
        desc = face_utils._describe_opencv_patch(patch_gray)
        self.assertEqual(desc.shape, (face_utils.OPENCV_ENCODING_SIZE,))
        self.assertNotEqual(desc.size, 1764)
        self.assertNotEqual(desc.size, 128)
        self.assertEqual(desc.dtype, np.float32)
        self.assertAlmostEqual(float(np.linalg.norm(desc)), 1.0, places=5)

    def test_descriptor_lighting_resilience_vs_different_pattern(self) -> None:
        patch_a = _synthetic_face_patch(10)
        bright_a = np.clip(patch_a.astype(np.int16) + 25, 0, 255).astype(np.uint8)
        patch_b = np.rot90(_synthetic_face_patch(99))

        desc_a = face_utils._describe_opencv_patch(patch_a)
        desc_bright = face_utils._describe_opencv_patch(bright_a)
        desc_b = face_utils._describe_opencv_patch(patch_b)

        dist_same_lit = float(np.linalg.norm(desc_a - desc_bright))
        dist_other = float(np.linalg.norm(desc_a - desc_b))
        self.assertLess(dist_same_lit, 0.25)
        self.assertGreater(dist_other, dist_same_lit)

    def test_inner_face_crop_stays_inside_haar_box(self) -> None:
        gray = np.zeros((200, 200), dtype=np.uint8)
        box = (50, 40, 100, 100)
        cropped = face_utils._crop_inner_face(gray, box)
        self.assertEqual(cropped.shape, (90, 84))

        shifted = face_utils._crop_inner_face(gray, box, dx=0.04, dy=-0.04, scale=1.06)
        self.assertGreater(shifted.shape[0], 0)
        self.assertGreater(shifted.shape[1], 0)

    def test_encoding_compatibility_detects_legacy_1764_blob(self) -> None:
        legacy_blob = face_utils.serialize_encoding(np.ones(1764, dtype=np.float32))
        new_blob = face_utils.serialize_encoding(
            np.ones(face_utils.OPENCV_ENCODING_SIZE, dtype=np.float32)
        )
        dlib_blob = face_utils.serialize_encoding(np.ones(128, dtype=np.float32))

        self.assertFalse(face_utils.is_encoding_compatible(None, backend="opencv"))
        self.assertFalse(face_utils.is_encoding_compatible(b"", backend="opencv"))
        self.assertFalse(face_utils.is_encoding_compatible(legacy_blob, backend="opencv"))
        self.assertTrue(face_utils.is_encoding_compatible(new_blob, backend="opencv"))
        self.assertTrue(
            face_utils.is_encoding_compatible(dlib_blob, backend="face_recognition")
        )
        self.assertFalse(
            face_utils.is_encoding_compatible(new_blob, backend="face_recognition")
        )

    def test_opencv_tolerance_env_override(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(face_utils.OPENCV_TOLERANCE_ENV_VAR, None)
            self.assertEqual(
                face_utils.opencv_match_tolerance(),
                face_utils.OPENCV_MATCH_TOLERANCE,
            )

        with patch.dict(
            os.environ, {face_utils.OPENCV_TOLERANCE_ENV_VAR: "0.61"}, clear=False
        ):
            self.assertAlmostEqual(face_utils.opencv_match_tolerance(), 0.61, places=5)

        for bad_val in ("abc", "0", "-0.5", ""):
            with patch.dict(
                os.environ, {face_utils.OPENCV_TOLERANCE_ENV_VAR: bad_val}, clear=False
            ):
                self.assertEqual(
                    face_utils.opencv_match_tolerance(),
                    face_utils.OPENCV_MATCH_TOLERANCE,
                )


class TestMultiProbeMatching(unittest.TestCase):
    def test_match_face_uses_flipped_probe(self) -> None:
        gray = _synthetic_face_patch(3)
        rgb = np.stack([gray, gray, gray], axis=-1)
        box = (10, 10, 100, 100)

        enrolled = face_utils._describe_opencv_patch(
            face_utils._crop_inner_face(gray, box)
        )
        known = [{"id": 1, "name": "Samiel", "encoding": enrolled}]

        flipped_rgb = np.ascontiguousarray(rgb[:, ::-1, :])
        image_bytes = _encode_png(flipped_rgb)

        with (
            patch.object(face_utils, "recognition_backend", return_value="opencv"),
            patch.object(face_utils, "_detect_opencv_face", return_value=box),
        ):
            match = face_utils.match_face(image_bytes, known)

        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.student_id, 1)
        self.assertEqual(match.name, "Samiel")
        self.assertLess(match.distance, 0.05)

    def test_match_face_raises_backend_mismatch_on_legacy_roster(self) -> None:
        gray = _synthetic_face_patch(5)
        rgb = np.stack([gray, gray, gray], axis=-1)
        image_bytes = _encode_png(rgb)
        legacy_known = [
            {"id": 2, "name": "Legacy", "encoding": np.ones(1764, dtype=np.float32)}
        ]

        with (
            patch.object(face_utils, "recognition_backend", return_value="opencv"),
            patch.object(
                face_utils, "_detect_opencv_face", return_value=(10, 10, 100, 100)
            ),
        ):
            with self.assertRaises(face_utils.FaceProcessingError) as ctx:
                face_utils.match_face(image_bytes, legacy_known)
        self.assertEqual(ctx.exception.code, "backend_mismatch")

    def test_match_face_empty_roster_still_enforces_no_face_first(self) -> None:
        blank = np.full((120, 120, 3), 128, dtype=np.uint8)
        image_bytes = _encode_png(blank)

        with patch.object(face_utils, "recognition_backend", return_value="opencv"):
            with self.assertRaises(face_utils.FaceProcessingError) as ctx:
                face_utils.match_face(image_bytes, [])
        self.assertEqual(ctx.exception.code, "no_face")

    def test_match_face_empty_roster_returns_none_when_face_detected(self) -> None:
        gray = _synthetic_face_patch(8)
        rgb = np.stack([gray, gray, gray], axis=-1)
        image_bytes = _encode_png(rgb)

        with (
            patch.object(face_utils, "recognition_backend", return_value="opencv"),
            patch.object(
                face_utils, "_detect_opencv_face", return_value=(10, 10, 100, 100)
            ),
        ):
            self.assertIsNone(face_utils.match_face(image_bytes, []))


class TestAccuracyAndAmbiguityRetry(unittest.TestCase):
    def test_distance_to_confidence_and_ambiguity_margin_env(self) -> None:
        self.assertEqual(face_utils.distance_to_confidence(0.0, backend="opencv"), 100)
        self.assertEqual(face_utils.distance_to_confidence(0.41, backend="opencv"), 92)
        self.assertEqual(face_utils.distance_to_confidence(0.56, backend="opencv"), 84)
        self.assertEqual(
            face_utils.distance_to_confidence(2.0, backend="opencv"), 0
        )
        self.assertEqual(
            face_utils.distance_to_confidence(0.5, backend="face_recognition"), 50
        )

        with patch.dict(
            os.environ, {face_utils.AMBIGUITY_MARGIN_ENV_VAR: "0.08"}, clear=False
        ):
            self.assertAlmostEqual(face_utils.ambiguity_margin(), 0.08, places=5)
        for bad in ("nope", "-0.1"):
            with patch.dict(
                os.environ, {face_utils.AMBIGUITY_MARGIN_ENV_VAR: bad}, clear=False
            ):
                self.assertEqual(
                    face_utils.ambiguity_margin(), face_utils.AMBIGUITY_MARGIN
                )

    def test_find_best_match_flags_close_lookalike_and_clears_when_separated(
        self,
    ) -> None:
        dim = face_utils.OPENCV_ENCODING_SIZE
        probe = np.zeros(dim, dtype=np.float32)
        probe[0] = 1.0

        # Construct two unit vectors near probe: dist ~0.20 and ~0.22 (gap 0.02 < 0.05)
        def _vec_at_dist(d: float, axis: int) -> np.ndarray:
            cos_sim = 1.0 - (d * d) / 2.0
            sin_val = float(np.sqrt(max(0.0, 1.0 - cos_sim * cos_sim)))
            v = np.zeros(dim, dtype=np.float32)
            v[0] = cos_sim
            v[axis] = sin_val
            return v

        close_known = [
            {"id": 1, "name": "Twin A", "encoding": _vec_at_dist(0.20, 1)},
            {"id": 2, "name": "Twin B", "encoding": _vec_at_dist(0.22, 2)},
        ]
        amb = face_utils.find_best_match(probe, close_known, tolerance=0.56)
        self.assertIsNotNone(amb)
        assert amb is not None
        self.assertTrue(amb.ambiguous)
        self.assertEqual(amb.name, "Twin A")
        self.assertEqual(amb.runner_up_name, "Twin B")
        self.assertIsNotNone(amb.runner_up_distance)
        self.assertGreater(amb.confidence, 90)

        # Well-separated runner-up (gap 0.25 >= 0.05) -> not ambiguous
        clear_known = [
            {"id": 1, "name": "Ada", "encoding": _vec_at_dist(0.20, 1)},
            {"id": 2, "name": "Alan", "encoding": _vec_at_dist(0.45, 2)},
        ]
        clear = face_utils.find_best_match(probe, clear_known, tolerance=0.56)
        self.assertIsNotNone(clear)
        assert clear is not None
        self.assertFalse(clear.ambiguous)
        self.assertIsNone(clear.runner_up_name)

        # Single-student roster -> never ambiguous
        single = face_utils.find_best_match(probe, [clear_known[0]], tolerance=0.56)
        self.assertIsNotNone(single)
        assert single is not None
        self.assertFalse(single.ambiguous)

    def test_attendance_capture_blocks_save_on_ambiguous_and_shows_accuracy(
        self,
    ) -> None:
        from tests.test_student_history import _stubbed_ui_modules
        import importlib

        with _stubbed_ui_modules() as env:
            attendance_mod = importlib.import_module("pages_.attendance")
            fu = importlib.import_module("face_utils")

            amb_match = fu.FaceMatch(
                student_id=1,
                name="Twin A",
                distance=0.20,
                confidence=98,
                ambiguous=True,
                runner_up_name="Twin B",
                runner_up_distance=0.22,
            )
            with (
                patch.object(fu, "load_known_faces", return_value=[{"id": 1}]),
                patch.object(fu, "match_face", return_value=amb_match),
                patch.object(env.db, "mark_attendance") as mock_mark,
            ):
                res = attendance_mod._recognize_capture(b"fake")
            self.assertEqual(res["kind"], "ambiguous")
            self.assertIn("Twin A or Twin B", res["subtitle"])
            self.assertIn("98%", res["note"])
            mock_mark.assert_not_called()

            clear_match = fu.FaceMatch(
                student_id=1, name="Ada", distance=0.30, confidence=96, ambiguous=False
            )
            with (
                patch.object(fu, "load_known_faces", return_value=[{"id": 1}]),
                patch.object(fu, "match_face", return_value=clear_match),
                patch.object(
                    env.db, "mark_attendance", return_value=(True, "08:05:00", "present")
                ) as mock_mark2,
            ):
                ok_res = attendance_mod._recognize_capture(b"fake")
            mock_mark2.assert_called_once_with(1)
            self.assertEqual(ok_res["kind"], "present")
            self.assertEqual(ok_res["status"], "present")
            self.assertEqual(ok_res["confidence"], 96)
            html = attendance_mod._result_lines(ok_res)
            self.assertIn("Recognition accuracy: 96%", html)


if __name__ == "__main__":
    unittest.main()
