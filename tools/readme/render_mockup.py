"""Compose real app captures into the README device mockup. No generated UI.

Run from any directory: uv run python tools/readme/render_mockup.py
Uses Pillow and installed fonts; macOS SF or Linux DejaVu Sans are supported.
"""

from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[2]
SHOTS = ROOT / "assets/screenshots"
SIZE = (2400, 1600)


def font(size, weight="Regular"):
    sf = Path("/System/Library/Fonts/SFNS.ttf")
    if sf.exists():
        face = ImageFont.truetype(str(sf), size)
        face.set_variation_by_name(weight)
        return face
    suffix = "-Bold" if weight != "Regular" else ""
    return ImageFont.truetype(f"/usr/share/fonts/truetype/dejavu/DejaVuSans{suffix}.ttf", size)


def rounded_paste(canvas, picture, position, radius):
    mask = Image.new("L", picture.size)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, picture.width - 1, picture.height - 1), radius, fill=255)
    layer = picture.convert("RGBA")
    layer.putalpha(ImageChops.multiply(layer.getchannel("A"), mask))
    canvas.alpha_composite(layer, dest=position)


def shadow(canvas, box, radius, blur=30, opacity=65):
    layer = Image.new("RGBA", SIZE)
    x0, y0, x1, y1 = box
    ImageDraw.Draw(layer).rounded_rectangle((x0, y0 + 20, x1, y1 + 20), radius, fill=(19, 29, 45, opacity))
    canvas.alpha_composite(layer.filter(ImageFilter.GaussianBlur(blur)))


def cubic(start, control_a, control_b, end, steps=50):
    return [tuple(round((1 - t) ** 3 * start[axis] + 3 * (1 - t) ** 2 * t * control_a[axis]
                        + 3 * (1 - t) * t ** 2 * control_b[axis] + t ** 3 * end[axis])
                  for axis in (0, 1)) for t in (i / steps for i in range(steps + 1))]


def main():
    canvas = Image.new("RGBA", SIZE)
    draw = ImageDraw.Draw(canvas)
    for y in range(SIZE[1]):
        ratio = y / (SIZE[1] - 1)
        color = tuple(round(a + (b - a) * ratio) for a, b in zip((249, 250, 252), (232, 238, 245)))
        draw.line((0, y, SIZE[0], y), fill=(*color, 255))
    glow = Image.new("RGBA", SIZE)
    g = ImageDraw.Draw(glow)
    g.ellipse((-150, 500, 1400, 1580), fill=(252, 222, 199, 64))
    g.ellipse((1350, 250, 2650, 1520), fill=(192, 217, 254, 92))
    canvas.alpha_composite(glow.filter(ImageFilter.GaussianBlur(130)))

    with Image.open(ROOT / "assets/framekeep-icon.png") as image:
        rounded_paste(canvas, image.resize((66, 66), Image.Resampling.LANCZOS), (112, 80), 16)
    draw = ImageDraw.Draw(canvas)
    draw.text((198, 92), "Framekeep", font=font(38, "Semibold"), fill="#222831")
    draw.text((108, 172), "Your library. Your devices.", font=font(84, "Bold"), fill="#1c2430")
    draw.text((112, 281), "Review on Mac. Approve on iPhone.", font=font(38), fill="#596575")

    # Preserve the real app content; remove only the screenshot's transparent surround.
    with Image.open(SHOTS / "mac-overview.png") as image:
        screen = image.convert("RGB").crop((56, 38, 1568, 986)).resize((1664, 1043), Image.Resampling.LANCZOS)
    outer = (93, 386, 1801, 1473)
    shadow(canvas, outer, 40, blur=36, opacity=65)
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle(outer, 40, fill="#15191f", outline="#5c6470", width=4)
    rounded_paste(canvas, screen, (115, 408), 23)
    draw = ImageDraw.Draw(canvas)
    draw.ellipse((942, 393, 950, 401), fill="#333944")
    # A subtle laptop base distinguishes the display from a floating app window.
    draw.polygon([(67, 1473), (1827, 1473), (1870, 1495), (24, 1495)], fill="#b2bac4")
    draw.rounded_rectangle((24, 1490, 1870, 1507), 8, fill="#929ca9")
    draw.rounded_rectangle((795, 1474, 1095, 1484), 5, fill="#8b95a3")

    # The maintainer's real companion capture shows an active run and connected status.
    phone_x, phone_y, phone_w = 1952, 530, 340
    with Image.open(SHOTS / "iphone-progress.png") as image:
        phone_h = round(image.height * phone_w / image.width)
        phone_screen = image.resize((phone_w, phone_h), Image.Resampling.LANCZOS)
    phone_box = (phone_x - 14, phone_y - 14, phone_x + phone_w + 14, phone_y + phone_h + 14)
    shadow(canvas, phone_box, 57, blur=32, opacity=80)
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle(phone_box, 57, fill="#161a21", outline="#69717c", width=4)
    rounded_paste(canvas, phone_screen, (phone_x, phone_y), 45)
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((phone_x + 121, phone_y + 13, phone_x + 219, phone_y + 43), 15, fill="black")
    draw.rounded_rectangle((phone_x - 18, phone_y + 135, phone_x - 14, phone_y + 181), 2, fill="#565e69")
    draw.rounded_rectangle((phone_x + phone_w + 14, phone_y + 177, phone_x + phone_w + 18, phone_y + 251), 2, fill="#565e69")

    # Labels describe the existing division of work; screenshot values stay untouched.
    draw.text((115, 350), "FRAMEKEEP  /  macOS", font=font(23, "Semibold"), fill="#5d697a")
    draw.text((1952, 450), "FRAMEKEEP LINK  /  iOS", font=font(23, "Semibold"), fill="#5d697a")
    draw.text((1940, 1363), "Follow the run.", font=font(29, "Semibold"), fill="#263345")
    draw.text((1940, 1406), "Confirm changes in Photos.", font=font(23), fill="#627084")
    draw.text((112, 1540), "Real app screens. Mac overview + iPhone run progress.", font=font(24), fill="#6b7787")

    # Illustrate the requested physical cable setup. This does not imply a USB protocol backend.
    # Route beneath the laptop and to the right of the phone captions, leaving both UIs intact.
    phone_bottom = phone_y + phone_h + 14
    phone_center = phone_x + phone_w // 2
    wire = cubic((1855, 1496), (1922, 1496), (1894, 1530), (1970, 1530))
    wire += [(2248, 1530)]
    wire += cubic((2248, 1530), (2320, 1530), (2360, 1480), (2360, 1410))
    wire += [(2360, 1380)]
    wire += cubic((2360, 1380), (2360, 1334), (2336, 1322), (2290, 1322))
    wire += [(phone_center + 36, 1322)]
    wire += cubic((phone_center + 36, 1322), (phone_center, 1322),
                  (phone_center, 1310), (phone_center, phone_bottom + 24))
    cable_shadow = Image.new("RGBA", SIZE)
    ImageDraw.Draw(cable_shadow).line([(x + 2, y + 5) for x, y in wire], fill=(29, 39, 54, 55), width=15)
    canvas.alpha_composite(cable_shadow.filter(ImageFilter.GaussianBlur(4)))
    draw = ImageDraw.Draw(canvas)
    draw.line(wire, fill="#9aa4b0", width=14, joint="curve")
    draw.line(wire, fill="#f7f9fc", width=10, joint="curve")
    draw.rounded_rectangle((1846, 1486, 1874, 1505), 4, fill="#dce2e9", outline="#909ba8", width=2)
    draw.rounded_rectangle((phone_center - 12, phone_bottom + 1, phone_center + 12, phone_bottom + 25),
                           5, fill="#e3e8ef", outline="#909ba8", width=2)
    draw.rounded_rectangle((phone_center - 8, phone_bottom - 3, phone_center + 8, phone_bottom + 3),
                           2, fill="#8c96a3")

    destination = SHOTS / "mac-and-iphone.png"
    canvas.convert("RGB").save(destination, optimize=True)
    print(destination)


if __name__ == "__main__":
    main()
