"""Local Simplified Chinese OCR. No images are written to disk."""

import asyncio
import re
from dataclasses import dataclass
from functools import lru_cache

from PIL import Image, ImageOps, ImageStat
from winrt.windows.globalization import Language
from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
from winrt.windows.media.ocr import OcrEngine
from winrt.windows.storage.streams import DataWriter

from .errors import require


@dataclass(frozen=True)
class Line:
    text: str
    x: int
    y: int
    r: int
    b: int

    @property
    def center(self):
        return (self.x + self.r) // 2, (self.y + self.b) // 2


@lru_cache(maxsize=3)
def engine(language="zh-Hans-CN"):
    e = OcrEngine.try_create_from_language(Language(language))
    require(e is not None, "missing_ocr", "Windows 未安装简体中文 OCR。")
    return e


def join_words(words):
    # WinRT inserts spaces inside many Chinese names, adjacent punctuation and filenames.
    s = ""
    prev = None
    for w in words:
        box = w.bounding_rect
        if prev:
            gap = box.x - (prev.x + prev.width)
            if gap > max(2, min(box.height, prev.height) * 0.20):
                s += " "
        s += w.text
        prev = box
    return re.sub(r"(?<=[\u3400-\u9fff]) (?=[\u3400-\u9fff])", "", s).strip()


async def _recognize(img, language):
    raw = img.convert("RGBA").tobytes("raw", "BGRA")
    writer = DataWriter()
    writer.write_bytes(raw)
    bitmap = SoftwareBitmap.create_copy_from_buffer(
        writer.detach_buffer(), BitmapPixelFormat.BGRA8, img.width, img.height
    )
    try:
        return await engine(language).recognize_async(bitmap)
    finally:
        bitmap.close()
        writer.close()


def lines(image, rect=None, zoom=2.0, invert=None, *, language="zh-Hans-CN"):
    left, top, right, bottom = rect or (0, 0, *image.size)
    if right <= left or bottom <= top:
        return []
    crop = image.crop((left, top, right, bottom))
    if invert is None:
        invert = ImageStat.Stat(crop.convert("L")).median[0] < 115
    if invert:
        crop = ImageOps.invert(crop)
    k = min(zoom, (OcrEngine.max_image_dimension - 2) / max(crop.size))
    crop = crop.resize((round(crop.width * k), round(crop.height * k)), Image.Resampling.LANCZOS)
    raw = asyncio.run(_recognize(crop, language))
    out = []
    for entry in raw.lines:
        words = list(entry.words)
        if not words:
            continue
        boxes = [w.bounding_rect for w in words]
        out.append(
            Line(
                join_words(words),
                left + round(min(b.x for b in boxes) / k),
                top + round(min(b.y for b in boxes) / k),
                left + round(max(b.x + b.width for b in boxes) / k),
                top + round(max(b.y + b.height for b in boxes) / k),
            )
        )
    return sorted(out, key=lambda l: (l.y, l.x))
