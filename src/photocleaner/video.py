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

from contextlib import contextmanager
from contextvars import ContextVar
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
    "prores": "ProRes: needs Apple's encoder, which could not be built on this Mac",
    "slomo": "Slow motion: needs Apple's encoder, which could not be built on this Mac",
    "multitrack": "More than one video track",
    "cinematic": "Cinematic with no finished version on the phone: converting would lose the depth data",
    "spatial": "Spatial: converting would lose the second eye",
    "edited": "Edited in Photos, with no edited file of its own to work from",
}
SDR_TRANSFERS = ("bt709", "smpte170m", "bt470bg", "iec61966-2-1")


def _ladder(short: int) -> float:
    return next(mbps for edge, mbps in LADDER if short >= edge)


def _busy(fps: float) -> float:
    """How much more than the 30 fps rate a faster clip is given. Frames closer together in time
    look more alike, so the rate grows far more slowly than the number of frames."""
    return 3.0 if fps >= 200 else 2.2 if fps >= 100 else 1.5 if fps > 31 else 1.0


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


# The same rule as flagged(), for picking these clips out of the index.
FLAGGED_SQL = ("(video_class IN ('prores','slomo') OR (video_class='edited' AND subtypes NOT LIKE '%spatial%' "
               "AND (rendered_bytes > 0 OR subtypes LIKE '%slomo%')))")


# A video the Camera cropped by itself and nothing more: shot from Photo mode, where the sensor's full
# 4:3 frame is kept behind the shape you chose.
CROPPED_SQL = ("(video_class='edited' AND rendered_bytes > 0 AND edit_by='camera' AND edit_ops='Crop' AND subtypes NOT LIKE '%spatial%' "
               "AND subtypes NOT LIKE '%cinematic%' AND subtypes NOT LIKE '%slomo%')")


def flagged(asset: dict) -> str | None:
    """Left alone unless the owner says otherwise, and which kind: 'cropped', 'edited', 'cinematic', 'slomo' or 'prores'.

    Never suggested and never counted as a saving. Each is offered with what it gives up said plainly.
      * A clip edited in Photos, a Cinematic clip, a slow-motion clip whose slow part was adjusted:
        the phone keeps two files, the untouched original and the finished version it shows. The
        finished version can stand in for both; the way back to the original is what goes.
      * 'cropped' is the commonest of those by far: nobody edited it. The Camera cropped the sensor's
        4:3 frame to the chosen shape as it recorded, and the phone's own record of the edit says so.
        Until that record has been read, such a clip counts as 'edited'.
      * A slow-motion clip with only its original: every frame can be kept at a lower rate.
      * A ProRes clip: one very large file made for editing, which can become an ordinary HEVC clip."""
    cls, subs = asset.get("video_class"), asset.get("subtypes") or ""
    if cls in ("prores", "slomo"):
        return cls
    if cls != "edited" or "spatial" in subs:
        return None
    special = "cinematic" if "cinematic" in subs else "slomo" if "slomo" in subs else None
    if asset.get("rendered_bytes"):
        camera_crop = asset.get("edit_by") == "camera" and asset.get("edit_ops") == "Crop"
        return special or ("cropped" if camera_crop else "edited")
    return "slomo" if special == "slomo" else None


def overridable(asset: dict) -> bool:
    return flagged(asset) is not None


def shown_file(asset: dict) -> bool:
    """True where the phone holds a finished version beside the original, which is what any option works from."""
    return flagged(asset) in ("cropped", "edited", "cinematic", "slomo") and bool(asset.get("rendered_bytes"))


def encode_class(real: dict) -> str | None:
    """How a fetched file has to be encoded, whatever kind of clip it belongs to: 'hdr', 'sdr', or
    None where its colour is not something this build knows how to keep (Apple Log, for one)."""
    if real.get("video_tracks") != 1:
        return None
    if real.get("dolby_vision") or real.get("transfer") in HDR_TRANSFERS:
        return "hdr"
    if real.get("transfer") in SDR_TRANSFERS or (real.get("transfer") is None and real.get("codec") == "h264"):
        return "sdr"
    return None


FPS_NAMES = (24, 25, 30, 48, 50, 60, 120, 240)


def tags(asset: dict) -> list[str]:
    """How a clip was shot, in a few words each: ['Quick video', '1080p', '30 fps', 'H.264', 'cropped by camera'].

    Worked out from what the phone reports, so only what is known is said."""
    subs, cls = asset.get("subtypes") or "", asset.get("video_class")
    w, h, fps = asset.get("width") or 0, asset.get("height") or 0, asset.get("fps") or 0
    short, long = min(w, h), max(w, h)
    kind = flagged(asset)
    out = []
    if "screen_recording" in subs or asset.get("source") == "screen recording":
        out.append("Screen recording")
    elif "cinematic" in subs or cls == "cinematic":
        out.append("Cinematic")
    elif "slomo" in subs or cls == "slomo" or fps >= 100:
        out.append("Slo-mo")
    elif "timelapse" in subs:
        out.append("Time-lapse")
    elif "spatial" in subs or cls == "spatial":
        out.append("Spatial")
    elif (short, long) == (1440, 1920) or kind == "cropped":
        out.append("Quick video")       # held shutter in Photo mode: the sensor's 4:3 frame
    if cls == "prores":
        out.append("ProRes")
    if kind == "cropped" and (short, long) == (1440, 1920):
        out.append("1080p")             # what you see once the Camera's crop to 16:9 is applied
    elif short:
        out.append("4K" if short >= 2160 else "1080p" if short == 1080 else "720p" if short == 720
                   else "4:3" if (short, long) == (1440, 1920) else f"{w}×{h}")
    if fps:
        near = min(FPS_NAMES, key=lambda f: abs(f - fps))
        out.append(f"{near if abs(near - fps) <= max(2, near * 0.12) else round(fps)} fps")
    if cls == "hdr":
        out.append("HDR")
    codec = (asset.get("codec") or "").lower()
    if codec in ("avc1", "h264"):
        out.append("H.264")
    elif codec in ("hvc1", "hev1", "hevc", "dvh1", "dvhe"):
        out.append("HEVC")
    if kind == "cropped":
        out.append("cropped by camera")
    elif kind == "edited":
        out.append("edited by you" if asset.get("edit_by") == "photos" else "edited")
    return out


def _as_seen(asset: dict) -> dict:
    """A two-file clip, described by its finished version: that is the file any option would work from.

    Its codec and rate are not known until it is fetched, so they are worked out from its size. A
    slow-motion clip's finished version does not run at the frame rate it was shot at, so that is unknown too."""
    seen = {**asset, "bytes": asset["rendered_bytes"], "bitrate": None, "codec": None}
    kind = flagged(asset)
    if kind == "slomo":
        seen["fps"] = None
    w, h = asset.get("width") or 0, asset.get("height") or 0
    if kind == "cropped" and (min(w, h), max(w, h)) == (1440, 1920):
        # The index holds the sensor's 4:3 frame; what plays, and what any option works from, is the 16:9 crop.
        seen["width"], seen["height"] = (1080, 1920) if h > w else (1920, 1080)
    return seen


AS_IS = {
    "cropped": ("Keep the version you see",
                "No re-encoding: the clip looks exactly as it does now. Only the full 4:3 frame behind it goes, so it can no longer be un-cropped."),
    "edited": ("Keep the edited version as it is",
               "No re-encoding: the clip looks exactly as it does now. Only the unedited original goes."),
    "cinematic": ("Keep it as it looks now",
                  "No re-encoding: the blur and focus stay exactly as they are now. The original with its depth data goes."),
    "slomo": ("Keep it as it plays now",
              "No re-encoding: the slow part stays exactly where it is now. The full-speed original goes."),
}
AGAIN = {
    "cropped": ("Re-encode the version you see",
                "Same size and frame rate. The clip you see is encoded again, smaller, and the full 4:3 frame behind it goes."),
    "edited": ("Re-encode the edited version",
               "Same size and frame rate. The edited version is encoded again, smaller, and the unedited original goes."),
    "cinematic": ("Re-encode it as it looks now",
                  "Same size and frame rate. The clip as it looks now is encoded again, smaller, and the original with its depth data goes."),
    "slomo": ("Re-encode it as it plays now",
              "Same size, every frame kept. The clip as it plays now is encoded again, smaller, and the full-speed original goes."),
}


def plan(asset: dict, key: str) -> dict | None:
    """What one option would do to this clip: target size, frame rate and bitrate."""
    short, fps, src_mbps, h264 = _facts(asset)
    res, _, cap = key.partition("@")
    target = short if res == "source" else int(res)
    if target > short or (cap and fps <= 31):
        return None
    out_fps = 30.0 if cap else fps
    mbps = _ladder(target) * _busy(out_fps)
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
    kind = flagged(asset)
    seen = shown_file(asset)
    encodable = convertible(asset) or bool(kind and helper())   # a flagged kind is only ever encoded by Apple's writer
    if not encodable and not seen:
        return []
    whole = asset["bytes"]          # what the phone holds for it now, and so what a saving is measured against
    out = []
    if seen:
        asset = _as_seen(asset)
        out.append({"key": "asis", "label": AS_IS[kind][0], "detail": AS_IS[kind][1],
                    "est_bytes": asset["bytes"], "saving": round(1 - asset["bytes"] / whole, 3) if whole else 0,
                    "worth": True})
    hdr = asset.get("video_class") == "hdr"
    short, fps, _, h264 = _facts(asset)
    rate = f"{fps:.0f} fps" if asset["fps"] else "frame rate"
    slow = fps >= 100               # shot to be slowed down
    w, h = asset["width"] or 0, asset["height"] or 0
    for res in ("source", "1080", "720") if encodable else ():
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
            if res == "source" and not cap and seen:
                label, detail = AGAIN[kind]
            elif res == "source" and not cap and kind == "prores":
                label = "Convert to HEVC"
                detail = f"Same {w}×{h} at {fps:.0f} fps. ProRes becomes HEVC, the format the phone normally records in."
            elif res == "source" and not cap and slow:
                label = "Re-encode, every frame kept"
                detail = f"Same {w}×{h} with all {fps:.0f} frames a second, so it can still be slowed down."
            elif res == "source" and not cap and hdr:
                label = "Same size and frame rate"
                detail = f"Same {w}×{h} at {fps:.0f} fps, fewer bits a second."
            elif res == "source" and not cap:
                label = "Re-encode only"
                detail = f"Same {w}×{h} at {fps:.0f} fps. Only the encoding changes" + \
                    (" (H.264 to HEVC)." if h264 else "; it is already HEVC, so little to gain.")
            else:
                label = (f"{res}p" if p["scaled"] else "Same size") + (", 30 fps" if cap else "")
                parts = ([f"{w}×{h} to {size}"] if p["scaled"] else []) + \
                    ([f"{fps:.0f} to 30 fps"] if cap else [f"{rate} kept"])
                detail = ", ".join(parts) + "."
                if cap and slow:
                    detail += " It becomes a normal-speed clip: no slow motion any more."
            worth = est <= 0.8 * asset["bytes"]
            if res == "source" and not cap:
                # A clip already at or below the target for its size has no spare bits to give up.
                src_mbps = _facts(asset)[2]
                worth = worth and src_mbps > _ladder(short) * _busy(fps) * 1.2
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
        return None  # a flagged clip has options, but none is ever suggested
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
    if flagged(asset) and (helper() or shown_file(asset)):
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


_checkpoint = ContextVar("encode_checkpoint", default=None)


@contextmanager
def interruptible(checkpoint):
    token = _checkpoint.set(checkpoint)
    try:
        yield
    finally:
        _checkpoint.reset(token)


def _run(cmd: list[str], max_file_bytes: int | None = None) -> subprocess.CompletedProcess:
    if max_file_bytes:
        # Apply the kernel limit in the child, without preexec_fn in the threaded engine.
        limit = ("import os,resource,sys; n=int(sys.argv[1]); "
                 "resource.setrlimit(resource.RLIMIT_FSIZE,(n,n)); os.execvp(sys.argv[2],sys.argv[2:])")
        cmd = [sys.executable, "-c", limit, str(max_file_bytes), *cmd]
    check = _checkpoint.get()
    if not check:
        return subprocess.run(cmd, capture_output=True, text=True)
    check()
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as child:
        try:
            while True:
                try:
                    stdout, stderr = child.communicate(timeout=0.25)
                    return subprocess.CompletedProcess(cmd, child.returncode, stdout, stderr)
                except subprocess.TimeoutExpired:
                    check()
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate()


def shrink(src: Path, out: Path, asset: dict, preset: str) -> dict:
    """Encode a smaller copy and check it. Returns status 'ready', 'discarded' or 'failed'."""
    started = time.time()
    if preset == "asis":
        # The finished version of a two-file clip, taken exactly as the phone holds it. Nothing is encoded.
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, out)
        if _sha(out) != _sha(src):
            out.unlink(missing_ok=True)
            return {"status": "failed", "detail": "The copy does not match the file it was made from.",
                    "seconds": time.time() - started}
        return {"status": "ready", "out_bytes": out.stat().st_size, "seconds": time.time() - started,
                "detail": "The version the phone shows, byte for byte as the phone holds it. Nothing was re-encoded."}
    p = plan(asset, preset)
    if not p:
        return {"status": "failed", "detail": "That option does not apply to this clip.", "seconds": 0}
    out.parent.mkdir(parents=True, exist_ok=True)
    hdr = asset.get("video_class") == "hdr"
    # HDR clips and every flagged kind go through Apple's writer or not at all: it is the one that
    # keeps Dolby Vision, the phone's data tracks and each frame's own timing.
    bounded = _checkpoint.get() is not None
    strict = bounded or hdr or bool(asset.get("apple_only"))
    tool, told, enc = helper(), {}, None
    output_limit = src.stat().st_size if bounded else None
    if tool:
        run = _run([str(tool), str(src), str(out), str(int(p["mbps"] * 1e6)), "30" if p["capped"] else "0",
                    str(p["target_short"]) if p["scaled"] else "0"], max_file_bytes=output_limit or src.stat().st_size + (1 << 20))
        try:
            told = json.loads(run.stdout.strip().splitlines()[-1]) if run.stdout.strip() else {}
        except ValueError:
            told = {}
        if run.returncode != 0 or told.get("status") != "ok":
            out.unlink(missing_ok=True)
            told = {"failed": (told.get("error") or run.stderr.strip())[-300:] or "Apple's encoder stopped."}
    if strict and (not tool or "failed" in told):
        # Never handed to the fallback: an HDR clip would come back without its Dolby Vision.
        return {"status": "failed", "seconds": time.time() - started, "detail": told.get("failed") or (
            NOT_CONVERTIBLE["hdr"] if hdr else "Needs Apple's encoder, which could not be built on this Mac.")}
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
                        "-map_metadata", "0", "-movflags", "+faststart+use_metadata_tags", str(out)], max_file_bytes=output_limit)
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
        if new["audio_tracks"] != (asset["audio_tracks"] or 0):
            problems.append("audio track count changed")
        if (new["width"] > new["height"]) != ((asset["width"] or 0) > (asset["height"] or 0)):
            problems.append("orientation changed")
        if asset.get("apple_only"):
            # Slow motion lives or dies by its frames: none may go missing unless that was the choice.
            was_n, new_n = media.frame_count(src), media.frame_count(out)
            if p["capped"]:
                if new["fps"] and new["fps"] > 33:
                    problems.append(f"still runs at {new['fps']:.0f} frames a second")
            elif not was_n or abs(was_n - new_n) > 1:
                problems.append(f"has {new_n} frames where the original has {was_n}")
        if hdr:
            # The whole point: it must still be HDR, 10-bit, and carry Dolby Vision if the original did.
            was = media.analyse_video(src, None)
            if new.get("transfer") not in HDR_TRANSFERS or new.get("transfer") != was.get("transfer"):
                problems.append("is no longer HDR")
            if was.get("dolby_vision") and not new.get("dolby_vision"):
                problems.append("lost its Dolby Vision")
        if strict and told.get("tracks_not_copied"):
            problems.append("some of the phone's tracks could not be copied")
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
