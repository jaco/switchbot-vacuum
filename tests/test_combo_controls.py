"""Offline tests for the Combo public API client."""

import base64
import hashlib
import hmac
import importlib.util
import json
import unittest
from pathlib import Path

PATH = Path(__file__).resolve().parents[1] / "custom_components/switchbot_vacuum/combo_api.py"
SPEC = importlib.util.spec_from_file_location("combo_api", PATH)
api = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(api)


class Response:
    def __init__(self, body, status=200):
        self.body = body
        self.status = status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def json(self):
        return self.body


class Session:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return next(self.responses)


class SigningTests(unittest.TestCase):
    def test_signature(self):
        headers = api.signed_headers("token", "secret", timestamp="123", nonce="abc")
        expected = base64.b64encode(
            hmac.new(b"secret", b"token123abc", hashlib.sha256).digest()
        ).decode()
        self.assertEqual(headers["sign"], expected)
        self.assertEqual(headers["Authorization"], "token")
        self.assertEqual(headers["t"], "123")
        self.assertEqual(headers["nonce"], "abc")

    def test_problem_status(self):
        self.assertTrue(api.combo_problem_status("InTrouble"))
        self.assertFalse(api.combo_problem_status("Charging"))
        self.assertFalse(api.combo_problem_status("Clearing"))
        self.assertIsNone(api.combo_problem_status(None))
        self.assertIsNone(api.combo_problem_status("unknown"))

    def test_invalid_device_or_credentials(self):
        for device, token, secret in (("../bad", "t", "s"), ("AABBCCDDEEFF", "", "s"),
                                      ("AABBCCDDEEFF", "t", "")):
            with self.assertRaises(api.ComboApiError):
                api.ComboApi(None, device, token, secret)


class CommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_command_is_sent_once(self):
        session = Session([Response({"statusCode": 100, "body": {}})])
        client = api.ComboApi(session, "AABBCCDDEEFF", "token", "secret")
        await client.command("startClean", {
            "action": "mop", "param": {"fanLevel": 2, "times": 1}
        })
        self.assertEqual(len(session.calls), 1)
        method, url, kwargs = session.calls[0]
        self.assertEqual(method, "POST")
        self.assertEqual(url, api.API_URL + "/devices/AABBCCDDEEFF/commands")
        self.assertFalse(kwargs["allow_redirects"])
        self.assertEqual(kwargs["json"]["command"], "startClean")
        self.assertEqual(kwargs["json"]["parameter"]["action"], "mop")

    async def test_status_checks_device_type(self):
        session = Session([Response({"statusCode": 100, "body": {"deviceType": "Other"}})])
        with self.assertRaises(api.ComboApiError):
            await api.ComboApi(session, "AABBCCDDEEFF", "token", "secret").status()

    async def test_rejected_command_is_not_retried(self):
        session = Session([Response({"statusCode": 160})])
        with self.assertRaises(api.ComboApiError):
            await api.ComboApi(session, "AABBCCDDEEFF", "token", "secret").command("dock")
        self.assertEqual(len(session.calls), 1)

    async def test_malformed_responses_are_reported(self):
        for body in (None, [], {"statusCode": 100, "body": ["invalid"]}):
            session = Session([Response(body)])
            client = api.ComboApi(session, "AABBCCDDEEFF", "token", "secret")
            with self.assertRaises(api.ComboApiError):
                await client.command("dock")
            self.assertEqual(len(session.calls), 1)

    async def test_http_error_does_not_expose_credentials(self):
        session = Session([Response({}, status=401)])
        with self.assertRaises(api.ComboApiError) as error:
            await api.ComboApi(session, "AABBCCDDEEFF", "token", "secret").status()
        self.assertNotIn("secret", str(error.exception))
        self.assertNotIn("token", str(error.exception))


if __name__ == "__main__":
    unittest.main()

