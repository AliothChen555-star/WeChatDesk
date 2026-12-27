"""No real desktop calls. The sent items live only in the fake adapter."""

import os
import threading
import time

import pytest

from wechatdesk.errors import DeskError
from wechatdesk.service import Service
from wechatdesk.state import TTL, Receipts, exclusive

TARGET = "文件传输助手"


class Fake:
    identity = (71, 4, 800)
    name = TARGET
    draft = ""
    behavior = "pass"
    clicked = 0
    staged = 0
    opened = 0
    activated = 0

    def begin_commit(self):
        self.activated += 1

    def preflight(self, target, navigate=False):
        self.opened += int(navigate)
        if self.draft:
            raise DeskError("draft_present", "draft")
        if self.name != target:
            raise DeskError("title_mismatch", "wrong chat")
        return self.name

    def stage(self, target, kind, payload):
        self.staged += 1
        if self.behavior == "change_file":
            payload.write_text("replaced", encoding="utf-8")
        if self.behavior == "focus_lost":
            raise DeskError("focus_lost", "focus")
        self.draft = payload
        return payload

    def submit(self, target, kind, payload, frame, mark_attempt):
        assert self.draft == frame == payload
        mark_attempt()
        self.clicked += 1
        self.draft = ""
        if self.behavior == "raise":
            raise RuntimeError("must not propagate confidential data")
        return self.behavior != "timeout" and not (self.behavior == "partial" and self.clicked == 2)


@pytest.fixture
def ctx(tmp_path):
    fake = Fake()
    return Service(tmp_path, factory=lambda: fake), fake


def preview(s, **payload):
    action = "file" if "paths" in payload else "text"
    p = s.execute(action, target=TARGET, **payload)
    assert p["status"] == "preview"
    return p["ticket"]


def test_default_no_write_without_explicit_matching_ticket(ctx):
    s, d = ctx
    text = "真实正文不能进入日志"
    token = preview(s, text=text)
    assert d.staged == d.clicked == 0
    assert s.execute("text", target=TARGET, text=text + "2", ticket=token)["status"] == "invalid_ticket"
    assert d.activated == d.clicked == 0
    assert s.execute("text", target=TARGET, text=text, ticket=token)["verified"] == 1
    assert s.execute("text", target=TARGET, text=text, ticket=token)["status"] == "invalid_ticket"
    assert d.activated == d.staged == d.clicked == 1
    assert s.execute("receipt", ticket=token)["status"] == "verified"
    content = (s.run / "receipts.sqlite").read_bytes()
    for value in (text, token, TARGET):
        assert value.encode() not in content


def test_expiry_and_process_change(ctx, monkeypatch):
    s, d = ctx
    token = preview(s, text="msg")
    d.identity = (71, 4, 900)
    assert s.execute("text", target=TARGET, text="msg", ticket=token)["status"] == "invalid_ticket"
    fresh = preview(s, text="msg")
    t = time.time()
    monkeypatch.setattr(time, "time", lambda: t + TTL + 1)
    assert s.execute("receipt", ticket=fresh)["status"] == "expired"
    assert s.execute("text", target=TARGET, text="msg", ticket=fresh)["status"] == "invalid_ticket"
    assert not d.staged


def test_permissions(ctx):
    s, d = ctx
    assert s.execute("text", target="另一个人", text="test")["status"] == "blocked"
    (s.base / "local.toml").write_text('mode="open"\nblocklist=["群聊"]', encoding="utf-8")
    assert s.execute("draft", target="群聊(3)", text="xx")["status"] == "blocked"
    assert s.execute("text", target="名称…", text="test")["status"] == "invalid_target"
    assert s.execute("text", target=TARGET, text=" ")["status"] == "invalid_text"
    assert d.opened == 0
    token = preview(s, text="hi")
    (s.base / "local.toml").write_text('mode="read_only"', encoding="utf-8")
    assert s.execute("text", target=TARGET, text="hi", ticket=token)["status"] == "blocked"
    assert not d.staged


def test_draft_preservation(ctx):
    s, d = ctx
    assert s.execute("draft", target=TARGET, text="only draft")["status"] == "draft_only"
    assert s.execute("draft", target=TARGET, text="new")["status"] == "draft_present"
    assert s.execute("text", target=TARGET, text="hi")["status"] == "draft_present"
    assert d.draft == "only draft" and d.clicked == 0


@pytest.mark.parametrize(
    "behavior,attempted,verified", [("timeout", 1, 0), ("raise", 1, 0), ("focus_lost", 0, 0)]
)
def test_never_retry(ctx, behavior, attempted, verified):
    s, d = ctx
    token = preview(s, text="x")
    d.behavior = behavior
    result = s.execute("text", target=TARGET, text="x", ticket=token)
    assert result["status"] == ("unconfirmed" if attempted else "stopped")
    assert "confidential" not in str(result)
    assert (result["attempted"], result["verified"]) == (attempted, verified)
    assert not s.execute("text", target=TARGET, text="x", ticket=token)["ok"]
    assert d.clicked == attempted


def test_chat_changed(ctx):
    s, d = ctx
    token = preview(s, text="any")
    d.name = "同名但不同对象"
    assert s.execute("text", target=TARGET, text="any", ticket=token)["status"] == "title_mismatch"
    assert not d.staged and not d.clicked


def test_attachment_changes(ctx):
    s, d = ctx
    p = s.base / "fix.ipynb"
    p.write_bytes(b"abc")
    paths = [str(p)]
    token = preview(s, paths=paths)
    before = p.stat().st_mtime_ns
    p.write_bytes(b"def")
    os.utime(p, ns=(before, before))
    assert s.execute("file", target=TARGET, paths=paths, ticket=token)["status"] == "invalid_ticket"
    assert not d.staged
    token = preview(s, paths=paths)
    d.behavior = "change_file"
    assert s.execute("file", target=TARGET, paths=paths, ticket=token)["reason"] == "file_changed"
    assert not d.clicked


def test_group_cannot_use_contact_ticket(ctx):
    s, d = ctx
    (s.base / "local.toml").write_text('mode = "open"')
    d.preflight = lambda *a, **kwargs: "项目讨论"
    token = s.execute("text", target="项目讨论", text="x")["ticket"]
    d.preflight = lambda *a, **kwargs: "项目讨论(32)"
    result = s.execute("text", target="项目讨论", text="x", ticket=token)
    assert result["status"] == "invalid_ticket"
    assert not d.staged and not d.clicked


def test_receipts_available_even_when_config_breaks(ctx):
    s, d = ctx
    token = preview(s, text="x")
    (s.base / "local.toml").write_text('mode = "')
    assert s.execute("receipt", ticket=token)["status"] == "preview"
    assert s.execute("text", target=TARGET, text="x", ticket=token)["status"] == "invalid_config"
    assert not d.staged


def test_partial_batch(ctx):
    s, d = ctx
    paths = []
    for i in range(3):
        p = s.base / f"{i}.txt"
        p.write_bytes(bytes([i]))
        paths.append(str(p))
    token = preview(s, paths=paths)
    d.behavior = "partial"
    r = s.execute("file", target=TARGET, paths=paths, ticket=token)
    assert r["verified"] == 1 and r["attempted"] == 2 and r["total"] == 3
    assert r["status"] == "unconfirmed" and d.clicked == 2
    assert d.activated == 1


def test_sending_file_validation(ctx):
    s, d = ctx
    p = s.base / "a.txt"
    assert s.execute("file", target=TARGET, paths=[str(p)])["status"] == "invalid_path"
    p.touch()
    assert s.execute("file", target=TARGET, paths=[str(p)])["status"] == "invalid_size"
    p.write_text("ok")
    assert not s.execute("file", target=TARGET, paths=[str(p)] * 2)["ok"]
    assert not s.execute("file", target=TARGET, paths=["a.txt"])["ok"]
    assert not s.execute("file", target=TARGET, paths=[r"\\server\a.txt"])["ok"]
    (s.base / "local.toml").write_text(
        "send_roots=['" + str(s.base / "narrow") + "']", encoding="utf-8"
    )
    assert s.execute("file", target=TARGET, paths=[str(p)])["status"] == "file_blocked"
    assert not d.staged


def test_lookup_scope(ctx):
    s, _ = ctx
    assert s.execute("files")["status"] == "missing_root"
    root = s.base / "msg" / "file"
    (s.base / "local.toml").write_text(f"received_root='{root}'", encoding="utf-8")
    for month in ["2026-11", "2026-12", "2026-14", "unrelated"]:
        directory = root / month
        directory.mkdir(parents=True)
        for f in ["same.ipynb", "same.tmp", "other.txt", "~$same.ipynb"]:
            (directory / f).touch()
    result = s.execute("files", keyword="same")
    assert len(result["files"]) == 2 and result["files"][0]["name"] == "same.ipynb"
    assert len(s.execute("files", keyword="same", limit=1)["files"]) == 1


def test_busy_and_corrupt_config(ctx):
    s, d = ctx
    with exclusive(s.run):
        assert s.execute("text", target=TARGET, text="hey")["status"] == "busy"
    (s.base / "local.toml").write_text("mode='oops'")
    assert s.execute("draft", target=TARGET, text="hey")["status"] == "invalid_config"
    assert not d.staged


def test_ticket_consumption_is_atomic(tmp_path):
    r = Receipts(tmp_path)
    token = r.issue(["once"], 1)
    successes = []

    def job():
        try:
            r.consume(token, ["once"])
            successes.append(1)
        except DeskError as e:
            assert e.code == "invalid_ticket"

    workers = [threading.Thread(target=job) for _ in range(5)]
    for t in workers:
        t.start()
    for t in workers:
        t.join()
    assert successes == [1]
