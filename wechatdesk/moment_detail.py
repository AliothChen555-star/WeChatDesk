"""Inspect a visible Moments detail pane without interacting with either pane."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, replace

from . import moment_view as view
from .errors import DeskError, require
from .ocr import Line, lines
from .vision import compact, normalized

PREFIX = "detail_"
ACTIONS = ("like", "unlike", "comment")
PRIVATE_NOTICE = "私密照片不能评论"


def has_header(im, d):
    p = d.p
    mid = (d.left + d.right) // 2
    return (
        d.right - d.left >= p(320)
        and d.height >= p(260)
        and view.label(im, (mid - p(70), p(81), mid + p(70), p(126)), {"详情"}) == "详情"
    )


def pane(im, left, s):
    return view.Feed(im.width, im.height, s, left, im.width - round(3 * s))


def _separator(im, d, line):
    """Both rules must be at the same height on either side of the native notice."""
    p = d.p
    xs = (line.x - p(16), line.x - p(22), line.r + p(16), line.r + p(22))
    if min(xs) <= d.left or max(xs) >= d.right:
        return False
    gray = im.convert("L")
    cy = line.center[1]
    for y in range(cy - p(3), cy + p(3) + 1):
        if y - p(3) < 0 or y + p(3) >= im.height:
            continue
        levels = [gray.getpixel((x, y)) for x in xs]
        if max(levels) - min(levels) <= 5 and all(
            abs(gray.getpixel((x, y + dy)) - val) >= 8
            for x, val in zip(xs, levels)
            for dy in (-p(3), p(3))
        ):
            return True
    return False


@dataclass(frozen=True)
class Detail:
    post_id: str
    top: int
    stamp: Line
    rows: list[Line]
    notice: str | None
    button_count: int
    card: view.Card | None

    def describe(self, d):
        p = d.p
        author = [l for l in self.rows if self.top <= l.center[1] < self.top + p(24)]
        body = [l.text for l in self.rows if self.top + p(24) <= l.center[1] < self.stamp.y - p(6)]
        replies = [
            l.text for l in self.rows if l.y > self.stamp.b + p(10) and compact(l.text) != self.notice
        ]
        if self.card:
            state = "needs_menu"
        elif not self.button_count and self.notice:
            state = "no_entry"
        else:
            state = "unknown"
        interactions = dict.fromkeys(ACTIONS, state)
        if self.notice:
            interactions["comment"] = "disabled"
        return {
            "scope": "moment_detail",
            "post_id": self.post_id,
            "author_ocr": normalized(author[0].text) if len(author) == 1 else None,
            "content_ocr": body,
            "time_ocr": [self.stamp.text],
            "reactions_ocr": replies,
            "y": self.top,
            "notice": self.notice,
            "interactions": interactions,
        }


def analyze(im, d, *, header_checked=False):
    """Never pair an avatar on the timeline with controls in a separate side pane."""
    p = d.p
    require(header_checked or has_header(im, d), "album_open", "相册侧栏中没有识别到动态详情页。")
    starts = view.avatars(im, d)
    require(len(starts) == 1, "incomplete_detail", "未识别到唯一完整的详情头像，请核对页面。")
    top = starts[0]
    rows = lines(im, (d.left + p(8), p(83), d.right - p(8), d.height - p(5)), zoom=3)
    x = d.left + d.margin + p(52)
    stamps = [
        l
        for l in rows
        if abs(l.x - x) <= p(9)
        and l.y > top + p(24)
        and re.search(r"(?<!\d)(?:[01]?\d|2[0-3]):[0-5]\d(?!\d)", compact(l.text))
    ]
    require(len(stamps) == 1, "incomplete_detail", "详情时间不完整或存在歧义，无法锁定动态。")
    stamp = stamps[0]
    mid = (d.left + d.right) // 2
    # A caption or photo containing the same words is never a privacy indicator.
    warnings = [l for l in rows if compact(l.text) == PRIVATE_NOTICE and l.y > stamp.b]
    notice = None
    if len(warnings) == 1:
        l = warnings[0]
        if (
            abs(l.center[0] - mid) <= p(6)
            and abs(l.center[1] - stamp.center[1] - p(50)) <= p(8)
            and _separator(im, d, l)
        ):
            notice = PRIVATE_NOTICE

    buttons = view.buttons(im, d)
    card = None
    if not warnings and len(buttons) == 1 and abs(buttons[0][1] - stamp.center[1]) <= p(6):
        matches = view.cards(im, d)
        if len(matches) == 1 and matches[0].button == buttons[0] and matches[0].top == top:
            card = matches[0]
    # Keep read-only and interactive IDs disjoint even when the body is identical.
    digest = hashlib.sha256(b"interactive" if card else b"inspection")
    digest.update(
        im.crop((d.left + d.margin, top, d.right - d.margin - p(55), stamp.b + p(2))).tobytes()
    )
    if card:
        digest.update(card.id.encode("ascii"))
    post_id = PREFIX + digest.hexdigest()[:24]
    if card:
        card = replace(card, id=post_id)
    return Detail(post_id, top, stamp, rows, notice, len(buttons), card)


def ensure_interaction(target, action):
    state = target["interactions"][action]
    if state == "needs_menu":
        return
    name = {"like": "点赞", "unlike": "取消赞", "comment": "评论"}[action]
    code, message = {
        "disabled": ("private_comment_disabled", f"微信提示「{target['notice']}」，无法评论。"),
        "no_entry": ("no_reaction_entry", f"这条详情中没有识别到{name}入口。"),
        "unknown": ("interaction_unknown", f"无法确认这条详情的{name}入口，已停止。"),
    }[state]
    raise DeskError(
        code,
        message,
        operation=action,
        post_id=target["post_id"],
        scope=target["scope"],
        notice=target["notice"],
        attempted=0,
        verified=0,
    )


def match_photo(im, d, detail, text, files):
    """Only the verified one-photo layout with one caption line is supported."""
    from .moment_album import caption_matches
    from .moment_post import similar_photo

    if (
        detail.notice != PRIVATE_NOTICE
        or detail.button_count
        or len(files) != 1
        or files[0].suffix.lower() in (".mp4", ".mov")
        or not text
        or "\n" in text
    ):
        return False
    p = d.p
    x = d.left + d.margin + p(52)
    y = detail.top + p(52)
    size = p(180)
    if x + size > d.right or abs(detail.stamp.center[1] - (y + size + p(24))) > p(5):
        return False
    return caption_matches(
        im, (x - p(4), detail.top + p(24), d.right - p(12), y - p(3)), text, d.scale
    ) and similar_photo(im.crop((x, y, x + size, y + size)), files[0])


def visible(detail, d, keyword=""):
    needle = compact(keyword)
    hits = [row for row in detail.rows if not needle or needle in compact(row.text)]
    return {
        "scope": "moment_detail",
        "posts": [detail.describe(d)] if hits else [],
        "lines": [{"text": row.text, "y": row.y} for row in hits],
    }
