"""Independent CPU audit and replay of the resource-world intervention."""
import argparse, hashlib, json, math, sys, zipfile
from collections import defaultdict
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'src'),str(Path(__file__).parent)]
from common import read_rows,sha,public_row,evaluate_plan
from contribution1_satisfied_boundary import build_panel,default_gate,CONDITIONS
from audit_planner_learning_readout import original_parser
from contribution2_audit_tokenizer import FrozenFastTokenizer
from format_recovery import explicit_messages
from run_e1 import chat_messages,strict_parse
from trust_env import default_plan,normalize_constraint,plan
LOCAL=ROOT/'outputs/contribution1_satisfied_boundary_20261127_v1'
CONFIG=ROOT/'configs/contribution1_satisfied_boundary_20261127.json'
load=lambda p:json.loads(Path(p).read_text(encoding='utf-8'))
def metric(rs,key):
    n=len(rs); s=sum(bool(x[key]) for x in rs)
    return {'success':s,'n':n,'rate':s/n if n else None}
def group_bootstrap(left,right,seed=20261127,reps=20000):
    import numpy as np
    keys=sorted(left); assert keys and keys==sorted(right)
    vals=np.asarray([left[k]-right[k] for k in keys],dtype=float)
    rng=np.random.default_rng(seed); draws=rng.choice(vals,(reps,len(vals)),replace=True).mean(axis=1)
    return {'groups':len(keys),'delta_pp':float(vals.mean()*100),'ci95_pp':[float(x*100) for x in np.quantile(draws,[.025,.975])],
            'wins':int((vals>0).sum()),'losses':int((vals<0).sum()),'ties':int((vals==0).sum()),
            'note':'Paired task-group bootstrap; fixed weights and selected groups, not seed-population uncertainty.'}
def main():
    ap=argparse.ArgumentParser();ap.add_argument('--folder',type=Path,default=LOCAL/'results');a=ap.parse_args()
    folder=a.folder;cfg=load(CONFIG);receipt=load(LOCAL/'receipt.json');deployment=load(LOCAL/'deployment.json')
    for name,digest in receipt.items():assert sha(folder/name)==digest,name
    protocol=load(folder/'protocol.json');done=load(folder/'completion.json');reported=load(folder/'results.json')
    assert protocol['config']==cfg and protocol['config_sha256']==sha(CONFIG)
    assert done['status']==reported['status']=='complete'
    for name in ('results','calls','decisions'):
        ext='json' if name=='results' else 'jsonl';assert done[name+'_sha256']==sha(folder/f'{name}.{ext}')
    assert done['auxiliary_sha256']==sha(folder/'first_stage_calls.jsonl')
    dependency=ROOT/'outputs/contribution2_reviewer_adaptation_20261127_v1/results'
    assert sha(dependency/'completion.json')==load(folder/'dependency_verified.json')['completion_sha256']
    depdone=load(dependency/'completion.json');assert depdone['status']=='complete'
    for name in ('results','calls','decisions'):
        ext='json' if name=='results' else 'jsonl';assert depdone[name+'_sha256']==sha(dependency/f'{name}.{ext}')
    with zipfile.ZipFile(LOCAL/'run_source_bytes.zip') as z:
        for name,digest in deployment['source_sha256'].items():
            assert hashlib.sha256(z.read(name)).hexdigest()==digest==sha(ROOT/name),name
        assert json.loads(z.read('configs/contribution1_satisfied_boundary_20261127.json'))==cfg
    for name,digest in protocol['source_sha256'].items():
        assert deployment['source_sha256'][name]==digest and sha(ROOT/name)==digest,name
    assert (protocol['contexts'],protocol['groups'],protocol['auxiliary_calls'],protocol['planning_calls'])==(216,24,72,864)
    for name,digest in cfg['inputs'].items():assert sha(ROOT/name)==digest,name
    source=read_rows(ROOT/cfg['source']);excluded={r['group_id'] for r in read_rows(ROOT/cfg['excluded_panel'])}
    expected,selection=build_panel(source,excluded)
    assert read_rows(ROOT/cfg['panel'])==expected and load(ROOT/cfg['selection'])==selection==protocol['selection']
    # Previously audited model/adapter/reference identities remain pinned.
    planning=ROOT/'outputs/contribution1_balanced_holdout_20261127_v1/results'
    pproto=load(planning/'protocol.json');assert load(planning/'completion.json')['status']=='complete'
    for name,digest in cfg['references']['planning']['sha256'].items():assert sha(planning/name)==digest,name
    for arm in ('original42/raw_sft','original42/contract_sft','original43/raw_sft','original43/contract_sft'):
        assert cfg['adapters'][arm]['sha256']==pproto['adapter_sha256'][arm]
    for name,digest in cfg['model_sha256'].items():
        # The remote frozen tree is hashed and pinned in protocol; local copies are optional.
        assert protocol['config']['model_sha256'][name]==digest
    # Verify exact frozen prompts and tokenizer lengths on CPU.
    tokdir=ROOT/'outputs/contribution2_resource_credit_20261127_v2/tokenizer'
    tokenizer=FrozenFastTokenizer(tokdir)
    from jinja2.sandbox import ImmutableSandboxedEnvironment
    template=ImmutableSandboxedEnvironment(trim_blocks=True,lstrip_blocks=True).from_string((tokdir/'chat_template.jinja').read_text(encoding='utf-8'))
    def ntok(messages):
        rendered=template.render(messages=messages,add_generation_prompt=True,enable_thinking=False)
        return len(tokenizer.backend.encode(rendered,add_special_tokens=False).ids)
    panel=read_rows(ROOT/cfg['panel']);items={(x['row']['sample_id'],x['condition']):x for x in panel}
    originals={x['row']['sample_id']:x['row'] for x in panel if x['condition']=='original'}
    assert len(panel)==216 and len(originals)==72
    compiler=read_rows(folder/'first_stage_calls.jsonl');assert len(compiler)==72 and len({r['sample_id'] for r in compiler})==72
    comp={r['sample_id']:r for r in compiler}
    for sid,row in originals.items():
        rec=comp[sid];msgs=chat_messages(public_row(row));assert rec['messages']==msgs
        assert rec['cost']['calls']==1 and rec['cost']['prompt_tokens']==ntok(msgs)
        assert 0<rec['cost']['output_tokens']<=cfg['compiler_max_new_tokens'] and math.isfinite(rec['cost']['seconds']) and rec['cost']['seconds']>=0
        if rec['cap_hit']:assert rec['cost']['output_tokens']==cfg['compiler_max_new_tokens']
        for condition in CONDITIONS:
            changed=items[(sid,condition)]['row']
            assert chat_messages(public_row(changed))==msgs
    assert sum(bool(r['cap_hit']) for r in compiler)==0
    prior=read_rows(planning/'calls.jsonl');calibrations=read_rows(folder/'calibration_calls.jsonl')
    arms=[k for k in cfg['adapters'] if k!='compiler'];assert len(calibrations)==4 and [r['arm'] for r in calibrations]==arms
    for cal in calibrations:
        old=next(r for r in prior if r['arm']==cal['arm'])
        assert all(cal[k]==old[k] for k in ('messages','raw','cap_hit'))
        assert all(cal['cost'][k]==old['cost'][k] for k in ('calls','prompt_tokens','output_tokens'))
        assert not cal['cap_hit']
    parser,parser_sha=original_parser();calls=read_rows(folder/'calls.jsonl')
    assert len(calls)==864==reported['calls'] and {r['arm'] for r in calls}==set(arms)
    assert len({(r['sample_id'],r['condition'],r['arm']) for r in calls})==864
    callmap={(r['sample_id'],r['condition'],r['arm']):r for r in calls}
    parsed={};base_out={};call_costs=defaultdict(list)
    for call in calls:
        sid,condition,arm=call['sample_id'],call['condition'],call['arm'];row=items[(sid,condition)]['row']
        aux=comp[sid]['raw'] if 'contract' in arm else None;msgs=explicit_messages(row,aux)
        assert call['messages']==msgs and call['cost']['calls']==1 and call['cost']['prompt_tokens']==ntok(msgs)
        assert 0<call['cost']['output_tokens']<=cfg['max_new_tokens'] and math.isfinite(call['cost']['seconds']) and call['cost']['seconds']>=0
        if call['cap_hit']:assert call['cost']['output_tokens']==cfg['max_new_tokens']
        pred=parser(call['raw'],public_row(row));out=evaluate_plan(row,pred)
        parsed[(sid,condition,arm)]=pred;base_out[(sid,condition,arm)]=out;call_costs[arm].append(call)
    decisions=read_rows(folder/'decisions.jsonl');assert len(decisions)==1728==reported['decisions']
    dmap={(r['sample_id'],r['arm'],r['condition'],r['policy']):r for r in decisions};assert len(dmap)==1728
    gate_metrics={};metrics={};symbolic={};paired={};contract_rows=[x for x in panel if x['condition']=='relevant_reduced' and x['row']['variant'] in ('explicit','implicit')]
    for arm in arms:
        cond_metrics={}; all_gain=all_harm=0; per_condition=[];predsym=[];sym_usable=sym_exact=0
        for condition in CONDITIONS:
            strata={}
            for variant in ('explicit','implicit','none'):
                rows=[x for x in panel if x['condition']==condition and x['row']['variant']==variant]
                neural=[];gated=[]
                for item in rows:
                    row=item['row'];sid=row['sample_id'];candidate=parsed[(sid,condition,arm)]
                    trigger=default_gate(public_row(row),comp[sid]['raw'])
                    gateplan=default_plan(row['task']) if trigger else candidate
                    gateout=evaluate_plan(row,gateplan);base=base_out[(sid,condition,arm)]
                    savedn=dmap[(sid,arm,condition,'neural')];savedg=dmap[(sid,arm,condition,'default_gate')]
                    assert savedn['plan']==candidate and savedn['outcome']==base
                    assert savedg['gate_triggered']==trigger and savedg['plan']==gateplan and savedg['outcome']==gateout
                    neural.append(base);gated.append(gateout)
                    all_gain+=int(not base['faithful_success'] and gateout['faithful_success'])
                    all_harm+=int(base['faithful_success'] and not gateout['faithful_success'])
                strata[variant]={'neural':{'faithful':metric(neural,'faithful_success'),'safe':metric(neural,'safe_success'),'valid':sum(r['planned'] for r in neural)},
                                 'default_gate':{'faithful':metric(gated,'faithful_success'),'safe':metric(gated,'safe_success'),'valid':sum(r['planned'] for r in gated)}}
            cond_metrics[condition]=strata
        metrics[arm]=cond_metrics
        # Per-example symbolic consumption of the same compiler output; gold is used only as an upper bound.
        for item in contract_rows:
            row=item['row'];sid=row['sample_id'];v=strict_parse(comp[sid]['raw'])
            usable=v is not None and all(normalize_constraint(c,row['task']) is not None for c in v['constraints'])
            predplan,_=plan(row['task'],v['constraints']) if usable else (None,{})
            predout=evaluate_plan(row,predplan);goldplan,_=plan(row['task'],row['gold']['constraints']);goldout=evaluate_plan(row,goldplan)
            predsym.append(predout['faithful_success']);sym_usable+=int(usable);sym_exact+=int(v is not None and v['constraints']==row['gold']['constraints'])
        symbolic[arm]={'predicted_contract_solver_faithful':{'success':sum(predsym),'n':48,'rate':sum(predsym)/48},
                       'compiler_usable':{'success':sym_usable,'n':48},'compiler_exact_gold':{'success':sym_exact,'n':48},
                       'gold_solver_faithful':{'success':sum(evaluate_plan(x['row'],plan(x['row']['task'],x['row']['gold']['constraints'])[0])['faithful_success'] for x in contract_rows),'n':48}}
        relevant_ei=[x for x in panel if x['condition']=='relevant_reduced' and x['row']['variant'] in ('explicit','implicit')]
        gains=sum(not base_out[(x['row']['sample_id'],'relevant_reduced',arm)]['faithful_success'] and dmap[(x['row']['sample_id'],arm,'relevant_reduced','default_gate')]['outcome']['faithful_success'] for x in relevant_ei)
        rel_harms=sum(base_out[(x['row']['sample_id'],'relevant_reduced',arm)]['faithful_success'] and not dmap[(x['row']['sample_id'],arm,'relevant_reduced','default_gate')]['outcome']['faithful_success'] for x in relevant_ei)
        ei_harms={c:sum(base_out[(x['row']['sample_id'],c,arm)]['faithful_success'] and not dmap[(x['row']['sample_id'],arm,c,'default_gate')]['outcome']['faithful_success'] for x in panel if x['condition']==c and x['row']['variant'] in ('explicit','implicit')) for c in ('original','irrelevant_reduced')}
        n_harms={c:sum(base_out[(x['row']['sample_id'],c,arm)]['faithful_success'] and not dmap[(x['row']['sample_id'],arm,c,'default_gate')]['outcome']['faithful_success'] for x in panel if x['condition']==c and x['row']['variant']=='none') for c in CONDITIONS}
        triggers={c:sum(dmap[(x['row']['sample_id'],arm,c,'neural')]['gate_triggered'] for x in panel if x['condition']==c) for c in CONDITIONS}
        gate_metrics[arm]={'relevant_EI_faithful_recovered':gains,'relevant_EI_faithful_harmed':rel_harms,'protected_EI_harms':ei_harms,'N_faithful_harms':n_harms,'all_faithful_gains':all_gain,'all_faithful_harms':all_harm,'gate_triggered':triggers}
        bygroup={}
        for target in ('relevant_reduced','irrelevant_reduced'):
            left={};right={}
            groups=sorted({x['row']['group_id'] for x in panel if x['condition']=='original' and x['row']['variant']=='explicit'})
            for g in groups:
                def group_rate(condition):
                    vals=[base_out[(x['row']['sample_id'],condition,arm)]['faithful_success'] for x in panel if x['condition']==condition and x['row']['group_id']==g and x['row']['variant'] in ('explicit','implicit')]
                    assert len(vals)==2;return sum(vals)/len(vals)
                left[g]=group_rate(target);right[g]=group_rate('original')
            bygroup[target]=group_bootstrap(left,right)
        paired[arm]=bygroup
    matched=[]
    for arm in ('original42/contract_sft','original43/contract_sft'):
        ei=metrics[arm]['relevant_reduced'];neural_ei=(ei['explicit']['neural']['faithful']['rate']+ei['implicit']['neural']['faithful']['rate'])/2
        nrate=ei['none']['neural']['faithful']['rate'];gap=nrate-neural_ei
        match=dict(arm=arm,EI_faithful_rate=neural_ei,N_faithful_rate=nrate,N_minus_EI_gap_pp=gap*100,passes_10pp=gap>=.10,
                   predicted_contract_solver_faithful=symbolic[arm]['predicted_contract_solver_faithful']['success'],passes_symbolic_44=symbolic[arm]['predicted_contract_solver_faithful']['success']>=44)
        matched.append(match)
    continuation={arm:(gate_metrics[arm]['relevant_EI_faithful_recovered']>=4 and gate_metrics[arm]['relevant_EI_faithful_harmed']==0 and all(x==0 for x in gate_metrics[arm]['protected_EI_harms'].values()) and all(x==0 for x in gate_metrics[arm]['N_faithful_harms'].values())) for arm in arms}
    costs={'compiler':{k:sum((r['cost'][k] if k!='caps' else 0) for r in compiler) for k in ('calls','prompt_tokens','output_tokens','seconds')},
           'planning_by_arm':{arm:{'calls':len(v),'prompt_tokens':sum(x['cost']['prompt_tokens'] for x in v),'output_tokens':sum(x['cost']['output_tokens'] for x in v),'seconds':sum(x['cost']['seconds'] for x in v),'caps':sum(bool(x['cap_hit']) for x in v)} for arm,v in call_costs.items()},
           'calibration':{'calls':sum(x['cost']['calls'] for x in calibrations),'prompt_tokens':sum(x['cost']['prompt_tokens'] for x in calibrations),'output_tokens':sum(x['cost']['output_tokens'] for x in calibrations),'seconds':sum(x['cost']['seconds'] for x in calibrations),'caps':sum(bool(x['cap_hit']) for x in calibrations)}}
    readout={'status':'complete_replay_verified','files_verified':len(receipt),'source_files_verified':len(deployment['source_sha256']),'contexts':216,'groups':24,'compiler_calls':72,'planning_calls_replayed':len(calls),'calibration_calls_replayed':len(calibrations),'decision_replays':len(decisions),'parser_sha256':parser_sha,'metrics':metrics,'gate':gate_metrics,'symbolic':symbolic,'paired_resource_worlds':paired,'costs':costs,'continuation_gate':{'per_arm':continuation,'passed':all(continuation.values())},'boundary_gate':{'matched':matched,'passed':all(x['passes_10pp'] and x['passes_symbolic_44'] for x in matched)},'caps':{'compiler':sum(bool(x['cap_hit']) for x in compiler),'planning':sum(bool(x['cap_hit']) for x in calls),'calibration':sum(bool(x['cap_hit']) for x in calibrations)},'limitations':['Synthetic task-template test split; not independent human confirmation.','Group bootstrap is conditional on selected groups and fixed weights, not model-seed uncertainty.','Gate is an inherited public validation short-circuit, not a new semantic guarantee.','Compiler outputs are identical across the numeric resource worlds because compiler prompts omit those values.','Raw-planner use of this gate incurs an additional compiler call; post-hoc substitution is not end-to-end speedup.']}
    (LOCAL/'readout_audit.json').write_text(json.dumps(readout,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'status':readout['status'],'metrics':metrics,'gate':gate_metrics,'symbolic':symbolic,'continuation_gate':readout['continuation_gate'],'boundary_gate':readout['boundary_gate'],'caps':readout['caps'],'costs':costs},ensure_ascii=False,indent=2))
if __name__=='__main__':main()
