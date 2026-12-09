"""Reading media files. Everything here opens inputs read-only."""
from __future__ import annotations

import calendar
import datetime as dt
import hashlib
import io
import json
import re
import subprocess
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except ImportError:  # HEIC files are then recorded with checksums only
    pass

RAW_EXT = {".dng"}
IMAGE_EXT = {".jpg", ".jpeg", ".heic", ".heif", ".png", ".gif", ".tif", ".tiff", ".webp"} | RAW_EXT
VIDEO_EXT = {".mov", ".mp4", ".m4v"}
SIDECAR_EXT = {".aae", ".xmp"}

PREVIEW_EDGE = 640
HASH_SIZE = 16  # 16 x 16 = 256-bit fingerprint


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(chunk):
            h.update(block)
    return h.hexdigest()


# ---------------------------------------------------------------- images

@lru_cache(maxsize=4)
def _dct_matrix(n: int) -> np.ndarray:
    k = np.arange(n)[:, None]
    x = np.arange(n)[None, :]
    m = np.cos(np.pi * (2 * x + 1) * k / (2 * n))
    m[0] *= 1 / np.sqrt(2)
    return m * np.sqrt(2 / n)


def phash(img: Image.Image) -> str:
    """256-bit perceptual fingerprint, hex. Stable under resizing and re-compression."""
    n = HASH_SIZE * 4
    a = np.asarray(img.convert("L").resize((n, n), Image.LANCZOS), dtype=np.float64)
    d = _dct_matrix(n)
    low = (d @ a @ d.T)[:HASH_SIZE, :HASH_SIZE]
    return np.packbits((low > np.median(low)).flatten()).tobytes().hex()


def sharpness(img: Image.Image) -> float:
    """Variance of a Laplacian at a fixed size. Higher is sharper. Only comparable within a group."""
    g = img.convert("L")
    g.thumbnail((512, 512))
    a = np.asarray(g, dtype=np.float64)
    if a.shape[0] < 3 or a.shape[1] < 3:
        return 0.0
    lap = a[1:-1, :-2] + a[1:-1, 2:] + a[:-2, 1:-1] + a[2:, 1:-1] - 4 * a[1:-1, 1:-1]
    return float(lap.var())


def _wall_epoch(d: dt.datetime) -> float:
    """Capture times are compared as wall-clock time, so the zone is dropped on purpose."""
    return calendar.timegm(d.replace(tzinfo=None).timetuple()) + d.microsecond / 1e6


def _exif_time(exif) -> float | None:
    try:
        sub = exif.get_ifd(0x8769)
    except Exception:
        sub = {}
    raw = sub.get(36867) or sub.get(36868) or exif.get(306)
    if not raw:
        return None
    try:
        return _wall_epoch(dt.datetime.strptime(str(raw).strip()[:19], "%Y:%m:%d %H:%M:%S"))
    except ValueError:
        return None


def _exif_gps(exif) -> tuple[float, float] | None:
    try:
        g = exif.get_ifd(0x8825)
        lat = sum(float(v) / 60**i for i, v in enumerate(g[2]))
        lon = sum(float(v) / 60**i for i, v in enumerate(g[4]))
    except Exception:
        return None
    if str(g.get(1, "N")).upper().startswith("S"):
        lat = -lat
    if str(g.get(3, "E")).upper().startswith("W"):
        lon = -lon
    if lat == 0 and lon == 0:
        return None
    return lat, lon


def analyse_image(path: Path, preview_path: Path | None) -> dict:
    """Metadata, fingerprint and preview for one image. Raises if the file cannot be decoded."""
    with Image.open(path) as im:
        exif = im.getexif()
        info = {
            "taken_at": _exif_time(exif),
            "camera": " ".join(str(exif.get(t, "")).strip() for t in (271, 272)).strip() or None,
        }
        gps = _exif_gps(exif)
        if gps:
            info["lat"], info["lon"] = gps
        upright = ImageOps.exif_transpose(im)
        info["width"], info["height"] = upright.size
        rgb = upright.convert("RGB")
    info["phash"] = phash(rgb)
    info["sharp"] = sharpness(rgb)
    if preview_path is not None:
        rgb.thumbnail((PREVIEW_EDGE, PREVIEW_EDGE))
        preview_path.parent.mkdir(parents=True, exist_ok=True)
        rgb.save(preview_path, "JPEG", quality=80)
    if path.suffix.lower() == ".png" and not info["camera"]:
        info["source"] = "screenshot"
    else:
        info["source"] = "camera" if info["camera"] else "saved"
    return info


def full_jpeg(path: Path, edge: int = 2400) -> bytes:
    """A large JPEG made in memory for the compare screen. Nothing is written to disk."""
    with Image.open(path) as im:
        rgb = ImageOps.exif_transpose(im).convert("RGB")
    rgb.thumbnail((edge, edge))
    buf = io.BytesIO()
    rgb.save(buf, "JPEG", quality=88)
    return buf.getvalue()


# ---------------------------------------------------------------- videos

def ffprobe(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True, timeout=120,
    )
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip() or "ffprobe failed")
    return json.loads(out.stdout)


def edit_record(path: Path) -> tuple[str, str]:
    """Who edited an item and how, from the small record the phone keeps beside it: ('camera', 'Crop').

    The Camera app writes one itself when it crops what the sensor saw to the shape you chose; Photos
    writes one when you trim, crop or filter by hand. '?' where the record cannot be read."""
    import plistlib
    import zlib
    try:
        record = plistlib.loads(path.read_bytes())
    except Exception:
        return "?", "?"
    bundle = str(record.get("adjustmentEditorBundleID") or "")
    by = {"com.apple.camera": "camera", "com.apple.mobileslideshow": "photos", "com.apple.Photos": "photos"}.get(bundle, bundle or "?")
    try:
        steps = json.loads(zlib.decompress(record["adjustmentData"], -15)).get("adjustments", [])
        ops = "+".join(str(s.get("identifier") or "?") for s in steps if s.get("enabled", True))
    except Exception:
        ops = "?"   # slow motion and Cinematic keep theirs in another form
    return by, ops


def frame_count(path: Path) -> int:
    """How many pictures the first video track holds, counted rather than read from the header."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries", "stream=nb_read_packets",
         "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=600)
    digits = out.stdout.strip().strip(",")
    return int(digits) if digits.isdigit() else 0


def _rate(text: str | None) -> float | None:
    if not text or text in ("0/0", "N/A"):
        return None
    num, _, den = text.partition("/")
    try:
        return float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        return None


def _video_time(tags: dict) -> float | None:
    local = tags.get("com.apple.quicktime.creationdate")
    if local:  # carries the local wall-clock time plus an offset
        m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)", local)
        if m:
            return _wall_epoch(dt.datetime.fromisoformat(m.group(1)))
    utc = tags.get("creation_time")
    if utc:
        try:
            return _wall_epoch(dt.datetime.fromisoformat(utc.replace("Z", "+00:00")))
        except ValueError:
            return None
    return None


def _video_gps(tags: dict) -> tuple[float, float] | None:
    loc = tags.get("com.apple.quicktime.location.ISO6709") or tags.get("location")
    m = re.match(r"([+-]\d+(?:\.\d+)?)([+-]\d+(?:\.\d+)?)", loc or "")
    return (float(m.group(1)), float(m.group(2))) if m else None


def classify_video(v: dict) -> str:
    """Which conversion class a clip belongs to. Only 'sdr' may be converted in this build."""
    if v["video_tracks"] != 1:
        return "multitrack"
    codec = v["codec"] or ""
    if codec.startswith("prores"):
        return "prores"
    if v["dolby_vision"] or v["transfer"] in ("smpte2084", "arib-std-b67"):
        return "hdr"
    if (v["fps"] or 0) >= 100:
        return "slomo"
    if codec not in ("h264", "hevc"):
        return "unknown"
    if v["transfer"] in ("bt709", "smpte170m", "bt470bg", "iec61966-2-1"):
        return "sdr"
    # Older H.264 clips often carry no colour tag at all and are standard range.
    if v["transfer"] is None and codec == "h264":
        return "sdr"
    return "unknown"


def analyse_video(path: Path, preview_path: Path | None) -> dict:
    probe = ffprobe(path)
    streams = probe.get("streams", [])
    vids = [s for s in streams if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")]
    if not vids:
        raise RuntimeError("no video track")
    v = vids[0]
    fmt = probe.get("format", {})
    tags = {k.lower() if k.lower() == "creation_time" else k: val for k, val in fmt.get("tags", {}).items()}
    side = v.get("side_data_list", [])
    rotation = next((abs(int(s["rotation"])) for s in side if "rotation" in s), 0)
    w, h = int(v.get("width", 0)), int(v.get("height", 0))
    if rotation in (90, 270):
        w, h = h, w
    duration = float(fmt.get("duration") or v.get("duration") or 0)
    info = {
        "width": w, "height": h,
        "duration": duration,
        "codec": v.get("codec_name"),
        "fps": _rate(v.get("avg_frame_rate")) or _rate(v.get("r_frame_rate")),
        "bitrate": int(fmt["bit_rate"]) if fmt.get("bit_rate") else None,
        "transfer": v.get("color_transfer") if v.get("color_transfer") not in (None, "unknown") else None,
        "dolby_vision": any("DOVI" in s.get("side_data_type", "") for s in side),
        "video_tracks": len(vids),
        "audio_tracks": sum(1 for s in streams if s.get("codec_type") == "audio"),
        "taken_at": _video_time(tags),
        "source": "camera" if tags.get("com.apple.quicktime.make") else "saved",
    }
    gps = _video_gps(tags)
    if gps:
        info["lat"], info["lon"] = gps
    info["video_class"] = classify_video(info)
    if preview_path is not None:
        preview_path.parent.mkdir(parents=True, exist_ok=True)
        grab = subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-ss", f"{min(duration * 0.1, 5):.2f}", "-i", str(path),
             "-frames:v", "1", "-vf", f"scale={PREVIEW_EDGE}:{PREVIEW_EDGE}:force_original_aspect_ratio=decrease",
             str(preview_path)],
            capture_output=True, text=True, timeout=120,
        )
        if grab.returncode == 0 and preview_path.exists():
            with Image.open(preview_path) as im:
                info["phash"] = phash(im)
    return info
