"""One frozen coverage/name-surface diagnostic on already exposed CCTU cases."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import re

from cctu_order_probe import INSTRUCTION, read_rows, write_rows, sha, run

ROOT=Path(__file__).resolve().parents[2]
OUTPUT=ROOT/'outputs/cctu_coverage_diagnostic_20261128_v1'


def name_pattern(names: list[str]):
    return re.compile(r'(?<!\w)(?:'+'|'.join(re.escape(n) for n in sorted(names,key=lambda s:(-len(s),s)))+r')(?!\w)')


def selected_blocks(row: dict) -> list[dict]:
    """Blank-line paragraphs with any exact tool name; no relation keyword gate."""
    match=name_pattern(row['names'])
    blocks=[]
    for mi,message in enumerate(row['messages']):
        lines=message['content'].splitlines()
        start=0
        for end in range(len(lines)+1):
            if end==len(lines) or not lines[end].strip():
                text='\n'.join(lines[start:end])
                if text and match.search(text):
                    blocks.append(dict(message_index=mi,start_line=start,end_line_exclusive=end,text=text))
                start=end+1
    return blocks


def aliases(row: dict) -> dict[str,str]:
    ordered=sorted(row['names'],key=lambda n:hashlib.sha256(('cctu-alias-20261128:'+row['id']+':'+n).encode()).digest())
    mapping={n:f'tool_{i+1:03d}' for i,n in enumerate(ordered)}
    assert len(set(mapping.values()))==len(mapping)
    assert not set(mapping)&set(mapping.values())
    return mapping


def replace_names(value: str, mapping: dict[str,str]) -> str:
    return name_pattern(list(mapping)).sub(lambda match:mapping[match.group()],value)


def diagnostic_tasks(panel: list[dict]) -> list[dict]:
    tasks=[]
    for row in panel:
        blocks=selected_blocks(row)
        material='\n\n'.join(b['text'] for b in blocks)
        content='Quoted task material:\n'+json.dumps(material,ensure_ascii=False)+'\nTool catalog:\n'+json.dumps(row['tools'],ensure_ascii=False)
        mapping=aliases(row)
        pair=[]
        for opaque in [False,True]:
            pair.append(dict(id=row['id'],arm='tool_blocks_opaque' if opaque else 'tool_blocks',
                names=[mapping[n] for n in row['names']] if opaque else row['names'],
                messages=[dict(role='system',content=INSTRUCTION),dict(role='user',content=replace_names(content,mapping) if opaque else content)],
                selected_blocks=blocks,alias_to_original={v:k for k,v in mapping.items()} if opaque else {},
                lexical_edges=[]))
        # Alternate arm order by predeclared id hash, not outcomes.
        if hashlib.sha256(('cctu-arm-order:'+row['id']).encode()).digest()[0]%2:pair.reverse()
        tasks.extend(pair)
    return tasks


def prepare() -> None:
    out=OUTPUT/'frozen_panel';out.mkdir(parents=True,exist_ok=False)
    panel=[];labels=[];parents={}
    for folder in ['cctu_feasibility_20261128_v1','cctu_prospective_control_20261128_v1']:
        p=ROOT/'outputs'/folder/'frozen_panel';m=json.loads((p/'manifest.json').read_text())
        assert sha(p/'panel.jsonl')==m['panel_sha256'] and sha(p/'labels.jsonl')==m['labels_sha256']
        parents[folder]=sha(p/'manifest.json')
        for row in read_rows(p/'panel.jsonl'):
            # Neither labels nor oracle clauses are uploaded for this diagnostic.
            panel.append({k:v for k,v in row.items() if k!='clauses'})
        labels.extend(read_rows(p/'labels.jsonl'))
    assert len(panel)==len({r['id'] for r in panel})==60
    write_rows(out/'panel.jsonl',panel);write_rows(out/'labels.jsonl',labels)
    sources={name:sha(Path(__file__).parent/name) for name in ['cctu_coverage_diagnostic.py','cctu_order_probe.py','cctu_order_waiter.py']}
    manifest=dict(panel_sha256=sha(out/'panel.jsonl'),labels_sha256=sha(out/'labels.jsonl'),parent_manifests=parents,
        implementation_sha256=sources,selected_ids=[r['id'] for r in panel],calls=120,
        counts=dict(order=sum(bool(r['edges']) for r in labels),none=sum(not r['edges'] for r in labels)),
        exposure='All 60 cases already evaluated; diagnostic only, no new heldout evidence.',
        remaining_reserved_groups=128)
    (out/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf8')
    print(json.dumps(dict(calls=120,counts=manifest['counts'])))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('op',choices=['prepare','run']);p.add_argument('--panel',type=Path);p.add_argument('--out',type=Path);p.add_argument('--prepare-only',action='store_true');a=p.parse_args()
    if a.op=='prepare':prepare()
    else:
        manifest=json.loads((a.panel/'manifest.json').read_text())
        for name,expected in manifest['implementation_sha256'].items():assert sha(Path(__file__).parent/name)==expected,name
        run(a.panel,a.out,prepare_only=a.prepare_only,task_factory=diagnostic_tasks)
