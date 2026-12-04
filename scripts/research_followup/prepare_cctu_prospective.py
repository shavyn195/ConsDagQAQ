"""Choose new cases using only frozen reserved-group metadata and order strata."""
import hashlib
import json
from pathlib import Path
import zipfile
from cctu_order_probe import read_rows,write_rows,sha,closure,tool_names

ROOT=Path(__file__).resolve().parents[2]
source=ROOT/'outputs/cctu_feasibility_20261128_v1'
out=ROOT/'outputs/cctu_prospective_control_20261128_v1/frozen_panel'
old=json.loads((source/'frozen_panel/manifest.json').read_text())
data=source/'source/mirror_input_data.jsonl';archive=source/'source/github_main.zip'
assert sha(data)==old['data_sha256'] and sha(archive)==old['archive_sha256']
rows={str(r['id']):r for r in read_rows(data)}
def clauses(r):return [c[2] for c in r['constraints_list'] if c[:2]==['Behavior','Sequential Dependencies']]
selected=[]
for positive in [True,False]:
    candidates=[g for g in old['reserved_groups'] if bool(clauses(rows[min(old['groups'][g],key=int)]))==positive]
    chosen=sorted(candidates,key=lambda g:hashlib.sha256(('cctu-prospective-20261128:'+g).encode()).digest())[:20]
    assert len(chosen)==20;selected.extend(chosen)
panel=[];labels=[]
with zipfile.ZipFile(archive) as z:
    for g in selected:
        r=rows[min(old['groups'][g],key=int)];names=tool_names(r);edges=[];files=[]
        for i,c in enumerate(r['constraints_list']):
            if c[:2]!=['Behavior','Sequential Dependencies']:continue
            name=f"CCTU-main/data/check_code/{r['id']}/check_constraint_{i}.json";b=z.read(name)
            for chain in json.loads(b)['order_constraints']:
                edges.extend([[a,b] for i,a in enumerate(chain) for b in chain[i+1:]])
            files.append(dict(path=name,sha256=hashlib.sha256(b).hexdigest()))
        panel.append(dict(id=str(r['id']),group=g,source=r['data_source'],messages=r['messages'],tools=json.loads(r['tools']),names=names,clauses=clauses(r)))
        labels.append(dict(id=str(r['id']),edges=closure(edges,names),files=files))
assert not set(r['id'] for r in panel)&set(old['selected_ids'])
out.mkdir(parents=True,exist_ok=False);write_rows(out/'panel.jsonl',panel);write_rows(out/'labels.jsonl',labels)
manifest=dict(data_sha256=sha(data),archive_sha256=sha(archive),panel_sha256=sha(out/'panel.jsonl'),labels_sha256=sha(out/'labels.jsonl'),
    source_sha256=sha(Path(__file__)),parent_manifest_sha256=sha(source/'frozen_panel/manifest.json'),selected_groups=selected,
    selected_ids=[r['id'] for r in panel],remaining_reserved_groups=[g for g in old['reserved_groups'] if g not in selected],
    counts=dict(selected=len(panel),order=sum(bool(r['clauses']) for r in panel)),interpretation='Prospective same-benchmark check; not independent real-world confirmation')
(out/'manifest.json').write_text(json.dumps(manifest,indent=2));print(json.dumps(manifest['counts']))
