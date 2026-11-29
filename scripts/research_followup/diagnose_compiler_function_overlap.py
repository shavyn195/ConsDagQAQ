"""Describe frozen reward overlap and sign conflicts; no fit or selection on test."""
from collections import Counter,defaultdict
import json
from pathlib import Path
from compiler_reward_objective import assign_group
from compiler_reward_components import parse_plan,outcome_vector
from common import read_rows

ROOT=Path(__file__).resolve().parents[2]
LOCAL=ROOT/'outputs/compiler_reward_evidence_20261129_v1'


def main():
    result={}
    for label in ['factorial','semantic']:
        rows={r['sample_id']:r for r in read_rows(LOCAL/label/'panel/train.jsonl')}
        for path in sorted((LOCAL/label/'results').glob('*/rollouts.jsonl')):
            items=read_rows(path);groups=defaultdict(list);reasons=Counter()
            for item in items:
                assert parse_plan(item['raw'])==item['plan']
                assert outcome_vector(rows[item['sample_id']],item['plan'])==item['signal']
                groups[item['sample_id']].append(item)
                if item['signal']['functional']==0:
                    reasons['parse_failure' if item['plan'] is None else 'parsed_but_nonfunctional']+=1
            values=Counter();examples=[]
            for key,g in groups.items():
                assert len(g)==4
                fs=[i['signal']['functional'] for i in g];cs=[i['signal']['semantic'] for i in g]
                scores=assign_group(g,[],n_constraints=1,mode='sequence',separation='separate')
                mixed=len(set(fs))>1
                if mixed:
                    values['F_mixed_groups']+=1
                    values['F_mixed_with_C_positive_at_F_zero']+=any(f==0 and c>0 for f,c in zip(fs,cs))
                    valid=[c for f,c in zip(fs,cs) if f==1]
                    values['F_mixed_with_distinct_feasible_C']+=len(valid)>1 and len(set(valid))>1
                    conflicts=[j for j,(i,s) in enumerate(zip(g,scores)) if i['signal']['functional']==1 and s['constraint_advantage']<0 and s['advantage_pre_whiten']>0]
                    values['low_C_valid_promoted_groups']+=bool(conflicts)
                    values['low_C_valid_promoted_rollouts']+=len(conflicts)
                    if conflicts:examples.append(dict(sample_id=key,F=fs,C=cs,separate=[s['advantage_pre_whiten'] for s in scores],C_adv=[s['constraint_advantage'] for s in scores]))
            result[label+'/'+path.parent.name]=dict(rollouts=len(items),F_zero=sum(i['signal']['functional']==0 for i in items),
                F_zero_C_zero=sum(i['signal']['functional']==0 and i['signal']['semantic']==0 for i in items),
                reasons=dict(reasons),groups=dict(values),examples=examples)
    (LOCAL/'function_overlap.json').write_text(json.dumps(result,indent=2))
    print(json.dumps({k:{n:v for n,v in d.items() if n!='examples'} for k,d in result.items()},indent=2))


if __name__=='__main__':main()
