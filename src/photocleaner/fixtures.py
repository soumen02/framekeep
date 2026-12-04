"""A small made-up library with known structure, for the demo and the tests. No real photos."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw


def scene(seed: int, size=(1200, 900), shift=(0, 0), nudge: int = 0) -> Image.Image:
    """A distinct picture per seed. `shift` and `nudge` imitate the next frame of a burst."""
    rng = np.random.default_rng(seed)
    base = Image.fromarray(rng.integers(0, 255, (6, 8, 3), dtype=np.uint8)).resize(size, Image.BICUBIC)
    draw = ImageDraw.Draw(base)
    for k in range(7):
        x, y = int(rng.integers(0, size[0])), int(rng.integers(0, size[1]))
        r = int(rng.integers(40, 220))
        colour = tuple(int(c) for c in rng.integers(0, 255, 3))
        dx = shift[0] + (nudge if k == 0 else 0)
        box = (x + dx, y + shift[1], x + dx + r, y + shift[1] + r)
        (draw.ellipse if k % 2 else draw.rectangle)(box, fill=colour)
    return base


def save_photo(img: Image.Image, path: Path, when: str | None, gps=None, camera=True, quality=92) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    exif = Image.Exif()
    if camera:
        exif[271], exif[272] = "Apple", "iPhone 15 Pro"
    if when:
        exif.get_ifd(0x8769)[36867] = when
    if gps:
        g = exif.get_ifd(0x8825)
        g[1], g[2] = ("N" if gps[0] >= 0 else "S"), (abs(gps[0]), 0.0, 0.0)
        g[3], g[4] = ("E" if gps[1] >= 0 else "W"), (abs(gps[1]), 0.0, 0.0)
    if path.suffix.lower() == ".png":
        img.save(path)
    else:
        img.save(path, quality=quality, exif=exif)


def save_video(path: Path, seconds=3, size="1920x1080", rate=30, mbps=16, pattern="testsrc2", tone=440,
               when="2026-05-02T10:30:00Z") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y",
         "-f", "lavfi", "-i", f"{pattern}=size={size}:rate={rate}:duration={seconds}",
         "-f", "lavfi", "-i", f"sine=frequency={tone}:duration={seconds}",
         "-c:v", "libx264", "-preset", "ultrafast", "-b:v", f"{mbps}M", "-minrate", f"{mbps}M",
         "-maxrate", f"{mbps}M", "-bufsize", f"{mbps}M", "-x264-params", "nal-hrd=cbr:filler=1",
         "-pix_fmt", "yuv420p", "-color_trc", "bt709", "-color_primaries", "bt709", "-colorspace", "bt709",
         "-c:a", "aac", "-shortest", "-metadata", f"creation_time={when}", str(path)],
        check=True, capture_output=True)


def build(root: Path) -> Path:
    """Lisbon trip (1-2 May), a later day at home (20 May), plus copies, a burst, Live Photos and videos."""
    if root.exists():
        if any(root.iterdir()) and not (root / ".photocleaner-demo").exists():
            raise SystemExit(f"{root} exists and is not a demo folder. Choose an empty folder.")
        shutil.rmtree(root)
    root.mkdir(parents=True)
    (root / ".photocleaner-demo").write_text("made-up library; safe to delete\n")
    lisbon, home = (38.7, -9.1), (52.5, 13.4)

    # Unrelated single shots on the trip.
    for i in range(6):
        save_photo(scene(100 + i), root / f"trip/IMG_{1000 + i}.jpg", f"2026:05:01 {9 + i}:15:00", lisbon)
    # A burst of four, one second apart. Frame 3 is the sharp full-size one; the others are slightly soft.
    for i in range(4):
        frame = scene(200, shift=(i * 5, i * 2), nudge=i * 12)
        if i != 2:
            frame = frame.resize((600, 450)).resize((1200, 900))
        save_photo(frame, root / f"trip/IMG_{1100 + i}.jpg", f"2026:05:01 16:00:0{i}", lisbon)
    # Exact copies: the same file three times, one under a different name and folder.
    save_photo(scene(300), root / "trip/IMG_1200.jpg", "2026:05:02 09:00:00", lisbon)
    shutil.copy2(root / "trip/IMG_1200.jpg", root / "trip/IMG_1200 copy.jpg")
    (root / "saved").mkdir()
    shutil.copy2(root / "trip/IMG_1200.jpg", root / "saved/FullSizeRender.jpg")
    # A re-saved, half-size copy of another shot, taken from a chat months later: same picture, not exact.
    save_photo(scene(301), root / "trip/IMG_1201.jpg", "2026:05:02 09:20:00", lisbon)
    save_photo(scene(301).resize((600, 450)), root / "saved/received_301.jpg", None, camera=False, quality=70)
    # Two Live Photos with identical stills and different motion: must NOT be exact copies.
    save_photo(scene(400), root / "trip/IMG_1300.jpg", "2026:05:02 11:00:00", lisbon)
    shutil.copy2(root / "trip/IMG_1300.jpg", root / "trip/IMG_1301.jpg")
    save_video(root / "trip/IMG_1300.mov", seconds=1, size="640x480", mbps=2, pattern="testsrc")
    save_video(root / "trip/IMG_1301.mov", seconds=1, size="640x480", mbps=2, pattern="smptebars")
    # Videos: a large 4K clip, a 1080p clip, the same picture with different sound, and a small efficient clip.
    save_video(root / "trip/IMG_1400.mov", seconds=3, size="3840x2160", mbps=45)
    save_video(root / "trip/IMG_1401.mov", seconds=3, mbps=16, when="2026-05-02T12:00:00Z")
    save_video(root / "trip/IMG_1402.mov", seconds=3, mbps=16, tone=880, when="2026-05-02T12:01:00Z")
    save_video(root / "trip/IMG_1403.mov", seconds=3, size="1280x720", mbps=1, when="2026-05-02T12:05:00Z")
    shutil.copy2(root / "trip/IMG_1401.mov", root / "saved/IMG_1401 copy.mov")
    # A screenshot and a later day at home.
    save_photo(scene(500, size=(1179, 2556)), root / "saved/Screenshot booking.png", None, camera=False)
    for i in range(4):
        save_photo(scene(600 + i), root / f"home/IMG_{2000 + i}.jpg", f"2026:05:20 1{i}:00:00", home)
    return root
