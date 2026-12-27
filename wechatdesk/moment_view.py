"""Recognition of the embedded Windows Moments timeline. No desktop input."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from PIL import ImageStat

from .errors import require
from .ocr import lines
from .vision import compact, green, normalized


def rect(s, *points):
    return tuple(round(s * x) for x in points)


def label(im, box, words, *, threshold=False):
    """Recognize a control only inside its expected bounds."""
    crop = im.crop(box)
    for level, z in ((None, 3), (None, 2), (150, 3), (None, 4), (125, 3), (None, 5)):
        if level and not threshold:
            continue
        img = (
            crop
            if not level
            else crop.convert("L").point(lambda c, t=level: 255 if c > t else 0).convert("RGB")
        )
        for line in lines(img, zoom=z):
            value = compact(line.text)
            if value in words:
                return value
    return ""


def discover_entry(im, s):
    # The compact sidebar renders the title as "朋…". Require the Discover compass
    # and a matching sequence of distinct adjacent icons before accepting that row.
    def count(x, y, match):
        area = im.crop(rect(s, x - 12, y - 12, x + 12, y + 12))
        pixels = area.get_flattened_data() if hasattr(area, "get_flattened_data") else area.getdata()
        return sum(match(*rgb) for rgb in pixels) / (s * s)

    if (
        count(30, 255, lambda r, g, b: green((r, g, b))) > 100
        and count(86, 152, lambda r, g, b: r > b + 45) > 38
        and count(86, 200, lambda r, g, b: r > g + 45) > 32
        and count(86, 296, lambda r, g, b: b > r + 45) > 50
    ):
        if selected(im, s):
            return count(86, 104, lambda r, g, b: min(r, g, b) > 215) > 38
        return (
            count(86, 104, lambda r, g, b: r > b + 45) > 30
            and count(86, 104, lambda r, g, b: b > r + 45) > 23
        )
    return label(im, rect(s, 66, 81, 225, 128), {"朋友圈"}) == "朋友圈"


def selected(im, s):
    return all(
        green(im.getpixel(rect(s, x, y))) for x, y in [(68, 89), (68, 117), (161, 115), (170, 90)]
    )


def camera(im, s):
    x, y = im.width - round(80 * s), round(56 * s)
    gray = im.convert("L")
    ring = [
        gray.getpixel((x + round(i * s), y + round(j * s)))
        for i, j in [(-6, -2), (-6, 1), (6, -2), (6, 1), (-3, -4), (3, 5), (0, -5), (0, 5)]
    ]
    center = gray.getpixel((x, y))
    return sum(abs(v - center) > 50 for v in ring) >= 6


@dataclass(frozen=True)
class Feed:
    width: int
    height: int
    scale: float
    left: int
    right: int

    def p(self, n):
        return round(n * self.scale)

    @property
    def area(self):
        return (self.left + self.p(16), self.p(82), self.right - self.p(16), self.height - self.p(7))

    @property
    def camera(self):
        return self.width - self.p(80), self.p(56)

    @property
    def margin(self):
        return self.p(24 if self.right - self.left < self.p(540) else 32)


def detect(im, s):
    w, h = im.size
    require(
        w >= round(640 * s) and h >= round(445 * s) and selected(im, s) and discover_entry(im, s),
        "not_moments",
        "请在微信主窗口中打开「发现 → 朋友圈」，并使用标准双栏布局。",
    )
    edge = next(
        (
            x
            for x in range(round(170 * s), min(w - round(335 * s), round(560 * s)))
            if sum(green(im.getpixel((x, round(y * s)))) for y in (86, 101, 118)) < 2
        ),
        None,
    )
    require(edge is not None, "unsupported_layout", "无法定位朋友圈分隔栏。")
    return Feed(w, h, s, edge, w - 3 * round(s))


def runs(values):
    first = last = None
    for x in values:
        if first is None:
            first = x
        elif x > last + 1:
            yield first, last
            first = x
        last = x
    if first is not None:
        yield first, last


def buttons(im, d):
    """The feedback control has two equally sized blue dots, unlike the V menu."""
    p = d.p
    pix = im.load()
    area = d.area

    def dot(x, y):
        r, g, b = pix[x, y]
        return b - r >= 19 and b > g > r and 60 < g < 210

    def contrast(x, y):
        return abs(pix[x - p(4), y][1] - pix[x, y][1]) > 26

    found = []
    origin = d.right - d.margin - p(17)
    for x in [origin] + [origin + offset for i in range(1, p(11) + 1) for offset in (-i, i)]:
        ys = (
            y
            for y in range(area[1] + p(10), area[3] - p(9))
            if dot(x - p(4), y) and dot(x + p(4), y) and contrast(x, y) and not dot(x, y)
        )
        for a, b in runs(ys):
            if not p(2) <= b - a + 1 <= p(6):
                continue
            y = (a + b + 1) // 2
            if any(abs(y - yy) < p(8) and abs(x - xx) < p(8) for xx, yy in found):
                continue
            if (
                all(
                    max(abs(c - v) for c, v in zip(pix[x, y], pix[x + p(i), y + p(j)])) < 10
                    for i, j in [(-11, 5), (11, -5), (0, 7)]
                )
                and not dot(x - p(4), y - p(5))
                and not dot(x + p(4), y + p(5))
            ):
                found.append((x, y))
    return sorted(found, key=lambda pt: pt[1])


def avatars(im, d):
    p = d.p
    px = im.load()
    left = d.left + d.margin
    bottom = d.area[3]

    def busy(y):
        bg = px[left - p(7), y]
        return (
            sum(
                max(abs(a - b) for a, b in zip(px[left + p(i), y], bg)) > 9
                for i in (4, 10, 17, 25, 32, 36)
            )
            >= 3
        )

    return [
        a
        for a, b in runs(y for y in range(d.area[1], bottom) if busy(y))
        if p(35) <= b - a + 1 <= p(44) and a > d.area[1] + p(2)
    ]


@dataclass(frozen=True)
class Card:
    id: str
    top: int
    button: tuple[int, int]
    bottom: int
    body: tuple[int, int, int, int]
    avatar: tuple[int, int, int, int]

    def describe(self, im, d):
        p = d.p
        left, top, right, end = self.body
        author = lines(im, (left, top, right - p(38), top + p(24)), zoom=3)
        text = lines(im, (left, top + p(24), right, end), zoom=2.2)
        stamp = lines(im, (left, end, right - p(38), self.button[1] + p(15)), zoom=3)
        comments = lines(im, (left, self.button[1] + p(17), right, self.bottom), zoom=2.5)
        return {
            "post_id": self.id,
            "author_ocr": normalized(author[0].text) if author else None,
            "content_ocr": [i.text for i in text],
            "time_ocr": [i.text for i in stamp],
            "reactions_ocr": [i.text for i in comments],
            "y": self.top,
        }


def cards(im, d):
    """Only complete visible cards receive an actionable ID. Never use a position as an ID."""
    p = d.p
    results = []
    starts = avatars(im, d)
    keys = buttons(im, d)
    for i, top in enumerate(starts):
        bottom = starts[i + 1] - p(16) if i + 1 < len(starts) else d.area[3]
        hits = [key for key in keys if top + p(22) < key[1] < bottom]
        if len(hits) != 1:
            continue
        x, y = hits[0]
        left = d.left + d.margin + p(50)
        avatar = (d.left + d.margin + p(1), top + p(2), d.left + d.margin + p(39), top + p(38))
        body = (left, top, x + p(14), y - p(15))
        if body[3] - top < p(18) or body[2] - left < p(150):
            continue
        # Exclude time, feedback, highlights, dropdown, and comment counts.
        h = hashlib.sha256()
        for box in [avatar, (left, top, x - p(28), body[3])]:
            h.update(im.crop(box).tobytes())
        results.append(Card(h.hexdigest()[:24], top, (x, y), bottom, body, avatar))
    return results


def locate(im, d, post_id):
    found = [c for c in cards(im, d) if c.id == post_id]
    require(
        len(found) == 1,
        "stale_post",
        "目标动态不完整、已变化或出现重复。请重新读取并核对，未按旧坐标操作。",
    )
    return found[0]


def solid_green(im, box):
    region = im.crop(box)
    return green(tuple(ImageStat.Stat(region).median))


def visible(im, d, keyword=""):
    rows = lines(im, d.area, zoom=2.2)
    posts = [c.describe(im, d) for c in cards(im, d)]
    needle = compact(keyword)
    if needle:
        posts = [
            c
            for c in posts
            if needle
            in compact(
                " ".join(
                    [c["author_ocr"] or "", *c["content_ocr"], *c["time_ocr"], *c["reactions_ocr"]]
                )
            )
        ]
    return {
        "scope": "visible_moments_ocr",
        "posts": posts,
        "lines": [{"text": l.text, "y": l.y} for l in rows if not needle or needle in compact(l.text)],
    }
