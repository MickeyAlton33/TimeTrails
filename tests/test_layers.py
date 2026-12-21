"""Test independent clip clocks and source isolation without loading a model."""

from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
import cv2
import numpy as np
from art import layers, studio, space
from art.blender_export import bake, _save_pass


class Layers(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = layers.Store(self.root)
        self.base = self.take("base", 0)
        self.red = self.take("object", 1)
        self.blue = self.take("object", 2)

    def take(self, role, index):
        folder = self.root / str(index)
        (folder / "frames").mkdir(parents=True)
        (folder / "source.mov").write_bytes(bytes([index]))
        if index:
            (folder / "masks").mkdir()
        (folder / "clip.json").write_text(
            json.dumps(dict(width=144, height=96, count=8, fps=8, seconds=1, start=0))
        )
        for i in range(8):
            pixels = np.full((96, 144, 3), 20 + i * 4, np.uint8)
            if index:
                alpha = np.zeros((96, 144), np.uint8)
                x = 20 + i * 10
                alpha[32:65, x : x + 12] = 255
                pixels[alpha > 0] = [40, 50, 232] if index == 1 else [235, 53, 40]
                cv2.imwrite(str(folder / "masks" / f"{i}.png"), alpha)
            cv2.imwrite(str(folder / "frames" / f"{i}.jpg"), pixels)
        meta = self.store.add(folder, role)
        return dict(
            id=meta["id"],
            visible=True,
            settings=dict(count=2, spacing=2, color="natural", opacity=0.75),
        )

    def compose(self, *objects):
        return layers.Mix(self.store, [self.base, *objects], studio.style)

    def test_first_clip_is_a_video(self):
        a = self.compose()
        self.assertNotEqual(int(a.compose(1)[10, 10, 0]), int(a.compose(5)[10, 10, 0]))
        self.assertEqual(self.store.background(self.base["id"])["id"], self.base["id"])
        choice = self.store.background(self.blue["id"])
        self.assertTrue(choice["tracked"])
        self.assertEqual(
            (self.store.root / choice["id"] / "source.mov").read_bytes(), b"\x02"
        )

    def test_stacking_visibility_and_bypass(self):
        x = self.compose(self.red, self.blue).compose(4)
        y = self.compose(self.blue, self.red).compose(4)
        self.assertGreater(int(np.max(cv2.absdiff(x, y))), 100)
        np.testing.assert_array_equal(
            self.compose(self.red).compose(4),
            self.compose(self.red, dict(self.blue, visible=False)).compose(4),
        )
        clean = self.compose(dict(self.red, trails=False)).compose(4)
        untouched = self.compose().compose(4)
        natural = self.compose(self.red).compose(4)
        self.assertTrue(np.any(clean != untouched))
        self.assertTrue(np.any(natural != clean))
        np.testing.assert_array_equal(
            clean, self.compose(dict(self.red, settings=dict(count=0))).compose(4)
        )
        np.testing.assert_array_equal(untouched[:8], natural[:8])

    def test_independent_clocks(self):
        a, b = self.compose(
            dict(self.red, start=0.25, speed=2, repeat="hold"),
            dict(self.blue, repeat="once"),
        ).objects
        self.assertIsNone(a.index(0.2))
        self.assertEqual(a.index(0.5), 4)
        self.assertEqual(a.index(2), 7)
        self.assertIsNone(b.index(2))
        self.assertEqual(self.compose(self.red).objects[0].index(1.125), 1)

    def test_closed_volume_and_shared_rim(self):
        import struct

        folder = self.store.root / self.red["id"]
        item = space.pose(folder, 2)
        vertices, faces, center, jpeg = item
        self.assertGreater(np.ptp(vertices[:, 2]), 0)
        self.assertEqual(center, (46, 48.5))
        self.assertTrue(np.isfinite(vertices).all())
        edges = np.vstack((faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]))
        # Every edge has two faces, in opposite directions, including at the seam.
        self.assertEqual(sorted(map(tuple, edges)), sorted(map(tuple, edges[:, ::-1])))
        packet = space.packet(item)
        n, f, x, y = struct.unpack_from("<IIff", packet)
        self.assertEqual(packet[16 + 20 * n + 12 * f :], jpeg)
        self.assertEqual((x, y), center)

    def test_depth_follows_the_original_instant(self):
        for rate, frame, old in ((1, 6, 4), (0.5, 6, 2), (2, 3, 2)):
            data = dict(
                layers=[
                    self.base,
                    dict(self.red, speed=rate),
                    dict(self.blue, visible=False),
                ]
            )
            scene, _ = space.prepare(self.store, data, studio.style)
            live, first, last = scene["tracks"][0]["exposures"]
            self.assertEqual(first["frames"][frame][:2], live["frames"][old][:2])
            self.assertIsNone(first["frames"][0])
            self.assertGreater(live["frames"][frame][1], first["frames"][frame][1])
            self.assertFalse(scene["tracks"][1]["visible"])
            self.assertEqual(last["lag"], 4)
        with self.assertRaises(ValueError):
            space.camera(dict(depth=float("nan")))

    def test_solo_and_delayed_visibility(self):
        active = self.store.root / self.red["id"]
        scene, _ = space.prepare(
            self.store, dict(settings=self.red["settings"]), studio.style, active
        )
        self.assertTrue(scene["clean"])
        self.assertEqual(len(scene["tracks"][0]["exposures"]), 3)
        self.assertEqual(space.packet(None), b"")
        data = dict(layers=[self.base, dict(self.red, start=0.5, trails=False)])
        scene, _ = space.prepare(self.store, data, studio.style)
        (live,) = scene["tracks"][0]["exposures"]
        self.assertIsNone(live["frames"][3])
        self.assertEqual(live["frames"][4][0], 0)

    def test_twelve_objects_keep_independent_depth_and_delay(self):
        items = [
            dict(self.red, z=k / 20, settings=dict(count=k, spacing=1))
            for k in range(12)
        ]
        spec, _ = space.prepare(
            self.store, dict(layers=[self.base, *items]), studio.style
        )
        self.assertEqual(len(spec["tracks"]), 12)
        for k, track in enumerate(spec["tracks"]):
            self.assertEqual(track["z"], k / 20)
            self.assertEqual(len(track["exposures"]), k + 1)
        with self.assertRaises(ValueError):
            space.prepare(
                self.store, dict(layers=[self.base, *items, self.blue]), studio.style
            )

    def test_pause_loop_cut_and_empty_mask(self):
        data = dict(
            layers=[
                self.base,
                dict(self.blue, speed=2, repeat="hold"),
                dict(self.red, speed=2, repeat="loop"),
            ]
        )
        spec, _ = space.prepare(self.store, data, studio.style)
        held, looped = spec["tracks"]
        self.assertEqual(
            held["exposures"][0]["frames"][5], held["exposures"][0]["frames"][7]
        )
        self.assertEqual(looped["exposures"][0]["frames"][4][0], 0)
        self.assertIsNone(looped["exposures"][1]["frames"][4])
        mix = self.compose(self.red)
        mix.objects[0].track.cuts[4] = True
        cut = space.describe(mix, [self.base, self.red], {}, False)["tracks"][0]
        self.assertIsNone(cut["exposures"][1]["frames"][5])
        self.assertEqual(cut["exposures"][1]["frames"][6][0], 4)
        mask = self.store.root / self.red["id"] / "masks/4.png"
        cv2.imwrite(str(mask), np.zeros((96, 144), np.uint8))
        self.assertIsNone(space.pose(mask.parent.parent, 4))

    def test_blender_tracks_share_source_meshes(self):
        root = self.root / "stage"
        data = dict(layers=[self.base, self.red, dict(self.red, speed=0.5)], audio=0)
        result = bake(root, self.store, data, studio.style, lambda *args: None)
        self.assertEqual(len(result["tracks"]), 2)
        self.assertEqual(len(list(root.rglob("*.npz"))), 8)
        self.assertEqual(len(list((root / "media/reference").glob("*.png"))), 8)
        self.assertNotIn(self.red["id"], (root / "scene.json").read_text())

    def test_blender_plane_recenter_roundtrip(self):
        canvas = np.zeros((96, 144, 3), np.uint8)
        matte = np.zeros(canvas.shape[:2], np.uint8)
        matte[2:61, 5:38] = 255
        canvas[matte > 0] = [123, 92, 21]
        path = self.root / "frame.png"
        dx, dy = _save_pass(path, canvas, matte, True)
        restored = cv2.warpAffine(
            cv2.imread(str(path), -1), np.float32([[1, 0, dx], [0, 1, dy]]), (144, 96)
        )
        np.testing.assert_array_equal(restored[:, :, :3], canvas)
        np.testing.assert_array_equal(restored[:, :, 3], matte)


if __name__ == "__main__":
    unittest.main()
