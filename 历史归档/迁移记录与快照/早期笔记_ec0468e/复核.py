"""Verify note separation and the first two-line migration batch without Git mutations."""
from pathlib import Path
import hashlib,json,subprocess,sys,re,difflib
A=Path(__file__).resolve().parent;R=A.parents[2]
sys.path.insert(0,str(R/'创作工作台/工具资源'))
from wikilinks import Vault
sha=lambda x:hashlib.sha256(x.encode() if isinstance(x,str) else x).hexdigest()
base=json.loads((A/'基线登记.json').read_text());ledger=json.loads((A/'01_逐块记录.json').read_text());split=ledger['split']
raw=(A/'原文/note.md').read_text();lines=raw.splitlines(keepends=True)
assert sha(raw)==base['source_sha256']
assert raw==subprocess.check_output(['git','show',base['head']+':note.md'],cwd=R).decode()
old=(A/'原文/note_2026-10-13.md').read_bytes();assert sha(old)==base['date_evidence']['sha256']
ops=[x for x in difflib.SequenceMatcher(None,old.decode().splitlines(),lines[:554] and ''.join(lines[:554]).splitlines()).get_opcodes() if x[0]!='equal']
assert ops==[('delete',95,98,95,95),('insert',555,555,552,554)],ops
assert sha(''.join(lines[:554]))==base['early_sha256'];assert sha(''.join(lines[554:]))==base['recent_sha256']
early=(R/split['early_file']).read_text().splitlines(keepends=True);note=(R/'note.md').read_text().splitlines(keepends=True)
remaining=''.join(early[split['remaining_start_line']-1:]);recent=''.join(note[split['recent_start_line']-1:split['recent_end_line']])
assert remaining==''.join(lines[2:554]);assert recent==''.join(lines[554:])
restored=[]
for b in ledger['blocks']:
 assert sha(b['text'])==b['source_sha256']
 s=(R/b['target']).read_text();start='<!-- migration:'+b['id']+':begin -->\n';end='<!-- migration:'+b['id']+':end -->'
 assert s.count(start)==s.count(end)==1,b['id']
 payload=s.split(start)[1].split(end)[0]
 assert payload==b['text']+('' if b['text'].endswith('\n') else '\n'),b['id']
 assert b['text']==lines[b['source_line']-1][b['start_column']-1:b['end_column']],b['id']
 assert '## '+b['heading']+'\n' in s
 restored.append(b['text'])
assert ''.join(restored)==''.join(lines[:2])
assert ''.join(restored)+remaining+recent==raw
for item in base['files']:
 before=(R/item['snapshot']).read_bytes();assert sha(before)==item['sha256']
 if item['file'].startswith(('设定/','剧情/')):assert (R/item['file']).read_bytes().startswith(before)
# Previously valid note anchors remain present after separation.
original_heads=[s.rstrip() for s in lines[554:] if re.match(r'^#{1,6} ',s)]
assert all(h in (R/'note.md').read_text().splitlines() for h in original_heads)
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=R).decode().strip()==base['head']
idx=Path(subprocess.check_output(['git','rev-parse','--git-path','index'],cwd=R).decode().strip());idx=idx if idx.is_absolute() else R/idx
assert sha(idx.read_bytes())==base['index_sha256']
assert not subprocess.check_output(['git','diff','--cached','--name-only'],cwd=R)
subprocess.run(['git','diff','--check'],cwd=R,check=True)
v=Vault(R,exclude=('历史归档','history'));links=v.check();assert not links['broken'],links['broken']
edges=v.outgoing(str((A/'01_迁移核对.md').relative_to(R)));assert not [e for e in edges if e['error']]
# The source's Markdown hard breaks are retained verbatim, including in snapshots.
result=dict(passed=True,head=base['head'],source_lines=len(lines),early_record_lines=554,early_migrated_lines=2,early_remaining_lines=552,migrated_fragments=len(restored),recent_original_lines_preserved=len(lines)-554,full_source_reconstructed=True,source_deletions_not_restored=True,previous_plot_and_setting_text_preserved=True,old_note_headings_preserved=len(original_heads),git_head_unchanged=True,git_index_unchanged=True,git_diff_check='passed',wikilinks={k:x for k,x in links.items() if k!='broken'},report_links=len(edges),status='首批待检查；构想尚未作为已定情节采用；未暂存、未提交')
(A/'验证结果.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');print(json.dumps(result,ensure_ascii=False,indent=2))
