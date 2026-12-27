"""Weixin 4.x two-pane layout. All coordinates are relative to its client area."""

import re
import unicodedata
from dataclasses import dataclass
from statistics import median

from PIL import Image, ImageChops, ImageStat

from .errors import DeskError, require
from .ocr import lines


def normalized(text):
    text = unicodedata.normalize("NFC", text.strip())
    return re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", text)


def group_title(value):
    return re.sub(r"\s*[(（〔]\s*[0-9]{1,5}\s*[）)〕]$", "", normalized(value))


def matches(target, actual):
    clean = normalized(actual)
    if normalized(target) == "文件传输助手":
        return clean == "文件传输助手"
    return bool(
        clean and normalized(target) in {clean, group_title(clean)} and not clean.endswith(("…", "..."))
    )


def compact(s):
    """Only used for evidence in the sent pane, never for recipient identity."""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s)).casefold()


def green(rgb):
    r, g, b = rgb
    return g >= 125 and g - r > 45 and g - b > 30


@dataclass(frozen=True)
class Layout:
    w: int
    h: int
    s: float
    split: int
    input_top: int
    panel: int = 0

    def px(self, x):
        return round(x * self.s)

    @property
    def editor(self):
        p = self.px
        return self.split + p(15), self.input_top + p(6), self.w - p(20), self.h - p(56)

    @property
    def message_area(self):
        p = self.px
        return self.split + p(10), p(81), (self.panel or self.w) - p(12), self.input_top - p(4)

    @property
    def button(self):
        return self.w - self.px(47), self.h - self.px(35)


def detect(im, scale=1.0):
    w, h = im.size
    p = lambda v: round(v * scale)
    require(w >= p(630) and h >= p(440), "unsupported_layout", "请展开微信双栏窗口。")
    gray = im.convert("L")
    # The conversation boundary meets three uninterrupted header strips.
    pixels = gray.load()

    def edge(x):
        return median(abs(pixels[x - 1, p(y)] - pixels[x, p(y)]) for y in (33, 36, 71, 74, 76))

    candidates = range(p(194), min(p(550), w - p(340)))
    split = max(candidates, key=lambda x: (edge(x), -abs(x - p(300))))
    require(edge(split) >= 3, "unsupported_layout", "未找到微信会话分隔栏，需使用标准双栏布局。")
    # Detect a thin horizontal separator with the same background above and below.
    # Group details overlay the conversation. The boundary is a long thin vertical line.
    ys = range(p(90), h - p(20), p(12))
    panel = next(
        (
            x
            for x in range(max(split + p(140), w - p(365)), w - p(188))
            if sum(abs(pixels[x, y] - pixels[x + 1, y]) >= 5 for y in ys) >= 0.75 * len(ys)
        ),
        0,
    )
    xs = list(range(split + p(35), (panel or w) - p(32), p(12)))
    for y in range(h - p(95), max(p(160), int(h * 0.32)), -1):
        n = 0
        for x in xs:
            a, b, c = pixels[x, y - p(4)], pixels[x, y], pixels[x, y + p(4)]
            if abs(a - c) <= 4 and abs(b - c) >= 5:
                n += 1
        if n >= len(xs) * 0.48:
            return Layout(w, h, scale, split, y, panel)
    raise DeskError("unsupported_layout", "找不到聊天输入区，请先在微信中打开一个普通聊天。")


def header(im, layout, zoom=3):
    p = layout.px
    area = layout.split + p(10), p(35), layout.w - p(125), p(76)
    titles = [l for l in lines(im, area, zoom) if l.x < layout.split + p(55)]
    if len(titles) != 1:
        return ""
    return normalized(titles[0].text)


def session_rows(im, layout):
    p = layout.px
    rows = []
    for row in range(50):
        y = p(80 + row * 65)
        if y + p(31) >= im.height:
            break
        area = p(114), y + p(5), layout.split - p(45), y + p(36)
        names = lines(im, area, 3)
        if not names:
            names = lines(im, area, 2, invert=False)
        if names:
            rows.append((normalized(names[0].text), (p(152), y + p(29))))
    return rows


def search_rows(im, layout):
    p = layout.px
    rect = p(68), p(80), layout.split - p(4), layout.h - p(9)
    return [l for l in lines(im, rect, 2.8) if l.x >= p(98) and l.b < layout.h - p(5)]


def has_send_button(im, layout):
    x, y = layout.button
    return (
        sum(
            green(im.getpixel((x + layout.px(i), y + layout.px(j))))
            for i in (-15, 0, 15)
            for j in (-9, 0, 9)
        )
        >= 4
    )


def editor_empty(im, layout):
    if has_send_button(im, layout):
        return False
    area = im.crop(layout.editor)
    gray = area.convert("L")
    bg = ImageStat.Stat(gray).median[0]
    mask = ImageChops.difference(gray, Image.new("L", gray.size, bg)).point(
        # WeChat draws a low-contrast voice-input hint in an otherwise empty box.
        lambda v: 255 if v > 58 else 0
    )
    box = mask.getbbox()
    # A single blinking caret is harmless.
    return box is None or box[2] - box[0] <= layout.px(3)


def read_rows(im, layout):
    """Report visible OCR lines without inventing senders or missing history."""
    area = layout.message_area
    rows = []
    for line in lines(im, area, zoom=2.0):
        _, y = line.center
        if not line.text:
            continue
        margin = layout.px(6)
        color = im.getpixel((max(line.x - margin, 0), y))
        kind = "outgoing_text" if green(color) else "visible"
        rows.append({"text": line.text, "kind": kind, "y": y})
    return rows


def last_text(im, layout):
    """Locate the newest outgoing green bubble anchored to the right avatar."""
    p = layout.px
    x = layout.w - p(87)
    pixels = im.load()
    end = layout.input_top - p(4)
    y = end
    while y > p(82) and not green(pixels[x, y]):
        y -= 1
    if y < end - p(75) or y <= p(82):
        return None
    top = y
    # A vertical strip just inside the bubble is normally solid green.
    while top > p(82) and any(green(pixels[xx, top]) for xx in range(x - p(3), x + p(5))):
        top -= 1
    if y - top < p(16):
        return None
    a = layout.split + p(62)
    start = next((i for i in range(a, x) if green(pixels[i, y - p(5)])), x)
    if start >= x:
        return None
    rect = (max(start - p(4), a), top, x + p(11), y + p(3))
    return rect, im.crop(rect)


def name_matches(display, name, truncated=False):
    actual, expected = compact(display), compact(name)
    if actual == expected:
        return True
    if truncated:
        parts = re.split(r"[.]{2,}|…+", actual)
        if len(parts) == 2:
            left, right = parts
            return (
                len(left) >= 3
                and len(right) >= 3
                and expected.startswith(left)
                and expected.endswith(right)
                and len(expected) > len(left) + len(right)
            )
    return False


def file_size(line):
    # Normalize WinRT's “2．OK” only inside a standalone size, never a filename.
    m = re.fullmatch(r"(\d+[.,][\do]+|\d+)\s*([kmgb])b?", compact(line))
    if m:
        value, unit = m.groups()
        return value.replace(",", ".").replace("o", "0"), unit
    return None


def size_matches(displays, size):
    for s in displays:
        match = file_size(s)
        if match:
            number, unit = match
            expected = size / (1024 ** {"b": 0, "k": 1, "m": 2, "g": 3}[unit])
            if abs(float(number) - expected) < (0.11 if "." in number else 0.51):
                return True
    return False


def preview_file(area, path):
    records = []
    for zoom in (3, 2, 4):
        records.extend(l.text for l in lines(area, zoom=zoom))
        if any(name_matches(t, path.name, True) for t in records) and size_matches(
            records, path.stat().st_size
        ):
            return True
    return False


def text_evidence(im, layout, text):
    bubble = last_text(im, layout)
    if not bubble:
        return False
    (x0, y0, _, y1), crop = bubble
    if red_flag(im, (x0 - layout.px(26), y0, x0, y1)):
        return False
    # Replace green fill and the background with white to improve black-text OCR.
    mono = crop.getchannel("G").point(lambda v: 255 if v > 118 else v)
    for z in (3, 2):
        parts = lines(mono.convert("RGB"), zoom=z, invert=False)
        if compact("".join(l.text for l in parts)) == compact(text):
            return True
    return False


def red_flag(im, rect):
    region = im.crop(rect)
    pixels = region.get_flattened_data() if hasattr(region, "get_flattened_data") else region.getdata()
    return sum(1 for r, g, b in pixels if r > 185 and g < 108 and b < 113) > 12


def file_evidence(im, layout, name, size):
    """Check the rightmost card's filename, size and upload state. Fail closed if unreadable."""
    p = layout.px
    right = layout.w - p(74)
    left = right - p(252)
    top = max(p(81), layout.input_top - p(145))
    if left < layout.split or red_flag(im, (left - p(26), top + p(35), left, layout.input_top)):
        return False
    card = im.crop((left, top, right, layout.input_top - p(2)))
    confirmed = False
    for z in (2.2, 3, 2):
        entries = lines(card, zoom=z)
        visible = compact("".join(l.text for l in entries))
        if any(s in visible for s in ("上传中", "发送中", "uploading", "失败", "重试", "已取消")):
            return False
        # Keep labels near the left edge of the expected outgoing card, in visual order.
        labels = [l for l in entries if 0 < l.x < p(32)]
        for i, label in enumerate(labels):
            if (
                i
                and size_matches([label.text], size)
                and any(
                    name_matches("".join(q.text for q in labels[j:i]), name, True)
                    for j in range(max(0, i - 2), i)
                )
            ):
                confirmed = True
    return confirmed
