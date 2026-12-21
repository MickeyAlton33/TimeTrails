"""Small offline checks for user control, segmentation and background isolation."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import numpy as np
import cv2

from art import track, studio, composite


class EditorTests(unittest.TestCase):
    def test_manual_does_not_use_a_model(self):
        with TemporaryDirectory() as root, patch.object(
            track, "engine", side_effect=AssertionError("Model used")
        ):
            p = Path(root)
            (p / "clip.json").write_text(
                json.dumps(dict(width=101, height=101, count=5))
            )

            def box(i, x):
                return {
                    "i": i,
                    "points": [
                        dict(x=x + dx, y=0.3 + dy)
                        for dx, dy in ((0, 0), (0.1, 0), (0.1, 0.2), (0, 0.2))
                    ],
                }

            a, b = box(1, 0.1), box(3, 0.7)
            b["points"].reverse()
            frames = dict(
                track.masks(p, dict(method="outline", keys=[b, a]), lambda *args: None)
            )
            self.assertEqual(list(frames), list(range(5)))
            self.assertEqual(frames[2][40, 45], 255)
            self.assertEqual(frames[2][40, 75], 0)
            np.testing.assert_array_equal(frames[0], frames[1])
            np.testing.assert_array_equal(frames[3], frames[4])

    def test_selection_checks(self):
        for x, label in [(-1, 1), (0.2, 0), (0.4, 9), (float("nan"), 1)]:
            with self.assertRaises(ValueError):
                track.keys_for(dict(i=0, points=[dict(x=x, y=0.1, label=label)]), 4)
        with self.assertRaises(ValueError):
            studio.style(dict(count=49))
        with self.assertRaises(ValueError):
            studio.style(dict(blur=13))
        with self.assertRaises(ValueError):
            studio.style(dict(fade=float("inf")))

    def test_custom_colors_and_controls(self):
        with TemporaryDirectory() as root:
            p = Path(root)
            (p / "clip.json").write_text(
                json.dumps(
                    dict(width=100, height=40, count=50, fps=25, start=0, seconds=2)
                )
            )
            setup = studio.style(
                dict(
                    count=48,
                    spacing=1,
                    fade=0,
                    opacity=0.68,
                    color="gradient",
                    nearColor="#ff0000",
                    farColor="#0000ff",
                )
            )
            a = composite._Timeline(p, setup)
            self.assertEqual(len(a.layers), 48)
            self.assertEqual(a.layers[-1][0], a.layers[0][0])
            self.assertGreater(a.layers[0][1][128, 0, 2], a.layers[0][1][128, 0, 0])
            self.assertGreater(a.layers[-1][1][128, 0, 0], a.layers[-1][1][128, 0, 2])
            setup["fade"] = 3
            self.assertLess(composite._Timeline(p, setup).layers[-1][0], 0.001)

    def test_blend_modes_keep_pixels_outside_the_matte(self):
        patch = np.full((31, 42, 3), [36, 83, 150], np.uint8)
        mask = np.zeros(patch.shape[:2], np.uint8)
        mask[4:22, 8:24] = 255
        for palette in ("natural", "cool", "warm", "mono", "spectrum", "gradient"):
            for mode in ("normal", "screen", "add", "lighten"):
                dst = np.full((48, 62, 3), 30, np.uint8)
                composite._echo(
                    dst,
                    (4, 5, patch, mask),
                    None,
                    0.76,
                    composite._palette(palette, 0.7),
                    mode,
                    0.85,
                )
                self.assertTrue((dst[5:36, 4:46][mask == 0] == 30).all())
                self.assertTrue((dst[17, 17] > 30).any())
        for shape in ("outline", "glow", "solid"):
            image, alpha = composite._finish_patch(
                patch.copy(), mask.copy(), shape, 0.5, 1
            )
            self.assertEqual(image.shape, patch.shape)
            self.assertGreater(int(alpha.max()), 0)
            if shape == "outline":
                self.assertEqual(alpha[14, 15], 0)
            if shape == "glow":
                self.assertGreater(alpha[14, 26], 0)


if __name__ == "__main__":
    unittest.main()
