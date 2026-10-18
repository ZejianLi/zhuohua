"""Command-line interface; JSON output is suitable for follow-up code queries."""
import argparse
import json
import sys

from .core import Vault, WikiError


def parser() -> argparse.ArgumentParser:
    def add_common(p, exclude_dest="exclude"):
        p.add_argument("--root", default=argparse.SUPPRESS, help="查询根目录，默认当前工作目录 .")
        p.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="输出 JSON")
        p.add_argument("--exclude", dest=exclude_dest, action="append", default=argparse.SUPPRESS,
                       help="扫描时排除根目录下的路径/通配模式，可重复；显式 resolve/read 不受影响")
    common = argparse.ArgumentParser(add_help=False)
    add_common(common)
    p = argparse.ArgumentParser(description="Wikilink 查询：所有文件路径从 --root（默认 .）解析。")
    add_common(p, "global_exclude")
    commands = p.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("resolve", "定位文件、标题或 ^块 ID，返回行段"),
        ("read", "读取目标原文，或用 --line 读取所在段落"),
        ("links", "列出文件/标题/块中的正向链接"),
        ("backlinks", "查找指向文件/标题/块的反向链接"),
    ):
        sub = commands.add_parser(name, help=help_text, parents=[common])
        sub.add_argument("target", help="根目录路径或完整 [[路径#标题|别名]]")
        sub.add_argument("--source", help="[[#标题]] 或 [[#^块]] 的源文件，仍用根目录路径")
        if name == "read":
            sub.add_argument("--line", type=int, help="读取这一行所在的段落/列表项，行号从 1 开始")
        if name in {"links", "backlinks"}:
            sub.add_argument("--snippets", action="store_true", help="带上每次引用所在的原文片段")
    sub = commands.add_parser("outline", help="列出文件的标题、块 ID 和行段", parents=[common])
    sub.add_argument("target")
    sub = commands.add_parser("files", help="按路径子串查找 Markdown 文件", parents=[common])
    sub.add_argument("query", nargs="?", default="")
    sub = commands.add_parser("check", help="检查扫描范围内的所有 Wikilink", parents=[common])
    sub.add_argument("--snippets", action="store_true")
    return p


def print_edges(edges: list[dict]) -> None:
    for edge in edges:
        origin = f"{edge['source']}:{edge['line']}:{edge['column']}"
        target = edge["target"]
        destination = f"{target['path']}:{target['line_start'] or '-'}" if target else edge["error"]["message"]
        print(f"{origin} → {destination}  {edge['raw']}")
        if "context" in edge:
            print(edge["context"]["text"], end="" if edge["context"]["text"].endswith("\n") else "\n")


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    as_json = getattr(args, "json", False)
    try:
        vault = Vault(getattr(args, "root", "."), tuple(getattr(args, "global_exclude", ())) + tuple(getattr(args, "exclude", ())))
        command = args.command
        if command == "resolve":
            result = vault.resolve(args.target, args.source).record()
        elif command == "read":
            result = vault.read(args.target, args.source, args.line)
        elif command == "links":
            result = vault.outgoing(args.target, args.source, args.snippets)
        elif command == "backlinks":
            result = vault.backlinks(args.target, args.source, args.snippets)
        elif command == "outline":
            result = vault.outline(args.target)
        elif command == "files":
            result = [p for p in vault.files() if args.query.casefold() in p.casefold()]
        else:
            result = vault.check(args.snippets)
        if as_json:
            print(json.dumps({"root": str(vault.root), "command": command, "result": result}, ensure_ascii=False, indent=2))
        elif command == "read":
            sys.stdout.write(result["text"])
        elif command in {"links", "backlinks"}:
            print_edges(result)
        elif command == "files":
            for path in result:
                print(path)
        elif command == "check":
            print(f"{result['files']} 个文件，{result['links']} 处链接，{result['broken_count']} 处未解析。")
            print_edges(result["broken"])
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if command == "check" and result["broken_count"] else 0
    except (WikiError, OSError, UnicodeError) as error:
        detail = error.record() if isinstance(error, WikiError) else {"code": "io_error", "message": str(error)}
        if as_json:
            print(json.dumps({"error": detail}, ensure_ascii=False, indent=2))
        else:
            print(f"错误：{detail['message']}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
