"""Behavior tests for root resolution, exact excerpts, and graph provenance."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from wikilinks import Vault, WikiError
from wikilinks.core import Document

ENTRY = Path(__file__).resolve().parents[2] / 'wikilink_cli.py'


class QueryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.write('首页.md', '# 首页\n\n[[人物/甲#经历|甲的经历]]、[[人物/甲#^past]]\n\n![[图像/像.png|200]]\n')
        self.write('人物/甲.md', '# 甲\n\n## 经历\n\n她在此长大。\n后来离开。 ^past\n\n### 少年\n\n少年片段。\n\n## 态度\n\n[[首页]] [[#经历]]\n')
        self.write('人物/首页.md', '# 错误的同目录页面\n')
        self.write('图像/像.png', 'image placeholder')
        self.vault = Vault(self.root)

    def write(self, path, text):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode('utf-8'))

    def error(self, code, function, *args):
        with self.assertRaises(WikiError) as ctx:
            function(*args)
        self.assertEqual(ctx.exception.code, code)

    def test_root_only_and_no_basename_fallback(self):
        links = self.vault.outgoing('人物/甲')
        self.assertEqual(links[0]['target']['path'], '首页.md')
        self.error('missing_file', self.vault.resolve, '甲', '人物/首页.md')
        self.error('invalid_path', self.vault.resolve, '../首页')
        self.assertEqual(self.vault.resolve('./首页').path, '首页.md')

    def test_file_extension_alias_embed_and_dotted_basename(self):
        self.assertEqual(self.vault.resolve('[[人物/甲.md|谁]]').path, '人物/甲.md')
        self.assertEqual(self.vault.resolve('![[图像/像.png|200]]').kind, 'asset')
        self.write('样章_v3.0.md', '# 章\n')
        self.assertEqual(self.vault.resolve('样章_v3.0').path, '样章_v3.0.md')
        self.write('样章_v3.0', 'conflict')
        self.error('ambiguous_file', self.vault.resolve, '样章_v3.0')

    def test_heading_subtree_and_nested_path(self):
        value = self.vault.read('人物/甲#经历')
        self.assertEqual(value['line_start'], 3)
        self.assertEqual(value['line_end'], 11)
        self.assertIn('### 少年', value['text'])
        self.assertNotIn('## 态度', value['text'])
        self.assertEqual(self.vault.read('人物/甲#经历#少年')['text'], '### 少年\n\n少年片段。\n\n')
        self.error('missing_fragment', self.vault.resolve, '人物/甲#态度#少年')

    def test_same_file_anchors_require_source(self):
        self.error('source_required', self.vault.resolve, '[[#经历]]')
        self.assertEqual(self.vault.resolve('[[#经历]]', '人物/甲').line_start, 3)
        self.assertEqual(self.vault.resolve('[[#^past]]', '人物/甲').line_start, 5)

    def test_blocks_and_unmarked_paragraph(self):
        value = self.vault.read('人物/甲#^past')
        self.assertEqual(value['text'], '她在此长大。\n后来离开。 ^past\n')
        paragraph = self.vault.read('人物/甲', line=10)
        self.assertEqual(paragraph['text'], '少年片段。\n')
        self.error('invalid_line', self.vault.read, '人物/甲', None, 500)
        self.error('conflicting_selector', self.vault.read, '人物/甲#经历', None, 5)

    def test_reverse_file_and_fragment_are_different(self):
        file_edges = self.vault.backlinks('人物/甲')
        self.assertEqual(len(file_edges), 3)  # two inbound, one self-reference
        exact_edges = self.vault.backlinks('人物/甲#经历')
        self.assertEqual(len(exact_edges), 2)
        self.assertEqual(len(self.vault.backlinks('人物/甲#^past')), 1)
        self.assertEqual(self.vault.backlinks('图像/像.png')[0]['source'], '首页.md')

    def test_outgoing_fragment_and_exact_source_columns(self):
        self.assertEqual(self.vault.outgoing('人物/甲#经历'), [])
        edges = self.vault.outgoing('首页', snippets=True)
        self.assertEqual(len(edges), 3)
        original = (self.root / '首页.md').read_text().splitlines()
        for edge in edges:
            self.assertEqual(original[edge['line'] - 1][edge['column'] - 1:edge['end_column'] - 1], edge['raw'])
            self.assertIn(edge['raw'], edge['context']['text'])
        self.assertTrue(edges[-1]['embedded'])

    def test_invalid_fragments_are_reported_not_dropped(self):
        self.write('失效.md', '[[人物/甲#不存在]] [[不存在]]\n')
        broken = self.vault.check()['broken']
        self.assertEqual({e['error']['code'] for e in broken}, {'missing_fragment', 'missing_file'})
        incoming = self.vault.backlinks('人物/甲')
        self.assertEqual(next(e for e in incoming if e['source'] == '失效.md')['error']['code'], 'missing_fragment')

    def test_duplicate_titles_and_ids_fail_loudly(self):
        self.write('重复.md', '# A\n\n## 状态\n\n甲 ^a\n\n# B\n\n## 状态\n\n乙 ^a\n')
        self.error('ambiguous_fragment', self.vault.resolve, '重复#状态')
        self.error('ambiguous_fragment', self.vault.resolve, '重复#^a')
        self.assertIn('乙', self.vault.read('重复#B#状态')['text'])

    def test_structured_blocks_standalone_and_inline_ids(self):
        self.write('块.md', '- 一\n- 二\n\n^list\n\n> 引文\n> 续句\n\n^quote\n\n| A | B |\n| --- | --- |\n| C | D |\n\n^table\n\n- 第一项 ^item\n- 第二项\n')
        self.assertTrue(self.vault.read('块#^list')['text'].startswith('- 一\n- 二\n'))
        self.assertIn('> 续句', self.vault.read('块#^quote')['text'])
        self.assertIn('| A | B |', self.vault.read('块#^table')['text'])
        self.assertEqual(self.vault.read('块#^item')['text'], '- 第一项 ^item\n')

    def test_ignore_code_comments_frontmatter_and_escape(self):
        text = ('---\nlinks: "[[隐藏]]"\n---\n\n'
                '```md\n[[隐藏]]\n## 假标题\n```\n\n'
                '    [[隐藏]]\n\n'
                '`[[隐藏]]` ``含 ` 与 [[隐藏]]`` [[首页]]\n\n'
                '<!-- [[隐藏]]\n## 假标题\n-->\n\n'
                '%% [[隐藏]]\n## 假标题\n%%\n\n'
                r'\[[隐藏]] [[首页]]' + '\n')
        self.write('过滤.md', text)
        links = self.vault.outgoing('过滤')
        self.assertEqual([e['raw'] for e in links], ['[[首页]]', '[[首页]]'])
        self.assertEqual(self.vault.outline('过滤')['headings'], [])

    def test_setext_and_formatted_heading(self):
        self.write('标题.md', '一级\n====\n\n## **粗体**与`代码`\n\n原文\n')
        self.assertEqual(self.vault.resolve('标题#一级').line_start, 1)
        self.assertEqual(self.vault.resolve('标题#粗体与代码').line_start, 4)

    def test_unmatched_backticks_do_not_hide_other_paragraphs(self):
        self.write('反引号.md', '`未闭合\n\n[[首页]]\n\n另一个 `\n')
        self.assertEqual(len(self.vault.outgoing('反引号')), 1)

    def test_comment_and_code_delimiters_do_not_interfere(self):
        for text in ['%%\n```\n%%\n\n[[首页]]\n',
                     '```\n%%\n```\n\n[[首页]]\n',
                     '`%%` [[首页]] `<!--`\n']:
            with self.subTest(text=text):
                self.assertEqual([x.raw for x in Document('例.md', text).links], ['[[首页]]'])

    def test_repeated_heading_can_be_disambiguated_by_nested_path(self):
        self.write('嵌套.md', '# 名称\n\n## 名称\n\n正文\n')
        self.error('ambiguous_fragment', self.vault.resolve, '嵌套#名称')
        self.assertEqual(self.vault.resolve('嵌套#名称#名称').line_start, 3)

    def test_empty_link_is_a_diagnostic_not_a_crash(self):
        self.write('空目标.md', '[[ |别名]]\n')
        self.assertEqual(self.vault.check()['broken'][0]['error']['code'], 'invalid_link')

    def test_table_alias_and_repeated_occurrences(self):
        self.write('表.md', '| 链接 |\n| --- |\n| [[人物/甲\\|甲]] |\n\n[[首页]] [[首页]]\n')
        edges = self.vault.outgoing('表')
        self.assertEqual(len(edges), 3)
        self.assertEqual(edges[0]['alias'], '甲')
        self.assertEqual(edges[0]['target']['path'], '人物/甲.md')
        self.assertNotEqual(edges[1]['column'], edges[2]['column'])

    def test_exclusions_apply_to_scan_not_explicit_resolution(self):
        self.write('历史归档/旧.md', '[[人物/甲]]\n')
        self.write('.venv/误入.md', '[[人物/甲]]\n')
        vault = Vault(self.root, ('历史归档',))
        self.assertNotIn('历史归档/旧.md', list(vault.files()))
        self.assertNotIn('.venv/误入.md', list(vault.files()))
        self.assertEqual(vault.resolve('历史归档/旧').path, '历史归档/旧.md')
        self.assertFalse(any(e['source'].startswith('历史归档/') for e in vault.backlinks('人物/甲')))

    def test_no_symlink_escape(self):
        with tempfile.TemporaryDirectory() as outside:
            file = Path(outside) / '外部.md'
            file.write_text('secret')
            (self.root / '外链.md').symlink_to(file)
            self.error('outside_root', self.vault.resolve, '外链')
            self.assertNotIn('外链.md', list(self.vault.files()))

    def test_cli_default_root_json_and_exit_codes(self):
        def run(*args):
            return subprocess.run([sys.executable, str(ENTRY), *args], cwd=self.root,
                                  text=True, capture_output=True)
        ok = run('resolve', '人物/甲#经历', '--json')
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(json.loads(ok.stdout)['result']['line_start'], 3)
        wrong = run('--json', 'resolve', '甲')
        self.assertEqual(wrong.returncode, 2)
        self.assertEqual(json.loads(wrong.stdout)['error']['code'], 'missing_file')
        self.write('坏.md', '[[失效]]\n')
        check = run('check', '--json')
        self.assertEqual(check.returncode, 1)
        self.assertEqual(json.loads(check.stdout)['result']['broken_count'], 1)
        excludes = run('--exclude', '坏.md', 'check', '--exclude', '人物', '--json')
        self.assertEqual(excludes.returncode, 0, excludes.stdout)
        self.assertEqual(json.loads(excludes.stdout)['result']['files'], 1)

    def test_crlf_excerpts_preserved_and_empty_file(self):
        self.write('换行.md', '# 标题\r\n\r\n内容。 ^id\r\n')
        self.assertEqual(self.vault.read('换行#^id')['text'], '内容。 ^id\r\n')
        self.write('空.md', '')
        self.assertEqual(self.vault.read('空')['text'], '')
        self.assertEqual(self.vault.outgoing('空'), [])


if __name__ == '__main__':
    unittest.main()
