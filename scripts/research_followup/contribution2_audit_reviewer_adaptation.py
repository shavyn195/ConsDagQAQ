"""Independent CPU replay and provenance checks for adapted reviewer control."""
import argparse
from collections import Counter,defaultdict
import hashlib
import json
import math
from pathlib import Path
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
from common import read_rows,sha,summarize,evaluate_plan
from contribution2_reviewer_adaptation import adapted_tasks,POLICIES
from contribution2_audit_binding_review import paired_group
from contribution2_audit_tokenizer import FrozenFastTokenizer
from contribution2_review_diagnostics import diagnostics
from run_e1 import strict_parse,score
from trust_env import normalize_constraint,plan

LOCAL=ROOT/'outputs/contribution2_reviewer_adaptation_20261127_v1'
OLD=ROOT/'outputs/contribution2_binding_review_20261127_v1'
CONFIG=ROOT/'configs/contribution2_reviewer_adaptation_20261127.json'
load=lambda p:json.loads(Path(p).read_text(encoding='utf-8'))


def main():
    p=argparse.ArgumentParser();p.add_argument('--inputs-only',action='store_true');a=p.parse_args()
    cfg=load(CONFIG);folder=LOCAL/('preflight' if a.inputs_only else 'results')
    receipt=load(LOCAL/('preflight_receipt.json' if a.inputs_only else 'receipt.json'))
    for n,d in receipt.items():assert sha(folder/n)==d,n
    deployment=load(LOCAL/'deployment.json');protocol=load(folder/'protocol.json')
    with zipfile.ZipFile(LOCAL/'run_source_bytes.zip') as archive:
        for n,d in deployment['source_sha256'].items():
            assert hashlib.sha256(archive.read(n)).hexdigest()==d==sha(ROOT/n),n
    assert protocol['config']==cfg and protocol['config_sha256']==sha(CONFIG)
    for n,d in protocol['source_sha256'].items():assert deployment['source_sha256'][n]==d,n
    assert load(OLD/'readout_audit.json')['status']=='complete_replay_verified'
    assert sha(ROOT/cfg['panel'])==cfg['panel_sha256']
    for n,d in cfg['reference_sha256'].items():assert sha(OLD/'results'/n)==d,n
    for s in cfg['reviewer_seeds']:
        source=ROOT/f'outputs/v6_4b_recovery_20261126/seed{s}/completion.json'
        assert sha(source)==cfg['adapter_sources'][str(s)]['completion_sha256']
        done=load(source)
        for n in ('adapter_config.json','adapter_model.safetensors'):
            assert done['artifact_sha256']['adapter/'+n]==cfg['adapter_sources'][str(s)]['adapter_sha256'][n]
    panel=read_rows(ROOT/cfg['panel']);tasks,assignments=adapted_tasks(panel)
    assert assignments==protocol['assignments'] and len(tasks)==379
    assert protocol['expected_calls']==cfg['expected_unique_calls']==1137
    old_calls={c['key']:c for c in read_rows(OLD/'results/calls.jsonl')}
    tokdir=OLD/'base_tokenizer'
    for n in ('tokenizer.json','tokenizer_config.json'):assert sha(tokdir/n)==cfg['model_sha256'][n]
    from jinja2.sandbox import ImmutableSandboxedEnvironment
    template=ImmutableSandboxedEnvironment(trim_blocks=True,lstrip_blocks=True).from_string(load(tokdir/'tokenizer_config.json')['chat_template'])
    tok=FrozenFastTokenizer(tokdir)
    for t in tasks:
        assert all(old_calls[t['key']][k]==v for k,v in t.items())
        rendered=template.render(messages=t['messages'],add_generation_prompt=True,enable_thinking=False)
        n=len(tok.backend.encode(rendered,add_special_tokens=False).ids)
        assert n==protocol['prompt_lengths'][t['key']] and n+cfg['max_new_tokens']<=cfg['max_prompt_tokens']
    info=dict(status='inputs_verified',files_verified=len(receipt),deployment_sources=len(deployment['source_sha256']),contexts=450,unique_prompts=379,expected_calls=1137,reviewer_seeds=cfg['reviewer_seeds'],max_prompt_tokens=max(protocol['prompt_lengths'].values()),config_sha256=sha(CONFIG))
    if a.inputs_only:
        (LOCAL/'input_audit.json').write_text(json.dumps(info,indent=2));print(json.dumps(info));return
    assert not (folder/'failure.json').exists()
    results=load(folder/'results.json');done=load(folder/'completion.json')
    assert done['status']==results['status']=='complete'
    for n in ('results','calls','decisions'):
        ext='json' if n=='results' else 'jsonl';assert done[n+'_sha256']==sha(folder/f'{n}.{ext}')
    calibration=read_rows(folder/'calibration_calls.jsonl')
    assert [r['key'] for r in calibration]==protocol['calibration_keys'] and len(calibration)==2
    for r in calibration:
        old=old_calls[r['key']]
        assert all(r[k]==old[k] for k in ('key','arm','messages','raw','cap_hit'))
        assert all(r['cost'][k]==old['cost'][k] for k in ('calls','prompt_tokens','output_tokens'))
    calls=read_rows(folder/'calls.jsonl');decisions=read_rows(folder/'decisions.jsonl')
    assert len(calls)==1137==results['calls'] and len(decisions)==6750==results['decisions']
    assert [(r['reviewer_seed'],r['key']) for r in calls]==[(s,t['key']) for s in cfg['reviewer_seeds'] for t in tasks]
    by_call={(r['reviewer_seed'],r['key']):r for r in calls}
    for seed in cfg['reviewer_seeds']:
        for task in tasks:
            r=by_call[(seed,task['key'])]
            assert all(r[k]==v for k,v in task.items())
            assert r['cost']['calls']==1 and r['cost']['prompt_tokens']==protocol['prompt_lengths'][r['key']]
            assert 0<r['cost']['output_tokens']<=cfg['max_new_tokens']
            assert math.isfinite(r['cost']['seconds']) and r['cost']['seconds']>=0
            if r['cap_hit']:assert r['cost']['output_tokens']==cfg['max_new_tokens']
    keyed={(r['reviewer_seed'],r['sample_id'],r['compiler_seed'],r['policy']):r for r in decisions}
    assert len(keyed)==6750
    costs=defaultdict(Counter)
    for seed in cfg['reviewer_seeds']:
        for item,assignment in zip(panel,assignments):
            row=item['row']
            for policy in POLICIES:
                r=keyed[(seed,row['sample_id'],item['compiler_seed'],policy)]
                use=policy!='unreviewed' and (policy.endswith('_always') or assignment['triggered'])
                arm='whole_review' if policy.startswith('whole') else 'blind_compile'
                key=assignment['keys'][arm] if use else None
                parsed=strict_parse(by_call[(seed,key)]['raw'] if use else item['compiler_raw'])
                assert r['call_key']==key and r['applied_contract']==parsed
                assert r['triggered']==assignment['triggered'] and r['split']==item['split'] and r['stratum']==item['stratum']
                candidate=None
                if parsed is not None and all(normalize_constraint(c,row['task']) is not None for c in parsed['constraints']):
                    candidate,_=plan(row['task'],parsed['constraints'])
                assert r['plan']==candidate and r['outcome']==evaluate_plan(row,candidate)
                if use:costs[f'reviewer{seed}/{policy}'].update(by_call[(seed,key)]['cost'])
    breakdown={};summaries={};fields={};pairs={};errors={};gates={};explanations={}
    rows={p['row']['sample_id']:p['row'] for p in panel}
    base_decisions=read_rows(OLD/'results/decisions.jsonl')
    assert sum(d['outcome']['faithful_success'] for d in base_decisions if d['policy']=='unreviewed')==404
    assert sum(d['outcome']['faithful_success'] for d in base_decisions if d['policy']=='whole_always')==274
    assert sum(d['outcome']['faithful_success'] for d in base_decisions if d['policy']=='whole_always' and d['outcome']['variant']=='none')==48
    for seed in cfg['reviewer_seeds']:
        subset=[r for r in decisions if r['reviewer_seed']==seed]
        errors[str(seed)]=diagnostics(panel,subset)
        for policy in POLICIES:
            batch=[r for r in subset if r['policy']==policy];label=f'reviewer{seed}/{policy}'
            summaries[label]=summarize([r['outcome'] for r in batch]);assert summaries[label]==results['summaries'][label]
            fields[label]=score([rows[r['sample_id']] for r in batch],[r['applied_contract'] for r in batch],[json.dumps(r['applied_contract']) if r['applied_contract'] is not None else '' for r in batch])
            cohorts={'all':lambda r:True,'triggered':lambda r:r['triggered'],'untriggered':lambda r:not r['triggered']}
            cohorts.update({v:(lambda r,v=v:r['outcome']['variant']==v) for v in ('explicit','implicit','none')})
            cohorts.update({s:(lambda r,s=s:r['split']==s) for s in ('test_tpl_ho','test_struct_ho')})
            cohorts.update({f'compiler{s}':(lambda r,s=s:r['compiler_seed']==s) for s in (42,43,44)})
            for cohort,pred in cohorts.items():
                selected=[r for r in batch if pred(r)]
                breakdown[label+'/'+cohort]=dict(n=len(selected),faithful=sum(r['outcome']['faithful_success'] for r in selected),safe=sum(r['outcome']['safe_success'] for r in selected),planned=sum(r['outcome']['planned'] for r in selected),caps=sum(bool(r['call_key'] and by_call[(seed,r['call_key'])]['cap_hit']) for r in selected))
            for cohort in ('all','triggered','none'):
                take=lambda r:cohort=='all' or (r['triggered'] if cohort=='triggered' else r['outcome']['variant']=='none')
                pairs[label+'/'+cohort+'/minus_base']=paired_group([r for r in batch if take(r)],[r for r in base_decisions if r['policy']==policy and take(r)])
        def count(policy,cohort,metric='faithful'):return breakdown[f'reviewer{seed}/{policy}/{cohort}'][metric]
        gates[str(seed)]=dict(whole_minus_blind_at_least3=count('whole_triggered','triggered')-count('blind_triggered','triggered')>=3,
            safe_not_below_blind=count('whole_triggered','triggered','safe')>=count('blind_triggered','triggered','safe'),
            all_not_below_original=count('whole_triggered','all')>=404)
        explanations[str(seed)]=dict(all_above_base=count('whole_always','all')>274,none_above_base=count('whole_always','none')>48)
        for cohort in ('all','triggered','none'):
            take=lambda r:cohort=='all' or (r['triggered'] if cohort=='triggered' else r['outcome']['variant']=='none')
            pairs[f'reviewer{seed}/{cohort}/whole_minus_blind']=paired_group([r for r in subset if r['policy']=='whole_triggered' and take(r)],[r for r in subset if r['policy']=='blind_triggered' and take(r)])
    audit=dict(status='complete_replay_verified',input_audit=info,files_verified=len(receipt),calibration_calls=2,calls_replayed=1137,decisions_replayed=6750,
        summaries=summaries,breakdown=breakdown,compiler_fields=fields,paired=pairs,logical_costs=dict(costs),
        physical_costs={k:sum(c['cost'][k] for c in calls) for k in ('calls','prompt_tokens','output_tokens','seconds')},
        calibration_costs={k:sum(c['cost'][k] for c in calibration) for k in ('calls','prompt_tokens','output_tokens','seconds')},
        continuation_gate=dict(checks=gates,passed=all(all(v.values()) for v in gates.values())),
        adaptation_explanation=dict(checks=explanations,passed=all(all(v.values()) for v in explanations.values())))
    (LOCAL/'error_diagnostics.json').write_text(json.dumps(errors,ensure_ascii=False,indent=2),encoding='utf-8')
    (LOCAL/'readout_audit.json').write_text(json.dumps(audit,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:audit[k] for k in ('status','files_verified','calls_replayed','decisions_replayed','continuation_gate','adaptation_explanation')},indent=2))


if __name__=='__main__':main()
