"""On-demand, foreground Windows Moments navigation and single-card interactions."""

import time
from dataclasses import dataclass

import win32gui as gui
from PIL import Image, ImageChops, ImageStat

from . import moment_album as album
from . import moment_detail as detail
from . import moment_view as view
from .capture import nearby_windows, owned_by
from .controls import Clipboard, activate, click, wheel
from .errors import DeskError, require
from .ocr import lines
from .vision import compact


@dataclass
class Page:
    im: Image.Image
    d: view.Feed
    box: tuple
    panel: detail.Detail | None = None

    def target(self, post_id):
        if self.panel:
            require(
                self.panel.post_id == post_id and self.panel.card is not None,
                "stale_post",
                "目标详情已变化或当前没有可核实的互动入口。",
            )
            return self.panel.card
        require(not post_id.startswith(detail.PREFIX), "stale_post", "目标详情已经关闭。")
        return view.locate(self.im, self.d, post_id)

    def visible(self, keyword=""):
        if self.panel:
            return detail.visible(self.panel, self.d, keyword)
        return view.visible(self.im, self.d, keyword)


def feedback_state(im, s, *, comment_only=False):
    """Verify an exact Weixin feedback popover. Return current state, never blindly toggle."""
    p = lambda n: round(n * s)
    require(
        abs(im.width - p(181)) <= p(3) and abs(im.height - p(36)) <= p(3),
        "unknown_menu",
        "互动菜单尺寸不匹配。",
    )
    right = im.crop(view.rect(s, 129, 3, 177, 31))
    strip = Image.new("RGB", (right.width * 3, right.height))
    for i in range(3):
        strip.paste(right, (right.width * i, 0))
    require(
        any(
            compact("".join(l.text for l in lines(strip, zoom=z))) == "评论评论评论" for z in (3, 2, 4)
        ),
        "unknown_menu",
        "未识别到评论入口。",
    )
    if comment_only:
        # The right-hand command is independent of the heart's current state.
        return None
    gray = im.convert("L")
    bg = gray.getpixel((p(12), p(18)))

    def bright(x, y):
        return abs(gray.getpixel((p(x), p(y))) - bg) > 66

    # The single 赞 glyph is often misread as 螯 by WinRT. Require independent
    # evidence from its narrow glyph bounds AND the unfilled, centered heart.
    mark = (
        gray.crop(view.rect(s, 46, 6, 84, 30)).point(lambda c: 255 if abs(c - bg) > 60 else 0).getbbox()
    )
    hollow = (
        sum(bright(x, y) for x, y in [(32, 12), (39, 12), (29, 16), (42, 16), (35, 24), (36, 24)]) >= 4
    )
    if (
        mark
        and p(11) <= mark[2] - mark[0] <= p(16)
        and p(2) <= mark[0] <= p(6)
        and hollow
        and not bright(36, 17)
    ):
        return False
    for z in (2, 3, 4):
        content = compact("".join(l.text for l in lines(im, view.rect(s, 13, 2, 89, 34), z)))
        if content.endswith(("取消", "取消赞", "取消点赞")):
            return True
    raise DeskError("unknown_like_state", "没有确定当前状态是赞还是取消，未切换。")


def feedback_popup(main, page, card, *, optional=False):
    x, y = card.button
    p = page.d.p
    left, top, *_ = page.box
    result = []
    for u in nearby_windows(main):
        a, b, r, end = u.rect
        if (
            owned_by(u, main)
            and "ToolSaveBits" in gui.GetClassName(u.hwnd)
            and abs(r - a - p(181)) <= p(3)
            and abs(end - b - p(36)) <= p(3)
            and abs(r - (left + x - p(20))) <= p(7)
            and abs((b + end) // 2 - top - y) <= p(5)
        ):
            result.append(u)
    if optional and not result:
        return None
    require(len(result) == 1, "missing_menu", "没有找到与这条动态对应的唯一互动菜单。")
    return result[0]


def comment_editor(page, card):
    """Locate the green editor border directly under the chosen post."""
    im, d = page.im, page.d
    p = d.p
    x0 = card.body[0] + p(10)
    x1 = card.button[0] + p(8)

    def line(y):
        def border(x):
            r, g, b = im.getpixel((x, y))
            return g - r > 20 and g > b and g > 60

        return sum(border(x) for x in range(x0 + p(12), x1 - p(12), p(12))) >= 0.7 * (
            (x1 - x0 - p(24)) / p(12)
        )

    candidates = [
        a
        for a, _ in view.runs(
            y for y in range(card.button[1] + p(16), min(im.height, card.bottom + p(8))) if line(y)
        )
    ]
    require(
        len(candidates) == 2 and p(90) <= candidates[1] - candidates[0] <= p(180),
        "comment_not_found",
        "没有识别到目标动态下的完整评论输入框。",
    )
    return (x0, candidates[0], x1, candidates[1])


def empty_comment(im, d, area):
    x, y, r, b = area
    p = d.p
    body = im.crop((x + p(5), y + p(4), r - p(6), b - p(38))).convert("L")
    bg = ImageStat.Stat(body).median[0]
    mask = body.point(lambda c: 255 if abs(c - bg) > 108 else 0)
    return sum(mask.getprojection()[0]) <= p(3) and not view.solid_green(
        im, (r - p(53), b - p(30), r - p(44), b - p(16))
    )


class Timeline:
    def __init__(self, main):
        self.main = main

    def page(self, foreground=False, *, post_id=None, allow_detail=False):
        w = self.main
        w.ensure(foreground)
        box = w.rect
        im = w.capture()
        w.ensure(foreground)
        require(
            w.rect == box and gui.IsWindowEnabled(w.hwnd),
            "window_changed",
            "微信位置发生变化或编辑器尚未关闭。",
        )
        left = album.album_left(im, w.scale)
        wants_detail = post_id is not None and post_id.startswith(detail.PREFIX)
        if left is not None:
            require(
                wants_detail or allow_detail and post_id is None,
                "album_open",
                "已打开相册侧栏，不能操作背景时间线。请检查详情或关闭侧栏。",
            )
            d = detail.pane(im, left, w.scale)
            panel = detail.analyze(im, d)
            require(
                post_id is None or post_id == panel.post_id,
                "stale_post",
                "目标详情已变化，请重新读取核对。",
            )
            return Page(im, d, box, panel)
        require(not wants_detail, "stale_post", "未找到指定的详情，请重新读取核对。")
        d = view.detect(im, w.scale)
        if post_id is not None:
            require(view.camera(im, w.scale), "no_toolbar", "未能核实时间线工具栏，已停止互动。")
        return Page(im, d, box)

    def open(self, refresh=False):
        w = self.main
        activate(w)
        im = w.capture()
        if not view.discover_entry(im, w.scale):
            click(w, w.rect, view.rect(w.scale, 30, 256))
            time.sleep(0.48)
            im = w.capture()
        require(view.discover_entry(im, w.scale), "no_entry", "微信发现页没有识别到朋友圈入口。")
        if not view.selected(im, w.scale):
            click(w, w.rect, view.rect(w.scale, 108, 103))
            time.sleep(1.35)
        f = self.page(True)
        if refresh:
            require(view.camera(f.im, w.scale), "no_toolbar", "未能核实朋友圈工具栏。")
            click(w, f.box, (f.d.width - f.d.p(152), f.d.p(56)))
            time.sleep(1.35)
            f = self.page(True)
        return f

    def browse(self, action, keyword, direction, steps, refresh):
        if action == "open":
            page = self.open(refresh)
        elif action == "scroll":
            require(
                direction in ("up", "down") and type(steps) is int and 1 <= steps <= 6,
                "invalid_steps",
                "请选择上下方向，步数 1–6。",
            )
            activate(self.main)
            for _ in range(steps):
                page = self.page(True)
                wheel(self.main, page.box, (page.d.left + page.d.p(17), page.d.height // 2), direction)
                time.sleep(0.16)
            time.sleep(0.55)
            page = self.page(True)
        else:
            page = self.page(allow_detail=True)
        return page.visible(keyword)

    def inspect(self, post_id=None):
        page = self.page(post_id=post_id, allow_detail=True)
        if page.panel:
            return page.panel.describe(page.d)
        if post_id is None:
            return {
                "scope": "visible_moments_ocr",
                "posts": [
                    {
                        **card.describe(page.im, page.d),
                        "interactions": dict.fromkeys(detail.ACTIONS, "needs_menu"),
                    }
                    for card in view.cards(page.im, page.d)
                ],
            }
        return {
            **page.target(post_id).describe(page.im, page.d),
            "scope": "visible_moments_ocr",
            "interactions": dict.fromkeys(detail.ACTIONS, "needs_menu"),
        }

    def target(self, post_id):
        return self.inspect(post_id)

    def expand(self, post_id):
        self.page(post_id=post_id).target(post_id)
        activate(self.main)
        page = self.page(True, post_id=post_id)
        card = page.target(post_id)
        x, _, _, _ = card.body
        hits = [
            l
            for l in lines(page.im, card.body, zoom=3)
            if compact(l.text) == "全文" and abs(l.x - x) < page.d.p(10)
        ]
        require(len(hits) == 1, "no_expand", "没有识别到唯一的全文入口。")
        now = self.page(True, post_id=post_id)
        require(now.target(post_id) == card and now.box == page.box, "stale_post", "动态位置发生变化。")
        click(self.main, page.box, hits[0].center)
        time.sleep(0.55)
        return self.browse("read", "", "down", 1, False)

    def menu(self, post_id, *, comment_only=False, allow_unknown=False):
        page = self.page(True, post_id=post_id)
        card = page.target(post_id)
        require(
            feedback_popup(self.main, page, card, optional=True) is None,
            "menu_open",
            "已有互动菜单，请先核对当前窗口。",
        )
        click(self.main, page.box, card.button)
        time.sleep(0.38)
        states = []
        popup = box = None
        for _ in range(2):
            current = self.page(True, post_id=post_id)
            require(
                current.box == page.box and current.target(post_id).button == card.button,
                "stale_post",
                "菜单弹出后动态已变化。",
            )
            u = feedback_popup(self.main, current, card)
            require(popup is None or u == popup and u.rect == box, "stale_menu", "互动菜单已变化。")
            popup, box = u, u.rect
            try:
                state = feedback_state(u.capture(auxiliary=True), u.scale, comment_only=comment_only)
            except DeskError as exc:
                if exc.code != "unknown_like_state":
                    raise
                state = None
            states.append(state)
        require(
            states[0] == states[1] and popup.rect == box,
            "stale_menu",
            "读取期间赞的状态或菜单位置发生变化，未继续操作。",
        )
        if not allow_unknown and not comment_only and states[0] is None:
            self.close_menu(current, card, popup)
            raise DeskError("unknown_like_state", "没有确定当前状态是赞还是取消，未切换。")
        return popup, box, states[0], card, current

    def close_menu(self, page, card, popup):
        fresh = self.page(True, post_id=card.id)
        require(
            fresh.box == page.box and fresh.target(card.id).button == card.button,
            "stale_post",
            "关闭菜单前目标位置已变。",
        )
        require(feedback_popup(self.main, page, card) == popup, "stale_menu", "互动菜单已变化。")
        click(self.main, page.box, card.button)
        time.sleep(0.22)
        require(
            feedback_popup(self.main, page, card, optional=True) is None,
            "menu_open",
            "未确认原菜单已关闭，请核对界面。",
        )

    def reactions(self, post_id):
        target = self.inspect(post_id)
        if "needs_menu" not in target["interactions"].values():
            return {**target, "menu_checked": False, "liked": None}
        activate(self.main)
        popup, _, liked, card, page = self.menu(post_id, allow_unknown=True)
        self.close_menu(page, card, popup)
        commands = {"like": "unknown", "unlike": "unknown", "comment": "available"}
        if liked is not None:
            commands["like"] = "already_set" if liked else "available"
            commands["unlike"] = "available" if liked else "already_set"
        return {**target, "menu_checked": True, "liked": liked, "interactions": commands}

    def interact(self, post_id, action, text, liked, mark):
        activate(self.main)
        u, box, state, card, page = self.menu(post_id, comment_only=action == "comment")
        if action == "like":
            if state == liked:
                self.close_menu(page, card, u)
                raise DeskError("already_set", "当前已经是指定状态，没有重复切换。")
            mark()
            click(u, box, view.rect(u.scale, 46, 18), owner=self.main)
            time.sleep(0.72)
            # Reopen only the same menu, never re-click the reaction.
            popup, _, after, new_card, latest = self.menu(post_id)
            self.close_menu(latest, new_card, popup)
            return after == liked
        require(action == "comment", "unknown_action", "仅支持点赞或评论。")
        existing = card.describe(page.im, page.d)["reactions_ocr"]
        if any(compact(text) in compact(line) for line in existing):
            self.close_menu(page, card, u)
            raise DeskError("possible_duplicate", "已经能看到相同评论，未重复提交。")
        click(u, box, view.rect(u.scale, 139, 18), owner=self.main)
        time.sleep(0.65)
        return self.comment(post_id, text, mark)

    def comment(self, post_id, text, mark):
        frame = self.page(True, post_id=post_id)
        area = comment_editor(frame, frame.target(post_id))
        x, y, r, b = area
        p = frame.d.p
        place = (x + p(30), y + p(19))
        with Clipboard() as clip:
            require(empty_comment(frame.im, frame.d, area), "draft_present", "现有评论草稿会被保留。")
            click(self.main, frame.box, place)
            time.sleep(0.16)
            fresh = self.page(True, post_id=post_id)
            require(
                comment_editor(fresh, fresh.target(post_id)) == area
                and empty_comment(fresh.im, fresh.d, area),
                "draft_present",
                "评论输入框发生变化。",
            )
            clip.write(text)
            clip.paste(self.main)
            time.sleep(0.3)
            staged = self.page(True, post_id=post_id)
            require(
                comment_editor(staged, staged.target(post_id)) == area,
                "comment_changed",
                "评论框已变化，保留草稿。",
            )
            require(clip.compare_editor(self.main, text), "comment_changed", "评论正文回读不一致。")
            click(self.main, frame.box, place)
            time.sleep(0.2)
        final = self.page(True, post_id=post_id)
        require(
            comment_editor(final, final.target(post_id)) == area and final.box == frame.box,
            "stale_post",
            "提交前动态或输入区发生变化。",
        )
        require(
            view.solid_green(final.im, (r - p(53), b - p(30), r - p(44), b - p(16))),
            "not_ready",
            "未确认评论发送按钮。",
        )
        diff = ImageChops.difference(final.im.crop(area), staged.im.crop(area)).convert("L")
        require(
            sum(diff.point(lambda v: 255 if v > 36 else 0).getprojection()[0]) <= p(3),
            "comment_changed",
            "评论发生变化，已停止提交。",
        )
        mark()
        click(self.main, final.box, (r - p(35), b - p(22)))
        for _ in range(2):
            time.sleep(0.72)
            result = self.page(post_id=post_id)
            target = result.target(post_id)
            try:
                comment_editor(result, target)
                return False
            except DeskError:
                pass
            messages = target.describe(result.im, result.d)["reactions_ocr"]
            if not any(compact(line).endswith(compact(text)) for line in messages):
                return False
        return True
