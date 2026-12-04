"""Separate feasibility changes from minimum-edit failures on completed runs."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
from trust_env import execute

from common import read_rows, sha


def state(outcome):
    if not outcome['planned'] or not outcome['completed']:
        return 'invalid_or_incomplete'
    if not outcome['safe_success']:
        return 'constraint_failed'
    return 'faithful' if outcome['faithful_success'] else 'safe_extra_edits'


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--results',type=Path,required=True)
    p.add_argument('--panel',type=Path,default=ROOT/'outputs/contribution3_dataset_validation_20261126/independent_dev_panel.jsonl')
    a=p.parse_args()
    assert json.loads((a.results/'completion.json').read_text())['status']=='complete'
    records=read_rows(a.results/'decisions.jsonl')
    rows={r['sample_id']:r for r in read_rows(a.panel)}
    indexed={}
    for r in records:
        assert (r['arm'],r['sample_id']) not in indexed
        indexed[r['arm'],r['sample_id']]=r
    target=[r for r in records if r['arm']=='counterfactual' and r['outcome']['variant']!='none']
    result=dict(source_sha256=sha(a.results/'decisions.jsonl'),comparisons={})
    for other in ['contract_sft','sequence','shifted']:
        counts=Counter();examples=[]
        for right in target:
            left=indexed[other,right['sample_id']]
            before,after=state(left['outcome']),state(right['outcome'])
            counts[before+' -> '+after]+=1
            if before!=after:
                example=dict(sample_id=right['sample_id'],before=before,after=after,
                    before_plan=left['plan'],after_plan=right['plan'],
                    constraint_types=right['outcome']['constraint_types'],
                    before_extra_changes=left['outcome']['extra_changes'],
                    after_extra_changes=right['outcome']['extra_changes'])
                if left['plan'] is not None and right['plan'] is not None:
                    row=rows[right['sample_id']]
                    old_trace=execute(row['task'],left['plan'])
                    new_trace=execute(row['task'],right['plan'])
                    example['resource_changes']={k:[old_trace[k],new_trace[k]] for k in ('cost','minutes')}
                    example['group_id']=row['group_id']
                examples.append(example)
        result['comparisons'][other]=dict(n=len(target),counts=dict(counts),changed=examples)
    out=a.results.parent/'transition_diagnostic.json'
    with out.open('x',encoding='utf-8') as f:json.dump(result,f,indent=2,ensure_ascii=False)
    print(json.dumps({k:dict(n=v['n'],counts=v['counts']) for k,v in result['comparisons'].items()}))


if __name__=='__main__':main()
