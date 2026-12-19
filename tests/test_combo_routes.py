"""Offline tests for Combo routes using synthetic reports."""
import importlib.util
import io
import json
import unittest
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1] / "custom_components/switchbot_vacuum"


def load_module(name):
    spec = importlib.util.spec_from_file_location(name, root / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


routes = load_module("combo_routes")
maps = load_module("combo_map")


def archive(map_id="test-map"):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as zf:
        zf.writestr("mapinfo.json", json.dumps({"uuid": map_id}))
        zf.writestr("track.json", json.dumps([[1, 2, 0, 10, 1, 0], [2, 2, 0, 20, 1, 0]]))
        zf.writestr("refined/map.pgm", b"P5\n20 16\n255\n" + bytes([254]) * 320)
        zf.writestr("refined/map.json", json.dumps({"origin": [0, 0, 0], "resolution": 1}))
        zf.writestr("labels.json", json.dumps({"data": []}))
    return data.getvalue()


class ComboRoutesTest(unittest.TestCase):
    def test_latest_zone_report_uses_clean_areas(self):
        records = [
            {"taskID": "room", "timestamp": 10, "status": 1,
             "action": "clean_rooms", "data": {"resource": "room.zip"}},
            {"taskID": "zone", "timestamp": 20, "status": 1,
             "action": "clean_areas", "data": {"resource": "zone.zip"}},
        ]
        self.assertEqual(routes.latest_combo_report({"recordList": records})["taskID"], "zone")

    def test_latest_completed_report(self):
        def record(task, stamp, status=1, action="clean_rooms"):
            return {"taskID": task, "timestamp": stamp, "status": status,
                    "action": action, "data": {"resource": "report.zip"}}
        records = [record("old", 10), record("new", 20), record("pending", 30, 0),
                   record("charge", 40, action="charge")]
        self.assertEqual(routes.latest_combo_report({"recordList": records})["taskID"], "new")
        self.assertIsNone(routes.latest_combo_report({"recordList": "invalid"}))

    def test_report_matches_map(self):
        self.assertEqual(len(routes.report_track(archive(), "test-map")), 2)
        self.assertEqual(routes.report_track(archive(), "other-map"), [])
        self.assertEqual(routes.report_track(archive(), None), [])

    def test_invalid_samples(self):
        points = [[1, 2, 0, 3], [True, 1, 2, 3], [0, float("nan"), 1, 2], "bad", [1]]
        self.assertEqual(routes.valid_poses(points), [points[0]])
        self.assertEqual(routes.valid_poses(points, fields=6), [])

    def test_render_and_compact_frame(self):
        frame, identity = maps.prepare_combo_frame(archive())
        self.assertEqual(identity, "test-map")
        with zipfile.ZipFile(io.BytesIO(frame)) as zf:
            self.assertNotIn("track.json", zf.namelist())
        base = maps.render_combo_map(frame)
        route = [[1, 2, 0, 10, 1, 0], [2, 2, 0, 20, 1, 0]]
        self.assertNotEqual(base, maps.render_combo_map(frame, route))
        self.assertNotEqual(base, maps.render_combo_map(frame, pose=route[-1]))
        self.assertEqual(base, maps.render_combo_map(frame, [[float("inf"), 1]]))


if __name__ == "__main__":
    unittest.main()
