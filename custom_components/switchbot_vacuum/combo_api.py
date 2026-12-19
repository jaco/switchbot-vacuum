"""SwitchBot public API commands for the K10+ Pro Combo."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import time
import uuid
from typing import Any

import aiohttp

API_URL = "https://api.switch-bot.com/v1.1"
CONF_API_TOKEN = "combo_api_token"
CONF_API_SECRET = "combo_api_secret"


class ComboApiError(Exception):
    """A Combo API request failed."""


def signed_headers(token: str, secret: str, *, timestamp: str, nonce: str) -> dict[str, str]:
    """Sign a public API request using the SwitchBot v1.1 scheme."""
    signature = hmac.new(
        secret.encode(), (token + timestamp + nonce).encode(), hashlib.sha256
    ).digest()
    return {
        "Authorization": token,
        "t": timestamp,
        "nonce": nonce,
        "sign": base64.b64encode(signature).decode(),
        "Content-Type": "application/json; charset=utf8",
    }


class ComboApi:
    """Send documented commands directly to SwitchBot."""

    def __init__(self, session: aiohttp.ClientSession, device_id: str, token: str, secret: str):
        if not re.fullmatch(r"[0-9A-Fa-f]{12}", device_id) or not token or not secret:
            raise ComboApiError("A valid device ID, API token and secret are required")
        self.session = session
        self.device_id = device_id
        self.token = token
        self.secret = secret

    async def _request(
        self, method: str, path: str, payload: dict[str, Any] | None = None,
        *, account_path: bool = False, allow_list: bool = False,
    ) -> dict[str, Any] | list[Any]:
        headers = signed_headers(
            self.token, self.secret, timestamp=str(int(time.time() * 1000)), nonce=str(uuid.uuid4())
        )
        try:
            async with self.session.request(
                method, f"{API_URL}/{path}" if account_path else f"{API_URL}/devices/{self.device_id}/{path}",
                headers=headers, json=payload, timeout=aiohttp.ClientTimeout(total=30),
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    raise ComboApiError(f"SwitchBot API returned HTTP {response.status}")
                result = await response.json()
        except (aiohttp.ClientError, TimeoutError, ValueError):
            raise ComboApiError("SwitchBot API connection failed; check robot state before retrying") from None
        if not isinstance(result, dict):
            raise ComboApiError("SwitchBot API returned an invalid response")
        if result.get("statusCode") != 100:
            raise ComboApiError(f"SwitchBot API rejected request (code {result.get('statusCode')})")
        body = result.get("body")
        if body is None:
            return {}
        if not isinstance(body, dict) and not (allow_list and isinstance(body, list)):
            raise ComboApiError("SwitchBot API returned an invalid response body")
        return body

    async def status(self) -> dict[str, Any]:
        """Read status to verify credentials and device type."""
        body = await self._request("GET", "status")
        if not isinstance(body, dict) or body.get("deviceType") != "Robot Vacuum Cleaner K10+ Pro Combo":
            raise ComboApiError("The API device is not a K10+ Pro Combo")
        return body

    async def command(self, command: str, parameter: Any = "default") -> None:
        """Send a command once. An ambiguous failure must be checked manually."""
        await self._request("POST", "commands", {
            "commandType": "command", "command": command, "parameter": parameter,
        })
    async def scenes(self) -> list[dict[str, str]]:
        """List manual scenes on the account."""
        body = await self._request("GET", "scenes", account_path=True, allow_list=True)
        if not isinstance(body, list):
            raise ComboApiError("SwitchBot API returned an invalid scene list")
        return [
            {"scene_id": item["sceneId"], "scene_name": item["sceneName"]}
            for item in body
            if isinstance(item, dict)
            and isinstance(item.get("sceneId"), str)
            and isinstance(item.get("sceneName"), str)
        ]

    async def execute_scene(self, scene_id: str) -> None:
        """Execute one existing manual scene once."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", scene_id):
            raise ComboApiError("Invalid SwitchBot scene ID")
        await self._request("POST", f"scenes/{scene_id}/execute", account_path=True)


def combo_problem_status(status: str | None) -> bool | None:
    """Return the problem state for a documented Combo working status."""
    if status == "InTrouble":
        return True
    if status in (
        "StandBy", "Clearing", "Paused", "GotoChargeBase", "Charging",
        "ChargeDone", "Dormant", "InRemoteControl", "InDustCollecting",
    ):
        return False
    return None

