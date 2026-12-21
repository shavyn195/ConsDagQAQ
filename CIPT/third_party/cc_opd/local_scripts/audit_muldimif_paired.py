"""Paired per-item audit using the pinned official MulDimIF checker."""
from __future__ import annotations
import argparse, json, math, os, pathlib, random, sys
import numpy as np
ROOT=pathlib.Path(__file__).resolve().parent
BENCH=ROOT/'benchmarks'/'MulDimIF'
CODE=BENCH/'Code'
RUN=ROOT/'runs'/'local_qwen3_repro_v1'/'muldimif128_official_v1'
sys.path.insert(0,str(CODE))
sys.path.insert(0,str(CODE/'evaluation'))
import evaluation

def read_scored(path):
    raw=evaluation.load_data(str(path))
    checked=evaluation.check(raw)
    return {str(r['id']):r for r in checked}

def all_pass(row): return int(bool(row['judges']) and all(bool(x) for x in row['judges']))
def exact_mcnemar(wins,losses):
    n=wins+losses
    if n==0: return 1.0
    k=min(wins,losses)
    p=sum(math.comb(n,i) for i in range(k+1))/(2**n)
    return min(1.0,2*p)

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--run',type=pathlib.Path,default=RUN); a=ap.parse_args(); a.run=a.run.resolve()
    scores={arm:read_scored(a.run/arm/'official_input.jsonl') for arm in ('base','opd','loo')}
    ids=sorted(scores['base'])
    if any(set(scores[arm])!=set(ids) for arm in scores): raise ValueError('arm item IDs differ')
    per_arm={}
    item_rows={}
    for arm in scores:
        pass_count=0; constraint_pass=0; constraint_total=0; diffs={}
        rows=[]
        for item_id in ids:
            row=scores[arm][item_id]; ok=all_pass(row); js=[int(bool(x)) for x in row['judges']]
            pass_count+=ok; constraint_pass+=sum(js); constraint_total+=len(js)
            d=str(row['difficulty']); diffs.setdefault(d,[0,0]); diffs[d][1]+=1; diffs[d][0]+=ok
            rows.append({'id':item_id,'difficulty':d,'pattern':row.get('constraint_pattern'),'judges':js,'all_constraints_pass':ok})
        item_rows[arm]=rows
        per_arm[arm]={'n':len(ids),'all_constraints_pass':pass_count,'all_constraints_rate':pass_count/len(ids),'constraint_pass':constraint_pass,'constraint_total':constraint_total,'constraint_micro_rate':constraint_pass/constraint_total,'by_difficulty':{d:{'pass':x,'n':n,'rate':x/n} for d,(x,n) in sorted(diffs.items())}}
        with (a.run/arm/'item_scores.jsonl').open('w',encoding='utf-8') as f:
            for row in rows: f.write(json.dumps(row,ensure_ascii=False)+'\n')
    comparisons={}
    rng=np.random.default_rng(20261220)
    for challenger in ('opd','loo'):
        b=np.array([all_pass(scores['base'][i]) for i in ids],dtype=int)
        c=np.array([all_pass(scores[challenger][i]) for i in ids],dtype=int)
        wins=int(((b==0)&(c==1)).sum()); losses=int(((b==1)&(c==0)).sum())
        constraint_deltas=[]
        for item_id in ids:
            x=scores['base'][item_id]['judges']; y=scores[challenger][item_id]['judges']
            if len(x)!=len(y): raise ValueError('constraint count mismatch')
            constraint_deltas.append((sum(y)-sum(x),len(x)))
        boot=[]
        for _ in range(10000):
            ix=rng.integers(0,len(ids),len(ids)); num=sum(constraint_deltas[j][0] for j in ix); den=sum(constraint_deltas[j][1] for j in ix)
            boot.append(num/den)
        comparisons[f'{challenger}_vs_base']={'all_pass_wins':wins,'all_pass_losses':losses,'all_pass_ties':len(ids)-wins-losses,'all_pass_delta_pp':100*(c.mean()-b.mean()),'exact_mcnemar_p':exact_mcnemar(wins,losses),'constraint_micro_delta_pp':100*(per_arm[challenger]['constraint_micro_rate']-per_arm['base']['constraint_micro_rate']),'constraint_micro_cluster_bootstrap_95ci_pp':[100*float(np.quantile(boot,.025)),100*float(np.quantile(boot,.975))]}
    b=np.array([all_pass(scores['opd'][i]) for i in ids],dtype=int); c=np.array([all_pass(scores['loo'][i]) for i in ids],dtype=int)
    wins=int(((b==0)&(c==1)).sum()); losses=int(((b==1)&(c==0)).sum())
    comparisons['loo_vs_opd']={'all_pass_wins':wins,'all_pass_losses':losses,'all_pass_ties':len(ids)-wins-losses,'all_pass_delta_pp':100*(c.mean()-b.mean()),'exact_mcnemar_p':exact_mcnemar(wins,losses)}
    payload={'n':len(ids),'per_arm':per_arm,'paired':comparisons,'method':'official MulDimIF per-constraint checker; item-level paired tests; 10,000 prompt-cluster bootstrap resamples for micro accuracy'}
    (a.run/'paired_audit.json').write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding='utf-8')
    lines=['# MulDimIF paired audit','',f"Sample: {len(ids)} prompts, 32 from each official difficulty level.",'','| Arm | All constraints pass | Per-constraint accuracy |','|---|---:|---:|']
    for arm in ('base','opd','loo'):
        x=per_arm[arm]; lines.append(f"| {arm} | {x['all_constraints_pass']}/{x['n']} ({100*x['all_constraints_rate']:.2f}%) | {x['constraint_pass']}/{x['constraint_total']} ({100*x['constraint_micro_rate']:.2f}%) |")
    lines+=['','| Comparison | All-pass wins/losses/ties | Delta (pp) | Exact McNemar p |','|---|---:|---:|---:|']
    for name,x in comparisons.items(): lines.append(f"| {name} | {x['all_pass_wins']}/{x['all_pass_losses']}/{x['all_pass_ties']} | {x['all_pass_delta_pp']:+.2f} | {x['exact_mcnemar_p']:.4f} |")
    lines+=['','Micro-accuracy prompt-cluster bootstrap 95% CIs:']
    for name,x in comparisons.items():
        if 'constraint_micro_cluster_bootstrap_95ci_pp' in x: lines.append(f"- {name}: [{x['constraint_micro_cluster_bootstrap_95ci_pp'][0]:+.2f}, {x['constraint_micro_cluster_bootstrap_95ci_pp'][1]:+.2f}] pp")
    (a.run/'paired_audit.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps(payload,ensure_ascii=False,indent=2))
if __name__=='__main__': main()

