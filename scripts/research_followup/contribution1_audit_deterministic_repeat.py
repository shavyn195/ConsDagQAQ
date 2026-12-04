"""Independently verify deterministic repeat weights, training records and outputs."""
import argparse
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import random
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
from common import evaluate_plan,paired,public_row,read_rows,sha,summarize
from contribution1_audit_fair_controls import load_json,totals,write_json
from contribution1_audit_seed_replication import audit_inputs,details
from audit_planner_learning_readout import original_parser
from audit_matched_planner_readout import interaction_ci
from format_recovery import explicit_messages

LOCAL=ROOT/'outputs/contribution1_deterministic_repeat_20261127_v1'
CONFIG=ROOT/'configs/contribution1_deterministic_repeat_20261127.json'
PRIOR=ROOT/'outputs/contribution1_seed_replication_20261127_v1/results'
TOKENIZER=ROOT/'outputs/contribution2_resource_credit_20261127_v2/tokenizer'
MODES=('raw','contract')
ARMS=('raw_sft/raw','raw_sft/contract','contract_sft/raw','contract_sft/contract')


def main():
    p=argparse.ArgumentParser();p.add_argument('--folder',type=Path,default=LOCAL/'results');p.add_argument('--inputs-only',action='store_true')
    args=p.parse_args();folder=args.folder;cfg=load_json(CONFIG)
    _,prior,rows,panel,cache,inputs,render,encode,prior_input_audit=audit_inputs(PRIOR,TOKENIZER)
    receipt=load_json(folder/'snapshot_receipt.json' if args.inputs_only else LOCAL/'receipt.json')
    for name,digest in receipt.items():assert sha(folder/name)==digest,name
    deployment=load_json(LOCAL/'deployment.json')
    with zipfile.ZipFile(LOCAL/'run_source_bytes.zip') as z:
        for name,digest in deployment['source_sha256'].items():assert hashlib.sha256(z.read(name)).hexdigest()==digest
        assert json.loads(z.read(CONFIG.relative_to(ROOT).as_posix()))==cfg
    protocol=load_json(folder/'protocol.json')
    assert protocol['config']==cfg and protocol['config_sha256']==sha(CONFIG)
    for name,digest in protocol['source_sha256'].items():
        assert digest==deployment['source_sha256']['scripts/research_followup/'+name]
        assert sha(Path(__file__).with_name(name))==digest
    for name,digest in cfg['replication_receipt'].items():assert sha(PRIOR/name)==digest
    assert protocol['input_sha256']==prior['input_sha256'] and protocol['data_sha256']==prior['data_sha256']
    assert protocol['model_sha256']==prior['model_sha256'] and protocol['initial_adapter_sha256']==prior['initial_adapter_sha256']
    assert protocol['eval_sample_ids']==prior['independent_sample_ids'] and protocol['train_sample_ids']==prior['train_sample_ids']
    assert cfg['deterministic_algorithms'] and cfg['training_sdpa_backend']=='math' and cfg['cublas_workspace_config']==':4096:8'
    assert cfg['training_cells']==[dict(label='repeatA43',order_seed=43,torch_seed=43,calibration=True),dict(label='repeatB43',order_seed=43,torch_seed=43,calibration=False)]
    assert cfg['training_inputs']==list(MODES)
    for seed in (42,43):
        order=list(prior['train_sample_ids']);random.Random(seed).shuffle(order)
        assert protocol['planned_orders'][str(seed)]==order
    assert protocol['new_auxiliary_calls']==0 and protocol['expected_new_evaluations']==288
    for name in ('shared_planner_sft.py','common.py','format_recovery.py'):
        assert protocol['source_sha256'][name]==prior['source_sha256'][name]
    info=dict(status='inputs_verified',prior_training_input_audit=prior_input_audit,used_training_representations=192,
        source_files_verified=len(deployment['source_sha256']),new_auxiliary_calls=0,expected_evaluations=288,config_sha256=sha(CONFIG))
    if args.inputs_only:
        write_json(LOCAL/'input_audit.json',info);print(json.dumps(dict(status=info['status'],representations=192,source_files=19)));return
    assert not (folder/'failure.json').exists()
    done=load_json(folder/'completion.json');results=load_json(folder/'results.json')
    assert done['status']==results['status']=='complete'
    assert done['results_sha256']==sha(folder/'results.json') and done['calls_sha256']==sha(folder/'calls.jsonl')
    assert results['calls']==288 and results['new_auxiliary_calls']==0
    trained={};runtime={};steps_by_arm={}
    for trial in ('repeatA43','repeatB43'):
        for mode in MODES:
            label=f'{trial}/{mode}_sft';dest=folder/label
            t=load_json(dest/'training.json');steps=read_rows(dest/'train_steps.jsonl');r=load_json(dest/'runtime.json')
            assert t['status']=='complete' and t['steps']==t['planned_steps']==len(steps)==24
            assert t['examples_seen']==96 and t['trainable_parameters']==11796480
            assert [sid for step in steps for sid in step['sample_ids']]==protocol['planned_orders']['43']
            tokens=dict(prompt=0,completion=0)
            for i,step in enumerate(steps):
                assert step['step']==i+1 and len(step['sample_ids'])==4
                assert all(math.isfinite(step[k]) and step[k]>=0 for k in ('loss','grad_norm','seconds','elapsed_seconds'))
                for sid in step['sample_ids']:
                    item=inputs[(mode,sid)];tokens['prompt']+=item['prompt_tokens'];tokens['completion']+=len(item['answer_ids'])
                assert step['tokens']==tokens
            assert t['tokens']==tokens
            assert {f.name:sha(f) for f in (dest/'adapter').iterdir() if f.is_file()}==t['adapter_sha256']
            assert r['deterministic'] is True and r['cublas']==':4096:8' and r['training_sdpa']=='math' and r['attn']=='sdpa'
            trained[label]=t;runtime[label]=r;steps_by_arm[label]=steps
    assert trained==results['training']
    # Read actual tensor values independently of the server's Torch equality log.
    import numpy as np
    from safetensors.numpy import load_file
    pairs={};logged=load_json(folder/'calibration.json')
    assert logged==results['calibration'] and len(logged)==2
    for mode in MODES:
        la=f'repeatA43/{mode}_sft';lb=f'repeatB43/{mode}_sft'
        left=load_file(str(folder/la/'adapter/adapter_model.safetensors'))
        right=load_file(str(folder/lb/'adapter/adapter_model.safetensors'))
        assert left.keys()==right.keys() and len(left)==288
        assert all(np.array_equal(left[k],right[k]) and left[k].dtype==right[k].dtype for k in left)
        assert runtime[la]==runtime[lb]
        a,b=steps_by_arm[la],steps_by_arm[lb]
        assert all(x['loss']==y['loss'] and x['grad_norm']==y['grad_norm'] and x['tokens']==y['tokens'] for x,y in zip(a,b))
        logged_pair=logged[lb]
        assert logged_pair['exact_weight_match'] and logged_pair['tensors']==288 and logged_pair['max_abs_weight_difference']==0
        assert logged_pair['max_loss_difference']==0
        assert logged_pair['new_adapter_sha256']==trained[lb]['adapter_sha256'] and logged_pair['old_adapter_sha256']==trained[la]['adapter_sha256']
        pairs[mode]=dict(tensors=288,exact_weights=True,exact_step_losses_and_grad_norms=True,exact_runtime_rng_snapshots=True)
    calls=read_rows(folder/'calls.jsonl');expected={(r['sample_id'],'repeatB43/'+arm) for r in panel for arm in ARMS}
    assert len(calls)==288 and len({(r['sample_id'],r['arm']) for r in calls})==288
    assert {(r['sample_id'],r['arm']) for r in calls}==expected
    parser,parser_sha=original_parser();grouped=defaultdict(list)
    for call in calls:
        assert call['order_seed']==call['torch_seed']==43 and call['cohort']=='independent'
        row=rows[call['sample_id']];condition=call['arm'].split('/')[-1]
        aux=None if condition=='raw' else cache[(row['sample_id'],condition)]['raw']
        messages=explicit_messages(row,aux);assert call['messages']==messages
        assert call['cost']['calls']==1 and call['cost']['prompt_tokens']==len(encode(render(messages)))
        assert 0<call['cost']['output_tokens']<=384 and math.isfinite(call['cost']['seconds']) and call['cost']['seconds']>=0
        if call['cap_hit']:assert call['cost']['output_tokens']==384
        candidate=parser(call['raw'],public_row(row));assert call['plan']==candidate and call['outcome']==evaluate_plan(row,candidate)
        grouped[call['arm'].split('/',1)[1]].append(call)
    old=[r for r in read_rows(PRIOR/'calls.jsonl') if r['seed']==43 and r['arm'].split('/',1)[1] in ARMS]
    assert len(old)==288
    for call in old:
        row=rows[call['sample_id']];candidate=parser(call['raw'],public_row(row))
        assert candidate==call['plan'] and evaluate_plan(row,candidate)==call['outcome']
    outcomes={arm:[r['outcome'] for r in records] for arm,records in grouped.items()}
    summaries={arm:summarize(o) for arm,o in outcomes.items()}
    for arm,s in summaries.items():assert results['arms']['repeatB43/'+arm]==s
    costs={}
    for arm,records in grouped.items():
        auxiliary=[] if arm.endswith('/raw') else [cache[(r['sample_id'],'contract')] for r in records]
        costs[arm]=dict(planner=totals(records),auxiliary=totals(auxiliary),total=totals(records+auxiliary))
    audit=dict(status='complete_replay_verified',input_audit=info,files_verified=len(receipt),pairs=pairs,runtime=runtime,
        records_replayed=288,old_records_replayed=288,training=trained,parser_sha256=parser_sha,summaries=summaries,
        paired_matched_minus_raw=paired(outcomes['contract_sft/contract'],outcomes['raw_sft/raw']),
        interface_interaction=interaction_ci(outcomes,'sft'),
        same_arm_vs_old43={arm:paired(o,[r['outcome'] for r in old if r['arm']=='seed43/'+arm]) for arm,o in outcomes.items()},
        breakdown={arm:details(rs,rows) for arm,rs in grouped.items()},system_costs=costs,
        caveats=['Same-process paired repeats; not independent process/machine reproducibility.',
                 'Numerical execution bundle changed; not a single-backend causal ablation.',
                 'One seed43 and exposed dev; not a new method superiority or final confirmation.',
                 'Historical fixed-weight evaluations remain valid, pure seed and numerical variability were confounded.'])
    write_json(LOCAL/'readout_audit.json',audit)
    print(json.dumps(dict(status=audit['status'],pairs=pairs,summaries=summaries,old43_deltas=audit['same_arm_vs_old43']),indent=2))


if __name__=='__main__':main()
