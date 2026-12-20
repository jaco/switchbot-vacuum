"""Synthetic editor tests without household data or network access."""
import importlib
import io
import json
import math
import sys
import types
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

root = Path(__file__).resolve().parents[1] / "custom_components/switchbot_vacuum"
package = types.ModuleType("editor_test_package")
package.__path__ = [str(root)]
sys.modules[package.__name__] = package
editor = importlib.import_module(package.__name__ + ".combo_editor")
maps = importlib.import_module(package.__name__ + ".combo_map")


def archive(origin=(0, 0, 0), extra=(), stamp="one"):
    out = io.BytesIO()
    bare = io.BytesIO()
    with zipfile.ZipFile(bare, "w") as z:
        z.writestr("refined/map.pgm", b"P5\n20 16\n255\n" + bytes([254]) * 320)
        z.writestr("refined/map.json", json.dumps({"origin": origin, "resolution": 1}))
    points = maps.rectangle_to_world(bare.getvalue(), 10, 20, 40, 60)
    marker = {"id": "CARPET_000", "type": "polygon", "name": editor.LIGHT_CARPET_NAME,
              "geometry": [v for p in points for v in p]}
    with zipfile.ZipFile(out, "w") as z:
        with zipfile.ZipFile(io.BytesIO(bare.getvalue())) as base:
            for name in base.namelist():
                z.writestr(name, base.read(name))
        z.writestr("mapinfo.json", '{"uuid":"map"}')
        z.writestr("labels.json", '{"data":[]}')
        z.writestr("markers.json", json.dumps({"data": [marker, *extra]}))
        z.writestr("unrelated.txt", stamp)
    return out.getvalue()


class EditorTest(unittest.TestCase):
    def test_verification_checks_target_geometry_and_removal(self):
        expected = {"data": [{"id": "CARPET_000", "type": "polygon", "name": "light",
                              "geometry": [1, 2, 3, 4, 5, 6, 7, 8]}]}
        actual = {"data": [{"id": "other"}, {**expected["data"][0], "extra": True}]}
        with patch.object(editor, "_download_combo_archive", return_value=b""), \
             patch.object(editor, "read_markers", return_value=actual):
            self.assertTrue(editor.verify_editor_markers("", "", "", {}, "map", expected, "CARPET_000"))
            actual["data"][1]["geometry"] = [0] * 8
            self.assertFalse(editor.verify_editor_markers("", "", "", {}, "map", expected, "CARPET_000"))
            self.assertFalse(editor.verify_editor_markers("", "", "", {}, "map", {"data": []}, "CARPET_000"))
            actual["data"].pop()
            self.assertTrue(editor.verify_editor_markers("", "", "", {}, "map", {"data": []}, "CARPET_000"))

    def test_round_trip_with_rotation(self):
        data = editor.build_editor_data(archive((12, -8, math.pi / 3)), "map")
        self.assertEqual(data["unsupported_count"], 0)
        rect = data["rectangles"][0]
        for key, expected in zip(("left", "top", "right", "bottom"), (10, 20, 40, 60)):
            self.assertAlmostEqual(rect[key], expected)
        self.assertTrue(data["image"].startswith("iVBOR"))

    def test_revision_ignores_zip_metadata_but_detects_markers(self):
        base = editor.editor_revision(archive(), "map")
        self.assertEqual(base, editor.editor_revision(archive(stamp="two"), "map"))
        self.assertNotEqual(base, editor.editor_revision(archive(extra=[{"id": "other"}]), "map"))
        with self.assertRaises(ValueError):
            editor.editor_revision(archive(), "wrong")

    def test_duplicate_and_unsupported_shapes_are_not_editable(self):
        extra = [{"id": "CARPET_000", "type": "polygon", "name": editor.LIGHT_CARPET_NAME,
                  "geometry": [0, 0, 1, 0, 2, 2, 0, 1]},
                 {"id": "bad", "type": "polygon", "name": editor.DARK_CARPET_NAME,
                  "geometry": [0, 0, 2, 0, 3, 2, 0, 1]}]
        frame, _ = maps.prepare_combo_frame(archive(extra=extra))
        rects, skipped = editor.editor_rectangles(frame)
        self.assertEqual(rects, [])
        self.assertEqual(skipped, 3)

    def test_clean_image_has_no_carpet_outline(self):
        frame, _ = maps.prepare_combo_frame(archive())
        self.assertNotEqual(maps.render_combo_map(frame), maps.render_combo_map(frame, show_carpet=False))

    def test_stale_and_mismatched_selection_rejected(self):
        source = archive()
        revision = editor.editor_revision(source, "map")
        editor.check_editor_revision(source, "map", revision, "CARPET_000", "light", False)
        with self.assertRaises(editor.StaleEditorError):
            editor.check_editor_revision(source, "map", "old", None, "light", False)
        with self.assertRaises(ValueError):
            editor.check_editor_revision(source, "map", revision, "CARPET_000", "dark", False)
        with self.assertRaises(ValueError):
            editor.check_editor_revision(source, "map", revision, "missing", "light", True)


if __name__ == "__main__":
    unittest.main()
