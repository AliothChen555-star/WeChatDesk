"""Read the dedicated personal album. Private posts may be absent from the shared feed."""

import time

import win32gui as gui

from . import moment_detail as detail
from . import moment_view as mv
from .capture import nearby_windows
from .controls import activate, click
from .errors import DeskError, require


def own_profile(main):
    x, y, *_ = main.rect
    for win in nearby_windows(main):
        l, t, r, _ = win.rect
        p = lambda n, s=win.scale: round(n * s)
        if (
            "ToolSaveBits" in gui.GetClassName(win.hwnd)
            and abs(r - l - p(328)) <= p(5)
            and abs(l - x - p(32)) < p(9)
            and abs(t - y - p(18)) < p(9)
            and gui.GetForegroundWindow() == win.hwnd
        ):
            return win
    return None


def open_own(main):
    card = own_profile(main)
    if card is None:
        activate(main)
        box = main.rect
        mv.detect(main.capture(), main.scale)
        click(main, box, mv.rect(main.scale, 30, 60))
        time.sleep(0.45)
        card = own_profile(main)
    require(card, "wrong_profile", "没能定位左上角的本人资料卡。")
    card.ensure(True)
    box = card.rect
    im = card.capture(auxiliary=True)
    require(
        mv.label(im, mv.rect(card.scale, 31, 126, 120, 196), {"朋友圈"}) == "朋友圈",
        "no_album",
        "资料卡中未识别到朋友圈入口。",
    )
    click(card, box, mv.rect(card.scale, 137, 156))
    time.sleep(0.75)


def album_left(im, s):
    p = lambda x: round(x * s)
    area = (max(p(305), im.width - p(840)), p(32), im.width - p(4), p(79))
    for z in (3, 2, 2.5):
        hits = [
            line.x - p(42)
            for line in mv.lines(im, area, zoom=z)
            if mv.compact(line.text) == "朋友圈" and line.x > p(435) and line.x < im.width - p(225)
        ]
        if len(hits) == 1 and mv.selected(im, s):
            return hits[0]
    return None


def album_page(main):
    im = main.capture()
    pos = album_left(im, main.scale)
    require(pos is not None, "album_not_open", "当前没有打开朋友圈相册侧栏。")
    return im, pos


def browse(main, keyword="", steps=0, direction="down"):
    from .controls import wheel

    require(type(steps) is int and 0 <= steps <= 6, "invalid_steps", "滚动步数范围为 0 到 6。")
    if album_left(main.capture(), main.scale) is None:
        open_own(main)
    im, pos = album_page(main)
    if steps:
        activate(main)
        for _ in range(steps):
            im, pos = album_page(main)
            wheel(main, main.rect, ((pos + im.width) // 2, im.height // 2), direction)
            time.sleep(0.14)
        time.sleep(0.46)
        im, pos = album_page(main)
    d = detail.pane(im, pos, main.scale)
    if detail.has_header(im, d):
        return detail.visible(detail.analyze(im, d, header_checked=True), d, keyword)
    rect = (pos + 8, round(83 * main.scale), im.width - 10, im.height - 5)
    return {
        "scope": "visible_album_ocr",
        "lines": [
            {"text": l.text, "y": l.y}
            for l in mv.lines(im, rect, zoom=3)
            if mv.compact(keyword) in mv.compact(l.text)
        ],
    }


def private_lock(im, x, y, s):
    """Solid white lock with a hollow shackle and keyhole, on the thumbnail's bottom right."""
    gray = im if im.mode == "L" else im.convert("L")

    def lum(a, b):
        return gray.getpixel((x + round(a * s), y + round(b * s)))

    return (
        all(
            lum(a, b) > 178
            for a, b in [(0, -10), (-3, -7), (3, -7), (-4, 0), (4, 0), (0, 4), (-3, 3), (3, 3)]
        )
        and lum(0, -7) < 145
        and lum(0, 0) < 145
    )


def first_tile(im, left, s):
    """Locate today's fixed camera tile, then the first personal post below."""
    p = lambda x: round(x * s)
    x = left + p(92)
    gray = im.convert("L")
    side = round((im.width - left - p(136)) / 3)
    if not p(70) <= side <= p(170):
        return None
    for y in range(p(420), im.height - 2 * side - p(8)):
        bg = gray.getpixel((x + p(12), y - p(2)))
        tile = gray.getpixel((x + p(12), y))
        if abs(bg - tile) < 9:
            continue
        mid = side // 2
        if all(
            abs(gray.getpixel((x + dx, y + dy)) - tile) < 6
            for dx, dy in (
                (side - p(9), p(5)),
                (p(8), side - p(8)),
                (side - p(13), side - p(8)),
                (p(13), mid),
                (mid, mid),
            )
        ) and all(
            abs(gray.getpixel((x + mid + p(dx), y + mid + p(dy))) - tile) > 10
            for dx, dy in ((-7, -4), (0, -9), (-5, 9))
        ):
            return x, y + side + p(8), side
    return None


def caption_matches(im, box, text, s):
    import re

    expected = mv.compact(text)
    if not expected:
        return True
    for zoom in (3, 2, 4):
        labels = mv.lines(im, box, zoom=zoom)
        observed = mv.compact("".join(l.text for l in labels))
        if observed == expected:
            return True
        # For a numeric suffix, require independent exact numeric OCR. Never silently map S to 5.
        suffix = re.fullmatch(r"(.+?)([0-9]{4})", expected)
        if suffix and len(labels) == 1 and observed[:-4] == suffix[1]:
            l = labels[0]
            p = lambda v: round(s * v)
            tail = im.crop((l.r - p(40), l.y - p(13), l.r + p(24), l.y + p(37))).convert("L")
            try:
                digits = mv.lines(tail.convert("RGB"), zoom=3, language="en-US")
                if re.findall(r"\d+", "".join(t.text for t in digits)) == [suffix[2]]:
                    return True
            except DeskError as e:
                if e.code != "missing_ocr":
                    raise
            for threshold in (60, 85, 140):
                mask = tail.point(lambda x, t=threshold: 255 if x > t else 0).convert("RGB")
                value = "".join(t.text for t in mv.lines(mask, zoom=3))
                if re.findall(r"\d+", value) == [suffix[2]]:
                    return True
    return False


def private_evidence(im, left, s, text, files, *, today=False):
    from .moment_post import similar_photo

    tile = first_tile(im, left, s)
    if not tile:
        return False
    x, y, side = tile
    p = lambda v: round(v * s)
    if today:
        # A new date heading next to this tile means it belongs to a previous day.
        date = im.crop((left + p(12), y, left + p(86), y + p(40))).convert("L")
        if max(date.getextrema()) - min(date.getextrema()) > 45:
            return False
    gray = im.convert("L")
    if not files:
        # A text-only entry needs both a readable matching body and a hollow lock glyph.
        if not text or not caption_matches(
            im, (x, y - p(4), im.width - p(8), y + side - p(2)), text, s
        ):
            return False
        for j in range(y + p(11), y + side - p(7)):
            for i in range(x + p(5), im.width - p(11)):
                if gray.getpixel((i, j - p(10))) >= 232 and private_lock(gray, i, j, s):
                    return True
        return False
    if len(files) == 1 and files[0].suffix.lower() not in (".mp4", ".mov"):
        if not similar_photo(im.crop((x, y, x + side, y + side)), files[0]):
            return False
    elif not text:
        # A video or mosaic has no reliable single thumbnail to compare.
        return False
    lock = any(
        private_lock(gray, x + side - p(18) + i, y + side - p(16) + j, s)
        for i in range(-2, 3)
        for j in range(-1, 2)
    )
    return lock and caption_matches(
        im, (x + side + p(3), y - p(4), im.width - p(8), y + side - p(2)), text, s
    )


def verify_private(main, text, files, *, open_album=False):
    # A pre-opened panel may be another person's album. Auto-verification always starts from our profile.
    if open_album:
        main.ensure(True)
        require(
            album_left(main.capture(), main.scale) is None,
            "album_already_open",
            "请先核实已打开相册的身份。",
        )
        open_own(main)
    until = time.monotonic() + 5
    good = 0
    while time.monotonic() < until:
        im, left = album_page(main)
        good = good + 1 if private_evidence(im, left, main.scale, text, files, today=open_album) else 0
        if good >= 2:
            return True
        time.sleep(0.45)
    return False


def check_private(main, text, files):
    """Read-only manual check. Never use detail evidence as a new-publication receipt."""
    im, left = album_page(main)
    d = detail.pane(im, left, main.scale)
    if detail.has_header(im, d):
        info = detail.analyze(im, d, header_checked=True)
        match = detail.match_photo(im, d, info, text, files)
        if match:
            time.sleep(0.35)
            fresh, new_left = album_page(main)
            other = detail.pane(fresh, new_left, main.scale)
            again = detail.analyze(fresh, other)
            match = (
                other == d
                and again.post_id == info.post_id
                and detail.match_photo(fresh, other, again, text, files)
            )
        return {
            "scope": "moment_detail",
            "post_id": info.post_id,
            "private_match": match,
            "notice": info.notice,
            "message": "仅核对当前详情的单行文案、单张图片及微信私密提示，不改变原提交回执。",
        }
    return {
        "scope": "visible_album_first_item",
        "private_match": verify_private(main, text, files),
        "message": "仅检查当前相册首项和私密锁，不改变原提交回执。",
    }


def close_album(main):
    activate(main)
    box = main.rect
    im, left = album_page(main)
    s = main.scale
    p = lambda v: round(v * s)
    gray = im.convert("L")
    x, y = left + p(222), p(56)
    bg = gray.getpixel((x - p(11), y))
    require(
        all(
            any(abs(gray.getpixel((x + p(i) + offset, y + p(j))) - bg) > 55 for offset in (-1, 0, 1))
            for i, j in ((-4, -4), (4, -4), (4, 4), (-4, 4), (0, 0))
        ),
        "no_close",
        "没有识别到相册侧栏的关闭按钮。",
    )
    click(main, box, (x, y))
    time.sleep(0.6)
    require(album_left(main.capture(), s) is None, "album_open", "侧栏仍未关闭。")
    return {"scope": "moments_feed", "status": "album_closed"}
