"""Makes templates/banner.jpg, the banner of the Nexus page, from templates/cover.jpg.

The cover is cut around the rider and widened on the left. Everything except the rider is blurred along the
slope, more behind the rider than in front. The title gets a trail of paper strips on its left. It needs the Arial Black font of Windows.
"""

from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"
TOP, HEIGHT = 196, 808       # rows kept from the cover
LEFT, WIDTH = 60, 2826       # pixels shown on the left of the cover, and width of the banner before scaling
MARGIN = 400                 # hidden pixels on both sides, so that the blur never reads outside the picture
EXTRA = LEFT + MARGIN
TITLE = (1440, 2775, 640)    # left and right ends of the title, and its baseline
OUT = (2600, 744)

# Outline of the rider and the horse, in the pixels of the cover.
RIDER = [(985, 215), (1090, 215), (1100, 270), (1200, 255), (1255, 310), (1245, 380), (1180, 420), (1200, 520), (1190, 610),
         (1250, 620), (1315, 670), (1300, 790), (1300, 900), (1290, 1010), (1240, 1055), (1180, 1040), (1110, 960), (1090, 1080),
         (780, 1080), (740, 1030), (700, 1000), (590, 960), (560, 870), (570, 760), (640, 690), (700, 640), (740, 560),
         (690, 440), (800, 390), (950, 350), (985, 300)]


def smear(image, dx, dy, steps):
    """Averages 2**steps copies of the image spread evenly over the shift (dx, dy), centred on the original."""
    span = 2 ** steps
    for step in range(steps):
        part = 2 ** step / span
        moved = image.transform(image.size, Image.AFFINE, (1, 0, dx * part, 0, 1, dy * part), Image.BICUBIC)
        image = Image.blend(image, moved, 0.5)
    return image.transform(image.size, Image.AFFINE, (1, 0, -dx / 2, 0, 1, -dy / 2), Image.BICUBIC)


def widen(cover):
    """Returns the cover with a mirrored copy of each side edge: EXTRA pixels on the left, MARGIN on the right."""
    mirror = cover.crop((0, 0, EXTRA, cover.height)).transpose(Image.FLIP_LEFT_RIGHT)
    wide = Image.new("RGB", (cover.width + EXTRA + MARGIN, cover.height))
    wide.paste(mirror, (0, 0))
    wide.paste(cover, (EXTRA, 0))
    right = cover.crop((cover.width - MARGIN, 0, cover.width, cover.height)).transpose(Image.FLIP_LEFT_RIGHT)
    wide.paste(right, (EXTRA + cover.width, 0))
    return wide


def ramp(size, start, end, low, high):
    """Returns a mask that goes from low at x=start to high at x=end."""
    line = Image.new("L", (size[0], 1))
    for x in range(size[0]):
        t = min(1, max(0, (x - start) / (end - start)))
        line.putpixel((x, 0), round(low + (high - low) * t))
    return line.resize(size)


def title(size):
    """Returns the mask of the slanted title and the mask of its trail, for a canvas of the given size.

    The font size is the largest one whose slanted text fits between the two ends given by TITLE.
    """
    left, right, base = TITLE
    slant = 0.24
    points = 400
    while True:
        font = ImageFont.truetype("C:/Windows/Fonts/ariblk.ttf", points)
        box = font.getbbox("Free FPS", anchor="ls")
        if box[2] - box[0] + slant * -box[1] <= right - left:
            break
        points -= 2
    text = Image.new("L", size, 0)
    ImageDraw.Draw(text).text((left - box[0], base), "Free FPS", font=font, fill=255, anchor="ls")
    text = text.transform(size, Image.AFFINE, (1, slant, -slant * base, 0, 1, 0), Image.BICUBIC)
    top = base + box[1]
    # Drawn four times larger, then reduced, so that the thin ends of the strips are smooth.
    trail = Image.new("L", (size[0] * 4, size[1] * 4), 0)
    draw = ImageDraw.Draw(trail)
    strips = [(0.06, 1250), (0.21, 1560), (0.36, 1120), (0.51, 1660), (0.66, 1330), (0.81, 1600), (0.95, 1180)]
    for where, length in strips:
        y = top + where * (base - top)
        x = left + slant * (base - y) + 40
        draw.polygon([(4 * x, 4 * y - 36), (4 * x, 4 * y + 36), (4 * (x - length), 4 * y)], fill=255)
    return text, trail.resize(size, Image.LANCZOS)


def shadow(canvas, mask, offset, blur, strength):
    """Darkens the canvas under a mask moved by the offset, like the shadow of a sheet of paper."""
    dark = ImageChops.offset(mask, *offset).filter(ImageFilter.GaussianBlur(blur)).point(lambda v: v * strength // 100)
    canvas.paste((10, 22, 34), (0, 0), dark)


def main():
    """Stacks the layers from back to front: blurred scene, dark side, trail, sharp rider, title."""
    cover = Image.open(TEMPLATES / "cover.jpg").convert("RGB")
    wide = widen(cover)
    mask = Image.new("L", wide.size, 0)
    ImageDraw.Draw(mask).polygon([(x + EXTRA, y) for x, y in RIDER], fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(9))

    strong = smear(wide, 330, 125, 8)
    light = smear(wide, 70, 26, 6)
    back = Image.composite(light, strong, ramp(wide.size, EXTRA + 620, EXTRA + 1300, 0, 255))
    box = (MARGIN, TOP, MARGIN + WIDTH, TOP + HEIGHT)
    canvas = back.crop(box)
    canvas.paste((14, 35, 47), (0, 0), ramp(canvas.size, LEFT + 1100, LEFT + 1850, 0, 130))
    text, trail = title(canvas.size)
    shadow(canvas, trail, (4, 7), 5, 50)
    canvas.paste((87, 201, 164), (0, 0), trail)
    canvas.paste(wide.crop(box), (0, 0), mask.crop(box))
    shadow(canvas, text, (10, 14), 9, 85)
    canvas.paste((250, 248, 243), (0, 0), text)
    canvas = ImageEnhance.Color(canvas).enhance(1.05)
    canvas.resize(OUT, Image.LANCZOS).save(TEMPLATES / "banner.jpg", quality=93)


if __name__ == "__main__":
    main()
