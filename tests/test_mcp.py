"""Launch an isolated stdio server from a foreign cwd. No desktop interaction."""

import asyncio
import shutil
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def test_stdio_contract(tmp_path):
    project = Path(__file__).resolve().parents[1]
    root = tmp_path / "测试目录 with spaces"
    shutil.copytree(
        project / "wechatdesk", root / "wechatdesk", ignore=shutil.ignore_patterns("__pycache__")
    )
    entry = shutil.copyfile(project / "launch.py", root / "launch.py")

    async def check():
        params = StdioServerParameters(
            command=sys.executable, args=["-I", "-X", "utf8", str(entry), "mcp"], cwd=tmp_path
        )
        async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as client:
            await client.initialize()
            tools = {t.name: t for t in (await client.list_tools()).tools}
            expected = {
                "status",
                "recent_chats",
                "read_current",
                "open_chat",
                "read_chat",
                "files",
                "draft",
                "send_text",
                "send_files",
                "receipt",
            }
            expected.update(
                "moments_" + verb
                for verb in (
                    "open",
                    "read",
                    "scroll",
                    "expand",
                    "album",
                    "inspect",
                    "reactions",
                    "back",
                    "check_private",
                    "like",
                    "comment",
                    "prepare",
                    "publish",
                )
            )
            assert set(tools) == {"wechat_" + name for name in expected}
            assert tools["wechat_moments_read"].annotations.readOnlyHint
            assert tools["wechat_moments_inspect"].annotations.readOnlyHint
            assert not tools["wechat_moments_reactions"].annotations.destructiveHint
            assert tools["wechat_moments_reactions"].inputSchema["required"] == ["post_id"]
            assert tools["wechat_moments_check_private"].annotations.readOnlyHint
            for name in ["like", "comment", "prepare", "publish"]:
                assert tools["wechat_moments_" + name].annotations.destructiveHint
            publish = tools["wechat_moments_publish"].inputSchema
            assert set(publish["required"]) == {"audience", "ticket"}
            assert set(publish["properties"]["audience"]["enum"]) == {"private", "public"}
            blocked = await client.call_tool(
                "wechat_moments_prepare", {"audience": "private", "text": "test"}
            )
            assert blocked.structuredContent["status"] == "blocked"
            assert tools["wechat_read_current"].annotations.readOnlyHint
            for name in ("wechat_send_text", "wechat_send_files"):
                assert tools[name].annotations.openWorldHint
                assert tools[name].annotations.destructiveHint
                assert "ticket" not in tools[name].inputSchema["required"]
            response = await client.call_tool("wechat_receipt", {"ticket": "未签发"})
            assert response.structuredContent["status"] == "unknown_ticket"
            response = await client.call_tool("wechat_files", {})
            assert response.structuredContent["status"] == "missing_root"

    asyncio.run(check())
