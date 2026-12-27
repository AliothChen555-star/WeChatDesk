"""Win32 client-area capture. Only accept a single visible WeChat main window."""

from ctypes import WinDLL, c_uint, c_void_p
from ctypes import wintypes as wt
from dataclasses import dataclass
from pathlib import Path

import psutil
import win32api
import win32gui as gui
import win32process
import win32ui
from PIL import Image, ImageGrab, ImageStat

from .errors import DeskError, require

user = WinDLL("user32", use_last_error=True)


def api(name, returns, *arguments):
    fn = getattr(user, name)
    fn.restype, fn.argtypes = returns, list(arguments)
    return fn


api("SetProcessDpiAwarenessContext", wt.BOOL, c_void_p)(c_void_p(-4))
print_window = api("PrintWindow", wt.BOOL, wt.HWND, wt.HDC, c_uint)
get_dpi = api("GetDpiForWindow", c_uint, wt.HWND)
open_desktop = api("OpenInputDesktop", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
close_desktop = api("CloseDesktop", wt.BOOL, wt.HANDLE)
root_of = api("GetAncestor", wt.HWND, wt.HWND, c_uint)


def interactive():
    desktop = open_desktop(0, False, 0x0001 | 0x0100)
    if desktop:
        close_desktop(desktop)
    return bool(desktop)


def version(exe):
    data = win32api.GetFileVersionInfo(exe, "\\")
    high, low = data["FileVersionMS"], data["FileVersionLS"]
    return ".".join(str(n) for n in (high >> 16, high & 65535, low >> 16, low & 65535))


@dataclass(frozen=True)
class Window:
    hwnd: int
    pid: int
    exe: str
    label: str

    @property
    def identity(self):
        return (self.hwnd, self.pid, psutil.Process(self.pid).create_time())

    @property
    def rect(self):
        x, y = gui.ClientToScreen(self.hwnd, (0, 0))
        _, _, w, h = gui.GetClientRect(self.hwnd)
        return x, y, x + w, y + h

    @property
    def scale(self):
        return (get_dpi(self.hwnd) or 96) / 96

    def ensure(self, foreground=False):
        require(interactive(), "desktop_locked", "桌面锁定或不可交互。")
        h = self.hwnd
        require(
            gui.IsWindow(h) and gui.IsWindowVisible(h) and not gui.IsIconic(h),
            "not_visible",
            "请从托盘打开已登录的微信主窗口并保持展开。",
        )
        require(
            gui.GetWindowText(h) == self.label
            and win32process.GetWindowThreadProcessId(h)[1] == self.pid,
            "window_changed",
            "微信窗口发生了变化。",
        )
        if foreground:
            require(
                gui.GetForegroundWindow() == h and gui.IsWindowEnabled(h),
                "focus_lost",
                "前台窗口发生变化，操作已停止。",
            )

    def visible_at(self, x, y):
        return root_of(gui.WindowFromPoint((x, y)), 2) == self.hwnd

    def capture(self, *, auxiliary=False):
        self.ensure()
        box = self.rect
        x, y, r, b = box
        width, height = r - x, b - y
        require(
            (40 if auxiliary else 540) <= width <= 8192
            and (20 if auxiliary else 400) <= height <= 4320,
            "unsupported_size",
            "请展开微信主窗口并使用双栏布局。",
        )
        dc = gui.GetDC(self.hwnd)
        source = win32ui.CreateDCFromHandle(dc)
        dest = source.CreateCompatibleDC()
        bitmap = win32ui.CreateBitmap()
        try:
            bitmap.CreateCompatibleBitmap(source, width, height)
            old = dest.SelectObject(bitmap)
            try:
                ok = print_window(self.hwnd, dest.GetSafeHdc(), 3)  # client only + full content
                if ok:
                    image = Image.frombytes(
                        "RGB", (width, height), bitmap.GetBitmapBits(True), "raw", "BGRX", 0, 1
                    )
                    if max(ImageStat.Stat(image.resize((100, 80))).stddev) > 2:
                        return image
            finally:
                dest.SelectObject(old)
        finally:
            if bitmap.GetHandle():
                gui.DeleteObject(bitmap.GetHandle())
            dest.DeleteDC()
            gui.ReleaseDC(self.hwnd, dc)
        # Do not fall back to a whole-desktop screenshot or another app's pixels.
        self.ensure(True)
        require(
            all(
                self.visible_at(x + i * width // 10, y + j * height // 10)
                for i in range(1, 10)
                for j in range(1, 10)
            ),
            "obscured",
            "微信窗口被遮挡。",
        )
        image = ImageGrab.grab(bbox=box, all_screens=True)
        self.ensure(True)
        require(self.rect == box, "window_changed", "微信窗口位置已变化。")
        return image


def _candidates() -> list[Window]:
    windows = []

    def visit(hwnd, _):
        try:
            if not gui.IsWindowVisible(hwnd):
                return
            label = gui.GetWindowText(hwnd)
            if label not in {"微信", "WeChat", "Weixin"}:
                return
            cls = gui.GetClassName(hwnd)
            if not (cls.startswith("Qt") or cls == "WeChatMainWndForPC"):
                return
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            path = psutil.Process(pid).exe()
            if Path(path).name.casefold() in {"weixin.exe", "wechat.exe"}:
                windows.append(Window(hwnd, pid, path, label))
        except (psutil.Error, OSError, gui.error):
            pass

    gui.EnumWindows(visit, None)
    return windows


def owned_by(window, parent):
    if window.pid != parent.pid:
        return False
    current = window.hwnd
    for _ in range(8):
        current = gui.GetWindow(current, 4)  # GW_OWNER works for nested Qt modals too.
        if not current:
            return False
        if current == parent.hwnd:
            return True
    return False


def find_window() -> Window:
    # Qt also titles its context menus "Weixin". They belong to a main window.
    candidates = _candidates()
    windows = [
        w
        for w in candidates
        if "ToolSaveBits" not in gui.GetClassName(w.hwnd)
        and not any(owned_by(w, parent) for parent in candidates if w.hwnd != parent.hwnd)
    ]
    if not windows:
        raise DeskError("not_visible", "未发现微信主窗口，请打开已登录的 Windows 微信。")
    require(len(windows) == 1, "multiple_windows", "检测到多个微信主窗口，无法确认使用哪个账号。")
    return windows[0]


def nearby_windows(main: Window) -> list[Window]:
    """Visible Qt surfaces and standard file pickers of the same process on this monitor."""
    found = []
    left, top, right, bottom = main.rect

    def visit(hwnd, _):
        try:
            if hwnd == main.hwnd or not gui.IsWindowVisible(hwnd) or gui.IsIconic(hwnd):
                return
            if win32process.GetWindowThreadProcessId(hwnd)[1] != main.pid:
                return
            cls = gui.GetClassName(hwnd)
            if not (cls.startswith("Qt") or cls == "#32770"):
                return
            win = Window(hwnd, main.pid, main.exe, gui.GetWindowText(hwnd))
            x, y, r, b = win.rect
            if r > left and b > top and x < right and y < bottom and r - x >= 40 and b - y >= 20:
                found.append(win)
        except (OSError, gui.error):
            pass

    gui.EnumWindows(visit, None)
    return found
