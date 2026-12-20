import unittest

from .test_combo_map_edit import edit

PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDRtest-data"
URL = "https://bucket.s3.amazonaws.com/key?X-Amz-SignedHeaders=host"


class DiagnosticsTest(unittest.IsolatedAsyncioTestCase):
    async def test_post_failure_redacted(self):
        async def post(*args, **kwargs):
            raise RuntimeError("private token")

        with self.assertRaisesRegex(edit.MarkerUpdateError, "^map update response failed$"):
            await edit.send_marker_update(
                post, None, {"data": []}, device_id="d", map_id="m", snapshot=PNG
            )

    async def test_invalid_url_never_put(self):
        async def post(*args, **kwargs):
            return {"uploadUrl": "https://example.com/private?secret=123"}

        with self.assertRaisesRegex(edit.MarkerUpdateError, "^unrecognised upload host$"):
            await edit.send_marker_update(
                post, None, {"data": []}, device_id="d", map_id="m", snapshot=PNG
            )

    async def test_http_status_redacted(self):
        async def post(*args, **kwargs):
            return {"uploadUrl": URL}

        class Response:
            status = 403

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        class Session:
            def put(self, *args, **kwargs):
                return Response()

        with self.assertRaisesRegex(edit.MarkerUpdateError, "^snapshot upload returned HTTP 403$"):
            await edit.send_marker_update(
                post, Session(), {"data": []}, device_id="d", map_id="m", snapshot=PNG
            )

    async def test_connection_error_redacted(self):
        async def post(*args, **kwargs):
            return {"uploadUrl": URL}

        class Session:
            def put(self, *args, **kwargs):
                raise RuntimeError("private URL")

        with self.assertRaisesRegex(edit.MarkerUpdateError, "^snapshot upload connection failed$"):
            await edit.send_marker_update(
                post, Session(), {"data": []}, device_id="d", map_id="m", snapshot=PNG
            )
