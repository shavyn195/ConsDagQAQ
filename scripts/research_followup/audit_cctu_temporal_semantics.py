"""CPU-only event semantics diagnosis over the 88 already evaluated cases."""
import hashlib
import json
from pathlib import Path
import zipfile
from collections import Counter
from cctu_order_probe import read_rows,sha
from cctu_temporal_semantics import solve,validate_trace

ROOT=Path(__file__).resolve().parents[2]


def main():
    out=ROOT/'outputs/cctu_temporal_semantics_20261128_v1';out.mkdir(exist_ok=False)
    selected=set();parents={}
    for folder in ['cctu_feasibility_20261128_v1','cctu_prospective_control_20261128_v1','cctu_coverage_confirmation_20261128_v1']:
        p=ROOT/'outputs'/folder/'frozen_panel/manifest.json';m=json.loads(p.read_text());selected.update(m['selected_ids']);parents[folder]=sha(p)
    assert len(selected)==88
    base=ROOT/'outputs/cctu_feasibility_20261128_v1';source=base/'source/mirror_input_data.jsonl';archive=base/'source/github_main.zip'
    result=[]
    with zipfile.ZipFile(archive) as z:
        handler=z.read('CCTU-main/utils/constraint_checker/handlers/tool.py')
        for row in read_rows(source):
            if str(row['id']) not in selected:continue
            order=[];parallel=[];caps={};files=[]
            for i,c in enumerate(row['constraints_list']):
                kind=tuple(c[:2])
                if kind not in {('Behavior','Sequential Dependencies'),('Behavior','Parallel Dependencies'),('Resource','Specific Tool Call Count')}:continue
                name=f"CCTU-main/data/check_code/{row['id']}/check_constraint_{i}.json";b=z.read(name);v=json.loads(b)
                files.append(dict(path=name,sha256=hashlib.sha256(b).hexdigest(),kind=kind,payload=v))
                # Mirrors handler configure overwrite behavior; never unions hidden rules.
                if 'order_constraints' in v:order=v['order_constraints']
                if 'parallel_groups' in v:parallel=v['parallel_groups']
                if 'max_calls_per_tool' in v:
                    for name,count in v['max_calls_per_tool'].items():
                        if str(count).lower()!='inf':caps[name]=int(count)
            involved=sorted({n for g in order+parallel for n in g}|set(caps))
            targets={n:solve(order,parallel,caps,[n]) for n in involved}
            joint=solve(order,parallel,caps,involved)
            result.append(dict(id=str(row['id']),order=order,parallel=parallel,caps=caps,files=files,
                conditional_targets=targets,all_involved_required=joint,
                vacuous_empty_trace_errors=validate_trace([],order,parallel,caps,[])))
    blocked={r['id']:[n for n,v in r['conditional_targets'].items() if v['status']=='unsat_fragment'] for r in result}
    blocked={k:v for k,v in blocked.items() if v}
    payload=dict(scope='88 exposed cases; only order/parallel/per-tool-max fragment. Required-target is an explicit diagnostic condition, not claim that source task requires every tool. SAT is not full benchmark feasibility.',
        parent_manifests=parents,data_sha256=sha(source),archive_sha256=sha(archive),handler_sha256=hashlib.sha256(handler).hexdigest(),
        solver_sha256=sha(Path(__file__).with_name('cctu_temporal_semantics.py')),audit_sha256=sha(Path(__file__)),
        blocked_targets=blocked,joint_statuses=dict(Counter(r['all_involved_required']['status'] for r in result)),records=result)
    (out/'audit.json').write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(dict(cases=len(result),blocked_targets=blocked,joint_statuses=payload['joint_statuses']),indent=2))

if __name__=='__main__':main()
