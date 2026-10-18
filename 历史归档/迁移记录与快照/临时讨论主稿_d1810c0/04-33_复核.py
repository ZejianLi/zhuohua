"""复核本批来源、原文、去重位置、跳过边界、导航及 Git 基线；不暂存或提交。"""
from pathlib import Path
from collections import Counter
import hashlib
import json
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[3]
ARCHIVE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / '创作工作台/工具资源'))
from wikilinks.core import Vault


def digest(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT).decode().strip()


def verify():
    ledger = json.loads((ARCHIVE / '04-33_逐块记录.json').read_text())
    baseline = json.loads((ARCHIVE / '04-33_基线登记.json').read_text())
    blocks = ledger['blocks']
    source = (ROOT / ledger['source_file']).read_bytes()
    assert digest(source) == ledger['source_sha256'] == baseline['source_sha256']
    assert source == (ARCHIVE / '原文' / Path(ledger['source_file']).name).read_bytes()
    lines = source.decode().splitlines(keepends=True)
    coverage = Counter()
    counts = Counter(b['action'] for b in blocks)
    added_files = sorted({b['target'] for b in blocks if b['action'] == 'verbatim'})
    target_texts = {p: (ROOT / p).read_text() for p in added_files}
    migrated = set()
    for b in blocks:
        raw = ''.join(lines[b['start'] - 1:b['end']])
        assert digest(raw) == b['sha256'], ('source_hash', b['id'])
        coverage.update(range(b['start'], b['end'] + 1))
        target = ROOT / b['target']
        assert target.is_file(), ('target_missing', b['id'])
        text = target.read_text()
        assert re.search(r'^#{1,6} ' + re.escape(b['target_heading']) + r'$', text, re.M), ('heading', b['id'])
        if b['action'] == 'verbatim':
            container = b['container_id']
            begin = '<!-- migration:' + container + ':begin -->\n'
            end = '<!-- migration:' + container + ':end -->'
            assert text.count(begin) == 1 and text.count(end) == 1, ('marker_count', b['id'])
            payload = text.split(begin, 1)[1].split(end, 1)[0]
            if b['kind'] == 'table_row':
                payload_lines = payload.splitlines(keepends=True)
                assert digest(''.join(payload_lines[:2])) == b['table_header_sha256']
                payload = payload_lines[b['target_payload_line'] - 1]
            assert raw == payload, ('verbatim', b['id'])
            migrated.add(b['id'])
        elif b['action'] in ('strict_duplicate', 'adopted_skip'):
            retained = b['retained_text']
            assert retained in text, ('retained_missing', b['id'])
            assert digest(retained) == b['retained_sha256']
            if b.get('comparison') == 'markdown_emphasis_only':
                normalize = lambda t: t.strip().removeprefix('- ').replace('**', '')
                assert normalize(raw) == normalize(retained)
            else:
                assert raw == retained, ('duplicate_not_exact', b['id'])
        elif b['action'] in ('obsolete_skip', 'review_hold'):
            for p, content in target_texts.items():
                assert '<!-- migration:' + b['id'] + ':begin -->' not in content, ('excluded_was_imported', b['id'], p)
        elif b['action'] == 'user_resolved':
            assert b['id'] in ledger['review_decision']['resolved_blocks']
            assert b['initial_review']['action'] == 'review_hold'
            for location in b['resolution']['locations']:
                current = (ROOT / location['file']).read_text()
                assert digest(location['text']) == location['sha256'], ('resolution_hash', b['id'])
                heading = re.search(r'^## ' + re.escape(location['heading']) + r'$', current, re.M)
                assert heading, ('resolution_heading', b['id'])
                section = re.split(r'^#{1,2} ', current[heading.end():], maxsplit=1, flags=re.M)[0]
                assert location['text'] in section, ('resolution_text', b['id'])
        elif b['action'] != 'structure':
            raise AssertionError(('unknown_action', b['id'], b['action']))
    if 'review_decision' in ledger:
        assert counts['review_hold'] == ledger['review_decision']['remaining_review_hold']
        assert counts['user_resolved'] == len(ledger['review_decision']['resolved_blocks'])
        for change in ledger['review_decision']['linked_replacements']:
            current = (ROOT / change['file']).read_text()
            assert change['old'] not in current, ('superseded_text', change['file'])
            assert change['new'] in current, ('confirmed_text', change['file'])
    assert set(coverage) == set(range(114, 2082))
    assert set(coverage.values()) == {1}, '源行有遗漏或重复登记'
    # Snapshot hashes and pre-existing pending edits remain intact.
    prefix_preserved = []
    for item in baseline['files']:
        frozen = (ROOT / item['snapshot']).read_bytes()
        assert digest(frozen) == item['sha256'], ('snapshot', item['file'])
        # User-approved review labels may advance after the original delivery.
        # Frozen bytes remain immutable; only these recorded text replacements
        # are allowed when comparing the current file with that baseline.
        for change in ledger.get('commit_review', {}).get('status_replacements', {}).get(item['file'], []):
            frozen = frozen.replace(change['old'].encode(), change['new'].encode())
        if item['file'] in baseline['content_append_targets'] or item['file'] == 'note.md':
            assert (ROOT / item['file']).read_bytes().startswith(frozen), ('prefix_changed', item['file'])
            prefix_preserved.append(item['file'])
        elif item['file'] not in baseline['auxiliary_files']:
            assert (ROOT / item['file']).read_bytes() == frozen, ('prior_work_changed', item['file'])
    assert git('rev-parse', 'HEAD') == baseline['head'], 'HEAD changed'
    index_path = Path(git('rev-parse', '--git-path', 'index'))
    if not index_path.is_absolute():
        index_path = ROOT / index_path
    assert digest(index_path.read_bytes()) == baseline['index_sha256'], 'Git index changed'
    # Detect accidental extra or missing migration payloads in this batch.
    seen = set()
    for content in target_texts.values():
        for marker in re.findall(r'<!-- migration:(T\d{2}-\d+):begin -->', content):
            if 4 <= int(marker[1:3]) <= 33:
                seen.add(marker)
    expected_plain = {b['id'] for b in blocks if b['action'] == 'verbatim' and b['kind'] != 'table_row'}
    assert seen == expected_plain, ('unregistered_payloads', sorted(seen ^ expected_plain))
    # Existing CLI resolves all links from repository root, including heading anchors.
    vault = Vault(ROOT, exclude=('历史归档', 'history'))
    active_links = vault.check()
    assert not active_links['broken'], ('active_links', active_links['broken'])
    report_paths = sorted((ARCHIVE / '04-33_逐节核对').glob('*.md')) + [ARCHIVE / '04-33_迁移核对.md', ARCHIVE / 'README.md']
    report_edges = []
    for p in report_paths:
        report_edges.extend(vault.outgoing(str(p.relative_to(ROOT))))
    broken = [x for x in report_edges if x['error']]
    assert not broken, ('report_links', broken)
    # JSON/report links are normal Markdown links; check them separately from Wikilinks.
    for p in report_paths:
        for target in re.findall(r'\]\(([^)]+)\)', p.read_text()):
            if not re.match(r'^https?://', target):
                assert (p.parent / target).exists(), ('markdown_link', str(p), target)
    result = subprocess.run(['git', 'diff', '--check'], cwd=ROOT, text=True, capture_output=True)
    assert result.returncode == 0, result.stdout + result.stderr
    # git diff --check does not inspect untracked reports; check their whitespace too.
    for p in report_paths + [ROOT / '创作工作台/待办与评审/临时讨论主稿迁移索引.md']:
        for n, line in enumerate(p.read_text().splitlines(), 1):
            assert line.rstrip() == line, ('trailing_whitespace', str(p), n)
    return dict(
        passed=True, source_sha256=ledger['source_sha256'], source_line_count=len(coverage),
        source_line_coverage='114—2081，每行恰好登记一次', counts=dict(counts),
        body_blocks=sum(v for k, v in counts.items() if k != 'structure'),
        verbatim_files=len(added_files), prior_pending_content_preserved=True,
        snapshot_hashes_checked=len(baseline['files']), unchanged_git_head=baseline['head'],
        git_index_unchanged=True, git_diff_check='passed',
        active_wikilinks={k: v for k, v in active_links.items() if k != 'broken'},
        report_wikilinks=dict(links=len(report_edges), broken_count=0),
        obsolete_not_imported=counts['obsolete_skip'], held_not_imported=counts['review_hold'],
        user_resolved=counts['user_resolved'],
        review_status=('迁移已获检查确认；此验证于提交前执行' if ledger.get('commit_review') else '待用户检查；尚未提交'),
    )


if __name__ == '__main__':
    # Reserve the result path so its Markdown link can be checked on the first run.
    result_path = ARCHIVE / '04-33_验证结果.json'
    if not result_path.exists():
        result_path.write_text('{"passed": false, "status": "checking"}\n')
    result = verify()
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))
