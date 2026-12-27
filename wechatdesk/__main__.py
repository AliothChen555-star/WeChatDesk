"""Run with python -m wechatdesk or the project's wxdesk.cmd."""

import argparse
import json
import sys


def parse():
    parser = argparse.ArgumentParser(prog="wxdesk", description="微信本地助手")
    subs = parser.add_subparsers(dest="action", required=True)
    for verb, desc in (
        ("status", "本机环境和窗口检测"),
        ("sessions", "可见会话"),
        ("read", "读取当前可见消息，可指定聊天"),
        ("open", "打开并核对聊天"),
        ("draft", "写入文字草稿，不发送"),
        ("text", "预演或提交文字"),
        ("file", "预演或提交附件"),
        ("files", "按名称查找本地接收文件"),
        ("receipt", "查询一次发送的本地回执"),
        ("mcp", "以 stdio 方式启动 MCP 服务"),
    ):
        p = subs.add_parser(verb, help=desc)
        if verb in {"read", "open", "draft", "text", "file"}:
            p.add_argument("target", **({"nargs": "?"} if verb == "read" else {}))
        if verb in {"draft", "text"}:
            p.add_argument("text")
        if verb == "file":
            p.add_argument("paths", nargs="+")
        if verb in {"file", "text"}:
            p.add_argument("--ticket", help="使用预演返回的编号实际提交，仅限一次")
        if verb == "receipt":
            p.add_argument("ticket")
        if verb == "files":
            p.add_argument("--keyword", default="")
            p.add_argument("--days", type=int, default=30)
            p.add_argument("--limit", type=int, default=20)
    moments = subs.add_parser("moments", help="朋友圈浏览、互动与发布")
    choices = moments.add_subparsers(dest="operation", required=True)
    for name in (
        "open",
        "read",
        "scroll",
        "expand",
        "inspect",
        "reactions",
        "like",
        "unlike",
        "comment",
        "prepare",
        "publish",
        "album",
        "back",
        "check-private",
    ):
        p = choices.add_parser(name)
        if name == "inspect":
            p.add_argument(
                "post_id", nargs="?", help="指定当前动态编号，省略则检查详情或列出时间线候选"
            )
        if name in ("read", "open", "scroll", "album"):
            p.add_argument("--keyword", default="")
        if name == "album":
            p.add_argument("--direction", choices=["up", "down"], default="down")
            p.add_argument("--steps", type=int, default=0)
        if name == "check-private":
            p.add_argument("--text", default="")
            p.add_argument("--media", dest="paths", nargs="+")
        if name == "open":
            p.add_argument("--refresh", action="store_true")
        if name == "scroll":
            p.add_argument("direction", choices=["up", "down"])
            p.add_argument("--steps", type=int, default=2)
        if name in ("like", "unlike", "comment", "expand", "reactions"):
            p.add_argument("post_id")
        if name == "comment":
            p.add_argument("text")
        if name in ("prepare", "publish"):
            p.add_argument("--audience", required=True, choices=["private", "public"])
            p.add_argument("--text", default="")
            p.add_argument("--media", dest="paths", nargs="+")
        if name == "prepare":
            p.add_argument("--resume", action="store_true", help="接续匹配的空白图片草稿")
        if name in ("like", "unlike", "comment", "publish"):
            p.add_argument("--ticket", required=name == "publish")
    return vars(parser.parse_args())


def main():
    args = parse()
    if args["action"] == "mcp":
        from .mcp_server import server

        server.run(transport="stdio")
        return 0
    from .service import Service

    if args["action"] == "moments":
        from .moment_service import MomentService

        args["action"] = args.pop("operation")
        if args["action"] == "unlike":
            args.update(action="like", liked=False)
        result = MomentService().execute(**args)
    else:
        result = Service().execute(**args)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
