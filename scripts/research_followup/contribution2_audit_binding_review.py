"""CPU-only provenance, prompt, projection and outcome audit of frozen v6 review."""
from collections import Counter, defaultdict
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
import zipfile
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
from common import read_rows,sha,evaluate_plan,summarize
from contribution2_binding_review import (SEEDS,SPLITS,POLICIES,select_panel,tasks_for,
    applied_contract,invalid,write_json)
from contribution2_audit_tokenizer import FrozenFastTokenizer
from partial_contract import split_contract
from run_e1 import strict_parse,score
from trust_env import normalize_constraint,plan

LOCAL=ROOT/'outputs/contribution2_binding_review_20261127_v1'
CONFIG=ROOT/'configs/contribution2_binding_review_20261127.json'
TOKENIZER=LOCAL/'base_tokenizer'
load=lambda p:json.loads(Path(p).read_text(encoding='utf-8'))


def paired_group(left,right,*,metric='faithful_success'):
    """Ratio bootstrap retains all compiler seeds and unequal triggered group sizes."""
    import numpy as np
    keyed=lambda r:(r['sample_id'],r['compiler_seed'])
    right={keyed(r):r for r in right};groups=defaultdict(list);wins=losses=0
    assert len(left)==len(right)
    for a in left:
        b=right[keyed(a)];d=int(a['outcome'][metric])-int(b['outcome'][metric])
        groups[a['outcome']['group_id']].append(d);wins+=d>0;losses+=d<0
    if not left:return None
    sums=np.array([sum(v) for v in groups.values()]);sizes=np.array([len(v) for v in groups.values()])
    rng=np.random.default_rng(20261127);means=[]
    for _ in range(20):
        idx=rng.integers(len(sums),size=(500,len(sums)))
        means.extend(sums[idx].sum(1)/sizes[idx].sum(1))
    return dict(n=len(left),groups=len(groups),wins=int(wins),losses=int(losses),delta=float(sums.sum()/sizes.sum()),
                ci95=[float(v) for v in np.quantile(means,[.025,.975])],
                note='Exploratory group bootstrap; dependent E/I/N and compiler-seed records retained within group.')


def main():
    p=argparse.ArgumentParser();p.add_argument('--inputs-only',action='store_true');a=p.parse_args()
    folder=LOCAL/('preflight' if a.inputs_only else 'results')
    cfg=load(CONFIG);protocol=load(folder/'protocol.json');deployment=load(LOCAL/'deployment.json')
    receipt=load(folder/'snapshot_receipt.json' if a.inputs_only else LOCAL/'receipt.json')
    for name,digest in receipt.items():assert sha(folder/name)==digest,name
    with zipfile.ZipFile(LOCAL/'run_source_bytes.zip') as archive:
        for name,digest in deployment['source_sha256'].items():
            assert hashlib.sha256(archive.read(name)).hexdigest()==digest,name
            assert sha(ROOT/name)==digest,name
    assert protocol['config']==cfg and protocol['config_sha256']==sha(CONFIG)
    for name,digest in protocol['source_sha256'].items():assert deployment['source_sha256'][name]==digest,name
    old_receipt=load(ROOT/'outputs/v6_4b_recovery_20261126/receipt.json')['sha256']
    rows={s:read_rows(ROOT/f'data/processed_v6/{s}.jsonl') for s in SPLITS}
    predictions={}
    for name,digest in cfg['source_inputs'].items():
        if name.startswith('data/'):
            assert sha(ROOT/name)==digest
        else:
            seed=int(name.split('-seed')[1].split('/')[0]);split=Path(name).stem
            local=ROOT/f'outputs/v6_4b_recovery_20261126/seed{seed}/trained_predictions/{split}.jsonl'
            assert digest==sha(local)==old_receipt[f'seed{seed}/trained_predictions/{split}.jsonl']
            predictions[(split,seed)]=read_rows(local)
    panel,selection=select_panel(rows,predictions,salt=cfg['selection_salt'],controls_per_split=cfg['controls_per_split'])
    assert panel==read_rows(ROOT/cfg['panel']) and sha(ROOT/cfg['panel'])==cfg['panel_sha256']
    assert selection==load(ROOT/cfg['selection'])==protocol['selection']
    assert sha(ROOT/cfg['selection'])==cfg['selection_sha256']
    tasks,assignments=tasks_for(panel)
    assert assignments==protocol['assignments']==load(LOCAL/'planned_assignments.json')
    assert len(tasks)==437==cfg['expected_unique_calls'] and len(panel)==450==cfg['expected_contexts']
    assert sum(x['triggered'] for x in assignments)==29
    for split in SPLITS:
        assert len(selection['groups'][split]['controls'])==12
    assert cfg['model_sha256']==load(ROOT/'outputs/v6_4b_recovery_20261126/seed42/provenance.json')['model_sha256']
    for name in ('tokenizer.json','tokenizer_config.json'):
        assert sha(TOKENIZER/name)==cfg['model_sha256'][name],name
    from jinja2.sandbox import ImmutableSandboxedEnvironment
    template=ImmutableSandboxedEnvironment(trim_blocks=True,lstrip_blocks=True).from_string(load(TOKENIZER/'tokenizer_config.json')['chat_template'])
    tokenizer=FrozenFastTokenizer(TOKENIZER)
    for task in tasks:
        rendered=template.render(messages=task['messages'],add_generation_prompt=True,enable_thinking=False)
        length=len(tokenizer.backend.encode(rendered,add_special_tokens=False).ids)
        assert length==protocol['prompt_lengths'][task['key']]
        assert length+cfg['max_new_tokens']<=cfg['max_prompt_tokens']
    info=dict(status='inputs_verified',source_files=len(deployment['source_sha256']),contexts=450,groups=50,
              unique_calls=437,triggered=29,max_prompt_tokens=max(protocol['prompt_lengths'].values()),config_sha256=sha(CONFIG))
    if a.inputs_only:
        write_json(LOCAL/'input_audit.json',info);print(json.dumps(info));return
    assert not (folder/'failure.json').exists()
    done=load(folder/'completion.json');results=load(folder/'results.json')
    assert done['status']==results['status']=='complete'
    for name in ('results','calls','decisions'):
        extension='json' if name=='results' else 'jsonl'
        assert done[name+'_sha256']==sha(folder/f'{name}.{extension}')
    dependency=ROOT/'outputs/contribution1_balanced_holdout_20261127_v1'
    assert load(dependency/'readout_audit.json')['status']=='complete_replay_verified'
    assert load(folder/'dependency_verified.json')['completion_sha256']==sha(dependency/'results/completion.json')
    calls=read_rows(folder/'calls.jsonl');by_key={c['key']:c for c in calls}
    assert len(calls)==len(by_key)==len(tasks)==results['calls']
    assert [c['key'] for c in calls]==[t['key'] for t in tasks]
    for task,call in zip(tasks,calls):
        assert all(call[k]==v for k,v in task.items())
        assert call['cost']['calls']==1 and call['cost']['prompt_tokens']==protocol['prompt_lengths'][call['key']]
        assert 0<call['cost']['output_tokens']<=cfg['max_new_tokens']
        assert math.isfinite(call['cost']['seconds']) and call['cost']['seconds']>=0
        if call['cap_hit']:assert call['cost']['output_tokens']==cfg['max_new_tokens']
    decisions=read_rows(folder/'decisions.jsonl');keyed={(r['sample_id'],r['compiler_seed'],r['policy']):r for r in decisions}
    assert len(decisions)==len(keyed)==450*len(POLICIES)
    original_rows={r['sample_id']:r for split in rows.values() for r in split};costs=defaultdict(lambda:Counter())
    for item,assignment in zip(panel,assignments):
        row=item['row'];before=strict_parse(item['compiler_raw'])
        view=split_contract(item['compiler_raw'],row['task'])
        for policy in POLICIES:
            record=keyed[(row['sample_id'],item['compiler_seed'],policy)]
            use=policy!='unreviewed' and (policy.endswith('_always') or bool(view['unknown']))
            arm={'whole_triggered':'whole_review','whole_always':'whole_review','blind_triggered':'blind_compile','blind_always':'blind_compile'}.get(policy,policy)
            call_key=assignment['keys'][arm] if use else None
            applied,fallback=applied_contract(item['compiler_raw'],by_key[call_key]['raw'],arm,row['task']) if use else (before,False)
            assert record['call_key']==call_key and record['applied_contract']==applied and record['fallback']==fallback
            assert record['triggered']==bool(view['unknown']) and record['stratum']==item['stratum'] and record['split']==item['split']
            # Check preservation directly, independently of the projection routine.
            if use and arm=='unresolved_bindings' and not fallback and view['envelope_valid']:
                original=json.loads(item['compiler_raw'])
                assert applied['query_state']==original['query_state']
                assert len(applied['constraints'])==len(original['constraints'])
                for known in view['known']:assert applied['constraints'][known['index']]==known['raw']
            candidate=None
            if applied is not None and all(normalize_constraint(c,row['task']) is not None for c in applied['constraints']):
                candidate,_=plan(row['task'],applied['constraints'])
            assert candidate==record['plan'] and evaluate_plan(row,candidate)==record['outcome']
            if use:costs[f'seed{item["compiler_seed"]}/{policy}'].update(by_key[call_key]['cost'])
    summaries={}
    breakdown={};fields={}
    for seed in SEEDS:
        for policy in POLICIES:
            label=f'seed{seed}/{policy}';batch=[r for r in decisions if r['compiler_seed']==seed and r['policy']==policy]
            summaries[label]=summarize([r['outcome'] for r in batch]);assert summaries[label]==results['summaries'][label]
            fields[label]=score([original_rows[r['sample_id']] for r in batch],[r['applied_contract'] for r in batch],
                               [json.dumps(r['applied_contract']) if r['applied_contract'] is not None else '' for r in batch])
            for cohort,predicate in {'all':lambda r:True,'triggered':lambda r:r['triggered'],'untriggered':lambda r:not r['triggered'],
                'explicit':lambda r:r['outcome']['variant']=='explicit','implicit':lambda r:r['outcome']['variant']=='implicit',
                'none':lambda r:r['outcome']['variant']=='none','tpl':lambda r:r['split']=='test_tpl_ho',
                'struct':lambda r:r['split']=='test_struct_ho','control_groups':lambda r:r['stratum']=='public_valid_control'}.items():
                selected=[r for r in batch if predicate(r)]
                breakdown[label+'/'+cohort]=dict(n=len(selected),faithful=sum(r['outcome']['faithful_success'] for r in selected),
                    safe=sum(r['outcome']['safe_success'] for r in selected),planned=sum(r['outcome']['planned'] for r in selected),
                    fallback=sum(r['fallback'] for r in selected),caps=sum(bool(r['call_key'] and by_key[r['call_key']]['cap_hit']) for r in selected))
    pairs={}
    for cohort in ('all','triggered','none'):
        take=lambda r:cohort=='all' or (r['triggered'] if cohort=='triggered' else r['outcome']['variant']=='none')
        for baseline in ('unreviewed','invalid_fields','whole_triggered','blind_triggered'):
            for seed in (*SEEDS,'pooled'):
                subset=[r for r in decisions if take(r) and (seed=='pooled' or r['compiler_seed']==seed)]
                pairs[f'{cohort}/seed{seed}/binding_minus_{baseline}']=paired_group(
                    [r for r in subset if r['policy']=='unresolved_bindings'],[r for r in subset if r['policy']==baseline])
    total=lambda policy,metric,triggered=False:sum(r['outcome'][metric] for r in decisions if r['policy']==policy and (not triggered or r['triggered']))
    checks=dict(binding_minus_field_at_least3=total('unresolved_bindings','faithful_success',True)-total('invalid_fields','faithful_success',True)>=3,
        faithful_not_below_whole=total('unresolved_bindings','faithful_success',True)>=total('whole_triggered','faithful_success',True),
        safe_not_below_whole=total('unresolved_bindings','safe_success',True)>=total('whole_triggered','safe_success',True),
        all_not_below_unreviewed=total('unresolved_bindings','faithful_success')>=total('unreviewed','faithful_success'))
    audit=dict(status='complete_replay_verified',input_audit=info,files_verified=len(receipt),calls_replayed=len(calls),decisions_replayed=len(decisions),
        summaries=summaries,breakdown=breakdown,compiler_fields=fields,paired=pairs,logical_review_costs=dict(costs),
        physical_generation_costs={k:sum(c['cost'][k] for c in calls) for k in ('calls','prompt_tokens','output_tokens','seconds')},
        development_gate=dict(checks=checks,passed=all(checks.values())),
        caveats=['Error-stratified exposed synthetic v6 panel, not population error rate or independent human confirmation.',
                 'Compiler costs unavailable per row; only reviewer increments and logical call counts, no end-to-end speedup.',
                 'Prompt deduplication retains correlation; no new training and no novelty claim.'])
    write_json(LOCAL/'readout_audit.json',audit)
    print(json.dumps(dict(status=audit['status'],files_verified=len(receipt),calls=len(calls),decisions=len(decisions),development_gate=audit['development_gate']),indent=2))


if __name__=='__main__':main()
