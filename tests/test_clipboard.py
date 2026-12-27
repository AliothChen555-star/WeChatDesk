"""Mock the clipboard, including delayed formats synthesized on CloseClipboard."""

import pytest

from wechatdesk import controls
from wechatdesk.controls import Clipboard, vk
from wechatdesk.errors import DeskError


class FakeClipboard:
    error = OSError
    sequence = 10
    dirty = False
    data = "最初的内容"

    def OpenClipboard(self, _):
        pass

    def CloseClipboard(self):
        if self.dirty:
            self.sequence += 1
            self.dirty = False

    def EmptyClipboard(self):
        self.data = None
        self.sequence += 1
        self.dirty = True

    def SetClipboardText(self, text, form):
        if text == "invalid":
            raise OSError("set failed")
        assert form == vk.CF_UNICODETEXT
        self.data = text
        self.sequence += 1
        self.dirty = True

    def GetClipboardSequenceNumber(self):
        return self.sequence

    def IsClipboardFormatAvailable(self, form):
        return form == vk.CF_UNICODETEXT and self.data is not None

    def GetClipboardData(self, form):
        assert form == vk.CF_UNICODETEXT
        return self.data

    def another_copy(self, text):
        self.data = text
        self.sequence += 1


@pytest.fixture
def clip(monkeypatch):
    api = FakeClipboard()
    monkeypatch.setattr(controls, "cb", api)
    monkeypatch.setattr(controls.gui, "GetDesktopWindow", lambda: 0)
    monkeypatch.setattr(controls, "shortcut", lambda *args: pytest.fail("unexpected key"))
    return api


def test_sequence_after_close(clip, monkeypatch):
    keys = []

    def shortcut(window, key):
        keys.append(key)
        if key == "C":
            clip.another_copy("第一行\r\n第二行")

    monkeypatch.setattr(controls, "shortcut", shortcut)
    with Clipboard() as c:
        c.write("第一行\n第二行")
        c.paste(None)
        assert c.compare_editor(None, "第一行\n第二行")
    assert keys == ["V", "A", "C"]
    assert clip.data == "最初的内容"


@pytest.mark.parametrize("when", ["before", "paste", "second", "after"])
def test_external_copy_wins(clip, when):
    with Clipboard() as c:
        if when != "before":
            c.write("payload")
        clip.another_copy("外部复制的内容")
        if when != "after":
            with pytest.raises(DeskError) as err:
                if when == "paste":
                    c.paste(None)
                else:
                    c.write("new")
            assert err.value.code == "clipboard_changed"
    assert clip.data == "外部复制的内容"


def test_restore_on_set_error(clip):
    with pytest.raises(OSError), Clipboard() as c:
        c.write("invalid")
    assert clip.data == "最初的内容"
