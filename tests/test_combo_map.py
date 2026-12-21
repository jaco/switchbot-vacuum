"""Offline tests for rendering Combo maps using synthetic data."""
import importlib.util
import io
import json
import struct
import unittest
import zipfile
from pathlib import Path

path = Path(__file__).resolve().parents[1] / "custom_components/switchbot_vacuum/combo_map.py"
spec = importlib.util.spec_from_file_location("combo_map", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def synthetic_map(pgm=None, origin=None):
    """Build a small map without using household data."""
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("refined/map.pgm", pgm or (b"P5\n20 16\n255\n" + bytes([254]) * 320))
        zf.writestr("refined/map.json", json.dumps({
            "origin": origin or [0, 0, 0], "resolution": 1,
        }))
        zf.writestr("labels.json", json.dumps({"data": [{
            "id": "ROOM_001", "name": "Test", "geometry": [2, 2, 16, 2, 16, 12, 2, 12],
        }]}))
    return archive.getvalue()


class ComboMapTest(unittest.TestCase):
    def test_png(self):
        image = module.render_combo_map(synthetic_map())
        self.assertEqual(image[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack(">II", image[16:24]), (80, 64))

    def test_invalid_pgm(self):
        with self.assertRaises(ValueError):
            module.render_combo_map(synthetic_map(b"P5\n20 16\n255\nshort"))

    def test_invalid_origin(self):
        with self.assertRaises(ValueError):
            module.render_combo_map(synthetic_map(origin=[0, 0]))

    def test_rectangle_to_world(self):
        points = module.rectangle_to_world(synthetic_map(), 0, 0, 100, 100)
        self.assertEqual(points, [[0, 15], [19, 15], [19, 0], [0, 0]])
        import math
        rotated = module.rectangle_to_world(synthetic_map(origin=[10, 20, math.pi / 2]), 0, 0, 100, 100)
        self.assertAlmostEqual(rotated[0][0], -5)
        self.assertAlmostEqual(rotated[0][1], 20)
        self.assertAlmostEqual(rotated[2][0], 10)
        self.assertAlmostEqual(rotated[2][1], 39)

    def test_invalid_rectangle(self):
        for bounds in ((0, 0, 0, 10), (20, 10, 10, 20), (-1, 0, 10, 10),
                       (0, 0, 101, 10), (0, float("nan"), 10, 10)):
            with self.assertRaises(ValueError):
                module.rectangle_to_world(synthetic_map(), *bounds)


if __name__ == "__main__":
    unittest.main()
