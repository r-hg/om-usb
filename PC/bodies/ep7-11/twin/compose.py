"""Screen pictures for the twin: compose the layers, compare with a reference, placeholder cards.

The camera has no finished screen frame in RAM (scope Q7): the PC rebuilds it from the live-view
picture at the bottom and the on-screen layers on top, index 0 transparent (atx's design).
"""
from __future__ import annotations

from PIL import Image, ImageChops, ImageDraw

from mockcam import font

SIZE = (720, 480)


def compose(lv, layers, size=SIZE):
    """Live view (RGB or None = black) at the bottom, RGBA layers on top in order -> RGB."""
    base = (lv.convert('RGBA').resize(size) if lv is not None
            else Image.new('RGBA', size, (0, 0, 0, 255)))
    for layer in layers:
        if layer is None:
            continue
        if layer.size != size:
            layer = layer.resize(size, Image.NEAREST)
        base = Image.alpha_composite(base, layer.convert('RGBA'))
    return base.convert('RGB')


def compare(img, ref, mask=None, tol=0.02, threshold=28):
    """Score = fraction of pixels that differ by more than `threshold` in any channel.

    mask: optional L image, white = ignore. Returns (passed, score, diff image)."""
    a = img.convert('RGB')
    b = ref.convert('RGB').resize(a.size)
    diff = ImageChops.difference(a, b)
    r, g, bl = diff.split()
    worst = ImageChops.lighter(ImageChops.lighter(r, g), bl)
    changed = worst.point(lambda v: 255 if v > threshold else 0)
    if mask is not None:
        m = mask.convert('L').resize(a.size).point(lambda v: 0 if v > 127 else 255)
        changed = ImageChops.multiply(changed, m)
        counted = sum(m.point(lambda v: 1 if v else 0).histogram()[1:]) or 1
    else:
        counted = a.size[0] * a.size[1]
    n = changed.histogram()[255]
    score = n / counted
    shown = Image.blend(b, Image.new('RGB', b.size, (0, 0, 0)), .55)
    shown.paste((255, 40, 40), (0, 0), changed)
    return score <= tol, score, shown


def placeholder(lines, size=SIZE, accent=(240, 168, 36), title=28):
    """A status card when there is no picture of the camera's screen. title: the first line's
    size (the live mirror's no-picture card uses one small line; its explanation is on the page's banner)."""
    img = Image.new('RGB', size, (10, 11, 14))
    d = ImageDraw.Draw(img)
    w, h = size
    for i in range(0, w, 24):
        d.line((i, 0, i, h), fill=(16, 17, 21))
    for j in range(0, h, 24):
        d.line((0, j, w, j), fill=(16, 17, 21))
    d.rounded_rectangle((40, 60, w - 40, h - 60), 18, fill=(18, 19, 24), outline=(48, 50, 58), width=2)
    y = 100
    for i, line in enumerate(lines):
        f = font(title if i == 0 else 19, i == 0)
        d.text((w // 2, y), line, font=f, fill=accent if i == 0 else (214, 214, 210), anchor='mm')
        y += 52 if i == 0 else 34
    return img
