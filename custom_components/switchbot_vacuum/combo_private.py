"""Parameters for the Combo's private room-cleaning command."""
from __future__ import annotations

import io
import json
import math
import re
import zipfile
from typing import Any


COMBO_ERROR_TYPES = {2009: "stuck"}


def combo_error_codes(value: Any) -> list[int] | None:
    """Preserve reported Combo errors, including unknown codes."""
    if not isinstance(value, list):
        return None
    codes = []
    for code in value:
        if isinstance(code, bool) or not isinstance(code, int) or code < 0:
            return None
        if code and code not in codes:
            codes.append(code)
    return codes


def combo_error_type(code: int) -> str:
    """Resolve Combo codes independently of other vacuum models."""
    return COMBO_ERROR_TYPES.get(code, f"error_{code}")


def current_map_resource(data: dict[str, Any]) -> tuple[str, str] | None:
    """Return the bucket and resource for the current map."""
    maps = data.get("mapList") or []
    if not isinstance(maps, list):
        raise ValueError("Invalid map list")
    if not maps:
        return None
    current = [
        item for item in maps if isinstance(item, dict)
        and item.get("isCurrent") in (True, 1, "1", "true")
    ]
    if not current and len(maps) == 1 and isinstance(maps[0], dict):
        current = maps
    if len(current) != 1:
        raise ValueError("Cannot identify the current map")
    bucket = data.get("bucket")
    resource = (current[0].get("data") or {}).get("resource")
    if (
        not isinstance(bucket, str)
        or not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket)
        or ".." in bucket
        or not isinstance(resource, str)
        or not resource
        or "://" in resource
        or ".." in resource.split("/")
    ):
        raise ValueError("Invalid map resource")
    return bucket, resource


def combo_room_labels(archive_bytes: bytes) -> dict[str, str]:
    """Read room names from a map archive without extracting files."""
    if len(archive_bytes) > 40_000_000:
        raise ValueError("Map exceeds size limit")
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        if "labels.json" not in archive.namelist():
            raise ValueError("Map has no room labels")
        if archive.getinfo("labels.json").file_size > 2_000_000:
            raise ValueError("Map labels exceed size limit")
        labels = json.loads(archive.read("labels.json"))
    entries = labels.get("data", [])
    if not isinstance(entries, list):
        raise ValueError("Invalid room labels")
    rooms: dict[str, str] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        room_id, name = entry.get("id"), entry.get("name")
        if isinstance(room_id, str) and re.fullmatch(r"ROOM_[A-Za-z0-9_]{1,48}", room_id):
            rooms[room_id] = name if isinstance(name, str) and name else room_id
    return rooms


def _download_combo_archive(
    bucket: str, resource: str, region: str, credentials: dict[str, Any]
) -> bytes:
    """Download a map in an executor thread without saving credentials or data."""
    import botocore.session
    from botocore.config import Config

    client = botocore.session.get_session().create_client(
        "s3",
        region_name=region,
        aws_access_key_id=credentials["AccessKeyId"],
        aws_secret_access_key=credentials["SecretAccessKey"],
        aws_session_token=credentials["SessionToken"],
        config=Config(connect_timeout=10, read_timeout=30, retries={"max_attempts": 1}),
    )
    try:
        body = client.get_object(Bucket=bucket, Key=resource)["Body"]
        try:
            archive = body.read(40_000_001)
        finally:
            body.close()
        if len(archive) > 40_000_000:
            raise ValueError("Map exceeds size limit")
        return archive
    finally:
        client.close()


def download_combo_rooms(
    bucket: str, resource: str, region: str, credentials: dict[str, Any]
) -> dict[str, str]:
    """Download room names from a map."""
    return combo_room_labels(_download_combo_archive(bucket, resource, region, credentials))


def download_combo_map(
    bucket: str, resource: str, region: str, credentials: dict[str, Any]
) -> tuple[dict[str, str], bytes | None, bytes | None, str | None]:
    """Download room names and render the saved map in one request."""
    from .combo_map import prepare_combo_frame, render_combo_map

    archive = _download_combo_archive(bucket, resource, region, credentials)
    rooms = combo_room_labels(archive)
    try:
        frame, map_id = prepare_combo_frame(archive)
        image = render_combo_map(frame)
    except (ValueError, KeyError, TypeError, OverflowError, zipfile.BadZipFile):
        image, frame, map_id = None, None, None
    return rooms, image, frame, map_id


def download_combo_report(
    bucket: str, resource: str, region: str, credentials: dict[str, Any], map_id: str
) -> list:
    """Download a completed route without storing the report or credentials."""
    from .combo_routes import report_track

    return report_track(_download_combo_archive(bucket, resource, region, credentials), map_id)


def room_clean_parameters(
    rooms: list[str], mode: str, fan_level: int, times: int, force_order: bool
) -> dict[str, Any]:
    """Build the same room request structure used by the SwitchBot app."""
    if not rooms or any(not isinstance(room, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", room) for room in rooms):
        raise ValueError("Select at least one valid room")
    if mode not in ("sweep", "mop") or fan_level not in (1, 2, 3, 4) or times not in (1, 2):
        raise ValueError("Choose sweep or mop, fan level 1–4 and one or two passes")
    settings = {"fan_level": fan_level, "times": times, "type": mode, "water_level": 1}
    return {
        "0": "clean_rooms",
        "1": {
            "force_order": force_order,
            "mode": settings,
            "rooms": [{"room_id": room, "mode": dict(settings)} for room in dict.fromkeys(rooms)],
        },
    }


def zone_clean_parameters(
    polygon: list[list[float]], mode: str, fan_level: int, times: int
) -> dict[str, Any]:
    """Build the Combo's single-zone request using map coordinates."""
    if (not isinstance(polygon, list) or len(polygon) != 4
            or any(not isinstance(p, list) or len(p) != 2
                   or not all(type(v) in (int, float) and math.isfinite(v)
                              and abs(v) <= 1_000_000 for v in p) for p in polygon)):
        raise ValueError("Choose four valid zone corners")
    # Require a convex, non-degenerate polygon in perimeter order.
    crosses = []
    for i in range(4):
        a, b, c = polygon[i], polygon[(i + 1) % 4], polygon[(i + 2) % 4]
        crosses.append((b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]))
    if not (all(v > 1e-9 for v in crosses) or all(v < -1e-9 for v in crosses)):
        raise ValueError("Zone corners must form a rectangle")
    if mode not in ("sweep", "mop") or type(fan_level) is not int or fan_level not in (1, 2, 3, 4) or type(times) is not int or times not in (1, 2):
        raise ValueError("Choose sweep or mop, fan level 1-4 and one or two passes")
    settings = {"fan_level": fan_level, "times": times, "type": mode, "water_level": 1}
    return {
        "0": "clean_areas",
        "1": {"force_order": False, "mode": settings,
              "areas": [{"polygon": polygon, "mode": dict(settings)}]},
    }

