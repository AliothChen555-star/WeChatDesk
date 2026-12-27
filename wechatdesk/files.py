"""Local file selection and integrity. Does not open WeChat databases."""

import hashlib
import re
import stat
import time
import tomllib
from datetime import datetime
from pathlib import Path

from .errors import DeskError, require

ROOT = Path(__file__).resolve().parents[1]


def settings(base=ROOT):
    config = base / "local.toml"
    try:
        opts = tomllib.loads(config.read_text(encoding="utf-8-sig")) if config.is_file() else {}
    except (UnicodeError, tomllib.TOMLDecodeError) as exc:
        raise DeskError("invalid_config", "local.toml 必须是有效的 UTF-8 TOML 文件。") from exc
    require(
        set(opts) <= {"received_root", "allowlist", "blocklist", "mode", "send_roots", "moments_mode"},
        "invalid_config",
        "local.toml 包含未知配置项。",
    )
    for key in ("allowlist", "blocklist", "send_roots"):
        value = opts.get(key, [])
        require(
            isinstance(value, list) and all(isinstance(s, str) and s.strip() for s in value),
            "invalid_config",
            f"{key} 应为非空字符串组成的数组。",
        )
    require(
        opts.get("mode", "allowlist") in ("open", "allowlist", "read_only"),
        "invalid_config",
        "mode 只能是 read_only、allowlist 或 open。",
    )
    require(
        opts.get("moments_mode", "read_only") in ("read_only", "private_only", "confirm"),
        "invalid_config",
        "moments_mode 只能是 read_only、private_only 或 confirm。",
    )
    return opts


def file_path(raw, roots):
    user_path = Path(raw)
    require(
        user_path.is_absolute() and not str(raw).startswith(("\\\\", "//")) and ":" not in str(raw)[2:],
        "invalid_path",
        "仅接受本地绝对路径。",
    )
    path = user_path.resolve()
    require(
        not str(path).startswith("\\\\") and path.is_file() and not user_path.is_symlink(),
        "invalid_path",
        "请使用普通本地文件，不能使用快捷路径或远程地址。",
    )
    require(
        not roots or any(path.is_relative_to(Path(root).resolve()) for root in roots),
        "file_blocked",
        "文件不在允许发送的目录内。",
    )
    require(0 < path.stat().st_size <= 200 * 1024**2, "invalid_size", "文件为空或大于 200 MiB。")
    return path


def fingerprint(path):
    before = path.stat()
    with path.open("rb") as stream:
        value = hashlib.file_digest(stream, "sha256").hexdigest()
    after = path.stat()
    require(
        before.st_mtime_ns == after.st_mtime_ns
        and before.st_size == after.st_size
        and before.st_ino == after.st_ino,
        "file_changed",
        "文件正在被改写，请稍后再试。",
    )
    return str(path), after.st_size, after.st_mtime_ns, value


def list_received(opts, keyword="", days=30, limit=20):
    """Only month directories in one explicitly selected account's msg/file folder."""
    raw = opts.get("received_root")
    require(
        isinstance(raw, str) and raw, "missing_root", "请在 local.toml 指定本账号的 msg/file 目录。"
    )
    root = Path(raw).resolve()
    require(
        tuple(s.casefold() for s in root.parts[-2:]) == ("msg", "file") and root.is_dir(),
        "wrong_root",
        "接收目录必须是 WeChat 的 msg/file。",
    )
    require(
        1 <= days <= 3650 and 1 <= limit <= 100, "invalid_range", "天数范围 1–3650，条数范围 1–100。"
    )
    cutoff = time.time() - days * 86400
    entries = []
    for month in root.iterdir():
        if not re.fullmatch(r"\d{4}-(?:0[1-9]|1[0-2])", month.name):
            continue
        if month.is_symlink() or month.is_junction() or not month.is_dir():
            continue
        for file in month.iterdir():
            if (
                keyword.casefold() not in file.name.casefold()
                or file.name.startswith(("~$", "."))
                or file.suffix.lower() in (".tmp", ".temp", ".part")
            ):
                continue
            try:
                info = file.stat(follow_symlinks=False)
                if (
                    info.st_mtime < cutoff
                    or not stat.S_ISREG(info.st_mode)
                    or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                ):
                    continue
            except OSError:
                continue
            entries.append((info.st_mtime, str(file), info.st_size))
    return [
        {
            "name": Path(path).name,
            "path": path,
            "bytes": size,
            "modified": datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds"),
        }
        for ts, path, size in sorted(entries, reverse=True)[:limit]
    ]
