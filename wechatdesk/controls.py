"""Foreground operations for Windows WeChat. No implicit Send/Enter or blind retries."""

import struct
import time
from contextlib import contextmanager

import win32api as wa
import win32clipboard as cb
import win32con as vk
import win32gui as gui

from .errors import DeskError, require


def activate(window):
    window.ensure()
    if gui.GetForegroundWindow() != window.hwnd:
        try:
            gui.SetForegroundWindow(window.hwnd)
        except gui.error:
            pass
        time.sleep(0.35)
    window.ensure(True)


def _point(window, box, point, owner=None):
    foreground = owner if owner is not None else window
    foreground.ensure(True)
    window.ensure()
    if owner is not None:
        from .capture import owned_by

        require(owned_by(window, owner), "wrong_popup", "浮层不属于预期的微信窗口。")
    require(box == window.rect, "window_changed", "微信窗口已移动。")
    x, y = box[0] + point[0], box[1] + point[1]
    require(box[0] <= x < box[2] and box[1] <= y < box[3], "bad_point", "点击位置超出了目标窗口。")
    require(window.visible_at(x, y), "obscured", "微信目标位置被其他窗口遮挡。")
    wa.SetCursorPos((x, y))
    foreground.ensure(True)
    require(
        wa.GetCursorPos() == (x, y) and window.visible_at(x, y) and window.rect == box,
        "interrupted",
        "鼠标或窗口位置已变化。",
    )


def click(window, box, point, *, right=False, owner=None):
    _point(window, box, point, owner)
    down, up = (
        (vk.MOUSEEVENTF_RIGHTDOWN, vk.MOUSEEVENTF_RIGHTUP)
        if right
        else (vk.MOUSEEVENTF_LEFTDOWN, vk.MOUSEEVENTF_LEFTUP)
    )
    wa.mouse_event(down, 0, 0)
    wa.mouse_event(up, 0, 0)


def wheel(window, box, point, direction):
    require(direction in ("up", "down"), "invalid_direction", "只能向上或向下滚动。")
    _point(window, box, point)
    wa.mouse_event(vk.MOUSEEVENTF_WHEEL, 0, 0, 120 if direction == "up" else -120)


def shortcut(window, letter):
    window.ensure(True)
    require(letter in ("A", "C", "V"), "invalid_key", "快捷键不在允许范围内。")
    require(
        not any(
            wa.GetAsyncKeyState(k) & 0x8000
            for k in (vk.VK_SHIFT, vk.VK_CONTROL, vk.VK_MENU, vk.VK_LWIN, vk.VK_RWIN)
        ),
        "interrupted",
        "键盘有按键正被按下。",
    )
    wa.keybd_event(vk.VK_CONTROL, 0, 0, 0)
    try:
        wa.keybd_event(ord(letter), 0, 0, 0)
        wa.keybd_event(ord(letter), 0, vk.KEYEVENTF_KEYUP, 0)
    finally:
        wa.keybd_event(vk.VK_CONTROL, 0, vk.KEYEVENTF_KEYUP, 0)
    time.sleep(0.09)


@contextmanager
def opened():
    for _ in range(15):
        try:
            cb.OpenClipboard(gui.GetDesktopWindow())
            break
        except cb.error:
            time.sleep(0.02)
    else:
        raise DeskError("clipboard_busy", "剪贴板正在使用。")
    try:
        yield
    finally:
        cb.CloseClipboard()


def hdrop(paths):
    names = "\0".join(str(p) for p in paths) + "\0\0"
    return struct.pack("<IiiII", 20, 0, 0, 0, 1) + names.encode("utf-16le")


class Clipboard:
    """Restore common clipboard data when it has not been replaced by the user."""

    def __enter__(self):
        self.old = []
        self.sequence = None
        with opened():
            for form in (vk.CF_HDROP, vk.CF_UNICODETEXT, vk.CF_DIB):
                if cb.IsClipboardFormatAvailable(form):
                    value = cb.GetClipboardData(form)
                    self.old.append((form, hdrop(value) if form == vk.CF_HDROP else value))
            require(
                self.old or not cb.CountClipboardFormats(),
                "clipboard_unsupported",
                "剪贴板含不支持还原的内容，请先自行保存。",
            )
            self.original_sequence = cb.GetClipboardSequenceNumber()
        return self

    def _restore(self):
        cb.EmptyClipboard()
        for form, value in self.old:
            if form == vk.CF_UNICODETEXT:
                cb.SetClipboardText(value, form)
            else:
                cb.SetClipboardData(form, value)

    def write(self, payload, is_file=False):
        raw = hdrop([payload]) if is_file else payload
        with opened():
            expected = self.original_sequence if self.sequence is None else self.sequence
            require(cb.GetClipboardSequenceNumber() == expected, "clipboard_changed", "剪贴板已变化。")
            cb.EmptyClipboard()
            try:
                if is_file:
                    cb.SetClipboardData(vk.CF_HDROP, raw)
                else:
                    cb.SetClipboardText(raw, vk.CF_UNICODETEXT)
            except (cb.error, OSError, ValueError, TypeError, MemoryError):
                self._restore()
                self.sequence = None
                raise
        # Windows can synthesize other formats and bump its sequence on close.
        self.sequence = cb.GetClipboardSequenceNumber()
        self.expected = (is_file, str(payload))

    def paste(self, window):
        is_file, payload = self.expected
        with opened():
            require(
                self.sequence == cb.GetClipboardSequenceNumber(), "clipboard_changed", "剪贴板已变化。"
            )
            form = vk.CF_HDROP if is_file else vk.CF_UNICODETEXT
            require(cb.IsClipboardFormatAvailable(form), "clipboard_changed", "剪贴板类型已变化。")
            content = cb.GetClipboardData(form)
            require(
                content == ((payload,) if is_file else payload), "clipboard_changed", "剪贴板已变化。"
            )
            self.sequence = cb.GetClipboardSequenceNumber()
        require(self.sequence == cb.GetClipboardSequenceNumber(), "clipboard_changed", "剪贴板已变化。")
        shortcut(window, "V")

    def compare_editor(self, window, expected):
        # A fresh selection copy must match the original exactly; OCR need not read prose perfectly.
        shortcut(window, "A")
        self.write("")
        shortcut(window, "C")
        for _ in range(12):
            if cb.GetClipboardSequenceNumber() != self.sequence:
                with opened():
                    if cb.IsClipboardFormatAvailable(vk.CF_UNICODETEXT):
                        got = cb.GetClipboardData(vk.CF_UNICODETEXT)
                        if got.replace("\r\n", "\n") == expected.replace("\r\n", "\n"):
                            self.sequence = cb.GetClipboardSequenceNumber()
                            return True
                return False
            time.sleep(0.03)
        return False

    def __exit__(self, *exc):
        if self.sequence is None:
            return
        with opened():
            if self.sequence == cb.GetClipboardSequenceNumber():
                self._restore()
