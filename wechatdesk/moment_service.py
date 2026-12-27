"""Shared MCP/CLI policy for WeChat Moments."""

import re
from pathlib import Path

from . import moment_detail as detail
from . import moment_post as publish
from .capture import find_window
from .errors import DeskError, require
from .files import ROOT, fingerprint, settings
from .state import TTL, Receipts, exclusive


def allowed(opts, action, audience):
    mode = opts.get("moments_mode", "read_only")
    private = action in ("prepare", "publish") and audience == "private"
    require(
        opts.get("mode", "allowlist") != "read_only"
        and (
            mode == "private_only"
            and private
            or mode == "confirm"
            and (opts.get("mode") == "open" or private)
        ),
        "blocked",
        "本机策略不允许这项朋友圈操作。",
    )


def valid_text(text, maximum, allow_empty=False):
    require(
        isinstance(text, str)
        and (text.strip() or allow_empty and text == "")
        and len(text) <= maximum
        and not any(c in text for c in "\x00\r"),
        "invalid_text",
        f"请检查文字内容与长度，最多 {maximum} 字符，换行请使用 LF。",
    )


def commit(receipts, ticket, key, operation):
    """Only one attempt can ever follow a specific preview. Uncertainty is sticky."""
    receipts.consume(ticket, key)
    attempted = False

    def mark():
        nonlocal attempted
        require(not attempted, "used", "本次操作已尝试。")
        attempted = True
        receipts.mark(ticket, "unconfirmed", 1, 0)

    try:
        verified = operation(mark)
        require(attempted and verified, "unconfirmed", "未确认本机界面结果。")
        receipts.mark(ticket, "verified", 1, 1)
        return {"ok": True, **receipts.read(ticket), "message": "微信本机界面已显示预期结果。"}
    except Exception as exc:  # noqa: BLE001 - no raw content or paths in local failures
        receipts.mark(ticket, "unconfirmed" if attempted else "stopped", int(attempted), 0)
        return {
            "ok": False,
            **receipts.read(ticket),
            "reason": getattr(exc, "code", type(exc).__name__),
            "message": "已进入提交阶段，请核对微信，不能自动重试。"
            if attempted
            else (str(exc) if isinstance(exc, DeskError) else "已停止，检查当前窗口与草稿。"),
        }


class MomentService:
    def __init__(self, base=ROOT, factory=find_window):
        self.base = Path(base)
        self.run = self.base / "runtime"
        self.factory = factory

    def execute(
        self,
        action,
        *,
        post_id=None,
        text="",
        paths=None,
        audience=None,
        ticket=None,
        liked=True,
        keyword="",
        direction="down",
        steps=2,
        refresh=False,
        resume=False,
    ):
        try:
            with exclusive(self.run):
                opts = settings(self.base)
                if action in {"prepare", "publish", "like", "comment"}:
                    allowed(opts, action, audience)
                if action in {"prepare", "publish"}:
                    require(
                        audience in ("private", "public"),
                        "invalid_audience",
                        "必须显式指定 private 或 public。",
                    )
                    require(
                        action == "prepare"
                        and ticket is None
                        or action == "publish"
                        and ticket
                        and not resume,
                        "invalid_ticket",
                        "发表需要有效的预演票据。",
                    )
                    valid_text(text, 1500, allow_empty=bool(paths))
                    files = publish.media_files(paths if paths is not None else [], opts)
                    return self._post(action, text, files, audience, ticket, resume)
                from .moments import Timeline

                if (
                    action in ("expand", "like", "comment", "reactions")
                    or action == "inspect"
                    and post_id is not None
                ):
                    require(
                        isinstance(post_id, str)
                        and re.fullmatch(rf"(?:{detail.PREFIX})?[a-f0-9]{{24}}", post_id),
                        "invalid_post",
                        "请提供本次读取返回的完整动态编号。",
                    )
                feed = Timeline(self.factory())
                if action == "inspect":
                    return {"ok": True, **feed.inspect(post_id)}
                if action == "reactions":
                    return {"ok": True, **feed.reactions(post_id)}
                if action in ("album", "back", "check-private"):
                    from . import moment_album as album

                    if action == "back":
                        return {"ok": True, **album.close_album(feed.main)}
                    if action == "check-private":
                        files = publish.media_files(paths if paths is not None else [], opts)
                        valid_text(text, 1500, allow_empty=bool(files))
                        result = album.check_private(feed.main, text, files)
                        return {
                            "ok": True,
                            "status": "matched" if result["private_match"] else "not_matched",
                            **result,
                        }
                    return {"ok": True, **album.browse(feed.main, keyword, steps, direction)}
                if action in ("read", "open", "scroll"):
                    return {"ok": True, **feed.browse(action, keyword, direction, steps, refresh)}
                if action == "expand":
                    return {"ok": True, **feed.expand(post_id)}
                require(action in ("like", "comment"), "unknown_action", "未知的朋友圈操作。")
                if action == "comment":
                    valid_text(text, 500)
                else:
                    require(type(liked) is bool, "invalid_like", "请指定是否点赞。")
                card = feed.target(post_id)
                if post_id.startswith(detail.PREFIX):
                    detail.ensure_interaction(
                        card, action if action == "comment" or liked else "unlike"
                    )
                if action == "comment":
                    from .vision import compact

                    require(
                        not any(
                            compact(text) in compact(line) for line in card.get("reactions_ocr", [])
                        ),
                        "possible_duplicate",
                        "已经能看到相同评论，未重复提交。",
                    )
                if opts.get("blocklist"):
                    from .service import allow_write

                    require(card.get("author_ocr"), "unknown_author", "无法确认作者是否在屏蔽名单中。")
                    allow_write(opts, card["author_ocr"])
                receipts = Receipts(self.run)
                key = [
                    "moments",
                    action,
                    feed.main.identity,
                    post_id,
                    text if action == "comment" else liked,
                ]
                if ticket is None:
                    return {
                        "ok": True,
                        "status": "preview",
                        "target": card,
                        "action": action,
                        "liked": liked if action == "like" else None,
                        "characters": len(text),
                        "ticket": receipts.issue(key, 1),
                        "expires_in": TTL,
                        "message": "仅核对当前动态，未进行互动。",
                    }
                return commit(
                    receipts,
                    ticket,
                    key,
                    lambda mark: feed.interact(post_id, action, text, liked, mark),
                )
        except DeskError as err:
            return err.result()
        except Exception as err:  # noqa: BLE001 - avoid exposing local paths and content
            return {
                "ok": False,
                "status": "local_error",
                "reason": type(err).__name__,
                "message": "本地操作未完成。请核对微信并先查回执，勿重复提交。",
            }

    def _post(self, action, text, files, audience, ticket, resume):
        data = [fingerprint(f) for f in files]
        receipts = Receipts(self.run)
        main = self.factory()
        base = ["moments-post", main.identity, audience, text, data]
        if action == "prepare":
            if resume:
                # An explicitly requested recovery can only use matching, otherwise untouched media.
                require(
                    files and all(p.suffix.lower() not in (".mov", ".mp4") for p in files),
                    "unsafe_resume",
                    "仅允许接续已核对缩略图的图片草稿。",
                )
                editor = publish.composer(main, 0.2)
                editor.ensure(True)
                snap = editor.capture(auxiliary=True)
                require(
                    publish.empty_body(snap, editor.scale),
                    "draft_present",
                    "已有文字的草稿不会被覆盖。",
                )
                publish.media_seal(snap, editor.scale, files)
                require(
                    publish.scope_label(snap, editor.scale, publish.check_composer(snap, editor.scale))
                    == audience,
                    "audience_mismatch",
                    "现有草稿的范围与指定值不符。",
                )
                signature = publish.complete_draft(editor, text, files, audience)
            else:
                signature = publish.prepare(main, text, files, audience)
            require([fingerprint(f) for f in files] == data, "file_changed", "预演过程中媒体发生变化。")
            return {
                "ok": True,
                "status": "draft_only",
                "audience": audience,
                "characters": len(text),
                "files": [{"name": p.name, "bytes": item[1]} for p, item in zip(files, data)],
                "ticket": receipts.issue([*base, signature], 1),
                "expires_in": TTL,
                "message": "微信编辑器内已核对草稿，未发表。",
            }
        editor = publish.composer(main, 0.25)
        signature, _ = publish.seal(editor, files, audience, foreground=False)
        return commit(
            receipts,
            ticket,
            [*base, signature],
            lambda mark: publish.publish(main, editor, text, files, audience, signature, data, mark),
        )
