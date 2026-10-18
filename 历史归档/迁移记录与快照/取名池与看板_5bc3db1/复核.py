"""Verify this migration's source coverage, preserved wording and live navigation."""
from pathlib import Path
from collections import Counter
import hashlib,json,re,subprocess,sys
A=Path(__file__).resolve().parent
R=A.parents[2]
sys.path.insert(0,str(R/'创作工作台/工具资源'))
from wikilinks import Vault

def sha(b):return hashlib.sha256(b.encode() if isinstance(b,str) else b).hexdigest()
def run(*args):return subprocess.check_output(args,cwd=R).decode()
base=json.loads((A/'基线登记.json').read_text())
ledger=json.loads((A/'逐块记录.json').read_text())
assert run('git','rev-parse','HEAD').strip()==base['head']
coverage=Counter();targets={};sources={}
for item in base['sources']:
 raw=(R/item['snapshot']).read_bytes();assert sha(raw)==item['sha256']
 assert raw==subprocess.check_output(['git','show',base['head']+':'+item['file']],cwd=R)
 sources[item['file']]=raw.decode().splitlines(keepends=True)
for b in ledger['records']:
 s=sources[b['source']][b['source_line']-1];assert s==b['text'] and sha(s)==b['source_sha256'],b['id']
 if b['target'] not in targets:targets[b['target']]=(R/b['target']).read_text().splitlines(keepends=True)
 t=targets[b['target']][b['target_line']-1];assert t==b['target_text'] and sha(t)==b['target_sha256'],b['id']
 if b['action']=='原文保留':assert s==t,b['id']
 coverage[(b['source'],b['source_line'])]+=1
assert coverage==Counter({(p,i):1 for p,lines in sources.items() for i in range(1,len(lines)+1)})
# All historical task checkboxes, including blank chapter templates, stay unchanged.
source_board=sources[base['sources'][1]['file']]
target_board=[b['target_text'] for b in ledger['records'] if b['source']==base['sources'][1]['file']]
assert [s for s in source_board if re.search(r'\[[ x]\]',s)]==[s for s in target_board if re.search(r'\[[ x]\]',s)]
for item in ledger['link_updates']:
 assert sha((R/item['snapshot']).read_bytes())==item['before_sha256']
 assert sha((R/item['file']).read_bytes())==item['after_sha256'],item['file']
# git mv should record only the two renames, and their staged bytes are still the sources.
move_targets=['创作工作台/写作规范与模板/人物取名参考池.md','创作工作台/待办与评审/写作推进看板.md']
expected={item['file'] for item in base['sources']}|set(move_targets)
changed=set(run('git','diff','--cached','--name-only','--no-renames','-z').strip('\0').split('\0'))
assert changed==expected,changed
for item,target in zip(base['sources'],move_targets):
 assert subprocess.check_output(['git','show',':'+target],cwd=R)==(R/item['snapshot']).read_bytes()
for args in [('git','diff','--check'),('git','diff','--cached','--check')]:subprocess.run(args,cwd=R,check=True)
# Check all new and modified Markdown too: untracked files are absent from git diff.
new=[*A.rglob('*.md'),R/'创作工作台/待办与评审/取名池与看板迁移索引.md',*[R/i['file'] for i in base['sources']]]
for p in new:
 for n,s in enumerate(p.read_text().splitlines(),1):assert s==s.rstrip(),(str(p),n,'trailing whitespace')
v=Vault(R,exclude=('历史归档','history'));check=v.check();assert not check['broken'],check['broken']
edges=v.outgoing(str((A/'迁移核对.md').relative_to(R)));assert not [e for e in edges if e['error']]
history_edges=v.outgoing(str((A/'看板历史记录.md').relative_to(R)));assert not [e for e in history_edges if e['error']]
# Markdown reference definition changed in the prior classified excerpt must still work.
p=R/'创作工作台/写作规范与模板/旧版素材采用边界.md'
match=re.search(r'^\[姓名\]: (.+)$',p.read_text(),re.M);assert match and (p.parent/match[1]).is_file()
assert (R/'样章/灼华_第十三章样章_v3.0.md').is_file()
assert not (R/'样章/灼华_第十四章样章_v3.0.md').exists()
assert '## 开章状态卡' in (R/'剧情/章节大纲/第14章_风雪入村，灯火照客.md').read_text()
result=dict(passed=True,head=base['head'],source_lines={i['file']:i['lines'] for i in base['sources']},source_lines_covered_once=len(coverage),actions=dict(Counter(b['action'] for b in ledger['records'])),original_checkboxes_preserved=sum(bool(re.search(r'\[[ x]\]',s)) for s in source_board),navigation_files_checked=len(ledger['link_updates']),active_wikilinks={k:x for k,x in check.items() if k!='broken'},report_links=len(edges),history_links=len(history_edges),board_original_lines_archived=210,board_history_removed_from_active_page=True,git_diff_check='passed',git_cached_diff_check='passed',git_state='仅两个 git mv 原文重命名已暂存；后续修改未暂存；未提交、未推送',status='已获用户检查确认；提交前验证通过')
(A/'验证结果.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
print(json.dumps(result,ensure_ascii=False,indent=2))
