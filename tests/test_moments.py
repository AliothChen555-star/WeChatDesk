"""No WeChat account or real input. Simulate both the timeline and the owned editor."""

from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from wechatdesk import moment_album as album
from wechatdesk import moment_post as post
from wechatdesk import moment_view as view
from wechatdesk import moments
from wechatdesk.errors import DeskError
from wechatdesk.moment_service import MomentService
from wechatdesk.ocr import Line
from wechatdesk.state import Receipts


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    (tmp_path / "local.toml").write_text('mode="open"\nmoments_mode="confirm"', encoding="utf-8")
    main = SimpleNamespace(identity=(190, 20, 300))
    editor = SimpleNamespace(identity=(191, 20, 300))
    result = SimpleNamespace(state="pass", clicks=0, prepares=0, seal="same", received=[])

    def signature():
        return [editor.identity, [410, 450], result.seal]

    def prepare(*args):
        result.prepares += 1
        return signature()

    def trigger(mark):
        if result.state == "focus":
            raise DeskError("focus_lost", "focus")
        mark()
        result.clicks += 1
        if result.state == "crash":
            raise ValueError("never expose private text")
        return result.state == "pass"

    monkeypatch.setattr(post, "prepare", prepare)
    monkeypatch.setattr(post, "composer", lambda *args: editor)
    monkeypatch.setattr(post, "seal", lambda *a, **k: (signature(), (1, 2)))
    monkeypatch.setattr(post, "publish", lambda *args: trigger(args[-1]))
    monkeypatch.setattr(
        moments.Timeline, "target", lambda *a: {"author_ocr": "测试用户", "content_ocr": ["测试"]}
    )

    def interact(self, post_id, action, text, liked, mark):
        result.received.append((post_id, action, text, liked))
        return trigger(mark)

    monkeypatch.setattr(moments.Timeline, "interact", interact)
    return MomentService(tmp_path, lambda: main), result


def test_post_is_bound_to_audience_text_window_media_and_once(ctx):
    s, r = ctx
    request = {"audience": "private", "text": "测试文案"}
    preview = s.execute("prepare", **request)
    assert preview["status"] == "draft_only" and r.prepares == 1 and r.clicks == 0
    token = preview["ticket"]
    for payload in (dict(request, audience="public"), dict(request, text="改动")):
        assert s.execute("publish", ticket=token, **payload)["status"] == "invalid_ticket"
    r.seal = "new"
    assert s.execute("publish", ticket=token, **request)["status"] == "invalid_ticket"
    r.seal = "same"
    s.factory().identity = (90, 20, 300)
    assert s.execute("publish", ticket=token, **request)["status"] == "invalid_ticket"
    s.factory().identity = (190, 20, 300)
    assert r.clicks == 0
    assert s.execute("publish", ticket=token, **request)["verified"] == 1
    assert s.execute("publish", ticket=token, **request)["status"] == "invalid_ticket"
    assert r.clicks == 1
    db = (s.run / "receipts.sqlite").read_bytes()
    assert token.encode() not in db and request["text"].encode() not in db


def test_policy_revoked_before_publish(ctx):
    s, r = ctx
    payload = {"text": "test", "audience": "public"}
    token = s.execute("prepare", **payload)["ticket"]
    (s.base / "local.toml").write_text('mode="open"\nmoments_mode="private_only"')
    assert s.execute("publish", ticket=token, **payload)["status"] == "blocked"
    assert s.execute("like", post_id="a" * 24)["status"] == "blocked"
    assert s.execute("prepare", text="test", audience="private")["status"] == "draft_only"
    (s.base / "local.toml").write_text('mode="read_only"\nmoments_mode="confirm"')
    assert s.execute("prepare", text="test", audience="private")["status"] == "blocked"
    assert not r.clicks


@pytest.mark.parametrize(
    "state,expected,clicks",
    [("timeout", "unconfirmed", 1), ("crash", "unconfirmed", 1), ("focus", "stopped", 0)],
)
def test_post_cannot_retry_uncertain(ctx, state, expected, clicks):
    s, r = ctx
    r.state = state
    payload = {"text": "test", "audience": "private"}
    token = s.execute("prepare", **payload)["ticket"]
    res = s.execute("publish", ticket=token, **payload)
    assert res["status"] == expected and "never expose" not in str(res)
    assert Receipts(s.run).read(token)["attempted"] == clicks
    assert not s.execute("publish", ticket=token, **payload)["ok"]
    assert r.clicks == clicks


@pytest.mark.parametrize(
    "action,params",
    [("like", {"liked": True}), ("like", {"liked": False}), ("comment", {"text": "评论内容"})],
)
def test_interaction_exact_post_and_state(ctx, action, params):
    s, r = ctx
    token = s.execute(action, post_id="a" * 24, **params)["ticket"]
    assert s.execute(action, post_id="b" * 24, ticket=token, **params)["status"] == "invalid_ticket"
    changed = {"liked": not params["liked"]} if action == "like" else {"text": "不同的评论"}
    assert s.execute(action, post_id="a" * 24, ticket=token, **changed)["status"] == "invalid_ticket"
    assert not r.clicks
    assert s.execute(action, post_id="a" * 24, ticket=token, **params)["status"] == "verified"
    assert s.execute(action, post_id="a" * 24, ticket=token, **params)["status"] == "invalid_ticket"
    assert r.clicks == 1 and r.received == [
        ("a" * 24, action, params.get("text", ""), params.get("liked", True))
    ]


def test_invalid_arguments_never_start_editor(ctx):
    s, r = ctx
    assert s.execute("prepare", text="hello")["status"] == "invalid_audience"
    assert s.execute("prepare", audience="private")["status"] == "invalid_text"
    assert s.execute("publish", audience="private", text="hi")["status"] == "invalid_ticket"
    assert s.execute("prepare", audience="private", text="hi", resume=True)["status"] == "unsafe_resume"
    assert s.execute("comment", post_id="a" * 24, text=" ")["status"] == "invalid_text"
    assert s.execute("comment", post_id="0", text="wrong")["status"] == "invalid_post"
    assert s.execute("like", post_id="a" * 24, liked="false")["status"] == "invalid_like"
    assert not r.prepares and not r.clicks


def test_media_validation_and_fingerprints(ctx):
    s, r = ctx
    img = s.base / "photo.png"
    Image.new("RGB", (80, 80), "blue").save(img)
    paths = [str(img)]
    payload = {"audience": "private", "paths": paths}
    token = s.execute("prepare", **payload)["ticket"]
    Image.new("RGB", (80, 80), "orange").save(img)
    assert s.execute("publish", ticket=token, **payload)["status"] == "invalid_ticket"
    video = s.base / "clip.mp4"
    video.write_bytes(b"invalid")
    for invalid in [paths * 2, paths * 10, [*paths, str(video)], [str(video)]]:
        assert not s.execute("prepare", audience="private", paths=invalid)["ok"]
    assert r.prepares == 1 and r.clicks == 0


def synthetic(y=205):
    im = Image.new("RGB", (880, 744), (30, 30, 31))
    d = view.Feed(880, 744, 1, 300, 877)
    draw = ImageDraw.Draw(im)
    draw.rectangle((332, y, 371, y + 39), fill="orange")
    draw.rectangle((384, y + 30, 550, y + 92), fill="blue")
    draw.rectangle((812, y + 100, 843, y + 119), fill=(47, 47, 48))
    for x in (824, 832):
        draw.rectangle((x - 2, y + 108, x + 1, y + 111), fill=(125, 144, 169))
    return im, d


def test_card_key_ignores_scroll_but_not_content():
    im, d = synthetic()
    card = view.cards(im, d)[0]
    moved, _ = synthetic(129)
    assert view.locate(moved, d, card.id).button != card.button
    ImageDraw.Draw(moved).rectangle((400, 169, 440, 189), fill="green")
    with pytest.raises(DeskError, match="目标动态"):
        view.locate(moved, d, card.id)
    draw = ImageDraw.Draw(im)
    draw.rectangle((330, 200, 374, 249), fill=(30, 30, 31))
    assert not view.cards(im, d)


def test_never_use_ambiguous_card(monkeypatch):
    im, d = synthetic()
    c = view.cards(im, d)[0]
    monkeypatch.setattr(view, "cards", lambda *a: [c, c])
    with pytest.raises(DeskError):
        view.locate(im, d, c.id)


def test_heart_requires_comment_label_and_unique_geometry(monkeypatch):
    im = Image.new("RGB", (181, 36), (96, 96, 96))
    draw = ImageDraw.Draw(im)
    draw.rectangle((50, 11, 63, 22), fill="white")
    for pt in [(32, 12), (39, 12), (29, 16), (42, 16), (35, 24), (36, 24)]:
        draw.point(pt, fill="white")
    monkeypatch.setattr(moments, "lines", lambda *a, **k: [])
    with pytest.raises(DeskError):
        moments.feedback_state(im, 1)
    monkeypatch.setattr(moments, "lines", lambda *a, **k: [Line("评论评论评论", 0, 0, 32, 16)])
    assert moments.feedback_state(im, 1) is False
    draw.point((36, 17), fill="white")
    with pytest.raises(DeskError):
        moments.feedback_state(im, 1)
    monkeypatch.setattr(
        moments,
        "lines",
        lambda im, *a, **k: [Line("取消" if im.width == 181 else "评论评论评论", 0, 0, 32, 16)],
    )
    assert moments.feedback_state(im, 1) is True


def test_private_picker_requires_two_labels_and_exactly_one_mark(monkeypatch):
    im = Image.new("RGB", (410, 485), "black")
    labels = [
        Line(t, 75, y - 5, 130, y + 5)
        for t, y in [("谁可以看", 68), ("所有朋友可见", 140), ("私密", 182), ("仅自己可见", 200)]
    ]
    monkeypatch.setattr(post, "lines", lambda *a, **k: labels)
    draw = ImageDraw.Draw(im)
    with pytest.raises(DeskError):
        post.audience_state(im, 1)
    draw.ellipse((57, 181, 73, 197), fill=(0, 160, 82))
    assert post.audience_state(im, 1) == "private"
    labels[-1] = Line("未知", 75, 195, 130, 205)
    with pytest.raises(DeskError):
        post.audience_state(im, 1)
    labels[-1] = Line("仅自己可见", 75, 195, 130, 205)
    draw.ellipse((57, 121, 73, 137), fill=(0, 160, 82))
    with pytest.raises(DeskError):
        post.audience_state(im, 1)


def test_album_requires_lock_picture_and_fresh_date(tmp_path, monkeypatch):
    file = tmp_path / "pic.png"
    Image.new("RGB", (76, 76), "navy").save(file)
    im = Image.new("RGB", (949, 744), (30, 30, 31))
    im.paste((0, 0, 128), (677, 564, 753, 640))
    draw = ImageDraw.Draw(im)
    monkeypatch.setattr(album, "first_tile", lambda *a: (677, 564, 76))

    def verify(fresh=True):
        return album.private_evidence(im, 585, 1, "", [file], today=fresh)

    assert not verify()
    for dx, dy in [(0, -10), (-3, -7), (3, -7), (-4, 0), (4, 0), (0, 4), (-3, 3), (3, 3)]:
        draw.point((735 + dx, 624 + dy), fill="white")
    assert verify()
    draw.rectangle((610, 565, 643, 581), fill="white")
    assert verify(False) and not verify()
    Image.new("RGB", (76, 76), "orange").save(file)
    assert not verify(False)


def test_interaction_respects_blocklist(ctx):
    service, record = ctx
    (service.base / "local.toml").write_text(
        'mode="open"\nmoments_mode="confirm"\nblocklist=["测试用户"]', encoding="utf8"
    )
    assert service.execute("like", post_id="a" * 24, liked=False)["status"] == "blocked"
    assert record.clicks == 0


def test_no_whitelist_override(ctx):
    service, record = ctx
    (service.base / "local.toml").write_text('mode="allowlist"\nmoments_mode="confirm"')
    assert service.execute("prepare", text="hi", audience="public")["status"] == "blocked"
    assert service.execute("comment", post_id="c" * 24, text="hi")["status"] == "blocked"
    assert record.prepares == record.clicks == 0


def test_never_increase_audience(monkeypatch):
    editor = SimpleNamespace(
        ensure=lambda *_: None,
        scale=1,
        rect=(0, 0, 410, 450),
        capture=lambda **k: Image.new("RGB", (410, 450)),
    )
    monkeypatch.setattr(post, "check_composer", lambda *_: 292)
    monkeypatch.setattr(post, "scope_label", lambda *_: "private")
    monkeypatch.setattr(post, "click", lambda *a, **k: pytest.fail("must not click"))
    with pytest.raises(DeskError) as exc:
        post.verify_scope(editor, "public", allow_private=True)
    assert exc.value.code == "audience_mismatch"


def test_no_post_after_late_editor_mutation(monkeypatch):
    observed = Image.new("RGB", (410, 450), "black")
    changed = observed.copy()
    ImageDraw.Draw(changed).rectangle((58, 62, 198, 80), fill="white")
    editor = SimpleNamespace(rect=(0, 0, 410, 450), scale=1, capture=lambda **kw: changed)
    monkeypatch.setattr(post, "activate", lambda *_: None)
    monkeypatch.setattr(post, "verify_scope", lambda *_: observed)
    monkeypatch.setattr(post, "check_text", lambda *_: observed)
    monkeypatch.setattr(post, "seal", lambda *_: (["text"], (145, 378)))
    monkeypatch.setattr(post, "click", lambda *a, **k: pytest.fail("must not click"))
    with pytest.raises(DeskError) as exc:
        post.publish(
            None, editor, "hello", [], "private", ["text"], [], lambda: pytest.fail("must not mark")
        )
    assert exc.value.code == "draft_mismatch"


def test_empty_comment_preserves_user_text():
    im, d = synthetic()
    card = view.cards(im, d)[0]
    draw = ImageDraw.Draw(im)
    draw.rectangle((392, 370, 836, 468), outline=(8, 116, 72), width=1)
    frame = moments.Page(im, d, (0, 0, *im.size))
    area = moments.comment_editor(frame, card)
    assert moments.empty_comment(im, d, area)
    draw.rectangle((408, 383, 530, 400), fill="white")
    assert not moments.empty_comment(im, d, area)


def test_media_preview_rejects_reordered_images(tmp_path):
    paths = [tmp_path / "one.png", tmp_path / "two.png"]
    im = Image.new("RGB", (410, 528), (30, 30, 30))
    draw = ImageDraw.Draw(im)
    for i, color in enumerate(["red", "cyan"]):
        img = Image.new("RGB", (96, 96), color)
        img.save(paths[i])
        im.paste(img, (57 + i * 100, 169))
    draw.line((296, 217, 316, 217), fill="white", width=2)
    assert post.media_seal(im, 1, paths)
    with pytest.raises(DeskError) as exc:
        post.media_seal(im, 1, paths[::-1])
    assert exc.value.code == "thumbnail_mismatch"
