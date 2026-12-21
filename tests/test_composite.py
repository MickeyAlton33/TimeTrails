"""CPU-only checks of the trail compositor on tiny synthetic frames."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from art import composite as c


class CompositingTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.job = Path(temp.name)
        clip = dict(width=160, height=112, count=3, fps=24, start=1.25, seconds=0.125)
        (self.job / "clip.json").write_text(json.dumps(clip))
        self.frames = np.zeros((3, 112, 160, 3), np.uint8)
        self.frames[:] = [26, 50, 84]
        self.masks = np.zeros((3, 112, 160), np.uint8)
        for i, x in enumerate((16, 32, 48)):
            self.frames[i, 40:75, x : x + 36] = np.eye(3, dtype=np.uint8)[i] * 252
            self.masks[i, 40:75, x : x + 36] = 255

    def read(self, path, flag):
        data = self.masks if path.parent.name == "masks" else self.frames
        return data[int(path.stem)].copy()

    def test_composite_order_and_current_frame_protection(self):
        settings = dict(count=2, spacing=1, opacity=0.7)
        with patch.object(c, "_read", self.read):
            result = c.preview(self.job, 2, settings)
            protected = (self.masks[2] > 0) | ~self.masks[:2].any(axis=0)
            np.testing.assert_array_equal(result[protected], self.frames[2][protected])
            self.assertGreater(result[52, 41, 1], result[52, 41, 0])
            self.assertGreater(result[52, 22, 0], self.frames[2, 52, 22, 0])
            # The cached export path must exactly reproduce the still preview.
            timeline = c._Timeline(self.job, settings)
            for i in range(3):
                movie = timeline.compose(i, True)
                np.testing.assert_array_equal(movie, c.preview(self.job, i, settings))

    def test_missing_history_and_spacing(self):
        with patch.object(c, "_read", self.read):
            np.testing.assert_array_equal(c.preview(self.job, 0, {}), self.frames[0])
            result = c.preview(self.job, 2, dict(spacing=2))
            self.assertGreater(result[48, 17, 0], self.frames[2, 48, 17, 0])
            np.testing.assert_array_equal(result[48, 54], self.frames[2, 48, 54])

    def test_fractional_warp_does_not_pull_background_into_cutout(self):
        dst = np.zeros((40, 44, 3), np.uint8)
        src = np.zeros((16, 16, 3), np.uint8)
        src[:] = [0, 255, 0]
        alpha = np.zeros((16, 16), np.uint8)
        alpha[4:12, 4:12] = 255
        src[alpha > 0] = [255, 0, 0]
        H = np.array([[1.0, 0.0, 1.5], [0.0, 1.0, 0.25], [0.0, 0.0, 1.0]])
        c._echo(dst, (10, 10, src, alpha), H, 0.8, None)
        self.assertEqual(dst[:, :, 1].max(), 0)
        self.assertGreater(dst[:, :, 0].max(), 190)
        self.assertTrue(((dst[:, :, 0] > 0) & (dst[:, :, 0] < 190)).any())

    def test_stabilization_warps_only_old_subject(self):
        steps = np.repeat(np.eye(3)[None], 3, axis=0)
        steps[1:, 0, 2] = 4.0
        np.savez(
            self.job / c._CACHE,
            steps=steps,
            shape=(160, 112, 3),
            cuts=np.zeros(3, bool),
        )
        with patch.object(c, "_read", self.read):
            result = c.preview(self.job, 2, dict(spacing=2, stabilize=1))
            self.assertGreater(result[49, 24, 0], self.frames[2, 49, 24, 0])
            np.testing.assert_array_equal(result[:, :24], self.frames[2, :, :24])
            keep = self.masks[2] > 0
            np.testing.assert_array_equal(result[keep], self.frames[2, keep])

    def test_hue_changes_stay_inside_mask(self):
        with patch.object(c, "_read", self.read):
            a = c.preview(self.job, 1, dict(spacing=1, color="warm"))
            b = c.preview(self.job, 1, dict(spacing=1, color="spectrum"))
            self.assertFalse(np.array_equal(a, b))
            np.testing.assert_array_equal(a[self.masks[0] == 0], b[self.masks[0] == 0])

    def test_camera_cache_reuse(self):
        rng = np.random.default_rng(41)
        a = cv2.GaussianBlur(rng.integers(0, 256, (112, 160), np.uint8), (3, 3), 0.8)
        frames = [np.roll(a, (2 * i, 4 * i), axis=(0, 1)) for i in range(3)]

        def image(path, mode):
            return frames[int(path.stem)]

        with patch.object(c, "_read", image):
            c.estimate(self.job, lambda *_: None)
        with patch.object(
            c, "_read", side_effect=AssertionError("Re-read cached frames")
        ):
            c.estimate(self.job, lambda *_: None)
        steps, cuts = c._camera(self.job, (160, 112, 3))
        self.assertFalse(cuts.any())
        result = c._project(steps[2] @ steps[1], [[70.0, 40.0]])
        np.testing.assert_allclose(result, [[78.0, 44.0]], atol=0.7)

    def test_portrait_and_audio_options(self):
        timeline = c._Timeline(self.job, {})
        timeline.w, timeline.h = 1080, 1920
        (self.job / "source.mov").touch()
        args = c._encode_args(timeline, self.job / "movie.mp4", True)
        self.assertIn("scale=1080:1920", args[args.index("-vf") + 1])
        self.assertIn("1:a:0?", args)
        self.assertEqual(args[args.index("-ss") + 1], "1.25")
        self.assertIn("-an", c._encode_args(timeline, self.job / "movie.mp4", False))


if __name__ == "__main__":
    unittest.main()
