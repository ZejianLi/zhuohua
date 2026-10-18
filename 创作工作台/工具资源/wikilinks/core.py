"""Read-only Wikilink queries. All paths are relative to the explicitly chosen root."""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import asdict, dataclass
import fnmatch
import os
from pathlib import Path, PurePosixPath
import re
from typing import Iterator
import unicodedata

from markdown_it import MarkdownIt

WIKI = re.compile(r"!?\[\[([^\[\]\r\n]+)\]\]")
BLOCK_ID = re.compile(r"(?:^|\s)\^([A-Za-z0-9-]+)\s*$")
MD = MarkdownIt("commonmark").enable("table")


class WikiError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code

    def record(self) -> dict:
        return {"code": self.code, "message": str(self)}


def blank(text: str) -> str:
    return re.sub(r"[^\r\n]", " ", text)


def escaped(text: str, pos: int) -> bool:
    before = text[:pos]
    return (len(before) - len(before.rstrip("\\"))) % 2 == 1


def key(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split()).casefold()


def split_link(raw: str) -> tuple[str, str, str | None, bool]:
    text = raw.strip()
    embedded = text.startswith("![[")
    if text.startswith(("[[", "![[")):
        if not text.endswith("]]"):
            raise WikiError("invalid_link", f"Wikilink 未闭合：{raw}")
        text = text[3 if embedded else 2:-2]
    target, sep, alias = text.partition("|")
    # In Markdown tables Obsidian accepts an escaped alias separator.
    if sep:
        target = target.removesuffix("\\")
    path, _, fragment = target.partition("#")
    if not path.strip() and not fragment.strip():
        raise WikiError("invalid_link", "链接目标不能为空")
    return path.strip(), fragment.strip(), alias if sep else None, embedded


@dataclass(frozen=True)
class Location:
    path: str
    kind: str
    line_start: int | None
    line_end: int | None
    heading: str | None = None
    block_id: str | None = None

    def record(self) -> dict:
        return asdict(self)


@dataclass
class Heading:
    title: str
    level: int
    start: int  # one-based, inclusive
    end: int


@dataclass
class Link:
    raw: str
    line: int
    column: int  # one-based Unicode character column
    end_column: int  # exclusive


class Document:
    def __init__(self, path: str, text: str):
        self.path = path
        self.text = text
        self.lines = text.splitlines(keepends=True)
        self.offsets = [0]
        for line in self.lines:
            self.offsets.append(self.offsets[-1] + len(line))
        structural, searchable = self._mask()
        self.tokens = MD.parse(structural)
        self.headings: list[Heading] = []
        self.spans: list[tuple[str, int, int, int]] = []
        for i, token in enumerate(self.tokens):
            if token.map and token.type in {
                "paragraph_open", "heading_open", "list_item_open", "bullet_list_open",
                "ordered_list_open", "blockquote_open", "table_open",
            }:
                self.spans.append((token.type, token.map[0] + 1, token.map[1], token.level))
            if token.type == "heading_open":
                title = self._title(self.tokens[i + 1])
                self.headings.append(Heading(title, int(token.tag[1:]), token.map[0] + 1, len(self.lines)))
        for i, heading in enumerate(self.headings):
            for following in self.headings[i + 1:]:
                if following.level <= heading.level:
                    heading.end = following.start - 1
                    break
        self.links: list[Link] = []
        for match in WIKI.finditer(searchable):
            if escaped(text, match.start()):
                continue
            line_idx = bisect_right(self.offsets, match.start()) - 1
            self.links.append(Link(text[match.start():match.end()], line_idx + 1,
                                   match.start() - self.offsets[line_idx] + 1,
                                   match.end() - self.offsets[line_idx] + 1))
        self.blocks: dict[str, list[Location]] = {}
        for i, line in enumerate(searchable.splitlines(), 1):
            match = BLOCK_ID.search(line)
            if not match:
                continue
            block_id = match.group(1)
            if line.strip() == "^" + block_id:
                previous = [s for s in self.spans if s[2] < i and
                            not "".join(searchable.splitlines(keepends=True)[s[2]:i - 1]).strip()]
                if not previous:
                    continue
                # A separate ID labels the complete preceding list/quote/table.
                end = max(s[2] for s in previous)
                span = min((s for s in previous if s[2] == end), key=lambda s: (s[3], s[1]))
                start, finish = span[1], i
            else:
                span = self._span(i)
                if span is None:
                    continue
                start, finish = span[1], span[2]
            self.blocks.setdefault(block_id, []).append(Location(path, "block", start, finish, block_id=block_id))

    @staticmethod
    def _title(token) -> str:
        text = "".join(t.content if t.type in {"text", "code_inline", "image"}
                       else " " if t.type in {"softbreak", "hardbreak"} else ""
                       for t in token.children or [])
        return WIKI.sub(lambda m: m.group(1).split("|")[-1], text).strip()

    def _mask(self) -> tuple[str, str]:
        text = self.text
        frontmatter = re.match(r"\A\ufeff?---\s*\r?\n.*?\r?\n(?:---|\.\.\.)[ \t]*(?:\r?\n|$)", text, re.S)
        if frontmatter:
            text = blank(frontmatter[0]) + text[frontmatter.end():]
        # Respect source order: a fence inside a %% comment is not a fence,
        # and a %% marker inside real code is not a comment delimiter.
        initial = MD.parse(text)
        code_ranges = [(self.offsets[t.map[0]], self.offsets[t.map[1]])
                       for t in initial if t.type in {"fence", "code_block"} and t.map]
        inline_ranges = [(self.offsets[t.map[0]], self.offsets[t.map[1]])
                         for t in initial if t.type == "inline" and t.map]
        chars = list(text)
        marker = re.compile(r"`+|<!--|%%")
        pos, code_idx = 0, 0
        while found := marker.search(text, pos):
            while code_idx < len(code_ranges) and code_ranges[code_idx][0] < pos:
                code_idx += 1
            if code_idx < len(code_ranges) and code_ranges[code_idx][0] <= found.start():
                pos = code_ranges[code_idx][1]
                code_idx += 1
                continue
            start = found.start()
            if escaped(text, start):
                pos = found.end()
                continue
            opening = found[0]
            if opening.startswith("`"):
                limit = next((end for begin, end in inline_ranges if begin <= start < end),
                             text.find("\n", found.end()))
                if limit < 0:
                    limit = len(text)
                closing = re.search(r"(?<!`)" + re.escape(opening) + r"(?!`)", text[found.end():limit])
                pos = found.end() + closing.end() if closing else found.end()
                continue
            closing = text.find("-->" if opening == "<!--" else "%%", found.end())
            end = len(text) if closing < 0 else closing + (3 if opening == "<!--" else 2)
            chars[start:end] = blank(text[start:end])
            pos = end
        structural = "".join(chars)
        # Re-parse after removing comments, whose contents may contain fake fences.
        for token in MD.parse(structural):
            if token.type in {"fence", "code_block"} and token.map:
                start, end = (self.offsets[n] for n in token.map)
                chars[start:end] = blank(structural[start:end])
        structural = "".join(chars)
        searchable = list(structural)
        inline_ranges = [(self.offsets[t.map[0]], self.offsets[t.map[1]])
                         for t in MD.parse(structural) if t.type == "inline" and t.map]
        pos = 0
        while found := re.search(r"`+", structural[pos:]):
            start = pos + found.start()
            end_open = pos + found.end()
            opening = found[0]
            if escaped(structural, start):
                pos = end_open
                continue
            # Inline code cannot cross paragraph/heading boundaries.
            limit = next((end for begin, end in inline_ranges if begin <= start < end),
                         structural.find("\n", end_open))
            if limit < 0:
                limit = len(structural)
            closing = re.search(r"(?<!`)" + re.escape(opening) + r"(?!`)", structural[end_open:limit])
            if closing:
                end = end_open + closing.end()
                searchable[start:end] = blank(structural[start:end])
                pos = end
            else:
                pos = end_open
        return structural, "".join(searchable)

    def _span(self, line: int):
        containing = [s for s in self.spans if s[1] <= line <= s[2]]
        items = [s for s in containing if s[0] == "list_item_open"]
        if items:
            return max(items, key=lambda s: s[3])
        return min(containing, key=lambda s: (s[2] - s[1], -s[3]), default=None)

    def paragraph(self, line: int) -> Location:
        if line < 1 or line > len(self.lines):
            raise WikiError("invalid_line", f"行号超出范围：{self.path}:{line}")
        span = self._span(line)
        if span is None:
            raise WikiError("no_paragraph", f"该行不在可定位的正文段落中：{self.path}:{line}")
        return Location(self.path, "paragraph", span[1], span[2])

    def fragment(self, fragment: str) -> Location:
        if not fragment:
            return Location(self.path, "file", 1 if self.lines else 0, len(self.lines))
        if fragment.startswith("^"):
            matches = self.blocks.get(fragment[1:], [])
        else:
            scopes = [(0, len(self.lines))]
            matches = []
            for part in fragment.split("#"):
                hits = [h for h in self.headings if key(h.title) == key(part) and
                        any(start < h.start <= end for start, end in scopes)]
                matches = [Location(self.path, "heading", h.start, h.end, heading=h.title) for h in hits]
                scopes = [(h.start, h.end) for h in hits]
        if not matches:
            raise WikiError("missing_fragment", f"标题或块不存在：{self.path}#{fragment}")
        if len(matches) > 1:
            lines = ", ".join(str(m.line_start) for m in matches)
            raise WikiError("ambiguous_fragment", f"标题或块不唯一：{self.path}#{fragment}（行 {lines}）；请指定上级标题")
        return matches[0]

    def excerpt(self, location: Location) -> str:
        if not location.line_start:
            return ""
        return "".join(self.lines[location.line_start - 1:location.line_end])


class Vault:
    """A per-query cache; instantiate again after editing files."""
    def __init__(self, root: str | Path = ".", exclude: tuple[str, ...] = ()):
        self.root = Path(root).resolve()
        if not self.root.is_dir():
            raise WikiError("invalid_root", f"根目录不存在：{root}")
        self.exclude = exclude
        self._documents: dict[str, Document] = {}

    def _path(self, name: str) -> Path:
        pure = PurePosixPath(name)
        if not name or pure.is_absolute() or ".." in pure.parts or "\\" in name or ":" in name:
            raise WikiError("invalid_path", f"路径须从根目录开始，不能使用绝对路径或 ..：{name}")
        path = self.root / pure
        if not path.resolve().is_relative_to(self.root):
            raise WikiError("outside_root", f"路径越过查询根目录：{name}")
        return path

    def file(self, raw: str, source: str | None = None) -> tuple[str, str]:
        name, fragment, _, _ = split_link(raw)
        if not name:
            if not source:
                raise WikiError("source_required", "同页锚点需要 --source 指定根目录下的源文件")
            name = split_link(source)[0]
        path = self._path(name)
        # .md is tried even for dotted note names, such as v3.0.
        candidates = [path] if path.suffix.lower() == ".md" else [path, Path(str(path) + ".md")]
        hits = [p for p in candidates if p.is_file()]
        if not hits:
            raise WikiError("missing_file", f"文件不存在（不按源文件目录或文件名猜测）：{name}")
        if len(hits) > 1:
            raise WikiError("ambiguous_file", f"路径同时匹配文件及 Markdown 页面，请写明扩展名：{name}")
        path = hits[0]
        if not path.resolve().is_relative_to(self.root):
            raise WikiError("outside_root", f"路径越过查询根目录：{name}")
        return path.relative_to(self.root).as_posix(), fragment

    def document(self, path: str) -> Document:
        if Path(path).suffix.lower() != ".md":
            raise WikiError("not_markdown", f"仅 Markdown 文件支持正文读取和锚点定位：{path}")
        if path not in self._documents:
            text = self._path(path).read_bytes().decode("utf-8")
            self._documents[path] = Document(path, text)
        return self._documents[path]

    def resolve(self, raw: str, source: str | None = None) -> Location:
        path, fragment = self.file(raw, source)
        if Path(path).suffix.lower() != ".md":
            if fragment:
                raise WikiError("unsupported_fragment", f"不支持附件内部锚点：{raw}")
            return Location(path, "asset", None, None)
        return self.document(path).fragment(fragment)

    def read(self, raw: str, source: str | None = None, line: int | None = None) -> dict:
        location = self.resolve(raw, source)
        document = self.document(location.path)
        if line is not None:
            if location.kind != "file":
                raise WikiError("conflicting_selector", "--line 与标题或块锚点不能同时使用")
            location = document.paragraph(line)
        return {**location.record(), "text": document.excerpt(location)}

    def files(self) -> Iterator[str]:
        def excluded(name: str) -> bool:
            return any(fnmatch.fnmatchcase(name, p) or name == p.rstrip("/") or
                       name.startswith(p.rstrip("/") + "/") for p in self.exclude)
        for directory, dirs, filenames in os.walk(self.root, followlinks=False):
            base = Path(directory)
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d != "__pycache__" and
                             not (base / d).is_symlink() and
                             not excluded((base / d).relative_to(self.root).as_posix()))
            for name in sorted(filenames):
                path = base / name
                relative = path.relative_to(self.root).as_posix()
                if not name.startswith(".") and path.suffix.lower() == ".md" and not excluded(relative):
                    # Symlinks are skipped during scans; explicit resolution still checks confinement.
                    if not path.is_symlink():
                        yield relative

    def _edge(self, document: Document, link: Link, snippets: bool) -> dict:
        result = {"source": document.path, "line": link.line, "column": link.column,
                  "end_column": link.end_column, "raw": link.raw, "target": None, "error": None,
                  "alias": None, "embedded": link.raw.startswith("![[")}
        try:
            _, _, alias, embedded = split_link(link.raw)
            result.update(alias=alias, embedded=embedded)
            result["target"] = self.resolve(link.raw, document.path).record()
        except WikiError as error:
            result["error"] = error.record()
        if snippets:
            try:
                location = document.paragraph(link.line)
            except WikiError:
                location = Location(document.path, "line", link.line, link.line)
            result["context"] = {**location.record(), "text": document.excerpt(location)}
        return result

    def outgoing(self, raw: str, source: str | None = None, snippets: bool = False) -> list[dict]:
        location = self.resolve(raw, source)
        document = self.document(location.path)
        return [self._edge(document, link, snippets) for link in document.links
                if location.line_start <= link.line <= location.line_end]

    def backlinks(self, raw: str, source: str | None = None, snippets: bool = False) -> list[dict]:
        target = self.resolve(raw, source)
        results = []
        for path in self.files():
            document = self.document(path)
            for link in document.links:
                try:
                    destination, _ = self.file(link.raw, path)
                except WikiError:
                    continue
                if destination != target.path:
                    continue
                edge = self._edge(document, link, snippets)
                # A file query includes links to its sections, even invalid sections.
                if target.kind in {"file", "asset"} or edge["target"] == target.record():
                    results.append(edge)
        return results

    def outline(self, raw: str) -> dict:
        location = self.resolve(raw)
        if location.kind != "file":
            raise WikiError("file_required", "outline 需要 Markdown 文件路径")
        document = self.document(location.path)
        return {"path": location.path,
                "headings": [{"heading": h.title, "level": h.level, "line_start": h.start,
                              "line_end": h.end} for h in document.headings],
                "blocks": [b.record() for group in document.blocks.values() for b in group]}

    def check(self, snippets: bool = False) -> dict:
        broken = []
        count = 0
        files = list(self.files())
        for path in files:
            for link in self.document(path).links:
                edge = self._edge(self.document(path), link, snippets)
                count += 1
                if edge["error"]:
                    broken.append(edge)
        return {"files": len(files), "links": count, "broken_count": len(broken), "broken": broken}
