"""Prepare isolated edits to Combo map labels without sending cloud writes.

Map writes use the app's signed snapshot upload flow. Rectangle coordinates
are converted from camera percentages to the map coordinate system.
"""

from __future__ import annotations

import io
import json
import math
import re
import zipfile
from copy import deepcopy
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .combo_map import prepare_combo_frame, rectangle_to_world
from .combo_private import _download_combo_archive, current_map_resource

CARPET_NAMES = frozenset(("\u5730\u6bef", "\u9ed1\u8272\u5730\u6bef"))
LIGHT_CARPET_NAME = "\u5730\u6bef"
DARK_CARPET_NAME = "\u9ed1\u8272\u5730\u6bef"


def read_markers(archive: bytes, map_id: str) -> dict[str, Any]:
    """Read the marker document from the current map, checking its identity."""
    if len(archive) > 40_000_000 or not map_id:
        raise ValueError("Invalid map archive")
    with zipfile.ZipFile(io.BytesIO(archive)) as source:
        for name, limit in (("mapinfo.json", 8192), ("markers.json", 2_000_000)):
            if source.getinfo(name).file_size > limit:
                raise ValueError("Map document exceeds size limit")
        info = json.loads(source.read("mapinfo.json"))
        if info.get("uuid") != map_id:
            raise ValueError("Map identity changed")
        markers = json.loads(source.read("markers.json"))
    _entries(markers)
    return markers


def next_carpet_id(markers: dict[str, Any], carpet_type: str) -> str:
    """Allocate an unused number across both carpet types."""
    if carpet_type not in ("dark", "light"):
        raise ValueError("Unknown carpet type")
    used = set()
    for item in _entries(markers):
        ident = item.get("id")
        match = (
            re.fullmatch(r"(?:BLACK_CARPET|CARPET)_(\d{3})", ident)
            if isinstance(ident, str)
            else None
        )
        if match:
            used.add(int(match.group(1)))
    prefix = "BLACK_CARPET" if carpet_type == "dark" else "CARPET"
    for index in range(1000):
        if index not in used:
            return f"{prefix}_{index:03d}"
    raise ValueError("No free carpet ID")


def next_dark_carpet_id(markers: dict[str, Any]) -> str:
    return next_carpet_id(markers, "dark")


def next_light_carpet_id(markers: dict[str, Any]) -> str:
    return next_carpet_id(markers, "light")


def upload_url_valid(url: str) -> bool:
    """Accept HTTPS S3 URLs with supported signed headers."""
    if not isinstance(url, str):
        return False
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        signed = parse_qs(parsed.query, keep_blank_values=True).get("X-Amz-SignedHeaders", [])
        return (
            parsed.scheme == "https"
            and parsed.port in (None, 443)
            and parsed.username is None
            and parsed.password is None
            and bool(re.fullmatch(r"(?:[a-z0-9.-]+\.)?s3(?:[.-][a-z0-9-]+)?\.amazonaws\.com", host))
            and signed in (["host"], ["host;x-amz-acl"])
            and bool(parsed.path)
            and not parsed.fragment
        )
    except ValueError:
        return False


class MarkerUpdateError(ValueError):
    """A safe diagnostic for an update that may already have been applied."""


def upload_url_problem(url: Any) -> str | None:
    """Describe a rejected URL without exposing its host, path or signature."""
    if not isinstance(url, str) or not url:
        return "missing upload URL"
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.username
            or parsed.password
            or parsed.port not in (None, 443)
        ):
            return "invalid upload URL scheme or authority"
        if not re.fullmatch(
            r"(?:[a-z0-9.-]+\.)?s3(?:[.-][a-z0-9-]+)?\.amazonaws\.com", parsed.hostname or ""
        ):
            return "unrecognised upload host"
        if parse_qs(parsed.query, keep_blank_values=True).get("X-Amz-SignedHeaders") not in (
            ["host"],
            ["host;x-amz-acl"],
        ):
            return "unsupported upload signature headers"
    except ValueError:
        return "malformed upload URL"
    return None if upload_url_valid(url) else "invalid upload URL"


def valid_snapshot(data: bytes) -> bool:
    """Check the bounded PNG used for the app's snapshot upload."""
    return (
        isinstance(data, bytes)
        and 24 <= len(data) <= 5_000_000
        and data.startswith(b"\x89PNG\r\n\x1a\n")
        and data[12:16] == b"IHDR"
    )


def marker_map_location(data: dict[str, Any], map_id: str) -> tuple[str, str, str, str]:
    """Resolve the current map and its snapshot for an explicitly selected ID."""
    location = current_map_resource(data)
    current = [
        m
        for m in data.get("mapList", [])
        if isinstance(m, dict) and m.get("isCurrent") in (True, 1, "1", "true")
    ]
    if not current and len(data.get("mapList", [])) == 1:
        current = data["mapList"]
    if not location or len(current) != 1 or current[0].get("mapID") != map_id:
        raise ValueError("Current map changed")
    snapshot = (current[0].get("data") or {}).get("snapshoot")
    if (
        not isinstance(snapshot, str)
        or not snapshot
        or "://" in snapshot
        or ".." in snapshot.split("/")
    ):
        raise ValueError("Invalid snapshot resource")
    fingerprint = repr(
        (
            current[0].get("version"),
            current[0].get("updateTime"),
            (current[0].get("data") or {}).get("md5"),
        )
    )
    return location[0], location[1], snapshot, fingerprint


def carpet_areas(archive: bytes, map_id: str) -> list[dict[str, Any]]:
    """Return identifiable carpet markers for the service response."""
    return [
        {"marker_id": item["id"], "name": "dark" if item["name"] == DARK_CARPET_NAME else "light"}
        for item in _entries(read_markers(archive, map_id))
        if item.get("type") == "polygon"
        and item.get("name") in CARPET_NAMES
        and isinstance(item.get("id"), str)
    ]


def download_carpet_areas(
    bucket: str, resource: str, region: str, policy: dict[str, Any], map_id: str
) -> list[dict[str, Any]]:
    return carpet_areas(_download_combo_archive(bucket, resource, region, policy), map_id)


def download_marker_context(
    bucket: str, resource: str, snapshot_key: str, region: str, policy: dict[str, Any], map_id: str
) -> tuple[bytes, bytes]:
    """Read current map and snapshot without persisting credentials."""
    archive = _download_combo_archive(bucket, resource, region, policy)
    read_markers(archive, map_id)
    snapshot = _download_combo_archive(bucket, snapshot_key, region, policy)
    if not valid_snapshot(snapshot):
        raise ValueError("Invalid map snapshot")
    return archive, snapshot


def update_carpet(
    markers: dict[str, Any],
    frame: bytes,
    marker_id: str,
    bounds: tuple[float, float, float, float],
    name: str,
) -> dict[str, Any]:
    """Replace one carpet polygon's geometry while retaining its identity."""
    if name not in CARPET_NAMES:
        raise ValueError("Unknown carpet label")
    entries = _entries(markers)
    matches = [i for i, item in enumerate(entries) if item.get("id") == marker_id]
    if not isinstance(marker_id, str) or not marker_id or len(matches) != 1:
        raise ValueError("A unique carpet marker ID is required")
    item = entries[matches[0]]
    if item.get("type") != "polygon" or item.get("name") != name:
        raise ValueError("Marker is not the requested carpet polygon")
    geometry = item.get("geometry")
    if (
        not isinstance(geometry, list)
        or len(geometry) != 8
        or not all(type(v) in (int, float) and math.isfinite(v) for v in geometry)
    ):
        raise ValueError("Unsupported carpet geometry")
    points = rectangle_to_world(frame, *bounds)
    result = deepcopy(markers)
    result["data"][matches[0]]["geometry"] = [v for point in points for v in point]
    return result


def update_dark_carpet(markers, frame, marker_id, bounds):
    return update_carpet(markers, frame, marker_id, bounds, DARK_CARPET_NAME)


def prepare_carpet_edit(
    archive: bytes,
    map_id: str,
    *,
    remove_id: str | None = None,
    update_id: str | None = None,
    carpet_type: str = "dark",
    bounds: tuple[float, float, float, float] | None = None,
) -> dict[str, Any]:
    """Prepare an edit from markers.json, retaining every unrelated marker."""
    if (
        remove_id is not None
        and (bounds is not None or update_id is not None)
        or remove_id is None
        and bounds is None
    ):
        raise ValueError("Choose exactly one carpet operation")
    if carpet_type not in ("dark", "light"):
        raise ValueError("Unknown carpet type")
    name = DARK_CARPET_NAME if carpet_type == "dark" else LIGHT_CARPET_NAME
    markers = read_markers(archive, map_id)
    if remove_id is not None:
        return remove_carpet(markers, remove_id)
    frame, frame_id = prepare_combo_frame(archive)
    if frame_id != map_id:
        raise ValueError("Map identity changed")
    if update_id is not None:
        return update_carpet(markers, frame, update_id, bounds, name)
    return add_carpet_rectangle(
        markers,
        frame,
        marker_id=(
            next_dark_carpet_id(markers) if carpet_type == "dark" else next_light_carpet_id(markers)
        ),
        name=name,
        left=bounds[0],
        top=bounds[1],
        right=bounds[2],
        bottom=bounds[3],
    )


async def send_marker_update(
    post, session, markers: dict[str, Any], *, device_id: str, map_id: str, snapshot: bytes
) -> None:
    """Send one marker update and its snapshot. Never retry an ambiguous write."""
    if not valid_snapshot(snapshot):
        raise ValueError("Invalid map snapshot")
    body = marker_update_body(markers, device_id=device_id, map_id=map_id)
    try:
        result = await post("sweeper/v1/map/updateMap", body, expected=100)
    except Exception:  # noqa: BLE001 - redact cloud errors that may contain credentials
        raise MarkerUpdateError("map update response failed") from None
    url = result.get("uploadUrl") if isinstance(result, dict) else None
    problem = upload_url_problem(url)
    if problem:
        raise MarkerUpdateError(problem)
    try:
        # The app sends raw PNG bytes and signs the ACL for some uploads.
        headers = {"Content-Type": "multipart/form-data; boundary=----SwitchBotSnapshot"}
        signed = parse_qs(urlsplit(url).query, keep_blank_values=True).get("X-Amz-SignedHeaders")
        if signed == ["host;x-amz-acl"]:
            headers["x-amz-acl"] = "bucket-owner-full-control"
        async with session.put(
            url, data=snapshot, headers=headers, allow_redirects=False
        ) as response:
            if response.status != 200:
                raise MarkerUpdateError(f"snapshot upload returned HTTP {response.status}")
    except MarkerUpdateError:
        raise
    except TimeoutError:
        raise MarkerUpdateError("snapshot upload timed out") from None
    except Exception:  # noqa: BLE001 - redact cloud errors that may contain credentials
        raise MarkerUpdateError("snapshot upload connection failed") from None


def _entries(labels: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(labels, dict) or not isinstance(labels.get("data"), list):
        raise ValueError("Invalid map labels")  # noqa: TRY004 - invalid map document
    entries = labels["data"]
    if any(not isinstance(item, dict) for item in entries):
        raise ValueError("Invalid map label entry")
    return entries


def add_carpet_rectangle(
    labels: dict[str, Any],
    frame: bytes,
    *,
    marker_id: str,
    name: str,
    left: float,
    top: float,
    right: float,
    bottom: float,
) -> dict[str, Any]:
    """Return a copy with one rectangular carpet polygon appended.

    The generic carpet label is a candidate for Light and needs confirmation.
    No ID format or cloud transaction is assumed here.
    """
    entries = _entries(labels)
    if (
        not isinstance(marker_id, str)
        or not marker_id.strip()
        or len(marker_id) > 128
        or any(item.get("id") == marker_id for item in entries)
    ):
        raise ValueError("A unique marker ID is required")
    if name not in CARPET_NAMES:
        raise ValueError("Unknown carpet label")
    points = rectangle_to_world(frame, left, top, right, bottom)
    geometry = [coordinate for point in points for coordinate in point]
    if not all(math.isfinite(coordinate) for coordinate in geometry):
        raise ValueError("Invalid carpet geometry")
    result = deepcopy(labels)
    result["data"].append(
        {
            "id": marker_id,
            "type": "polygon",
            "name": name,
            "geometry": geometry,
        }
    )
    return result


def remove_carpet(labels: dict[str, Any], marker_id: str) -> dict[str, Any]:
    """Return a copy with exactly one identified carpet polygon removed."""
    entries = _entries(labels)
    matches = [i for i, item in enumerate(entries) if item.get("id") == marker_id]
    if not isinstance(marker_id, str) or not marker_id or len(matches) != 1:
        raise ValueError("A unique carpet marker ID is required")
    item = entries[matches[0]]
    if item.get("type") != "polygon" or item.get("name") not in CARPET_NAMES:
        raise ValueError("Marker is not a carpet polygon")
    result = deepcopy(labels)
    del result["data"][matches[0]]
    return result


def marker_update_body(labels: dict[str, Any], *, device_id: str, map_id: str) -> dict[str, str]:
    """Prepare the observed marker request. Upload completion is still required."""
    entries = _entries(labels)
    if not isinstance(device_id, str) or not device_id or not isinstance(map_id, str) or not map_id:
        raise ValueError("Device and map IDs are required")
    return {
        "deviceID": device_id,
        "mapID": map_id,
        "target": "marker",
        "data": json.dumps(
            {"data": entries}, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ),
    }
