"""Own one WeChat window for the duration of a command."""

import time
from dataclasses import dataclass

import win32gui
from PIL import Image, ImageChops

from . import moment_view as mv
from . import vision as v
from .capture import find_window, interactive, version
from .controls import Clipboard, activate, click, shortcut
from .errors import DeskError, require
from .ocr import engine


@dataclass
class Frame:
    image: Image.Image
    box: tuple
    layout: v.Layout
    title: str

    def check(self, target, *, exact=True):
        matches = (
            v.normalized(target) == v.normalized(self.title) if exact else v.matches(target, self.title)
        )
        require(matches, "title_mismatch", "未能准确核对聊天标题，已停止。")
        require(not self.layout.panel, "side_panel", "聊天资料侧栏遮挡了输入区，请先关闭侧栏。")

    def check_editor(self, staged):
        require(
            self.box == staged.box and self.layout == staged.layout,
            "window_changed",
            "提交前窗口发生改变。",
        )
        change = ImageChops.difference(
            self.image.crop(self.layout.editor), staged.image.crop(self.layout.editor)
        )
        columns, _ = change.convert("L").point(lambda x: 255 if x > 30 else 0).getprojection()
        # A blinking caret can move between two different columns during text verification.
        require(sum(columns) <= self.layout.px(3), "draft_changed", "输入内容发生变化，取消提交。")


class Desktop:
    def __init__(self):
        self.win = find_window()

    @property
    def identity(self):
        return self.win.identity

    def frame(self, foreground=False):
        self.win.ensure(foreground)
        box = self.win.rect
        image = self.win.capture()
        self.win.ensure(foreground)
        require(self.win.rect == box, "window_changed", "微信窗口已移动。")
        require(
            not (mv.selected(image, self.win.scale) and mv.discover_entry(image, self.win.scale)),
            "moments_active",
            "当前为朋友圈页面，请使用朋友圈工具或先切回聊天。",
        )
        layout = v.detect(image, self.win.scale)
        return Frame(image, box, layout, v.header(image, layout))

    def status(self):
        w = self.win
        info = {
            "version": version(w.exe),
            "dpi_scale": w.scale,
            "minimized": bool(win32gui.IsIconic(w.hwnd)),
            "interactive": interactive(),
            "ocr": engine().recognizer_language.language_tag,
        }
        try:
            f = self.frame()
            info.update(
                title_readable=bool(f.title),
                side_panel=bool(f.layout.panel),
                width=f.layout.w,
                height=f.layout.h,
                layout_ok=True,
            )
        except DeskError as e:
            if e.code == "moments_active":
                from . import moment_detail
                from .moment_album import album_left

                image = w.capture()
                left = album_left(image, w.scale)
                state = "timeline"
                if left is not None:
                    pane = moment_detail.pane(image, left, w.scale)
                    state = "detail" if moment_detail.has_header(image, pane) else "album"
                info.update(
                    layout_ok=True,
                    surface="moments",
                    moments_view=state,
                    side_panel=left is not None,
                    width=image.width,
                    height=image.height,
                )
            else:
                info.update(layout_ok=False, reason=e.code)
        info.setdefault("surface", "chat" if info.get("layout_ok") else "unknown")
        return info

    def sessions(self):
        frame = self.frame()
        return [name for name, _ in v.session_rows(frame.image, frame.layout)]

    def read(self, target=None):
        f = self.navigate(target) if target else self.frame()
        require(f.title, "unreadable_title", "无法识别当前会话标题。")
        rows = v.read_rows(f.image, f.layout)
        return {
            "title": f.title,
            "scope": "visible_ocr",
            "lines": rows,
            "side_panel": bool(f.layout.panel),
        }

    def navigate(self, target):
        """Click only a single exact visible label. Never press Enter on a search result."""
        activate(self.win)
        f = self.frame(True)
        visible = [pt for name, pt in v.session_rows(f.image, f.layout) if v.matches(target, name)]
        require(len(visible) <= 1, "ambiguous_chat", "可见列表里存在重名会话，请使用唯一备注。")
        if v.matches(target, f.title):
            # The current chat can change while OCR scans the visible list.
            current = self.frame(True)
            require(v.matches(target, current.title), "title_mismatch", "检查会话期间目标发生变化。")
            return current
        if visible:
            point = visible[0]
        else:
            # Use the fixed search box in the left pane. Do not change the current message draft.
            p = f.layout.px
            with Clipboard() as clip:
                click(self.win, f.box, (p(138), p(56)))
                time.sleep(0.18)
                shortcut(self.win, "A")
                clip.write(target)
                clip.paste(self.win)
                time.sleep(0.85)
            self.win.ensure(True)
            im = self.win.capture()
            hits = [l for l in v.search_rows(im, f.layout) if v.matches(target, l.text)]
            require(
                len(hits) == 1,
                "ambiguous_chat" if hits else "chat_not_found",
                "未找到唯一且完整匹配的会话，请手动打开目标聊天再试。",
            )
            point = hits[0].center
        click(self.win, f.box, point)
        time.sleep(0.48)
        for _ in range(4):
            candidate = self.frame(True)
            if v.matches(target, candidate.title):
                return candidate
            time.sleep(0.2)
        raise DeskError("title_mismatch", "切换后未识别到目标标题，未发送任何内容。")

    def preflight(self, target, navigate=False):
        # A manual CLI confirmation usually starts in a foreground terminal.
        # Inspect the same chat without taking focus until the ticket is validated.
        f = self.navigate(target) if navigate else self.frame()
        f.check(target, exact=False)
        require(v.editor_empty(f.image, f.layout), "draft_present", "输入框不是空的，已保留原草稿。")
        return f.title

    def begin_commit(self):
        # Once per authorized request. stage() will verify the title and editor again.
        activate(self.win)

    def _editor_check(self, f, target, kind, value):
        f.check(target)
        require(v.has_send_button(f.image, f.layout), "not_staged", "粘贴后没有识别到可用的发送按钮。")
        if kind == "file":
            area = f.image.crop(f.layout.editor)
            # WeChat abbreviates long attachment names. The file clipboard was built from one path.
            require(
                v.preview_file(area, value),
                "unverified_attachment",
                "无法核对输入框中的附件名或大小，已停止。请检查并清理草稿后再操作。",
            )

    def stage(self, target, kind, value):
        f = self.frame(True)
        f.check(target)
        d = f.layout
        require(v.editor_empty(f.image, d), "draft_present", "输入框已有内容。")
        with Clipboard() as clip:
            click(self.win, f.box, (d.split + d.px(55), d.input_top + d.px(24)))
            time.sleep(0.12)
            current = self.frame(True)
            current.check(target)
            require(
                current.box == f.box and v.editor_empty(current.image, current.layout),
                "draft_present",
                "输入框已变化，取消粘贴。",
            )
            clip.write(value, is_file=kind == "file")
            clip.paste(self.win)
            time.sleep(0.45)
            staged = self.frame(True)
            self._editor_check(staged, target, kind, value)
            if kind == "text":
                require(
                    clip.compare_editor(self.win, value),
                    "draft_mismatch",
                    "粘贴后回读文字不一致，没有点击发送。",
                )
                # Deselect text without sending or deleting it.
                click(
                    self.win,
                    staged.box,
                    (
                        staged.layout.split + staged.layout.px(50),
                        staged.layout.input_top + staged.layout.px(25),
                    ),
                )
                time.sleep(0.12)
                before, staged = staged, self.frame(True)
                staged.check_editor(before)
                self._editor_check(staged, target, kind, value)
        return staged

    def submit(self, target, kind, value, staged, mark_attempt):
        """One mouse click. A timeout must never trigger a second send."""
        f = self.frame(True)
        self._editor_check(f, target, kind, value)
        f.check_editor(staged)
        require(
            not self._evidence(f, kind, value),
            "possible_duplicate",
            "末条消息可能与待发内容重复，保留草稿等待人工核对。",
        )
        # OCR above can take a moment. Recheck the live editor before allowing a single click.
        final = self.frame(True)
        final.check(target)
        final.check_editor(staged)
        require(v.has_send_button(final.image, final.layout), "not_staged", "发送按钮已变化。")
        mark_attempt()
        click(self.win, final.box, final.layout.button)
        # Require a new right-side bubble, a cleared composer, and two stable observations.
        stable = 0
        deadline = time.monotonic() + (18 if kind == "file" else 7)
        while time.monotonic() < deadline:
            time.sleep(0.55)
            after = self.frame()
            if v.normalized(target) != v.normalized(after.title) or after.layout.panel:
                return False
            if v.editor_empty(after.image, after.layout) and self._evidence(after, kind, value):
                stable += 1
                if stable >= 2:
                    return True
            else:
                stable = 0
        return False

    @staticmethod
    def _evidence(f, kind, value):
        if kind == "text":
            return v.text_evidence(f.image, f.layout, value)
        return v.file_evidence(f.image, f.layout, value.name, value.stat().st_size)
