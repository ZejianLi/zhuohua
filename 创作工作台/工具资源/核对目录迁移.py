#!/usr/bin/env python3
"""只读核对目录迁移的来源、覆盖、目标原文、Git 状态与活动链接。"""

import argparse
import hashlib
import json
import re
import subprocess
import sys
import unicodedata
from pathlib import Path
from urllib.parse import unquote, urlsplit


DEFAULT_MANIFEST = "历史归档/迁移记录与快照/目录重组_bbc535d/迁移清单.json"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def plain_markdown(text, strip_inline=True):
    """遮去注释、围栏代码及行内代码，同时保留换行位置。"""
    blank = lambda match: re.sub(r"[^\n]", " ", match.group(0))
    text = re.sub(r"<!--[\s\S]*?-->", blank, text)
    lines = []
    fence = None
    for line in text.splitlines(keepends=True):
        opening = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if fence:
            closing = re.match(r"^ {0,3}(" + re.escape(fence[0]) + r"{" + str(fence[1]) + r",})\s*$", line)
            lines.append(re.sub(r"[^\n]", " ", line))
            if closing:
                fence = None
        elif opening:
            fence = (opening.group(1)[0], len(opening.group(1)))
            lines.append(re.sub(r"[^\n]", " ", line))
        else:
            lines.append(line)
    text = "".join(lines)
    return re.sub(r"(`+)(?!`)([\s\S]*?)(?<!`)\1(?!`)", blank, text) if strip_inline else text


def clean_heading(text):
    text = re.sub(r"\s+#+\s*$", "", text.strip())
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]*>", "", text)
    return text.replace("`", "").replace("**", "").replace("__", "").strip()


def heading_anchors(text):
    anchors = set()
    counts = {}
    lines = plain_markdown(text, strip_inline=False).splitlines()
    for index, line in enumerate(lines):
        match = re.match(r"^ {0,3}#{1,6}\s+(.+)$", line)
        heading = match.group(1) if match else None
        if heading is None and index and re.fullmatch(r" {0,3}(?:=+|-+)\s*", line):
            previous = lines[index - 1].strip()
            if previous and not previous.startswith(("|", "-", ">")):
                heading = previous
        if heading is not None:
            heading = clean_heading(heading)
            anchors.add(heading)
            slug = "".join(c for c in heading.lower() if c in "-_" or c.isspace() or unicodedata.category(c)[0] in "LN")
            slug = re.sub(r"\s", "-", slug)
            number = counts.get(slug, 0)
            counts[slug] = number + 1
            anchors.add(slug if not number else f"{slug}-{number}")
        for block in re.finditer(r"(?:^|\s)\^([A-Za-z0-9-]+)\s*$", line):
            anchors.add("^" + block.group(1))
    return anchors


def markdown_links(text):
    """返回 (原文行号, 目标, 是否为 Wikilink)，不请求远端 URL。"""
    text = plain_markdown(text)
    found = []
    for match in re.finditer(r"!?\[\[([^\]\n]+)\]\]", text):
        found.append((text.count("\n", 0, match.start()) + 1, match.group(1).split("|", 1)[0], True))
    text = re.sub(r"!?\[\[[^\]\n]+\]\]", lambda m: " " * len(m.group(0)), text)
    definitions = {}
    definition_pattern = r"^ {0,3}\[([^\]\n]+)\]:\s*(<[^>\n]*>|\S+)(?:[^\n]*)$"
    normalize = lambda value: " ".join(value.split()).casefold()
    for match in re.finditer(definition_pattern, text, re.MULTILINE):
        definitions[normalize(match.group(1))] = match.group(2).strip("<>")
        found.append((text.count("\n", 0, match.start()) + 1, match.group(2).strip("<>"), False))
    text = re.sub(definition_pattern, lambda m: " " * len(m.group(0)), text, flags=re.MULTILINE)
    pattern = r"!?\[([^\]\n]*)\](?:\(\s*(<[^>\n]*>|(?:\\.|[^\s()\\]|\([^()]*\))*)(?:\s+[\"'][^\n]*?[\"'])?\s*\)|\[([^\]\n]*)\])"
    for match in re.finditer(pattern, text):
        line = text.count("\n", 0, match.start()) + 1
        if match.group(2) is not None:
            target = match.group(2).strip("<>")
        else:
            label = normalize(match.group(3) or match.group(1))
            target = definitions.get(label)
            if target is None:
                found.append((line, "!UNDEFINED_REFERENCE:" + label, False))
                continue
        found.append((line, re.sub(r"\\([\\()\[\] ])", r"\1", target), False))
    remaining = re.sub(pattern, lambda m: " " * len(m.group(0)), text)
    for match in re.finditer(r"!?\[([^\]\n]+)\]", remaining):
        label = normalize(match.group(1))
        if label in definitions:
            found.append((remaining.count("\n", 0, match.start()) + 1, definitions[label], False))
    return found


class Audit:
    def __init__(self, root):
        self.root = root
        self.errors = []
        self.scope_count = 0
        self.block_count = 0
        self.link_count = 0
        self.asset_count = 0
        self.update_count = 0
        self.anchor_cache = {}
        self.revision_inputs = {}

    def check_support_revisions(self, manifest, active, snapshots):
        """逐批验证索引修订，保存前一批的中间版本用于历史核对。"""
        chains = {}
        allowed = set()
        for batch in manifest["batches"]:
            if not batch.get("support_ledger"):
                continue
            ledger = self.read_json(self.path(batch["support_ledger"]))
            self.require(ledger["batch"] == batch["id"], "索引修订批次编号不符")
            for update in ledger["updates"]:
                target = self.path(update["path"])
                snapshot = self.path(update["before_snapshot"])
                self.require(target != snapshot, f"索引修订覆盖了自身快照：{update['path']}")
                chains.setdefault(target, []).append(update)
                snapshots.add(snapshot)
                allowed.add(update["path"])
                if target.suffix.lower() == ".md":
                    active.add(target)
        for target, updates in chains.items():
            self.revision_inputs[target] = self.path(updates[0]["before_snapshot"])
            previous = None
            for update in updates:
                original = self.path(update["before_snapshot"]).read_bytes()
                self.require(sha256(original) == update["source_sha256"], f"索引修订快照哈希不符：{update['path']}")
                if previous is not None:
                    self.require(original == previous, f"索引修订版本链断裂：{update['path']}")
                previous = self.replay_asset_changes(original, update["changes"], update["path"])
                self.require(sha256(previous) == update["target_sha256"], f"索引修订目标哈希不符：{update['path']}")
            self.require(target.read_bytes() == previous, f"当前索引不是最新登记修订：{self.label(target)}")
        return allowed

    def require(self, condition, message):
        if not condition:
            self.errors.append(message)
        return condition

    def replay_user_revisions(self, block, migrated):
        """迁移后的用户设定修改独立登记，不伪装成迁移时的原文。"""
        revisions = block.get("post_migration_revisions", [])
        if not revisions:
            return migrated
        block_id = block["id"]
        self.require(sha256(migrated.encode("utf-8")) == block.get("migration_target_sha256"),
                     f"迁移时目标校验值不符：{block_id}")
        current = migrated
        for revision in revisions:
            self.require(revision.get("kind") == "user_edit" and bool(revision.get("authorization"))
                         and bool(revision.get("instruction")), f"缺少用户修订确认记录：{block_id}")
            self.require(sha256(current.encode("utf-8")) == revision["before_sha256"],
                         f"用户修订前校验值不符：{block_id}")
            before, after = revision["before"], revision["after"]
            if self.require(bool(before) and current.count(before) == 1,
                            f"用户修订原文不存在或不唯一：{block_id}"):
                current = current.replace(before, after, 1)
            self.require(sha256(current.encode("utf-8")) == revision["after_sha256"],
                         f"用户修订后校验值不符：{block_id}")
        return current

    def path(self, value):
        path = (self.root / value).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError(f"路径超出仓库：{value}")
        return path

    def label(self, path):
        return str(path.relative_to(self.root))

    def git(self, *arguments):
        return subprocess.run(["git", "-C", str(self.root), *arguments], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout

    def read_json(self, path):
        return json.loads(path.read_bytes().decode("utf-8"))

    def baseline_assets(self, baseline):
        """用基线树枚举完整资源集合，不以工作区或账本决定来源范围。"""
        objects = {}
        for record in self.git("ls-tree", "-r", "-z", "--full-tree", baseline, "--", "assets/").split(b"\0"):
            if not record:
                continue
            metadata, filename = record.split(b"\t", 1)
            mode, object_type, object_id = metadata.split()
            path = filename.decode("utf-8")
            if self.require(object_type == b"blob" and mode in (b"100644", b"100755"), f"资源基线存在非普通文件：{path}"):
                objects[path] = object_id.decode("ascii")
        return objects

    def asset_blobs(self, objects):
        """一个 cat-file 进程逐份读取；不把全部图片同时装进内存。"""
        command = ["git", "-C", str(self.root), "cat-file", "--batch"]
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
            try:
                for path, object_id in objects.items():
                    process.stdin.write(object_id.encode("ascii") + b"\n")
                    process.stdin.flush()
                    header = process.stdout.readline().strip().split()
                    if len(header) != 3 or header[0].decode("ascii") != object_id or header[1] != b"blob":
                        raise ValueError(f"无法读取资源基线对象：{path}")
                    size = int(header[2])
                    data = process.stdout.read(size)
                    if len(data) != size or process.stdout.read(1) != b"\n":
                        raise ValueError(f"资源基线对象读取不完整：{path}")
                    yield path, data
            finally:
                process.stdin.close()
                process.stdout.close()
            if process.wait() != 0:
                raise ValueError("git cat-file 未能完成资源基线读取")

    def replay_asset_changes(self, original, changes, label):
        if not changes:
            return original
        expected = original.decode("utf-8")
        for change in changes:
            self.require(change["kind"] in ("markdown_link", "json_path", "script_path", "annotation"), f"未允许的资源转换：{label}")
            before, after = change["before"], change["after"]
            count = change.get("count", -1)
            count_valid = isinstance(count, int) and not isinstance(count, bool) and (count == -1 or count > 0)
            self.require(count_valid, f"资源转换 count 无效：{label}")
            if self.require(isinstance(before, str) and bool(before) and before in expected, f"资源转换原文不存在或为空：{label}") and count_valid:
                expected = expected.replace(before, after, count)
        return expected.encode("utf-8")

    def check_assets(self, ledger_path, baseline, active, snapshots):
        ledger = self.read_json(ledger_path)
        self.require(ledger["baseline_commit"] == baseline, "资源账本与主清单基线不一致")
        objects = self.baseline_assets(baseline)
        entries = {}
        destinations = set()
        allowed = set()
        for entry in ledger["entries"]:
            source_name = entry["source"]
            target = self.path(entry["target"])
            self.require(source_name not in entries, f"资源来源重复：{source_name}")
            self.require(target not in destinations, f"资源目标重复：{entry['target']}")
            self.require(not target.is_relative_to(self.root / "assets"), f"资源目标仍在根 assets 下：{entry['target']}")
            entries[source_name] = entry
            destinations.add(target)
            allowed.add(source_name)
            if target.suffix.lower() == ".md":
                active.add(target)
        missing = set(objects) - set(entries)
        extra = set(entries) - set(objects)
        self.require(not missing and not extra, f"资源来源集合与 Git 基线不一致（漏 {len(missing)}，多 {len(extra)}）：" + "、".join(sorted(missing | extra)[:10]))
        for source_name, original in self.asset_blobs(objects):
            if source_name not in entries:
                continue
            self.asset_count += 1
            entry = entries[source_name]
            source = self.path(source_name)
            target = self.path(entry["target"])
            self.require(not source.exists() and not source.is_symlink(), f"已迁资源来源仍存在：{source_name}")
            self.require(sha256(original) == entry["source_sha256"] and len(original) == entry["source_bytes"], f"资源来源哈希／字节数不符：{source_name}")
            if not self.require(target.is_file(), f"资源目标不存在：{entry['target']}"):
                continue
            actual = target.read_bytes()
            self.require(sha256(actual) == entry["target_sha256"] and len(actual) == entry["target_bytes"], f"资源目标哈希／字节数不符：{entry['target']}")
            expected = self.replay_asset_changes(original, entry["changes"], source_name)
            self.require(actual == expected, f"资源目标不是登记转换后的来源：{source_name}")

        updated = set()
        for update in ledger["updates"]:
            self.update_count += 1
            target = self.path(update["path"])
            snapshot = self.path(update["before_snapshot"])
            self.require(target not in updated, f"资源补充修订重复：{update['path']}")
            self.require(target not in destinations, f"补充修订与资源目标重叠：{update['path']}")
            self.require(target != snapshot, f"补充修订不能覆盖其快照：{update['path']}")
            updated.add(target)
            snapshots.add(snapshot)
            allowed.add(update["path"])
            original = snapshot.read_bytes()
            actual = self.revision_inputs.get(target, target).read_bytes()
            self.require(sha256(original) == update["source_sha256"], f"资源补充修订快照哈希不符：{update['before_snapshot']}")
            self.require(sha256(actual) == update["target_sha256"], f"资源补充修订目标哈希不符：{update['path']}")
            expected = self.replay_asset_changes(original, update["changes"], update["path"])
            self.require(actual == expected, f"资源补充修订不是登记转换后的原文：{update['path']}")
            if target.suffix.lower() == ".md":
                active.add(target)
        for path in ledger_path.parent.rglob("*.md"):
            parts = path.relative_to(ledger_path.parent).parts[:-1]
            if path not in snapshots and not any("快照" in part or part.lower() in ("snapshot", "snapshots") for part in parts):
                active.add(path)
        return allowed

    def link_target(self, source, target, wiki):
        if target.startswith("!UNDEFINED_REFERENCE:"):
            return None, "", "未定义引用：" + target.split(":", 1)[1]
        parsed = urlsplit(target)
        if parsed.scheme or parsed.netloc:
            return None, "", None
        name = unquote(parsed.path)
        fragment = unquote(parsed.fragment)
        if not name:
            return source, fragment, None
        if wiki:
            choices = [self.root / name, source.parent / name]
            choices += [Path(str(candidate) + ".md") for candidate in choices]
        else:
            choices = [(self.root / name.lstrip("/")) if name.startswith("/") else source.parent / name]
            if name.startswith(str(self.root) + "/"):
                choices = [Path(name)]
        for candidate in choices:
            candidate = candidate.resolve()
            if candidate.is_relative_to(self.root) and candidate.exists():
                return candidate, fragment, None
        if wiki and "/" not in name:
            matches = []
            for filename in (name, name + ".md"):
                matches = [p for p in self.root.rglob(filename) if ".git" not in p.relative_to(self.root).parts]
                if matches:
                    break
            if len(matches) == 1:
                return matches[0], fragment, None
            if len(matches) > 1:
                return None, fragment, f"Wikilink 目标不唯一：{target}"
        return None, fragment, f"目标不存在：{target}"

    def links(self, path):
        if not self.require(path.is_file(), f"待检查 Markdown 不存在：{self.label(path)}"):
            return
        text = path.read_bytes().decode("utf-8")
        for line, raw, wiki in markdown_links(text):
            self.link_count += 1
            target, fragment, error = self.link_target(path, raw, wiki)
            context = f"{self.label(path)}:{line}"
            if error:
                self.errors.append(f"{context} {error}")
            elif target and fragment:
                if target.suffix.lower() != ".md":
                    self.errors.append(f"{context} 非 Markdown 目标的锚点未能验证：{raw}")
                    continue
                if target not in self.anchor_cache:
                    self.anchor_cache[target] = heading_anchors(target.read_bytes().decode("utf-8"))
                self.require(fragment in self.anchor_cache[target], f"{context} 标题或块锚点不存在：{raw}")

    def run(self, manifest_path):
        manifest = self.read_json(manifest_path)
        baseline = manifest["baseline_commit"]
        snapshots = set()
        source_entries = {}
        for entry in manifest["scope"]:
            self.scope_count += 1
            source = self.path(entry["path"])
            snapshot = self.path(entry["snapshot"])
            self.require(source not in source_entries, f"重复来源登记：{entry['path']}")
            source_entries[source] = entry
            snapshots.add(snapshot)
            original = self.git("show", f"{baseline}:{entry['path']}")
            frozen = snapshot.read_bytes()
            self.require(sha256(original) == entry["sha256"] and len(original) == entry["bytes"], f"基线哈希／字节数不符：{entry['path']}")
            self.require(frozen == original, f"快照不等于 Git 基线：{entry['snapshot']}")
            if entry.get("target"):
                target = self.path(entry["target"])
                self.require(target.is_file() and target.read_bytes() == frozen, f"迁入资源不等于冻结原件：{entry['target']}")
                self.require(not source.exists(), f"迁入资源仍残留旧文件：{entry['path']}")
            if entry["status"] == "未迁移":
                self.require(source.is_file() and source.read_bytes() == frozen, f"未迁移来源已改变：{entry['path']}")

        active = {self.path("首页.md"), self.path("AGENTS.md")}
        moved_sources = {move["source"] for move in manifest.get("allowed_staged_moves", [])}
        active.update(self.path(name) for name in manifest["allowed_tracked_changes"] if name.endswith(".md") and name not in moved_sources)
        revision_allowed = self.check_support_revisions(manifest, active, snapshots)
        registered_ids = set()
        for batch in manifest["batches"]:
            ledger_path = self.path(batch["ledger"])
            ledger = self.read_json(ledger_path)
            self.require(ledger["batch"] == batch["id"], f"批次编号不符：{batch['ledger']}")
            source = self.path(ledger["source"])
            snapshot = self.path(ledger["snapshot"])
            self.require(source in source_entries, f"批次来源未登记：{ledger['source']}")
            if source in source_entries:
                self.require(snapshot == self.path(source_entries[source]["snapshot"]), f"批次与清单快照不符：{ledger['source']}")
            original = snapshot.read_bytes()
            self.require(sha256(original) == ledger["source_sha256"], f"批次来源哈希不符：{ledger['source']}")
            lines = original.decode("utf-8").splitlines(keepends=True)
            self.require(len(lines) == ledger["source_line_count"], f"来源行数不符：{ledger['source']}")
            cursor = 1
            for block in ledger["blocks"]:
                self.block_count += 1
                block_id = block["id"]
                self.require(block_id not in registered_ids, f"重复块编号：{block_id}")
                registered_ids.add(block_id)
                start, end = block["source_start_line"], block["source_end_line"]
                self.require(start == cursor and start <= end <= len(lines), f"来源行覆盖不连续或越界：{block_id}（应从 {cursor} 行开始）")
                cursor = end + 1
                raw = "".join(lines[start - 1:end])
                self.require(sha256(raw.encode("utf-8")) == block["source_sha256"], f"来源块哈希不符：{block_id}")
                self.require(block["action"] == "原文迁移", f"本批不得去重或改写：{block_id}")
                expected = raw
                for change in block["transforms"]:
                    self.require(change["kind"] in ("link_target", "heading", "table_context"), f"未允许的转换：{block_id}")
                    if change["kind"] == "table_context":
                        hs, he = change["header_source_start_line"], change["header_source_end_line"]
                        header = "".join(lines[hs - 1:he])
                        self.require(1 <= hs <= he < start and he - hs == 1, f"表头来源行段不符：{block_id}")
                        self.require(all(line.startswith("|") for line in lines[hs - 1:he]), f"表头不是原表两行：{block_id}")
                        self.require(change["before"] == raw and change["after"] == header + raw, f"表格上下文改写了原行：{block_id}")
                    before, after = change["before"], change["after"]
                    if self.require(bool(before) and before in expected, f"转换原文不存在或为空：{block_id}"):
                        expected = expected.replace(before, after)
                expected = self.replay_user_revisions(block, expected)
                target = self.path(block["target"])
                active.add(target)
                target_text = target.read_bytes().decode("utf-8")
                begin = f"<!-- migration:{block_id}:begin -->\n"
                finish = f"<!-- migration:{block_id}:end -->"
                if self.require(target_text.count(begin) == 1 and target_text.count(finish) == 1, f"目标标记缺失或重复：{block_id}"):
                    payload_start = target_text.index(begin) + len(begin)
                    payload_end = target_text.index(finish)
                    actual = target_text[payload_start:payload_end]
                    self.require(payload_end >= payload_start and actual == expected, f"目标块不是登记转换后的原文：{block_id}")
                    self.require(sha256(actual.encode("utf-8")) == block["target_sha256"], f"目标块哈希不符：{block_id}")
                heading = block["target_heading"].lstrip("# ")
                self.require(heading in heading_anchors(target_text), f"目标标题不存在：{block_id} → {heading}")
            self.require(cursor == len(lines) + 1, f"来源末尾存在未覆盖行：{ledger['source']}")
            for path in ledger_path.parent.rglob("*.md"):
                relative_parts = path.relative_to(ledger_path.parent).parts[:-1]
                if path not in snapshots and not any("快照" in part or part.lower() in ("snapshot", "snapshots") for part in relative_parts):
                    active.add(path)
            active.add(source)

        allowed = set(manifest["allowed_tracked_changes"])
        allowed.update(revision_allowed)
        if manifest.get("asset_ledger"):
            allowed.update(self.check_assets(self.path(manifest["asset_ledger"]), baseline, active, snapshots))
        changed = {name.decode("utf-8") for name in self.git("diff", "--name-only", "-z", manifest.get("worktree_baseline_commit", "HEAD")).split(b"\0") if name}
        self.require(changed <= allowed, "存在未允许的已跟踪改动：" + "、".join(sorted(changed - allowed)))
        staged = {name.decode("utf-8") for name in self.git("diff", "--cached", "--no-renames", "--name-only", "-z").split(b"\0") if name}
        authorized_moves = manifest.get("allowed_staged_moves", [])
        authorized_paths = {move[key] for move in authorized_moves for key in ("source", "target")}
        self.require(staged == authorized_paths, "暂存区与用户明确授权的移动不一致")
        for move in authorized_moves:
            staged_bytes = self.git("show", ":" + move["target"])
            if move.get("baseline_commit"):
                self.require(move["baseline_commit"] == manifest["worktree_baseline_commit"], "移动登记基线不一致：" + move["source"])
                original_bytes = self.git("show", move["baseline_commit"] + ":" + move["source"])
                self.require(staged_bytes == original_bytes and sha256(staged_bytes) == move["sha256"], "暂存重命名不等于原索引基线：" + move["target"])
                self.require(move["target"] in revision_allowed, "移动后正文未登记修订链：" + move["target"])
            else:
                entries = [entry for entry in manifest["scope"] if entry["path"] == move["source"] and entry.get("target") == move["target"]]
                self.require(len(entries) == 1 and entries[0]["sha256"] == move["sha256"], "暂存移动未对应冻结来源：" + move["source"])
                self.require(sha256(staged_bytes) == move["sha256"] and staged_bytes == self.path(move["target"]).read_bytes(), "暂存移动内容不等于原件：" + move["target"])
            self.require(not self.git("ls-files", "--", move["source"]), "移动旧路径仍在索引中：" + move["source"])
            self.require(not self.path(move["source"]).exists(), "移动旧路径仍在工作区中：" + move["source"])
        for path in sorted(active - snapshots):
            self.links(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", default=DEFAULT_MANIFEST, help="仓库相对或绝对迁移清单路径")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    audit = Audit(root)
    try:
        audit.run(audit.path(args.manifest))
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        audit.errors.append(f"无法完成核对：{error}")
    if audit.errors:
        print(f"核对失败：{len(audit.errors)} 项问题。")
        for error in audit.errors[:20]:
            print("- " + error)
        if len(audit.errors) > 20:
            print(f"- 另有 {len(audit.errors) - 20} 项未显示。")
        return 1
    resources = f"、{audit.asset_count} 份资源、{audit.update_count} 份补充修订" if audit.asset_count or audit.update_count else ""
    print(f"核对通过：{audit.scope_count} 份来源、{audit.block_count} 个迁移块{resources}、{audit.link_count} 个活动链接；快照、逐字覆盖、改动范围及暂存区均符合授权记录。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
