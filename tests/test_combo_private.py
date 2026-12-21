"""Offline tests for Combo room parameters."""
import importlib.util
import io
import json
import sys
import types
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

path = Path(__file__).resolve().parents[1] / "custom_components/switchbot_vacuum/combo_private.py"
spec = importlib.util.spec_from_file_location("combo_private", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class RoomParametersTest(unittest.TestCase):
    def test_combo_errors(self):
        self.assertEqual(module.combo_error_codes([2009, 0, 2009, 9999]), [2009, 9999])
        self.assertEqual(module.combo_error_codes([]), [])
        self.assertIsNone(module.combo_error_codes(None))
        self.assertIsNone(module.combo_error_codes([True]))
        self.assertEqual(module.combo_error_type(2009), "stuck")
        self.assertEqual(module.combo_error_type(9999), "error_9999")

    def test_download_closes_resources(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("labels.json", json.dumps({"data": [{"id": "ROOM_001", "name": "Office"}]}))
        body = MagicMock()
        body.read.return_value = archive.getvalue()
        client = MagicMock()
        client.get_object.return_value = {"Body": body}
        session = MagicMock()
        session.create_client.return_value = client
        botocore = types.ModuleType("botocore")
        botocore.session = types.ModuleType("botocore.session")
        botocore.session.get_session = lambda: session
        config = types.ModuleType("botocore.config")
        config.Config = MagicMock()
        credentials = {"AccessKeyId": "test", "SecretAccessKey": "test", "SessionToken": "test"}
        with patch.dict(sys.modules, {"botocore": botocore, "botocore.session": botocore.session,
                                      "botocore.config": config}):
            self.assertEqual(module.download_combo_rooms("bucket", "map", "eu-central-1", credentials),
                             {"ROOM_001": "Office"})
        body.close.assert_called_once()
        client.close.assert_called_once()

    def test_map_labels(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("labels.json", json.dumps({"data": [
                {"id": "ROOM_001", "name": "Bedroom"},
                {"id": "ROOM_002", "name": "Office"},
                {"id": "../bad", "name": "Invalid"},
            ]}))
        self.assertEqual(module.combo_room_labels(archive.getvalue()),
                         {"ROOM_001": "Bedroom", "ROOM_002": "Office"})

    def test_current_map_resource(self):
        data = {"bucket": "prod-eu-sweeper-origin", "mapList": [
            {"isCurrent": False, "data": {"resource": "old"}},
            {"isCurrent": True, "data": {"resource": "maps/current.zip"}},
        ]}
        self.assertEqual(module.current_map_resource(data),
                         ("prod-eu-sweeper-origin", "maps/current.zip"))
        self.assertIsNone(module.current_map_resource({"mapList": []}))
        with self.assertRaises(ValueError):
            module.current_map_resource({"bucket": "valid-bucket", "mapList": [
                {"isCurrent": True, "data": {"resource": "../bad"}}
            ]})

    def test_sweep(self):
        result = module.room_clean_parameters(["ROOM_001", "ROOM_002"], "sweep", 4, 2, True)
        self.assertEqual(result["0"], "clean_rooms")
        self.assertEqual(result["1"]["mode"]["fan_level"], 4)
        self.assertEqual(result["1"]["mode"]["times"], 2)
        self.assertEqual([r["room_id"] for r in result["1"]["rooms"]], ["ROOM_001", "ROOM_002"])
        self.assertTrue(result["1"]["force_order"])

    def test_invalid(self):
        for rooms, mode, fan, times in (([], "sweep", 1, 1), (["../bad"], "sweep", 1, 1),
                                         (["ROOM_001"], "sweep_mop", 1, 1), (["ROOM_001"], "mop", 5, 1),
                                         (["ROOM_001"], "mop", 1, 3)):
            with self.assertRaises(ValueError):
                module.room_clean_parameters(rooms, mode, fan, times, True)

    def test_zone(self):
        polygon = [[0, 2], [3, 2], [3, 0], [0, 0]]
        result = module.zone_clean_parameters(polygon, "sweep", 4, 2)
        self.assertEqual(result["0"], "clean_areas")
        self.assertEqual(result["1"]["areas"][0]["polygon"], polygon)
        self.assertEqual(result["1"]["areas"][0]["mode"]["fan_level"], 4)
        self.assertFalse(result["1"]["force_order"])
        for bad in ([], [[0, 0]] * 4, [[0, 0], [2, 2], [2, 0], [0, 2]],
                    [[0, 0], [1, 0], [1, float("inf")], [0, 1]]):
            with self.assertRaises(ValueError):
                module.zone_clean_parameters(bad, "sweep", 1, 1)


if __name__ == "__main__":
    unittest.main()

