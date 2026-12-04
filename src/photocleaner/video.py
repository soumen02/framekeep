"""Smaller video copies. The source is only ever read; output goes to the workspace.

A clip can be made smaller in three independent ways, and each option says which it uses:
  * re-encode only   H.264 -> HEVC at the same size and frame rate
  * lower resolution 4K -> 1080p, 1080p -> 720p
  * lower frame rate 60 -> 30 frames a second
Encoding is done by Apple's own writer (tools/hdrcopy), which keeps an HDR clip HDR with its Dolby
Vision, copies the sound and the phone's data tracks across untouched, and carries the date and
camera written in the file. Where that tool cannot be built (no Xcode tools), standard clips fall
back to Apple's hardware encoder driven by ffmpeg, and HDR clips are left alone.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import media

AUDIO_BPS = 128_000
# HEVC megabits per second at up to 30 fps, by the shorter side of the frame. Starting values:
# roughly half of what the iPhone camera itself writes. A blind comparison decides whether they stay.
LADDER = [(2160, 16.0), (1440, 10.0), (1080, 6.0), (720, 3.2), (480, 1.6), (0, 1.0)]
HDR_TRANSFERS = ("arib-std-b67", "smpte2084")
NOT_CONVERTIBLE = {
    "hdr": "HDR or Dolby Vision: needs Apple's encoder, which could not be built on this Mac",
    "prores": "ProRes: left alone for now",
    "slomo": "Slow motion: converting would break its timing",
    "multitrack": "More than one video track",
    "cinematic": "Cinematic: converting would lose the depth data",
    "spatial": "Spatial: converting would lose the second eye",
    "edited": "Edited in Photos: left alone so the edit is not lost",
}


def _ladder(short: int) -> float:
    return next(mbps for edge, mbps in LADDER if short >= edge)


def _facts(asset: dict) -> tuple[int, float, float, bool]:
    short = min(asset["width"] or 0, asset["height"] or 0)
    fps = asset["fps"] or 30
    dur = asset["duration"] or 0
    src_mbps = (asset["bitrate"] or (asset["bytes"] * 8 / dur if dur else 0)) / 1e6
    h264 = (asset["codec"] or "").lower() in ("h264", "avc1")
    return short, fps, src_mbps, h264


_helper: list = []


def helper() -> Path | None:
    """Apple's writer as a small program, built once from tools/hdrcopy and kept. None if it cannot be built."""
    if _helper:
        return _helper[0]
    found = None
    source = Path(__file__).resolve().parents[2] / "tools/hdrcopy/main.swift"
    if sys.platform == "darwin" and shutil.which("swiftc") and source.is_file():
        try:
            cache = Path.home() / "Library/Caches/LocalPhotoCleaner/hdrcopy"
            target = cache / hashlib.sha256(source.read_bytes()).hexdigest()
            if not target.is_file():
                cache.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(dir=cache) as tmp:
                    binary = Path(tmp) / "hdrcopy"
                    subprocess.run(["swiftc", "-O", str(source), "-o", str(binary)], check=True,
                                   capture_output=True, timeout=300)
                    os.replace(binary, target)
            found = target
        except (OSError, subprocess.SubprocessError):
            found = None
    _helper.append(found)
    return found


def convertible(asset: dict) -> bool:
    """Standard clips always; HDR clips when Apple's writer is there to keep them HDR."""
    cls = asset.get("video_class")
    return cls == "sdr" or (cls == "hdr" and helper() is not None)


def overridable(asset: dict) -> bool:
    """Left alone unless the owner says otherwise: a clip edited in Photos.

    The phone keeps two files for such a clip, the unedited original and the edited version it shows.
    The edited version can stand in for both: what you see is kept, the way back to the original is
    not. Never suggested and never counted as a saving; it is offered, with that said plainly.
    Slow motion and Cinematic clips are not offered yet: nobody has checked what their edited version holds."""
    return asset.get("video_class") == "edited" and bool(asset.get("rendered_bytes")) and not asset.get("subtypes")


def _as_seen(asset: dict) -> dict:
    """An edited clip, described by its edited version: that is the file any option would work from.

    Its codec and rate are not known until it is fetched, so they are worked out from its size."""
    return {**asset, "bytes": asset["rendered_bytes"], "bitrate": None, "codec": None}


def plan(asset: dict, key: str) -> dict | None:
    """What one option would do to this clip: target size, frame rate and bitrate."""
    short, fps, src_mbps, h264 = _facts(asset)
    res, _, cap = key.partition("@")
    target = short if res == "source" else int(res)
    if target > short or (cap and fps <= 31):
        return None
    out_fps = 30.0 if cap else fps
    mbps = _ladder(target) * (1.5 if out_fps > 31 else 1)
    if res == "source" and not cap and asset.get("video_class") == "hdr":
        # The recipe the owner compared by eye on a real 1080p60 Dolby Vision clip and accepted:
        # same size, same frame rate, the plain ladder rate (9 Mbps at 60 fps).
        mbps = min(mbps, src_mbps * 0.8) if src_mbps else mbps
    elif res == "source" and not cap:
        # Nothing visible should change, so aim higher and lean on HEVC needing about half of H.264's bits.
        mbps = min(mbps * 1.3, src_mbps * (0.55 if h264 else 0.8)) if src_mbps else mbps * 1.3
    elif src_mbps:
        mbps = min(mbps, src_mbps * 0.9)
    return {"target_short": target, "fps": out_fps, "mbps": max(mbps, 0.3), "scaled": target < short, "capped": bool(cap)}


def options(asset: dict) -> list[dict]:
    """Every way this clip could be made smaller, with an estimate for each. Empty if it is left alone."""
    edited = overridable(asset)
    if not convertible(asset) and not edited:
        return []
    whole = asset["bytes"]          # what the phone holds for it now, and so what a saving is measured against
    out = []
    if edited:
        asset = _as_seen(asset)
        out.append({"key": "asis", "label": "Keep the edited version as it is",
                    "detail": "No re-encoding: the clip looks exactly as it does now. Only the unedited original goes.",
                    "est_bytes": asset["bytes"], "saving": round(1 - asset["bytes"] / whole, 3) if whole else 0,
                    "worth": True})
    hdr = asset.get("video_class") == "hdr"
    short, fps, _, h264 = _facts(asset)
    w, h = asset["width"] or 0, asset["height"] or 0
    for res in ("source", "1080", "720"):
        if res != "source" and short <= int(res) * 1.05:
            continue
        for cap in ("", "@30"):
            p = plan(asset, res + cap)
            if not p:
                continue
            scale = p["target_short"] / short if short else 1
            size = f"{round(w * scale / 2) * 2}×{round(h * scale / 2) * 2}"
            est = int((p["mbps"] * 1e6 + AUDIO_BPS) * (asset["duration"] or 0) / 8)
            saving = 1 - est / whole if whole else 0
            if res == "source" and not cap and hdr:
                label = "Same size and frame rate"
                detail = f"Same {w}×{h} at {fps:.0f} fps, fewer bits a second."
            elif res == "source" and not cap and edited:
                label = "Re-encode the edited version"
                detail = "Same size and frame rate. The edited version is encoded again, smaller, and the unedited original goes."
            elif res == "source" and not cap:
                label = "Re-encode only"
                detail = f"Same {w}×{h} at {fps:.0f} fps. Only the encoding changes" + \
                    (" (H.264 to HEVC)." if h264 else "; it is already HEVC, so little to gain.")
            else:
                label = (f"{res}p" if p["scaled"] else "Same size") + (", 30 fps" if cap else "")
                parts = ([f"{w}×{h} to {size}"] if p["scaled"] else []) + \
                    ([f"{fps:.0f} to 30 fps"] if cap else [f"{fps:.0f} fps kept"])
                detail = ", ".join(parts) + "."
            worth = est <= 0.8 * asset["bytes"]
            if res == "source" and not cap:
                # A clip already at or below the target for its size has no spare bits to give up.
                src_mbps = _facts(asset)[2]
                worth = worth and src_mbps > _ladder(short) * (1.5 if fps > 31 else 1) * 1.2
            if hdr:
                detail += " HDR and Dolby Vision kept."
            out.append({"key": res + cap, "label": label, "detail": detail, "est_bytes": est,
                        "saving": round(saving, 3), "worth": worth})
    return out


def default_option(asset: dict) -> dict | None:
    """The option suggested when you have not chosen.

    A standard clip: 1080p if it is larger, otherwise re-encode only. An HDR clip: same size and
    frame rate at a lower rate, which keeps the most for editing later; failing that, the smallest step down."""
    if not convertible(asset):
        return None  # an edited clip has options, but none is ever suggested
    opts = {o["key"]: o for o in options(asset)}
    if asset.get("video_class") == "hdr":
        return next((o for o in opts.values() if o["worth"]), None) if not (opts.get("source") or {}).get("worth") \
            else opts["source"]
    pick = opts.get("1080") or opts.get("source")
    return pick if pick and pick["worth"] else None


def chosen_option(asset: dict, preset: str | None) -> dict | None:
    """The option a staged clip will use: the one chosen, else the suggested one, else the gentlest there is."""
    opts = options(asset)
    return next((o for o in opts if o["key"] == preset), None) or default_option(asset) or (opts[0] if opts else None)


def why_not(asset: dict) -> str | None:
    if overridable(asset):
        return None
    if not convertible(asset):
        return NOT_CONVERTIBLE.get(asset.get("video_class") or "", "Format not recognised")
    return None if default_option(asset) else "Already efficient: little to gain for a visible loss"


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True)


def shrink(src: Path, out: Path, asset: dict, preset: str) -> dict:
    """Encode a smaller copy and check it. Returns status 'ready', 'discarded' or 'failed'."""
    started = time.time()
    if preset == "asis":
        # The edited version of a clip, taken exactly as the phone holds it. Nothing is encoded.
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, out)
        if _sha(out) != _sha(src):
            out.unlink(missing_ok=True)
            return {"status": "failed", "detail": "The copy does not match the file it was made from.",
                    "seconds": time.time() - started}
        return {"status": "ready", "out_bytes": out.stat().st_size, "seconds": time.time() - started,
                "detail": "The edited version, byte for byte as the phone holds it. Nothing was re-encoded."}
    p = plan(asset, preset)
    if not p:
        return {"status": "failed", "detail": "That option does not apply to this clip.", "seconds": 0}
    out.parent.mkdir(parents=True, exist_ok=True)
    hdr = asset.get("video_class") == "hdr"
    tool, told, enc = helper(), {}, None
    if tool:
        run = _run([str(tool), str(src), str(out), str(int(p["mbps"] * 1e6)), "30" if p["capped"] else "0",
                    str(p["target_short"]) if p["scaled"] else "0"])
        try:
            told = json.loads(run.stdout.strip().splitlines()[-1]) if run.stdout.strip() else {}
        except ValueError:
            told = {}
        if run.returncode != 0 or told.get("status") != "ok":
            out.unlink(missing_ok=True)
            told = {"failed": (told.get("error") or run.stderr.strip())[-300:] or "Apple's encoder stopped."}
    if hdr and (not tool or "failed" in told):
        # An HDR clip is never handed to the fallback: it would come back without its Dolby Vision.
        return {"status": "failed", "detail": told.get("failed") or NOT_CONVERTIBLE["hdr"], "seconds": time.time() - started}
    if not tool or "failed" in told:
        filters = []
        if p["scaled"]:
            t = p["target_short"]
            filters.append(f"scale='if(gt(iw,ih),-2,{t})':'if(gt(iw,ih),{t},-2)'")
        if p["capped"]:
            filters.append("fps=30")
        vf = ["-vf", ",".join(filters)] if filters else []
        for encoder in (["-c:v", "hevc_videotoolbox", "-b:v", f"{p['mbps']:.2f}M"],
                        ["-c:v", "libx265", "-b:v", f"{p['mbps']:.2f}M", "-preset", "medium"]):
            enc = _run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-map", "0:v:0", "-map", "0:a:0?",
                        *vf, *encoder, "-tag:v", "hvc1", "-c:a", "aac", "-b:a", "128k",
                        "-map_metadata", "0", "-movflags", "+faststart+use_metadata_tags", str(out)])
            if enc.returncode == 0:
                break
        else:
            out.unlink(missing_ok=True)
            return {"status": "failed", "detail": enc.stderr.strip()[-300:], "seconds": time.time() - started}

    problems = []
    try:
        new = media.analyse_video(out, None)
    except Exception as exc:
        new, problems = None, [f"cannot be read back: {exc}"]
    if new:
        drift = abs(new["duration"] - (asset["duration"] or 0))
        if drift > max(2 / p["fps"], 0.05):
            problems.append(f"duration differs by {drift:.3f} s")
        if (new["audio_tracks"] > 0) != ((asset["audio_tracks"] or 0) > 0):
            problems.append("audio track missing")
        if (new["width"] > new["height"]) != ((asset["width"] or 0) > (asset["height"] or 0)):
            problems.append("orientation changed")
        if hdr:
            # The whole point: it must still be HDR, 10-bit, and carry Dolby Vision if the original did.
            was = media.analyse_video(src, None)
            if new.get("transfer") not in HDR_TRANSFERS or new.get("transfer") != was.get("transfer"):
                problems.append("is no longer HDR")
            if was.get("dolby_vision") and not new.get("dolby_vision"):
                problems.append("lost its Dolby Vision")
            if told.get("tracks_not_copied"):
                problems.append("some of the phone's data tracks could not be copied")
        decode = _run(["ffmpeg", "-v", "error", "-i", str(out), "-map", "0:v:0", "-f", "null", "-"])
        # A phone clip's frames are not perfectly evenly spaced, and the checker grumbles about that
        # for the original too. Only a real decoding fault counts.
        faults = [line for line in decode.stderr.splitlines() if line.strip() and "non monotonically increasing dts" not in line]
        if decode.returncode != 0 or faults:
            problems.append("does not decode cleanly")
    seconds = time.time() - started
    if problems:
        out.unlink(missing_ok=True)
        return {"status": "failed", "detail": "; ".join(problems), "seconds": seconds}
    size = out.stat().st_size
    if size >= asset["bytes"]:
        out.unlink(missing_ok=True)
        return {"status": "discarded", "detail": "The copy came out no smaller, so it was discarded.",
                "seconds": seconds, "out_bytes": size}
    return {"status": "ready", "out_bytes": size, "seconds": seconds,
            "detail": f"{new['width']}×{new['height']}, {new['fps']:.0f} fps, decodes fully, duration and audio match"
                      + (", HDR and Dolby Vision kept" if hdr and new.get("dolby_vision") else ", HDR kept" if hdr else "")
                      + (", made by Apple's encoder" if told.get("status") == "ok" else "")}
