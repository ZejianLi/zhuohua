"""Read-only source/content/link verification; updates only this batch's result JSON."""
from pathlib import Path
from collections import Counter
import hashlib,json,re,subprocess,sys
A=Path(__file__).resolve().parent
R=A.parents[2]
sys.path.insert(0,str(R/'创作工作台/工具资源'))
from wikilinks.core import Vault

def sha(x):return hashlib.sha256(x if isinstance(x,bytes) else x.encode()).hexdigest()
def git(*args):return subprocess.check_output(['git',*args],cwd=R).decode().strip()
def verify():
 l=json.loads((A/'逐块记录.json').read_text());base=json.loads((A/'基线登记.json').read_text());blocks=l['blocks']
 source=(R/l['source_file']).read_bytes();assert sha(source)==l['source_sha256']==base['source_sha256']
 assert source==(A/'原文'/Path(l['source_file']).name).read_bytes()
 lines=source.decode().splitlines(keepends=True);coverage=Counter();imports=[];texts={}
 def text(p):
  if p not in texts:texts[p]=(R/p).read_text()
  return texts[p]
 def hasheading(p,h):assert re.search(r'^#{1,6} '+re.escape(h)+r'$',text(p),re.M),(p,h)
 for b in blocks:
  raw=''.join(lines[b['start']-1:b['end']]);assert raw==b['text'];assert sha(raw)==b['sha256'];coverage.update(range(b['start'],b['end']+1))
  hasheading(b['target'],b['target_heading'])
  if b['action']=='split':assert ''.join(x['text'] for x in b['parts'])==raw
  for x in b.get('parts',[]) if b['action']=='split' else [b]:
   assert sha(x['text'])==x['sha256'],x['id']
   if x['action']=='verbatim':
    begin='<!-- migration:'+x['marker']+':begin -->\n';end='<!-- migration:'+x['marker']+':end -->'
    s=text(x['target']);assert s.count(begin)==s.count(end)==1,x['id'];payload=s.split(begin)[1].split(end)[0]
    head=x.get('table_header','');assert payload.startswith(head);payload=payload[len(head):]
    expected=x['text']+('' if x['text'].endswith('\n') else '\n');assert payload==expected,('payload',x['id'])
    hasheading(x['target'],x['target_heading']);imports.append(x)
   else:
    for e in x.get('evidence',[]):
     if e.get('whole_file'):continue
     assert e['text'] in text(e['file']),('evidence',x['id']);assert sha(e['text'])==e['sha256'];hasheading(e['file'],e['heading'])
 assert set(coverage)==set(range(1,len(lines)+1));assert set(coverage.values())=={1}
 seen=[]
 for p in {x['target'] for x in imports}:
  seen+=re.findall(r'<!-- migration:(CV1-\d+(?:-\d+)?):begin -->',text(p))
 assert Counter(seen)==Counter(x['marker'] for x in imports)
 for item in base['files']:
  frozen=(R/item['snapshot']).read_bytes();assert sha(frozen)==item['sha256'];assert (R/item['file']).read_bytes().startswith(frozen),('preexisting_edit_changed',item['file'])
 assert git('rev-parse','HEAD')==base['head'];idx=Path(git('rev-parse','--git-path','index'));idx=idx if idx.is_absolute() else R/idx;assert sha(idx.read_bytes())==base['index_sha256']
 v=Vault(R,exclude=('历史归档','history'));links=v.check();assert not links['broken'],links['broken']
 edges=v.outgoing(str((A/'迁移核对.md').relative_to(R)));assert not [e for e in edges if e['error']],[e for e in edges if e['error']]
 for p in {x['target'] for x in imports}:
  # Reference-style source links used by the copied payloads need definitions.
  s=text(p)
  for ref in set(re.findall(r'\[[^]\n]+\]\[([^]\n]+)\]',s)):
   defs=re.findall(r'^\['+re.escape(ref)+r'\]:\s+(\S+)',s,re.M);assert defs,('missing_reference',p,ref)
   for target in defs:
    if not target.startswith(('http:','https:')):assert (R/p).parent.joinpath(target.split('#')[0]).resolve().exists(),('reference_path',p,target)
 result=subprocess.run(['git','diff','--check'],cwd=R,text=True,capture_output=True);assert result.returncode==0,result.stdout+result.stderr
 for p in [A/'迁移核对.md',R/'创作工作台/待办与评审/临时讨论分类稿迁移索引.md']:
  assert all(line.rstrip()==line for line in p.read_text().splitlines()),p
 return dict(passed=True,head=base['head'],source_sha256=sha(source),source_lines=len(lines),each_source_line_covered_once=True,source_unchanged=True,
  source_block_counts=dict(Counter(b['action'] for b in blocks)),verbatim_blocks_and_fragments=len(imports),verbatim_target_files=len({x['target'] for x in imports}),
  duplicates_with_retained_evidence=sum(b['action']=='covered_duplicate' for b in blocks),snapshots_checked=len(base['files']),preexisting_content_preserved=True,
  git_head_unchanged=True,git_index_unchanged=True,git_diff_check='passed',active_wikilinks={k:v for k,v in links.items() if k!='broken'},report_links=len(edges),report_broken_links=0,status='已获用户检查确认；提交前验证通过')
if __name__=='__main__':
 result=verify();(A/'验证结果.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');print(json.dumps(result,ensure_ascii=False,indent=2))
