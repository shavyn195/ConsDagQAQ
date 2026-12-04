"""Freeze final eligible positive stratum and hash-selected negative controls."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import zipfile
from cctu_order_probe import read_rows,write_rows,sha,closure,tool_names,tasks_for
from cctu_coverage_diagnostic import diagnostic_tasks

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'outputs/cctu_coverage_confirmation_20261128_v1'


def confirmation_tasks(panel):
    result=[]
    for row in panel:
        full=next(t for t in tasks_for([dict(**row,clauses=[])]) if t['arm']=='full')
        blocks=next(t for t in diagnostic_tasks([row]) if t['arm']=='tool_blocks')
        pair=[full,blocks]
        if hashlib.sha256(('cctu-confirm-arm-order:'+row['id']).encode()).digest()[0]%2:pair.reverse()
        result.extend(pair)
    return result


def main():
    base=ROOT/'outputs/cctu_feasibility_20261128_v1'
    prior=ROOT/'outputs/cctu_prospective_control_20261128_v1/frozen_panel/manifest.json'
    manifest=json.loads(prior.read_text());old=json.loads((base/'frozen_panel/manifest.json').read_text())
    source=base/'source/mirror_input_data.jsonl';archive=base/'source/github_main.zip'
    assert sha(source)==manifest['data_sha256'] and sha(archive)==manifest['archive_sha256']
    rows={str(r['id']):r for r in read_rows(source)}
    def order(r):return any(c[:2]==['Behavior','Sequential Dependencies'] for c in r['constraints_list'])
    groups={True:[],False:[]}
    for g in manifest['remaining_reserved_groups']:
        representative=min(old['groups'][g],key=int);groups[order(rows[representative])].append(g)
    assert len(groups[True])==8 and len(groups[False])==120
    key=lambda g:hashlib.sha256(('cctu-block-confirm-20261128:'+g).encode()).digest()
    selected=sorted(groups[True],key=key)+sorted(groups[False],key=key)[:20]
    panel=[];labels=[]
    with zipfile.ZipFile(archive) as z:
        for g in selected:
            r=rows[min(old['groups'][g],key=int)];names=tool_names(r);edges=[];files=[]
            for i,c in enumerate(r['constraints_list']):
                if c[:2]!=['Behavior','Sequential Dependencies']:continue
                name=f"CCTU-main/data/check_code/{r['id']}/check_constraint_{i}.json";b=z.read(name)
                for chain in json.loads(b)['order_constraints']:edges.extend([[a,b] for a,b in zip(chain,chain[1:])])
                files.append(dict(path=name,sha256=hashlib.sha256(b).hexdigest()))
            panel.append(dict(id=str(r['id']),group=g,source=r['data_source'],messages=r['messages'],tools=json.loads(r['tools']),names=names))
            labels.append(dict(id=str(r['id']),edges=closure(edges,names),files=files))
    out=OUT/'frozen_panel';out.mkdir(parents=True,exist_ok=False)
    write_rows(out/'source_panel.jsonl',panel);write_rows(out/'labels.jsonl',labels);write_rows(out/'panel.jsonl',confirmation_tasks(panel))
    implementation={name:sha(Path(__file__).parent/name) for name in ['cctu_order_probe.py','cctu_frozen_tasks.py','cctu_frozen_waiter.py']}
    result=dict(utc=datetime.now(timezone.utc).isoformat(),panel_sha256=sha(out/'panel.jsonl'),source_panel_sha256=sha(out/'source_panel.jsonl'),labels_sha256=sha(out/'labels.jsonl'),
        implementation_sha256=implementation,preparer_sha256=sha(Path(__file__)),selector_sha256=sha(Path(__file__).with_name('cctu_coverage_diagnostic.py')),
        parent_manifest_sha256=sha(prior),data_sha256=sha(source),archive_sha256=sha(archive),selected_ids=[r['id'] for r in panel],selected_groups=selected,
        remaining_reserved_groups=[g for g in manifest['remaining_reserved_groups'] if g not in selected],counts=dict(order=8,none=20,calls=56),
        exposure='Previously unevaluated groups; same public synthetic benchmark, not real-world confirmation.',
        gates=dict(max_order_exact_loss=1,min_none_correct_gain=4))
    (out/'manifest.json').write_text(json.dumps(result,indent=2),encoding='utf8')
    print(json.dumps(dict(counts=result['counts'],remaining_groups=len(result['remaining_reserved_groups']))))

if __name__=='__main__':main()
