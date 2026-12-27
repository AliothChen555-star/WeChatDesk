"""Shared policy for MCP and CLI. All sends use a matching one-off preview."""

from pathlib import Path

from .errors import DeskError, require
from .files import ROOT, file_path, fingerprint, list_received, settings
from .state import TTL, Receipts, exclusive
from .vision import matches, normalized


def recipient(value):
    require(
        isinstance(value, str)
        and 0 < len(value.strip()) <= 100
        and value.isprintable()
        and not value.strip().endswith(("…", "...")),
        "invalid_target",
        "请提供完整、唯一的聊天标题或联系人备注名。",
    )
    return normalized(value)


def allow_write(opts, target):
    mode = opts.get("mode", "allowlist")
    blocked = any(matches(t, target) or matches(target, t) for t in opts.get("blocklist", []))
    allowed = mode == "open" or (
        mode == "allowlist"
        and target in [normalized(t) for t in opts.get("allowlist", ["文件传输助手"])]
    )
    require(allowed and not blocked, "blocked", "当前发送策略不允许向此目标写入。")


def desktop_factory():
    from .desktop import Desktop

    return Desktop()


class Service:
    def __init__(self, base=ROOT, factory=desktop_factory):
        self.base, self.factory = Path(base), factory
        self.run = self.base / "runtime"

    def execute(
        self, action, *, target=None, text=None, paths=None, ticket=None, keyword="", days=30, limit=20
    ):
        try:
            with exclusive(self.run):
                # Recovery must work even if local.toml is edited after a request.
                if action == "receipt":
                    require(ticket, "missing_ticket", "请提供预演编号。")
                    return {"ok": True, **Receipts(self.run).read(ticket)}
                opts = settings(self.base)
                if action == "files":
                    return {
                        "ok": True,
                        "files": list_received(opts, keyword, days, limit),
                        "scope": "local_month_folders_not_attributed_to_sender",
                    }
                if action not in ("status", "sessions", "read") or target is not None:
                    target = recipient(target)
                if action in ("text", "file", "draft"):
                    allow_write(opts, target)
                desktop = self.factory()
                if action == "status":
                    return {
                        "ok": True,
                        **desktop.status(),
                        "mode": opts.get("mode", "allowlist"),
                        "moments_mode": opts.get("moments_mode", "read_only"),
                        "received_folder_configured": bool(opts.get("received_root")),
                    }
                if action == "sessions":
                    return {"ok": True, "chats": desktop.sessions(), "scope": "visible_ocr"}
                if action == "read":
                    return {"ok": True, **desktop.read(target)}
                if action == "open":
                    return {"ok": True, "title": desktop.navigate(target).title}
                if action in ("text", "draft"):
                    require(
                        text and text.strip() and "\x00" not in text and len(text) <= 4000,
                        "invalid_text",
                        "文字必须为 1–4000 个字符，不能为空。",
                    )
                    if action == "draft":
                        actual = desktop.preflight(target, navigate=True)
                        allow_write(opts, actual)
                        desktop.stage(actual, "text", text)
                        return {"ok": True, "status": "draft_only", "title": actual}
                    return self._send(desktop, opts, target, "text", [text], ticket)
                if action == "file":
                    require(paths and 1 <= len(paths) <= 9, "invalid_files", "一次请提供 1–9 个文件。")
                    files = [file_path(p, opts.get("send_roots", [])) for p in paths]
                    require(len(files) == len(set(files)), "invalid_files", "检测到重复的附件路径。")
                    return self._send(desktop, opts, target, "file", files, ticket)
                raise DeskError("unknown_action", "未知操作。")
        except DeskError as err:
            return err.result()
        except Exception as err:  # noqa: BLE001 - do not include arbitrary OS paths or chat data in tool errors
            return {
                "ok": False,
                "status": "local_error",
                "error": type(err).__name__,
                "message": "本地操作未完成。若涉及发送，请先查回执，勿重复提交。",
            }

    def _send(self, desk, opts, target, kind, items, ticket):
        data = [fingerprint(p) for p in items] if kind == "file" else items
        receipts = Receipts(self.run)
        title = desk.preflight(target, navigate=ticket is None)
        allow_write(opts, title)
        # Bind the displayed title too. A group and a contact can share the requested name.
        key = [kind, target, title, data, desk.identity]
        if ticket is None:
            return {
                "ok": True,
                "status": "preview",
                "target": title,
                "kind": kind,
                "files": [{"name": Path(p).name, "bytes": size} for p, size, *_ in data]
                if kind == "file"
                else [],
                "characters": len(items[0]) if kind == "text" else 0,
                "ticket": receipts.issue(key, len(items)),
                "expires_in": TTL,
                "message": "只核对了目标和内容，尚未粘贴或发送。",
            }
        receipts.consume(ticket, key)
        attempted = verified = 0

        def mark_attempt():
            nonlocal attempted
            attempted += 1
            receipts.mark(ticket, "unconfirmed", attempted, verified)

        try:
            desk.begin_commit()
            for i, value in enumerate(items):
                if i:
                    require(desk.preflight(title) == title, "title_mismatch", "会话标题已变化。")
                staged = desk.stage(title, kind, value)
                if kind == "file":
                    require(fingerprint(value) == data[i], "file_changed", "预演后文件内容发生改变。")
                if not desk.submit(title, kind, value, staged, mark_attempt):
                    raise DeskError(
                        "unconfirmed", "点击后未确认完整发送记录。请检查微信，禁止自动重发。"
                    )
                verified += 1
                receipts.mark(
                    ticket, "verified" if verified == len(items) else "partial", attempted, verified
                )
        except Exception as exc:  # noqa: BLE001 - persist a conservative receipt even for Windows API failures
            status = "unconfirmed" if attempted > verified else ("partial" if verified else "stopped")
            receipts.mark(ticket, status, attempted, verified)
            result = receipts.read(ticket)
            return {
                "ok": False,
                **result,
                "reason": getattr(exc, "code", type(exc).__name__),
                "message": str(exc)
                if isinstance(exc, DeskError) and status != "unconfirmed"
                else "请先检查微信记录和草稿，不能自动重发。",
            }
        return {
            "ok": True,
            **receipts.read(ticket),
            "message": "已在本机微信看见新的发送记录。此状态不能证明收件人已读。",
        }
