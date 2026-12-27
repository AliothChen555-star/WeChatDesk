"""Connect this project to Codex without changing existing settings or duplicate skills."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NAME = "wechat-desk"


def install(home, codex_home):
    home, codex_home = Path(home), Path(codex_home)
    python = ROOT / ".venv" / "Scripts" / "python.exe"
    entry = ROOT / "launch.py"
    if not (python.is_file() and entry.is_file()):
        raise RuntimeError("请先在项目根目录运行 uv sync --frozen。")
    source = ROOT / "skills" / NAME
    target = home / ".agents" / "skills" / NAME
    old = codex_home / "skills" / NAME
    if old.exists() or old.is_symlink():
        raise RuntimeError(f"已有同名 Skill，未改动 {old}")
    if target.exists():
        for path in source.rglob("*"):
            if path.is_file() and (target / path.relative_to(source)).read_bytes() != path.read_bytes():
                raise RuntimeError("已有不同内容的同名 Skill，停止安装。")
    path = codex_home / "config.toml"
    if path.is_symlink():
        raise RuntimeError("没有改动链接形式的 Codex 配置。")
    content = path.read_bytes() if path.exists() else b""
    settings = tomllib.loads(content.decode("utf-8-sig"))
    args = ["-I", "-X", "utf8", str(entry), "mcp"]
    wanted = {"command": str(python), "args": args, "startup_timeout_sec": 30, "tool_timeout_sec": 240}
    existing = settings.get("mcp_servers", {}).get(NAME)
    if existing is not None and existing != wanted:
        raise RuntimeError("已有其他同名 MCP 配置，停止安装。")
    if existing is None:
        extra = "\n[mcp_servers.wechat-desk]\n" + "".join(
            f"{key} = {json.dumps(value, ensure_ascii=False)}\n" for key, value in wanted.items()
        )
        combined = content + extra.encode()
        expected = tomllib.loads(combined.decode("utf-8-sig"))
        settings.setdefault("mcp_servers", {})[NAME] = wanted
        if expected != settings:
            raise RuntimeError("预检失败，没有写入配置。")
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, target)
    if existing is None:
        codex_home.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=codex_home, delete=False) as temp:
            temp.write(combined)
        pending = Path(temp.name)
        try:
            if (path.read_bytes() if path.exists() else b"") != content:
                raise RuntimeError("配置已由其他程序更改，未覆盖。")
            os.replace(pending, path)
        finally:
            pending.unlink(missing_ok=True)
        if path.read_bytes() != combined:
            raise RuntimeError("写回后校验失败，请核对配置。")
    return path, target


if __name__ == "__main__":
    home = Path.home()
    config, skill = install(home, os.environ.get("CODEX_HOME", home / ".codex"))
    print("MCP", config)
    print("Skill", skill)
