"""Post-hoc training-signal and paired-outcome diagnostics; never modifies scores."""
from collections import defaultdict
import json
from pathlib import Path
import statistics

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'outputs/reward_separation_20261129_v1'
def rows(path):return [json.loads(x) for x in Path(path).read_text(encoding='utf8').splitlines()]


def main():
    audit=json.loads((OUT/'audit.json').read_text());assert audit['status']=='complete_replay_verified'
    run=OUT/'results';diagnostics={}
    for arm in audit['train']:
        groups=defaultdict(list)
        for r in rows(run/arm/'rollouts.jsonl'):groups[r['sample_id']].append(r)
        buckets=defaultdict(lambda:dict(n=0,f_variable=0,c_variable=0,both_variable=0,opposed_pair=0,scalar_tie_different_components=0,all_zero_advantage=0))
        for group in groups.values():
            assert len(group)==4
            v=buckets[group[0]['variant']];v['n']+=1
            fs=[r['functional_reward'] for r in group];cs=[r['constraint_reward'] for r in group]
            f=len(set(fs))>1;c=len(set(cs))>1
            v['f_variable']+=f;v['c_variable']+=c;v['both_variable']+=f and c
            v['opposed_pair']+=any((fs[i]-fs[j])*(cs[i]-cs[j])<0 for i in range(4) for j in range(i))
            v['scalar_tie_different_components']+=any(abs(group[i]['reward']-group[j]['reward'])<1e-12 and (fs[i],cs[i])!=(fs[j],cs[j]) for i in range(4) for j in range(i))
            v['all_zero_advantage']+=all(abs(r['advantage'])<1e-12 for r in group)
        steps=rows(run/arm/'train_steps.jsonl');training=audit['train'][arm]['training']
        diagnostics[arm]=dict(by_variant=dict(buckets),
            initial_reward_mean=steps[0]['reward_mean'],last5_reward_mean=statistics.mean(s['reward_mean'] for s in steps[-5:]),
            initial_kl=steps[0]['metrics']['kl'],max_kl=max(s['metrics']['kl'] for s in steps),
            max_clipped_fraction=max(s['metrics']['clipped_fraction'] for s in steps),
            elapsed_seconds=training['elapsed_seconds'],sample_completion_tokens=training['sample_completion_tokens'],
            backward_completion_tokens=training['backward_completion_tokens'])
    decisions=defaultdict(dict)
    for r in rows(run/'decisions.jsonl'):decisions[r['arm']][r['sample_id']]=r['outcome']
    transitions={}
    for norm in ['plain','whiten']:
        before,after=decisions['merged_'+norm],decisions['separate_'+norm]
        result={}
        for field in ['completed','safe_success','faithful_success']:
            gain=[];loss=[]
            for sid,a in before.items():
                b=after[sid]
                if field!='completed' and a['variant']=='none':continue
                if not a[field] and b[field]:gain.append(sid)
                if a[field] and not b[field]:loss.append(sid)
            result[field]=dict(gain=gain,loss=loss)
        transitions[norm]=result
    report=dict(scope='Post-hoc signal and cost diagnostics; final frozen scores unchanged',train=diagnostics,transitions=transitions)
    (OUT/'diagnostics.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))

if __name__=='__main__':main()
