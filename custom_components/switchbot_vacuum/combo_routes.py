"""Validate Combo cleaning reports and pose samples."""
from __future__ import annotations

import io
import json
import math
import zipfile
from typing import Any


def latest_combo_report(data: Any) -> dict | None:
    """Select the latest completed cleaning report with a storage resource."""
    if not isinstance(data, dict) or not isinstance(data.get("recordList"), list):
        return None
    records = [
        r for r in data["recordList"]
        if isinstance(r, dict) and r.get("status") == 1
        and r.get("action") in ("clean_rooms", "clean_all", "clean_area", "clean_areas", "clean_zone")
        and type(r.get("timestamp")) in (int, float) and math.isfinite(r["timestamp"])
        and isinstance(r.get("data"), dict) and isinstance(r["data"].get("resource"), str)
        and isinstance(r.get("taskID"), str)
    ]
    return max(records, key=lambda r: r["timestamp"]) if records else None


def report_track(raw: bytes, map_id: str | None) -> list:
    """Read a report only when it belongs to the displayed map."""
    if not map_id or len(raw) > 16_000_000:
        return []
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        if sum(item.file_size for item in archive.infolist()) > 32_000_000:
            raise ValueError("Report exceeds size limit")
        if archive.getinfo("mapinfo.json").file_size > 8192:
            raise ValueError("Invalid report map information")
        info = json.loads(archive.read("mapinfo.json"))
        if not isinstance(info, dict) or info.get("uuid") != map_id:
            return []
        points = json.loads(archive.read("track.json"))
    return valid_poses(points, fields=6)


def valid_poses(points: Any, fields: int = 4) -> list:
    """Discard malformed samples and bound the amount of work."""
    if not isinstance(points, list) or len(points) > 100_000:
        return []
    return [
        p for p in points if isinstance(p, list) and len(p) >= fields
        and all(type(v) in (int, float) and math.isfinite(v) for v in p[:fields])
    ]
