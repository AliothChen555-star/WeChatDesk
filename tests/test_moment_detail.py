"""Synthetic desktop replay. These tests never read or click a real WeChat window."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from wechatdesk import moment_album as album
from wechatdesk import moment_detail as detail
from wechatdesk import moment_view as view
from wechatdesk import moments
from wechatdesk.moment_service import MomentService
from wechatdesk.ocr import Line


def reject_input(*args, **kwargs):
    pytest.fail("A read-only check must not touch the desktop")


@pytest.fixture
def screen(tmp_path, monkeypatch):
    (tmp_path / "local.toml").write_text('mode="open"\nmoments_mode="confirm"', encoding="utf-8")
    im = Image.new("RGB", (1112, 744), (30, 30, 30))
    draw = ImageDraw.Draw(im)
    draw.rectangle((692, 152, 731, 191), fill="orange")
    draw.rectangle((744, 204, 923, 383), fill="teal")
    for start in (808, 948):
        draw.line((start, 458, start + 20, 458), fill=(48, 48, 48))
    rows = [
        Line("详情", 874, 99, 902, 111),
        Line("测试用户", 744, 157, 823, 170),
        Line("原文", 744, 181, 812, 194),
        Line("昨天 20：21", 745, 403, 820, 414),
        Line(detail.PRIVATE_NOTICE, 840, 454, 936, 465),
    ]
    main = SimpleNamespace(
        rect=(0, 0, *im.size),
        scale=1,
        hwnd=1,
        identity=(1, 2, 3),
        ensure=lambda *args: None,
        capture=im.copy,
    )
    screen = SimpleNamespace(
        im=im,
        draw=draw,
        rows=rows,
        left=668,
        header="详情",
        main=main,
        service=MomentService(tmp_path, lambda: main),
    )
    monkeypatch.setattr(moments.gui, "IsWindowEnabled", lambda h: True)
    monkeypatch.setattr(album, "album_left", lambda *args: screen.left)
    monkeypatch.setattr(view, "label", lambda *args: screen.header)
    monkeypatch.setattr(detail, "lines", lambda *a, **k: list(rows))
    monkeypatch.setattr(view, "lines", lambda *a, **k: [])
    for module in (album, moments):
        monkeypatch.setattr(module, "activate", reject_input)
        monkeypatch.setattr(module, "click", reject_input)
        monkeypatch.setattr(module, "time", SimpleNamespace(sleep=lambda t: None))
    monkeypatch.setattr(moments, "Clipboard", reject_input)
    monkeypatch.setattr(moments, "wheel", reject_input)
    return screen


def interactive(screen):
    screen.rows[:] = [l for l in screen.rows if l.text != detail.PRIVATE_NOTICE]
    screen.draw.rectangle((1052, 399, 1083, 418), fill=(47, 47, 48))
    for x in (1064, 1072):
        screen.draw.rectangle((x - 2, 407, x + 1, 410), fill=(125, 144, 169))


def test_inspect_read_and_album_identify_only_the_right_pane(screen):
    run = screen.service.execute
    info = run("inspect")
    assert info["ok"] and info["scope"] == "moment_detail"
    assert info["post_id"].startswith("detail_")
    assert info["notice"] == detail.PRIVATE_NOTICE
    assert info["interactions"] == {"like": "no_entry", "unlike": "no_entry", "comment": "disabled"}
    assert info["reactions_ocr"] == []
    assert run("inspect", post_id=info["post_id"]) == info
    assert run("reactions", post_id=info["post_id"]) == {**info, "liked": None, "menu_checked": False}
    for command in ("read", "album"):
        assert run(command, keyword="不能评论", steps=0)["posts"] == [
            {key: value for key, value in info.items() if key != "ok"}
        ]
        assert run(command, keyword="不匹配", steps=0)["posts"] == []
    screen.left = None
    assert run("inspect", post_id=info["post_id"])["status"] == "stale_post"


@pytest.mark.parametrize(
    "action,params,operation,expected",
    [
        ("like", {}, "like", "no_reaction_entry"),
        ("like", {"liked": False}, "unlike", "no_reaction_entry"),
        ("comment", {"text": "测试"}, "comment", "private_comment_disabled"),
    ],
)
@pytest.mark.parametrize("ticket", [None, "forged-ticket"])
def test_disabled_never_gets_a_ticket_or_submission(
    screen, action, params, operation, expected, ticket
):
    run = screen.service.execute
    key = run("inspect")["post_id"]
    res = run(action, post_id=key, ticket=ticket, **params)
    assert not res["ok"] and res["status"] == expected and res["operation"] == operation
    assert res["attempted"] == res["verified"] == 0 and "ticket" not in res
    assert not (screen.service.run / "receipts.sqlite").exists()


@pytest.mark.parametrize("damage", ["caption", "offcenter", "no_separator", "duplicate", "wrong_row"])
def test_content_and_ocr_without_layout_never_prove_private_status(screen, damage):
    if damage == "caption":
        screen.rows[-1] = Line(detail.PRIVATE_NOTICE, 840, 181, 936, 194)
    if damage == "offcenter":
        screen.rows[-1] = Line(detail.PRIVATE_NOTICE, 780, 454, 876, 465)
    if damage == "wrong_row":
        screen.rows[-1] = Line(detail.PRIVATE_NOTICE, 840, 484, 936, 495)
    if damage == "duplicate":
        screen.rows.append(screen.rows[-1])
    if damage == "no_separator":
        screen.draw.line((808, 458, 830, 458), fill=(30, 30, 30))
    info = screen.service.execute("inspect")
    assert info["notice"] is None and set(info["interactions"].values()) == {"unknown"}
    assert screen.service.execute("like", post_id=info["post_id"])["status"] == "interaction_unknown"


def test_private_notice_plus_unexpected_button_is_not_actionable(screen):
    native = screen.rows[-1]
    interactive(screen)
    screen.rows.append(native)
    info = screen.service.execute("inspect")
    assert info["interactions"] == {"like": "unknown", "unlike": "unknown", "comment": "disabled"}
    assert screen.service.execute("reactions", post_id=info["post_id"])["menu_checked"] is False


def test_reject_insufficient_or_conflicting_identifiers(screen):
    run = screen.service.execute
    post_id = run("inspect")["post_id"]
    for name in ("like", "inspect", "reactions", "expand"):
        assert run(name, post_id=post_id.removeprefix("detail_"))["status"] == "album_open"
        assert run(name, post_id="detail_123")["status"] == "invalid_post"
    assert run("reactions")["status"] == "invalid_post"
    screen.header = ""
    assert run("inspect")["status"] == "album_open"
    screen.header = "详情"
    screen.rows.append(Line("12:43", 745, 223, 813, 234))
    assert run("inspect")["status"] == "incomplete_detail"
    screen.rows.pop()
    screen.draw.rectangle((692, 506, 731, 545), fill="red")
    assert run("inspect")["status"] == "incomplete_detail"


def test_detail_match_requires_caption_photo_notice_and_two_identical_frames(
    screen, tmp_path, monkeypatch
):
    path = tmp_path / "image.png"
    screen.im.crop((744, 204, 924, 384)).save(path)
    monkeypatch.setattr(album, "caption_matches", lambda im, box, text, s: text == "原文")

    def check(text="原文", files=None):
        return album.check_private(screen.main, text, files if files is not None else [path])

    assert check()["private_match"] is True
    assert not check("错字")["private_match"]
    for files in ([], [path, path], [Path("x.mov")]):
        assert not check(files=files)["private_match"]
    other = screen.im.copy()
    other.putpixel((701, 177), (0, 20, 36))
    monkeypatch.setattr(screen.main, "capture", iter([screen.im, other]).__next__)
    assert not check()["private_match"]
    monkeypatch.setattr(screen.main, "capture", screen.im.copy)
    Image.new("RGB", (180, 180), "white").save(path)
    assert not check()["private_match"]
    screen.rows.pop()
    assert not check()["private_match"]


def test_content_change_or_missing_entry_cannot_reuse_preview(screen):
    interactive(screen)
    run = screen.service.execute
    info = run("inspect")
    assert set(info["interactions"].values()) == {"needs_menu"}
    key = info["post_id"]
    ticket = run("like", post_id=key)["ticket"]
    screen.im.putpixel((871, 309), (138, 1, 100))
    assert run("like", post_id=key, ticket=ticket)["status"] == "stale_post"
    screen.im.putpixel((871, 309), (0, 128, 128))
    assert run("inspect")["post_id"] == key
    screen.draw.rectangle((1052, 399, 1083, 418), fill=(30, 30, 30))
    assert run("like", post_id=key, ticket=ticket)["status"] == "stale_post"
    assert run("inspect")["post_id"] != key


def test_read_only_policy_allows_inspection_but_never_previews(screen):
    (screen.service.base / "local.toml").write_text('mode="read_only"\nmoments_mode="read_only"')
    info = screen.service.execute("inspect")
    assert info["ok"]
    assert screen.service.execute("like", post_id=info["post_id"])["status"] == "blocked"


@pytest.fixture
def replay(screen, monkeypatch):
    """Run the real service, frame and menu code over simulated Weixin controls."""
    interactive(screen)
    model = SimpleNamespace(
        liked=False,
        popup=False,
        editor=False,
        typed="",
        toggles=0,
        sent=[],
        unreadable=False,
        race=False,
        captures=0,
        fail_toggle=False,
    )
    d = detail.pane(screen.im, screen.left, 1)
    card = view.cards(screen.im, d)[0]
    x, y = card.button
    assert (x, y) == (1068, 409)
    base = screen.im.copy()
    popup = SimpleNamespace(hwnd=2, scale=1, rect=(x - 201, y - 18, x - 20, y + 18))
    model.popup_window = popup

    def capture_popup(*, auxiliary):
        assert auxiliary and model.popup
        model.captures += 1
        if model.race and model.captures == 2:
            model.liked = not model.liked
        im = Image.new("RGB", (181, 36), (96, 96, 96))
        draw = ImageDraw.Draw(im)
        if not (model.liked or model.unreadable):
            draw.rectangle((50, 11, 63, 22), fill="white")
            for pt in [(32, 12), (39, 12), (29, 16), (42, 16), (35, 24), (36, 24)]:
                draw.point(pt, fill="white")
        return im

    def labels(im, *args, **kwargs):
        if im.width != 181:
            return [Line("评论评论评论", 0, 0, 24, 16)]
        if model.liked and not model.unreadable:
            return [Line("取消", 0, 0, 24, 16)]
        return []

    def update():
        screen.im.paste(base)
        if model.editor:
            screen.draw.rectangle((752, 467, 1076, 567), outline=(8, 116, 72), width=1)
            if model.typed:
                screen.draw.rectangle((773, 482, 833, 497), fill="white")
                screen.draw.rectangle((1010, 530, 1066, 558), fill=(8, 181, 82))

    def mouse(win, box, point, *, owner=None):
        assert win.rect == box
        if win is popup:
            assert owner is screen.main and model.popup
            if point == (46, 18):
                model.toggles += 1
                if not model.fail_toggle:
                    model.liked = not model.liked
            else:
                assert point == (139, 18)
                model.editor = True
            model.popup = False
        else:
            assert win is screen.main and owner is None
            if point == card.button:
                model.popup = not model.popup
            elif point == (1041, 545):
                assert model.editor and model.typed
                model.sent.append(model.typed)
                screen.rows.append(Line("测试用户：" + model.typed, 758, 465, 934, 478))
                model.editor = False
                model.typed = ""
            else:
                assert model.editor and point == (782, 486)
        update()

    class Clip:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def write(self, text):
            self.value = text

        def paste(self, main):
            assert main is screen.main and model.editor
            model.typed = self.value
            update()

        def compare_editor(self, main, text):
            return model.typed == text

    def read_comments(im, rect, **kwargs):
        return [line for line in screen.rows if rect[1] <= line.y and line.b <= rect[3]]

    popup.capture = capture_popup
    monkeypatch.setattr(moments, "nearby_windows", lambda main: [popup] if model.popup else [])
    monkeypatch.setattr(moments, "owned_by", lambda u, main: u is popup and main is screen.main)
    monkeypatch.setattr(moments.gui, "GetClassName", lambda hwnd: "QtToolSaveBits")
    monkeypatch.setattr(moments, "lines", labels)
    monkeypatch.setattr(view, "lines", read_comments)
    monkeypatch.setattr(moments, "activate", lambda main: None)
    monkeypatch.setattr(moments, "click", mouse)
    monkeypatch.setattr(moments, "Clipboard", Clip)
    monkeypatch.setattr(view, "detect", lambda *args: d)
    monkeypatch.setattr(view, "camera", lambda *args: True)
    model.screen = screen
    model.run = screen.service.execute
    model.update = update
    return model


def submit(model, action, key, **opts):
    preview = model.run(action, post_id=key, **opts)
    assert preview["status"] == "preview" and "ticket" in preview
    return model.run(action, post_id=key, ticket=preview["ticket"], **opts)


@pytest.mark.parametrize("panel", [True, False])
def test_replay_query_like_already_set_unlike_and_comment(replay, panel):
    m = replay
    if not panel:
        m.screen.left = None
    result = m.run("inspect")
    key = result["post_id"] if panel else result["posts"][0]["post_id"]
    assert key.startswith(detail.PREFIX) == panel
    assert m.run("inspect", post_id=key)["interactions"]["like"] == "needs_menu"
    before = m.run("reactions", post_id=key)
    assert before["liked"] is False and before["menu_checked"]
    assert before["interactions"]["like"] == "available"
    assert not m.popup and not m.toggles and not m.sent
    assert submit(m, "like", key, liked=True)["status"] == "verified"
    after = m.run("reactions", post_id=key)
    assert after["liked"] is True and after["interactions"]["unlike"] == "available"
    assert after["interactions"]["like"] == "already_set"
    duplicate = submit(m, "like", key, liked=True)
    assert duplicate["reason"] == "already_set" and duplicate["attempted"] == 0
    assert m.toggles == 1 and m.liked and not m.popup
    assert submit(m, "like", key, liked=False)["status"] == "verified"
    assert not m.liked and m.toggles == 2 and not m.popup
    res = submit(m, "comment", key, text="模拟流程")
    assert res["status"] == "verified" and res["attempted"] == 1
    assert m.sent == ["模拟流程"] and not m.editor
    assert m.run("comment", post_id=key, text="模拟流程")["status"] == "possible_duplicate"
    assert m.sent == ["模拟流程"]


def test_readable_comment_does_not_depend_on_heart_ocr(replay):
    m = replay
    m.unreadable = True
    key = m.run("inspect")["post_id"]
    status = m.run("reactions", post_id=key)
    assert status["liked"] is None and status["interactions"] == {
        "like": "unknown",
        "unlike": "unknown",
        "comment": "available",
    }
    assert not m.popup
    assert submit(m, "comment", key, text="独立评论")["status"] == "verified"
    rejected = submit(m, "like", key)
    assert rejected["reason"] == "unknown_like_state" and rejected["attempted"] == 0
    assert not m.toggles and not m.popup and m.sent == ["独立评论"]


def test_changing_menu_prevents_reaction(replay):
    m = replay
    m.race = True
    res = submit(m, "like", m.run("inspect")["post_id"])
    assert res["reason"] == "stale_menu" and res["attempted"] == 0 and m.toggles == 0


def test_no_repeat_if_state_did_not_change(replay):
    m = replay
    m.fail_toggle = True
    result = submit(m, "like", m.run("inspect")["post_id"])
    assert result["status"] == "unconfirmed" and result["attempted"] == 1
    assert m.toggles == 1 and not m.popup


def test_original_draft_is_never_overwritten(replay):
    m = replay
    m.typed = "原有草稿"
    result = submit(m, "comment", m.run("inspect")["post_id"], text="测试")
    assert result["reason"] == "draft_present" and result["attempted"] == 0
    assert m.typed == "原有草稿" and not m.sent


def test_popup_must_belong_to_this_target(replay):
    m = replay
    m.popup_window.rect = (0, 0, 181, 36)
    result = submit(m, "like", m.run("inspect")["post_id"])
    assert result["reason"] == "missing_menu" and result["attempted"] == 0 and not m.toggles


@pytest.mark.parametrize(
    "left,header,expected", [(668, "详情", "detail"), (668, "", "album"), (None, "", "timeline")]
)
def test_status_identifies_page_without_returning_post_content(
    screen, monkeypatch, left, header, expected
):
    from wechatdesk import desktop

    screen.main.exe = "synthetic.exe"
    screen.left = left
    screen.header = header
    monkeypatch.setattr(desktop, "find_window", lambda: screen.main)
    monkeypatch.setattr(desktop, "interactive", lambda: True)
    monkeypatch.setattr(desktop, "version", lambda path: "4.x")
    monkeypatch.setattr(desktop.win32gui, "IsIconic", lambda h: False)
    monkeypatch.setattr(
        desktop,
        "engine",
        lambda: SimpleNamespace(recognizer_language=SimpleNamespace(language_tag="zh-CN")),
    )
    monkeypatch.setattr(view, "selected", lambda *args: True)
    monkeypatch.setattr(view, "discover_entry", lambda *args: True)
    result = desktop.Desktop().status()
    assert result["surface"] == "moments" and result["moments_view"] == expected
    assert result["side_panel"] == (left is not None)
    assert "测试用户" not in str(result) and "原文" not in str(result)


def test_ticket_does_not_cross_panes_when_avatar_and_content_match(replay):
    m = replay
    key = m.run("inspect")["post_id"]
    ticket = m.run("like", post_id=key)["ticket"]
    m.screen.left = None
    timeline_id = m.run("inspect")["posts"][0]["post_id"]
    assert m.run("like", post_id=key, ticket=ticket)["status"] == "stale_post"
    assert m.run("like", post_id=timeline_id, ticket=ticket)["status"] == "invalid_ticket"
    assert not m.popup and not m.toggles


def test_hidden_toolbar_prevents_interaction_if_side_pane_title_was_missed(replay, monkeypatch):
    m = replay
    m.screen.left = None
    key = m.run("inspect")["posts"][0]["post_id"]
    monkeypatch.setattr(view, "camera", lambda *args: False)
    assert m.run("like", post_id=key)["status"] == "no_toolbar"
    assert not m.popup and not m.toggles
