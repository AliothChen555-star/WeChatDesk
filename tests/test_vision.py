"""Synthetic WeChat views only. No chat content or real mouse/keyboard actions."""

from dataclasses import replace

import pytest
from PIL import Image, ImageDraw

from wechatdesk import desktop
from wechatdesk import vision as v
from wechatdesk.desktop import Desktop, Frame
from wechatdesk.errors import DeskError
from wechatdesk.ocr import Line
from wechatdesk.service import Service

TARGET = "文件传输助手"


def view(panel=False, ready=False):
    im = Image.new("RGB", (880, 744), (30, 30, 30))
    draw = ImageDraw.Draw(im)
    draw.rectangle((60, 0, 299, 743), fill=(47, 47, 47))
    draw.line((301, 600, 878, 600), fill=(42, 42, 42))
    if panel:
        draw.rectangle((625, 80, 879, 743), fill=(38, 38, 38))
    if ready:
        draw.rectangle((810, 697, 852, 722), fill=(25, 188, 129))
        draw.rectangle((324, 616, 402, 632), fill="white")
    return Frame(im, (0, 0, *im.size), v.detect(im), TARGET)


def test_detect_layout_and_panel():
    f = view()
    assert f.layout == v.Layout(880, 744, 1, 300, 600)
    assert v.editor_empty(f.image, f.layout)
    f.check(TARGET)
    panel = view(panel=True)
    assert panel.layout.panel == 624
    with pytest.raises(DeskError, match="资料侧栏"):
        panel.check(TARGET)
    with pytest.raises(DeskError):
        v.detect(Image.new("RGB", (880, 744)))


def test_placeholder_caret_and_existing_draft():
    f = view()
    draw = ImageDraw.Draw(f.image)
    draw.rectangle((320, 614, 444, 632), fill=(75, 75, 75))
    draw.line((319, 614, 319, 632), fill="white")
    assert v.editor_empty(f.image, f.layout)
    draw.rectangle((320, 614, 335, 630), fill=(200, 200, 200))
    assert not v.editor_empty(f.image, f.layout)
    ready = view(ready=True)
    assert v.has_send_button(ready.image, ready.layout)
    assert not v.editor_empty(ready.image, ready.layout)


def test_names_fail_closed():
    assert v.matches(TARGET, "文件 传 输 助手")
    assert not v.matches(TARGET, "文件传输助手(3)")
    assert v.matches("项目群", "项目群（33）")
    assert not v.matches("项目群", "项目群二")
    assert not v.matches("项目群", "项目群…")
    assert not v.matches("Ming", "ming")
    # The group count may help locate a chat but must stay unchanged after preview.
    with pytest.raises(DeskError):
        replace(view(), title="项目群(9)").check("项目群")


def test_attachment_matching():
    assert v.size_matches(["2．OK"], 2048)
    assert not v.size_matches(["2．OK"], 4096)
    assert not v.size_matches(["2.0K.pdf"], 2048)
    assert v.name_matches("期末作业…副本.ipynb", "期末作业考核 - 副本.ipynb", True)
    assert not v.name_matches("期末作业…副本.ipynb", "期末作业考核 - 副本.ipynb")
    assert not v.name_matches("期末作业…副本.ipynb", "期末作业考核 - 副本.pdf", True)
    assert not v.name_matches("…1.txt", "版本1.txt", True)


def test_attachment_evidence(monkeypatch):
    f = view()
    items = [Line("DeskTest.txt", 14, 65, 100, 81), Line("2．OK", 14, 91, 58, 106)]
    monkeypatch.setattr(v, "lines", lambda *a, **k: items)

    def evidence():
        return v.file_evidence(f.image, f.layout, "DeskTest.txt", 2048)

    assert evidence()
    assert not v.file_evidence(f.image, f.layout, "DeskTest.txt", 4096)
    assert not v.file_evidence(f.image, f.layout, "other.txt", 2048)
    items.append(Line("上传中", 180, 105, 205, 125))
    assert not evidence()
    items.pop()
    ImageDraw.Draw(f.image).ellipse((534, 538, 548, 552), fill="red")
    assert not evidence()


def test_text_evidence(monkeypatch):
    f = view()
    draw = ImageDraw.Draw(f.image)
    draw.rectangle((625, 548, 804, 590), fill=(61, 205, 133))
    monkeypatch.setattr(v, "lines", lambda *a, **k: [Line("checked", 18, 15, 80, 31)])
    assert v.text_evidence(f.image, f.layout, "checked")
    assert not v.text_evidence(f.image, f.layout, "wrong")
    draw.ellipse((602, 563, 615, 576), fill="red")
    assert not v.text_evidence(f.image, f.layout, "checked")


@pytest.fixture
def desk(monkeypatch):
    adapter = object.__new__(Desktop)
    adapter.win = object()
    monkeypatch.setattr(desktop, "activate", lambda w: None)
    monkeypatch.setattr(desktop, "click", lambda *a: pytest.fail("unexpected click"))
    monkeypatch.setattr(desktop, "shortcut", lambda *a: pytest.fail("unexpected input"))
    return adapter


@pytest.mark.parametrize("active", [TARGET, "另一个聊天"])
def test_duplicate_visible_chat_even_when_active(desk, monkeypatch, active):
    f = replace(view(), title=active)
    desk.frame = lambda *a: f
    monkeypatch.setattr(v, "session_rows", lambda *a: [(TARGET, (1, 1)), (TARGET, (1, 20))])
    with pytest.raises(DeskError) as err:
        desk.navigate(TARGET)
    assert err.value.code == "ambiguous_chat"


@pytest.mark.parametrize(
    "change,code",
    [
        ("recipient", "title_mismatch"),
        ("edit", "draft_changed"),
        ("duplicate", "possible_duplicate"),
        ("size", "window_changed"),
    ],
)
def test_last_second_change_cancels_click(desk, change, code):
    original = view(ready=True)
    final = view(ready=True)
    if change == "recipient":
        final.title = "同名(9)"
    elif change == "edit":
        ImageDraw.Draw(final.image).rectangle((400, 620, 455, 632), fill="white")
    elif change == "size":
        final.box = (1, 0, 881, 744)
    seq = iter([original, final])
    desk.frame = lambda *a: next(seq)
    desk._evidence = lambda *a: change == "duplicate"
    with pytest.raises(DeskError) as err:
        desk.submit(TARGET, "text", "content", original, lambda: pytest.fail("unexpected submit"))
    assert err.value.code == code


def test_verify_only_after_two_consecutive_observations(desk, monkeypatch):
    ready, blank = view(ready=True), view()
    seq = iter([ready, ready, blank, blank, blank, blank])
    desk.frame = lambda *a: next(seq)
    observations = iter([False, True, False, True, True])
    desk._evidence = lambda *a: next(observations)
    trace = []
    monkeypatch.setattr(desktop, "click", lambda *a: trace.append("clicked"))
    monkeypatch.setattr(desktop.time, "sleep", lambda *a: None)
    assert desk.submit(TARGET, "text", "content", ready, lambda: trace.append("attempt"))
    assert trace == ["attempt", "clicked"]
    assert next(observations, None) is None


def test_commit_from_terminal_only_activates_matching_preview(desk, monkeypatch, tmp_path):
    from types import SimpleNamespace

    desk.win = SimpleNamespace(identity=(1, 2, 3))
    s = Service(tmp_path, factory=lambda: desk)
    trace = []
    active = view()

    def capture(foreground=False):
        trace.append("foreground" if foreground else "background")
        return active

    desk.frame = capture
    monkeypatch.setattr(desktop, "activate", lambda *a: trace.append("activate"))
    monkeypatch.setattr(v, "session_rows", lambda *a: [(TARGET, (152, 109))])
    token = s.execute("text", target=TARGET, text="ok")["ticket"]
    trace.clear()
    assert s.execute("text", target=TARGET, text="wrong", ticket=token)["status"] == "invalid_ticket"
    assert trace == ["background"]
    trace.clear()

    # A switch immediately after activation must fail before a click is possible.
    def focus_changed(*a):
        trace.append("activate")
        active.title = "已换会话"

    monkeypatch.setattr(desktop, "activate", focus_changed)
    result = s.execute("text", target=TARGET, text="ok", ticket=token)
    assert trace == ["background", "activate", "foreground"]
    assert result["reason"] == "title_mismatch" and result["attempted"] == 0
