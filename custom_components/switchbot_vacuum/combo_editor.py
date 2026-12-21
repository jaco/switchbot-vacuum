"""Read-only data for the Combo carpet editor."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import re
import zipfile

from .combo_map import _read_member, prepare_combo_frame, render_combo_map
from .combo_map_edit import DARK_CARPET_NAME, LIGHT_CARPET_NAME, read_markers
from .combo_private import _download_combo_archive


class StaleEditorError(ValueError):
    """The map changed after the editor loaded it."""


def editor_revision(archive: bytes, map_id: str) -> str:
    """Fingerprint the map content relevant to editing, independent of ZIP metadata."""
    read_markers(archive, map_id)
    digest = hashlib.sha256(map_id.encode())
    with zipfile.ZipFile(io.BytesIO(archive)) as source:
        for name, limit in (
            ("refined/map.pgm", 1_100_000), ("refined/map.json", 4096),
            ("labels.json", 2_000_000), ("markers.json", 2_000_000),
        ):
            data = _read_member(source, name, limit)
            digest.update(len(data).to_bytes(8, "big"))
            digest.update(data)
    return digest.hexdigest()


def editor_rectangles(frame: bytes) -> tuple[list[dict], int]:
    """Project only axis-aligned, editable carpet rectangles into image percentages."""
    with zipfile.ZipFile(io.BytesIO(frame)) as source:
        pgm = _read_member(source, "refined/map.pgm", 1_100_000)
        meta = json.loads(_read_member(source, "refined/map.json", 4096))
        markers = json.loads(_read_member(source, "markers.json", 2_000_000))
    header = re.match(rb"P5\s+(?:#[^\r\n]*[\r\n]+\s*)*(\d+)\s+(\d+)\s+(\d+)\s", pgm)
    if not header:
        raise ValueError("Unsupported map image")
    width, height, maximum = map(int, header.groups())
    origin, resolution = meta.get("origin"), meta.get("resolution")
    if (not 1 < width <= 2048 or not 1 < height <= 2048 or maximum != 255
            or len(pgm) - header.end() != width * height
            or not isinstance(origin, list) or len(origin) != 3
            or not all(type(v) in (int, float) and math.isfinite(v) for v in origin)
            or type(resolution) not in (int, float) or not math.isfinite(resolution)
            or resolution <= 0 or not isinstance(markers.get("data"), list)):
        raise ValueError("Invalid map coordinates")
    c, s = math.cos(origin[2]), math.sin(origin[2])

    def project(x, y):
        dx, dy = x - origin[0], y - origin[1]
        return (100 * (c * dx + s * dy) / (resolution * (width - 1)),
                100 * (1 - (-s * dx + c * dy) / (resolution * (height - 1))))

    entries = markers["data"]
    ids = [item.get("id") for item in entries if isinstance(item, dict)]
    result, skipped = [], 0
    for item in entries:
        if not isinstance(item, dict) or item.get("name") not in (LIGHT_CARPET_NAME, DARK_CARPET_NAME):
            continue
        ident, geom = item.get("id"), item.get("geometry")
        if (item.get("type") != "polygon" or not isinstance(ident, str) or not ident
                or ids.count(ident) != 1 or not isinstance(geom, list) or len(geom) != 8
                or not all(type(v) in (int, float) and math.isfinite(v) for v in geom)):
            skipped += 1
            continue
        points = [project(x, y) for x, y in zip(geom[::2], geom[1::2])]
        left, right = min(p[0] for p in points), max(p[0] for p in points)
        top, bottom = min(p[1] for p in points), max(p[1] for p in points)
        tolerance = 0.00001
        corners = [(left, top), (right, top), (right, bottom), (left, bottom)]
        matched = []
        for x, y in points:
            candidates = [i for i, (cx, cy) in enumerate(corners)
                          if abs(x - cx) <= tolerance and abs(y - cy) <= tolerance]
            matched.append(candidates[0] if len(candidates) == 1 else -1)
        if (left < -tolerance or top < -tolerance or right > 100 + tolerance
                or bottom > 100 + tolerance or len(set(matched)) != 4 or -1 in matched
                or any((matched[(i + 1) % 4] - matched[i]) % 4 not in (1, 3) for i in range(4))):
            skipped += 1
            continue
        result.append({"marker_id": ident, "type": "dark" if item["name"] == DARK_CARPET_NAME else "light",
                       "left": max(0, left), "top": max(0, top),
                       "right": min(100, right), "bottom": min(100, bottom)})
    return result, skipped


def build_editor_data(archive: bytes, map_id: str) -> dict:
    """Return an authenticated response without exposing storage credentials."""
    revision = editor_revision(archive, map_id)
    frame, identity = prepare_combo_frame(archive)
    if identity != map_id:
        raise ValueError("Map identity changed")
    rectangles, skipped = editor_rectangles(frame)
    image = render_combo_map(frame, show_carpet=False)
    return {"map_id": map_id, "revision": revision, "rectangles": rectangles,
            "unsupported_count": skipped, "image": base64.b64encode(image).decode("ascii")}


def download_editor_data(bucket, resource, region, policy, map_id):
    """Download and render in the executor."""
    return build_editor_data(_download_combo_archive(bucket, resource, region, policy), map_id)


def check_editor_revision(archive, map_id, revision, selected, carpet_type, removing):
    """Reject stale maps and selections the card cannot safely edit."""
    if editor_revision(archive, map_id) != revision:
        raise StaleEditorError("Map changed. Reload the editor before saving")
    frame, _ = prepare_combo_frame(archive)
    rectangles, _ = editor_rectangles(frame)
    if selected and not any(
        r["marker_id"] == selected and (removing or r["type"] == carpet_type)
        for r in rectangles
    ):
        raise ValueError("Selected rectangle is no longer editable")


def verify_editor_markers(bucket, resource, region, policy, map_id, expected, marker_id):
    """Check the requested marker without depending on unrelated metadata or order."""
    actual = read_markers(_download_combo_archive(bucket, resource, region, policy), map_id)
    wanted = [m for m in expected["data"] if m.get("id") == marker_id]
    found = [m for m in actual["data"] if m.get("id") == marker_id]
    if not wanted:
        return not found
    if len(wanted) != 1 or len(found) != 1:
        return False
    target, saved = wanted[0], found[0]
    if any(target.get(key) != saved.get(key) for key in ("type", "name")):
        return False
    a, b = target.get("geometry"), saved.get("geometry")
    return (
        isinstance(a, list) and isinstance(b, list) and len(a) == len(b) == 8
        and all(type(x) in (int, float) and type(y) in (int, float)
                and math.isfinite(x) and math.isfinite(y)
                and math.isclose(x, y, rel_tol=0, abs_tol=0.0001)
                for x, y in zip(a, b))
    )
