import unittest

from .test_combo_map_edit import edit


class SignedAclTest(unittest.IsolatedAsyncioTestCase):
    async def test_signed_acl_sent_only_for_observed_signature(self):
        snapshot = b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDRtest-data"
        for signed, expected in [("host", None), ("host%3Bx-amz-acl", "bucket-owner-full-control")]:
            calls = []

            async def post(*args, signed=signed, **kwargs):
                return {
                    "uploadUrl": "https://bucket.s3.amazonaws.com/key?X-Amz-SignedHeaders=" + signed
                }

            class Response:
                status = 200

                async def __aenter__(self):
                    return self

                async def __aexit__(self, *args):
                    return False

            class Session:
                def put(self, url, calls=calls, **kwargs):
                    calls.append(kwargs)
                    return Response()

            await edit.send_marker_update(
                post, Session(), {"data": []}, device_id="d", map_id="m", snapshot=snapshot
            )
            self.assertEqual(len(calls), 1)
            self.assertEqual(calls[0]["headers"].get("x-amz-acl"), expected)
            self.assertFalse(calls[0]["allow_redirects"])
            self.assertEqual(calls[0]["data"], snapshot)

    def test_rejects_unrecognised_or_duplicate_signed_headers(self):
        for suffix in (
            "host%3Bx-amz-acl%3Bcontent-type",
            "host&X-Amz-SignedHeaders=host",
            "host%3Bx-amz-acl&X-Amz-SignedHeaders=",
            "x-amz-acl",
        ):
            self.assertFalse(
                edit.upload_url_valid(
                    "https://bucket.s3.amazonaws.com/key?X-Amz-SignedHeaders=" + suffix
                )
            )
