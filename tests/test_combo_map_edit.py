"""Synthetic tests for preparing map edits. No cloud calls are made."""

import importlib.util
import io
import json
import sys
import types
import unittest
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1] / "custom_components/switchbot_vacuum"
package = types.ModuleType("combo_edit_test_package")
package.__path__ = [str(root)]
sys.modules[package.__name__] = package
spec = importlib.util.spec_from_file_location(
    package.__name__ + ".combo_map_edit", root / "combo_map_edit.py"
)
edit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(edit)


def frame():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("refined/map.pgm", b"P5\n20 16\n255\n" + bytes([254]) * 320)
        archive.writestr("refined/map.json", json.dumps({"origin": [0, 0, 0], "resolution": 1}))
    return buf.getvalue()


def map_archive():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("mapinfo.json", json.dumps({"uuid": "map"}))
        archive.writestr(
            "markers.json",
            json.dumps(
                {
                    "data": [
                        {"id": "POSE_000", "type": "pose", "name": "pose", "geometry": [1, 2, 0]},
                        {
                            "id": "BLACK_CARPET_000",
                            "type": "polygon",
                            "name": edit.DARK_CARPET_NAME,
                            "geometry": [1, 1, 2, 1, 2, 2, 1, 2],
                        },
                    ]
                }
            ),
        )
        archive.writestr("refined/map.pgm", b"P5\n20 16\n255\n" + bytes([254]) * 320)
        archive.writestr("refined/map.json", json.dumps({"origin": [0, 0, 0], "resolution": 1}))
        archive.writestr("labels.json", '{"data": []}')
    return buf.getvalue()


class MapEditTest(unittest.TestCase):
    def setUp(self):
        self.labels = {
            "version": 1,
            "data": [
                {"id": "room0001", "type": "polygon", "name": "Room", "extra": {"keep": True}}
            ],
        }

    def add(self, **kwargs):
        args = {
            "marker_id": "carpet01", "name": edit.DARK_CARPET_NAME,
            "left": 0, "top": 0, "right": 100, "bottom": 100,
        }
        args.update(kwargs)
        return edit.add_carpet_rectangle(self.labels, frame(), **args)

    def test_add_and_remove_preserve_other_data(self):
        result = self.add()
        self.assertEqual(len(self.labels["data"]), 1)
        self.assertEqual(result["data"][-1]["geometry"], [0, 15, 19, 15, 19, 0, 0, 0])
        self.assertEqual(edit.remove_carpet(result, "carpet01"), self.labels)
        result["data"][0]["extra"]["keep"] = False
        self.assertTrue(self.labels["data"][0]["extra"]["keep"])

    def test_reject_duplicate_id_unknown_name_and_bounds(self):
        for args in ({"marker_id": "room0001"}, {"name": "unknown"}, {"right": 0}):
            with self.assertRaises(ValueError):
                self.add(**args)

    def test_only_unique_carpet_can_be_removed(self):
        for marker_id in ("room0001", "missing", ""):
            with self.assertRaises(ValueError):
                edit.remove_carpet(self.labels, marker_id)
        result = self.add()
        result["data"].append(result["data"][-1].copy())
        with self.assertRaises(ValueError):
            edit.remove_carpet(result, "carpet01")

    def test_marker_request_uses_observed_target_and_preserves_entries(self):
        labels = self.add()
        body = edit.marker_update_body(labels, device_id="device", map_id="map")
        self.assertEqual(body["target"], "marker")
        self.assertEqual(json.loads(body["data"]), {"data": labels["data"]})
        with self.assertRaises(ValueError):
            edit.marker_update_body(labels, device_id="device", map_id="")

    def test_fresh_marker_document_and_id(self):
        archive = map_archive()
        markers = edit.prepare_carpet_edit(archive, "map", bounds=(0, 0, 100, 100))
        self.assertEqual(markers["data"][-1]["id"], "BLACK_CARPET_001")
        self.assertEqual(
            edit.carpet_areas(archive, "map"), [{"marker_id": "BLACK_CARPET_000", "name": "dark"}]
        )
        removed = edit.prepare_carpet_edit(archive, "map", remove_id="BLACK_CARPET_000")
        self.assertEqual(removed["data"][0]["type"], "pose")
        with self.assertRaises(ValueError):
            edit.read_markers(archive, "other")

    def test_upload_url_restrictions(self):
        self.assertTrue(
            edit.upload_url_valid(
                "https://bucket.s3.eu-west-1.amazonaws.com/a?X-Amz-SignedHeaders=host"
            )
        )
        for url in (
            "http://bucket.s3.amazonaws.com/a?X-Amz-SignedHeaders=host",
            "https://evil.example/a?X-Amz-SignedHeaders=host",
            "https://bucket.s3.amazonaws.com/a?X-Amz-SignedHeaders=host%3Bcontent-type",
        ):
            self.assertFalse(edit.upload_url_valid(url))


class MarkerUploadTest(unittest.IsolatedAsyncioTestCase):
    async def test_uploads_snapshot_once_after_marker_update(self):
        calls = []

        async def post(path, body, expected):
            calls.append((path, body["target"], expected))
            return {"uploadUrl": "https://bucket.s3.amazonaws.com/key?X-Amz-SignedHeaders=host"}

        class Response:
            status = 200

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        class Session:
            def put(self, url, **kwargs):
                calls.append(("put", kwargs["data"], kwargs["allow_redirects"]))
                return Response()

        snapshot = b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR" + b"test-data"
        await edit.send_marker_update(
            post, Session(), {"data": []}, device_id="device", map_id="map", snapshot=snapshot
        )
        self.assertEqual(calls[0], ("sweeper/v1/map/updateMap", "marker", 100))
        self.assertEqual(calls[1], ("put", snapshot, False))
        self.assertEqual(len(calls), 2)

    async def test_invalid_snapshot_does_not_post(self):
        async def post(*args, **kwargs):
            self.fail("Unexpected write")

        with self.assertRaises(ValueError):
            await edit.send_marker_update(
                post, None, {"data": []}, device_id="device", map_id="map", snapshot=b"invalid"
            )

    async def test_failed_upload_is_not_retried(self):
        calls = []

        async def post(*args, **kwargs):
            calls.append("post")
            return {"uploadUrl": "https://bucket.s3.amazonaws.com/key?X-Amz-SignedHeaders=host"}

        class Session:
            def put(self, *args, **kwargs):
                calls.append("put")
                raise TimeoutError()

        snapshot = b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR" + b"test-data"
        with self.assertRaisesRegex(edit.MarkerUpdateError, "timed out"):
            await edit.send_marker_update(
                post, Session(), {"data": []}, device_id="device", map_id="map", snapshot=snapshot
            )
        self.assertEqual(calls, ["post", "put"])


if __name__ == "__main__":
    unittest.main()
