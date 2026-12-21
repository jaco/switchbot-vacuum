"""Render the Combo's saved occupancy map without external image libraries."""
from __future__ import annotations

import io
import json
import math
import re
import struct
import unicodedata
import zipfile
import zlib

# Small bitmap lettering used for room names on the generated PNG.
_FONT = {
    "A": "010101111101101", "B": "110101110101110", "C": "011100100100011",
    "D": "110101101101110", "E": "111100110100111", "F": "111100110100100",
    "G": "011100101101011", "H": "101101111101101", "I": "111010010010111",
    "J": "001001001101010", "K": "101101110101101", "L": "100100100100111",
    "M": "101111111101101", "N": "101111111111101", "O": "010101101101010",
    "P": "110101110100100", "Q": "010101101111011", "R": "110101110101101",
    "S": "011100010001110", "T": "111010010010010", "U": "101101101101111",
    "V": "101101101101010", "W": "101101111111101", "X": "101101010101101",
    "Y": "101101010010010", "Z": "111001010100111", "0": "111101101101111",
    "1": "010110010010111", "2": "110001010100111", "3": "110001010001110",
    "4": "101101111001001", "5": "111100110001110", "6": "011100111101111",
    "7": "111001010010010", "8": "111101111101111", "9": "111101111001110",
    " ": "000000000000000", "-": "000000111000000", "?": "110001010000010",
}


def _read_member(archive: zipfile.ZipFile, name: str, limit: int) -> bytes:
    info = archive.getinfo(name)
    if info.file_size > limit:
        raise ValueError("Map member exceeds size limit")
    return archive.read(info)


def _png(width: int, height: int, pixels: bytearray) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(
            ">I", zlib.crc32(kind + data) & 0xFFFFFFFF
        )

    rows = b"".join(b"\0" + pixels[y * width * 3:(y + 1) * width * 3]
                    for y in range(height))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def prepare_combo_frame(data: bytes) -> tuple[bytes, str | None]:
    """Keep only the map members needed for rendering, plus its identity."""
    with zipfile.ZipFile(io.BytesIO(data)) as source:
        members = {
            "refined/map.pgm": _read_member(source, "refined/map.pgm", 1_100_000),
            "refined/map.json": _read_member(source, "refined/map.json", 4096),
            "labels.json": _read_member(source, "labels.json", 2_000_000),
        }
        if "markers.json" in source.namelist():
            members["markers.json"] = _read_member(source, "markers.json", 2_000_000)
        info = json.loads(_read_member(source, "mapinfo.json", 8192)) if "mapinfo.json" in source.namelist() else {}
    identity = info.get("uuid") if isinstance(info, dict) else None
    frame = io.BytesIO()
    with zipfile.ZipFile(frame, "w", compression=zipfile.ZIP_DEFLATED) as target:
        for name, content in members.items():
            target.writestr(name, content)
    return frame.getvalue(), identity if isinstance(identity, str) else None


def rectangle_to_world(
    frame: bytes, left: float, top: float, right: float, bottom: float
) -> list[list[float]]:
    """Convert percentages of the displayed image to four map coordinates."""
    values = (left, top, right, bottom)
    if (not all(type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 100
                for v in values) or left >= right or top >= bottom):
        raise ValueError("Choose a non-empty rectangle within the map")
    with zipfile.ZipFile(io.BytesIO(frame)) as archive:
        pgm = _read_member(archive, "refined/map.pgm", 1_100_000)
        meta = json.loads(_read_member(archive, "refined/map.json", 4096))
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
            or resolution <= 0):
        raise ValueError("Invalid map coordinates")
    c, s = math.cos(origin[2]), math.sin(origin[2])

    def world(x_pct: float, y_pct: float) -> list[float]:
        x = x_pct / 100 * (width - 1) * resolution
        y = (1 - y_pct / 100) * (height - 1) * resolution
        return [origin[0] + c * x - s * y, origin[1] + s * x + c * y]

    return [world(left, top), world(right, top), world(right, bottom), world(left, bottom)]


def render_combo_map(
    data: bytes, track: list | None = None, pose: list | None = None,
    *, show_carpet: bool = True,
) -> bytes:
    """Render the saved map, optional recorded track and last reported pose."""
    if len(data) > 40_000_000:
        raise ValueError("Map archive exceeds size limit")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        pgm = _read_member(archive, "refined/map.pgm", 1_100_000)
        meta = json.loads(_read_member(archive, "refined/map.json", 4096))
        labels = json.loads(_read_member(archive, "labels.json", 2_000_000))
        markers = (json.loads(_read_member(archive, "markers.json", 2_000_000))
                   if "markers.json" in archive.namelist() else {})
    header = re.match(rb"P5\s+(?:#[^\r\n]*[\r\n]+\s*)*(\d+)\s+(\d+)\s+(\d+)\s", pgm)
    if not header:
        raise ValueError("Unsupported occupancy image")
    width, height, maximum = map(int, header.groups())
    if not (1 <= width <= 2048 and 1 <= height <= 2048 and width * height <= 1_000_000
            and maximum == 255):
        raise ValueError("Invalid occupancy dimensions")
    cells = pgm[header.end():]
    if len(cells) != width * height:
        raise ValueError("Invalid occupancy image length")
    origin, resolution = meta.get("origin"), meta.get("resolution")
    if (not isinstance(origin, list) or len(origin) != 3
            or not isinstance(resolution, (float, int)) or not math.isfinite(resolution)
            or resolution <= 0 or not all(isinstance(v, (float, int)) and math.isfinite(v) for v in origin)):
        raise ValueError("Invalid map coordinates")
    # ROS occupancy images start at the top left, world coordinates at the origin.
    c, s = math.cos(origin[2]), math.sin(origin[2])

    def point(x: float, y: float) -> tuple[float, float]:
        dx, dy = x - origin[0], y - origin[1]
        return ((c * dx + s * dy) / resolution,
                height - 1 - (-s * dx + c * dy) / resolution)

    scale = min(4, max(1, 900 // max(width, height)))
    out_w, out_h = width * scale, height * scale
    if out_w * out_h > 4_000_000:
        raise ValueError("Rendered image exceeds size limit")
    palette = [(232, 237, 243)] * 256
    for value in range(0, 100):
        palette[value] = (35, 47, 63)
    for value in range(240, 256):
        palette[value] = (250, 252, 255)
    pixels = bytearray()
    for y in range(height):
        row = b"".join(bytes(palette[v]) * scale for v in cells[y * width:(y + 1) * width])
        for _ in range(scale):
            pixels.extend(row)

    def dot(x: int, y: int, colour: tuple[int, int, int]) -> None:
        if 0 <= x < out_w and 0 <= y < out_h:
            offset = (y * out_w + x) * 3
            pixels[offset:offset + 3] = bytes(colour)

    def line(a: tuple[int, int], b: tuple[int, int], colour=(56, 125, 181), thick=False) -> None:
        x, y = a
        x2, y2 = b
        dx, dy = abs(x2 - x), -abs(y2 - y)
        sx, sy = 1 if x < x2 else -1, 1 if y < y2 else -1
        error = dx + dy
        while True:
            dot(x, y, colour)
            if thick:
                dot(x + 1, y, colour)
                dot(x, y + 1, colour)
            if x == x2 and y == y2:
                break
            twice = 2 * error
            if twice >= dy:
                error += dy
                x += sx
            if twice <= dx:
                error += dx
                y += sy

    entries = labels.get("data", [])
    if not isinstance(entries, list):
        raise ValueError("Invalid room labels")
    captions = []
    for entry in entries[:100]:
        if not isinstance(entry, dict):
            continue
        geom, name = entry.get("geometry"), entry.get("name")
        if (not isinstance(geom, list) or len(geom) < 6 or len(geom) % 2
                or len(geom) > 10000 or not isinstance(name, str)
                or not all(isinstance(v, (float, int)) and math.isfinite(v) for v in geom)):
            continue
        points = [point(x, y) for x, y in zip(geom[::2], geom[1::2])]
        if any(not (-1 <= x <= width and -1 <= y <= height) for x, y in points):
            continue
        scaled = [(round(x * scale), round(y * scale)) for x, y in points]
        for a, b in zip(scaled, scaled[1:] + scaled[:1]):
            line(a, b)
        # Polygon centroid, with a bounding-box fallback for degenerate polygons.
        area = cx = cy = 0.0
        for (x, y), (xx, yy) in zip(scaled, scaled[1:] + scaled[:1]):
            cross = x * yy - xx * y
            area += cross
            cx += (x + xx) * cross
            cy += (y + yy) * cross
        if abs(area) > 0.001:
            cx, cy = cx / (3 * area), cy / (3 * area)
        else:
            cx = sum(x for x, _ in scaled) / len(scaled)
            cy = sum(y for _, y in scaled) / len(scaled)
        label = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().upper()[:20]
        if label:
            captions.append((round(cx), round(cy), label))

    # Persistent carpet markers are stored separately from room labels.
    for marker in (markers.get("data") or [])[:100] if show_carpet else []:
        if not isinstance(marker, dict) or marker.get("type") != "polygon":
            continue
        ident, geom = marker.get("id"), marker.get("geometry")
        if not isinstance(ident, str) or not ident.startswith(("BLACK_CARPET_", "CARPET_")):
            continue
        if (not isinstance(geom, list) or len(geom) != 8 or
                not all(type(v) in (int, float) and math.isfinite(v) for v in geom)):
            continue
        points = [point(x, y) for x, y in zip(geom[::2], geom[1::2])]
        if any(not (-1 <= x <= width and -1 <= y <= height) for x, y in points):
            continue
        scaled = [(round(x * scale), round(y * scale)) for x, y in points]
        for a, b in zip(scaled, scaled[1:] + scaled[:1]):
            line(a, b, (106, 65, 139), thick=True)

    def project(p):
        if (not isinstance(p, (list, tuple)) or len(p) < 2
                or not all(type(v) in (int, float) and math.isfinite(v) for v in p[:2])):
            return None
        x, y = point(p[0], p[1])
        if not (0 <= x < width and 0 <= y < height):
            return None
        return round(x * scale), round(y * scale)

    previous = None
    for sample in (track or [])[:100_000]:
        pixel = project(sample)
        if pixel is None:
            previous = None
            continue
        if previous is not None:
            last, last_pixel = previous
            # Do not join separate segments or bridge large gaps.
            same_segment = len(last) < 5 or len(sample) < 5 or last[4] == sample[4]
            if same_segment and math.hypot(sample[0] - last[0], sample[1] - last[1]) <= 2:
                line(last_pixel, pixel, (28, 133, 91), thick=True)
        previous = sample, pixel

    marker = project(pose)
    if marker is not None:
        x, y = marker
        for yy in range(y - 10, y + 11):
            for xx in range(x - 10, x + 11):
                distance = math.hypot(xx - x, yy - y)
                if distance <= 10:
                    dot(xx, yy, (235, 126, 24) if distance <= 7 else (255, 255, 255))

    font_scale = 2 if out_w >= 400 else 1
    for cx, cy, label in captions:
        label = label[:max(0, (out_w - 6) // (4 * font_scale))]
        if not label:
            continue
        w, h = len(label) * 4 * font_scale + 2, 5 * font_scale + 4
        left = max(0, min(out_w - w, cx - w // 2))
        top = max(0, min(out_h - h, cy - h // 2))
        for y in range(top, top + h):
            for x in range(left, left + w):
                dot(x, y, (237, 245, 253))
        for i, char in enumerate(label):
            glyph = _FONT.get(char, _FONT["?"])
            for pos, bit in enumerate(glyph):
                if bit == "1":
                    for yy in range(font_scale):
                        for xx in range(font_scale):
                            dot(left + 2 + (i * 4 + pos % 3) * font_scale + xx,
                                top + 2 + (pos // 3) * font_scale + yy, (24, 55, 85))
    return _png(out_w, out_h, pixels)
