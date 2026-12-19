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


if __name__ == "__main__":
    unittest.main()
