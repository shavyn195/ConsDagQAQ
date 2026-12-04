"""Audit batch coverage intervention and all fixed-RNG43 paired controls."""
import argparse
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import random
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from common import evaluate_plan, paired, public_row, read_rows, sha, summarize
from contribution1_audit_fair_controls import load_json, totals, write_json
from contribution1_audit_seed_replication import audit_inputs, details
from audit_planner_learning_readout import original_parser
from audit_matched_planner_readout import interaction_ci
from format_recovery import explicit_messages

LOCAL = ROOT / 'outputs/contribution1_balanced_schedule_20261127_v1'
REFERENCE = ROOT / 'outputs/contribution1_deterministic_repeat_20261127_v1'
CROSS = ROOT / 'outputs/contribution1_deterministic_cross_20261127_v1'
PRIOR = ROOT / 'outputs/contribution1_seed_replication_20261127_v1/results'
CONFIG = ROOT / 'configs/contribution1_balanced_schedule_20261127.json'
TOKENIZER = ROOT / 'outputs/contribution2_resource_credit_20261127_v2/tokenizer'
MODES = ('raw', 'contract')
ARMS = tuple(f'{m}_sft/{c}' for m in MODES for c in MODES)
CELLS = ((42, 42), (42, 43), (43, 42), (43, 43))


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--folder', type=Path, default=LOCAL / 'results')
    p.add_argument('--inputs-only', action='store_true')
    args = p.parse_args()
    folder = args.folder
    cfg = load_json(CONFIG)
    _, prior, rows, panel, cache, inputs, render, encode, input_info = audit_inputs(PRIOR, TOKENIZER)
    receipt = load_json(folder / 'snapshot_receipt.json' if args.inputs_only else LOCAL / 'receipt.json')
    for name, digest in receipt.items():
        assert sha(folder / name) == digest, name
    deployment = load_json(LOCAL / 'deployment.json')
    with zipfile.ZipFile(LOCAL / 'run_source_bytes.zip') as archive:
        for name, digest in deployment['source_sha256'].items():
            assert hashlib.sha256(archive.read(name)).hexdigest() == digest, name
        assert json.loads(archive.read(CONFIG.relative_to(ROOT).as_posix())) == cfg
    protocol = load_json(folder / 'protocol.json')
    assert protocol['config'] == cfg and protocol['config_sha256'] == sha(CONFIG)
    for name, digest in protocol['source_sha256'].items():
        assert deployment['source_sha256']['scripts/research_followup/' + name] == digest
        assert sha(Path(__file__).with_name(name)) == digest, name
    for name, digest in cfg['replication_receipt'].items():
        assert sha(PRIOR / name) == digest, name
    for key in ('input_sha256', 'data_sha256', 'model_sha256', 'initial_adapter_sha256', 'train_sample_ids'):
        assert protocol[key] == prior[key], key
    assert protocol['eval_sample_ids'] == prior['independent_sample_ids']
    expected_cells = [dict(label='calibration43', order_seed=43, torch_seed=43, calibration=True)] + [
        dict(label=f'balanced{o}', order_seed=o, torch_seed=43, calibration=False) for o in (42, 43)]
    assert cfg['training_cells'] == expected_cells and cfg['training_inputs'] == list(MODES)
    assert cfg['deterministic_algorithms'] and cfg['training_sdpa_backend'] == 'math'
    assert cfg['cublas_workspace_config'] == ':4096:8'
    assert protocol['new_auxiliary_calls'] == 0 and protocol['expected_new_evaluations'] == 576
    def bucket(sid):
        constraints = rows[sid]['gold']['constraints']
        return 'none' if not constraints else 'resource' if any(c['type'] in ('budget','deadline') for c in constraints) else 'nonresource'
    from collections import Counter
    categories = ('none','resource','nonresource')
    schedule_audit = {}
    for cell in cfg['training_cells']:
        original = list(prior['train_sample_ids']); random.Random(cell['order_seed']).shuffle(original)
        actual = protocol['planned_orders'][cell['label']]
        assert Counter(actual) == Counter(original) and all(rows[s]['subset']=='train' for s in actual)
        if cell['calibration']:
            assert actual == original
        else:
            queues = {c:[s for s in original if bucket(s)==c] for c in categories}
            extras = {c:len(q)-24 for c,q in queues.items()}; used = Counter(); reconstructed=[]
            assert extras == dict(none=8,resource=4,nonresource=12)
            for i in range(24):
                extra = max((c for c in categories if used[c]<extras[c]),key=lambda c:(i+1)*extras[c]-24*used[c]);used[extra]+=1
                slots=list(categories)+[extra];slots=slots[i%4:]+slots[:i%4]
                reconstructed.extend(queues[c].pop(0) for c in slots)
                assert {bucket(s) for s in actual[i*4:(i+1)*4]} == set(categories)
            assert reconstructed == actual and not any(queues.values())
            for c in categories:
                assert [s for s in actual if bucket(s)==c] == [s for s in original if bucket(s)==c]
        schedule_audit[cell['label']] = dict(examples=len(actual),category_counts=dict(Counter(bucket(s) for s in actual)),per_batch_coverage=not cell['calibration'])
    for name,digest in cfg['cross_receipt'].items():assert sha(CROSS/'results'/name)==digest,name
    assert load_json(CROSS/'readout_audit.json')['status']=='complete_replay_verified'
    info = dict(status='inputs_verified', prior_input_audit=input_info, used_training_representations=192,
                source_files_verified=len(deployment['source_sha256']), expected_new_evaluations=576,
                new_auxiliary_calls=0, config_sha256=sha(CONFIG),schedule=schedule_audit)
    if args.inputs_only:
        write_json(LOCAL / 'input_audit.json', info)
        print(json.dumps({k: v for k, v in info.items() if k != 'prior_input_audit'}))
        return

    assert not (folder / 'failure.json').exists()
    done = load_json(folder / 'completion.json')
    results = load_json(folder / 'results.json')
    assert done['status'] == results['status'] == 'complete'
    assert done['results_sha256'] == sha(folder / 'results.json') and done['calls_sha256'] == sha(folder / 'calls.jsonl')
    assert results['calls'] == 576 and results['new_auxiliary_calls'] == 0
    ref = REFERENCE / 'results'
    for name, digest in load_json(REFERENCE / 'receipt.json').items():
        assert sha(ref / name) == digest, name
    assert load_json(REFERENCE / 'readout_audit.json')['status'] == 'complete_replay_verified'
    ref_protocol = load_json(ref / 'protocol.json')
    assert ref_protocol['config_sha256'] == cfg['expected_calibration_config_sha256']
    dependency = load_json(folder / 'dependency_verified.json')
    assert dependency == {key + '_sha256': sha(ref / (key + '.json')) for key in ('completion', 'protocol', 'calibration')}
    for key in ('model', 'epochs', 'learning_rate', 'lora_rank', 'lora_alpha', 'lora_dropout', 'target_modules',
                'gradient_accumulation_steps', 'weight_decay', 'gradient_checkpointing', 'initial_planner_adapter',
                'max_new_tokens', 'max_seq_len', 'deterministic_algorithms', 'training_sdpa_backend', 'cublas_workspace_config'):
        assert cfg[key] == ref_protocol['config'][key], key
    assert all(x['exact_weight_match'] for x in load_json(ref / 'calibration.json').values())
    trained, runtime, steps_by_arm = {}, {}, {}
    for cell in cfg['training_cells']:
        for mode in MODES:
            label = cell['label'] + '/' + mode + '_sft'
            dest = folder / label
            t, steps, run = load_json(dest / 'training.json'), read_rows(dest / 'train_steps.jsonl'), load_json(dest / 'runtime.json')
            assert t['status'] == 'complete' and t['steps'] == t['planned_steps'] == len(steps) == 24
            assert t['examples_seen'] == 96 and t['trainable_parameters'] == 11796480
            assert [sid for step in steps for sid in step['sample_ids']] == protocol['planned_orders'][cell['label']]
            tokens = dict(prompt=0, completion=0)
            for i, step in enumerate(steps):
                assert step['step'] == i + 1 and len(step['sample_ids']) == 4
                assert all(math.isfinite(step[k]) and step[k] >= 0 for k in ('loss', 'grad_norm', 'seconds', 'elapsed_seconds'))
                for sid in step['sample_ids']:
                    item = inputs[(mode, sid)]
                    tokens['prompt'] += item['prompt_tokens']
                    tokens['completion'] += len(item['answer_ids'])
                assert step['tokens'] == tokens
            assert t['tokens'] == tokens
            assert {f.name: sha(f) for f in (dest / 'adapter').iterdir() if f.is_file()} == t['adapter_sha256']
            assert run['deterministic'] is True and run['cublas'] == ':4096:8' and run['training_sdpa'] == 'math' and run['attn'] == 'sdpa'
            trained[label], runtime[label], steps_by_arm[label] = t, run, steps
    assert trained == results['training']
    import numpy as np
    from safetensors.numpy import load_file
    calibration = load_json(folder / 'calibration.json')
    assert calibration == results['calibration'] and len(calibration) == 2
    for mode in MODES:
        label = 'calibration43/' + mode + '_sft'
        previous = ref / ('repeatB43/' + mode + '_sft')
        left = load_file(str(folder / label / 'adapter/adapter_model.safetensors'))
        right = load_file(str(previous / 'adapter/adapter_model.safetensors'))
        assert left.keys() == right.keys() and len(left) == 288
        assert all(np.array_equal(left[k], right[k]) and left[k].dtype == right[k].dtype for k in left)
        assert runtime[label] == load_json(previous / 'runtime.json')
        assert all(x['loss'] == y['loss'] and x['grad_norm'] == y['grad_norm'] and x['tokens'] == y['tokens']
                   for x, y in zip(steps_by_arm[label], read_rows(previous / 'train_steps.jsonl')))
        logged = calibration[label]
        assert logged['exact_weight_match'] and logged['tensors'] == 288
        assert logged['max_abs_weight_difference'] == logged['max_loss_difference'] == 0
        assert logged['new_adapter_sha256'] == trained[label]['adapter_sha256']
        assert logged['old_adapter_sha256'] == load_json(previous / 'training.json')['adapter_sha256']
    calls = read_rows(folder / 'calls.jsonl')
    old_calls = [r for r in read_rows(CROSS/'results/calls.jsonl') if r['order_seed']==42 and r['torch_seed']==43] + read_rows(ref/'calls.jsonl')
    assert len(old_calls)==576 and len(calls)==576
    expected={(r['sample_id'],f'balanced{o}/'+arm) for r in panel for o in (42,43) for arm in ARMS}
    assert {(r['sample_id'],r['arm']) for r in calls}==expected
    parser,parser_sha=original_parser();grouped=defaultdict(list)
    for scheme,records in (('balanced',calls),('original',old_calls)):
        for call in records:
            row=rows[call['sample_id']];order=call['order_seed'];arm=call['arm'].split('/',1)[1]
            assert order in (42,43) and call['torch_seed']==43 and call['cohort']=='independent' and arm in ARMS
            prefix=f'balanced{order}' if scheme=='balanced' else 'order42_rng43' if order==42 else 'repeatB43'
            assert call['arm']==prefix+'/'+arm
            condition=arm.split('/')[-1]
            auxiliary=None if condition=='raw' else cache[(row['sample_id'],condition)]['raw']
            messages=explicit_messages(row,auxiliary)
            assert call['messages']==messages and call['cost']['calls']==1
            assert call['cost']['prompt_tokens']==len(encode(render(messages)))
            assert 0<call['cost']['output_tokens']<=384 and math.isfinite(call['cost']['seconds']) and call['cost']['seconds']>=0
            if call['cap_hit']:assert call['cost']['output_tokens']==384
            candidate=parser(call['raw'],public_row(row));assert candidate==call['plan'] and evaluate_plan(row,candidate)==call['outcome']
            grouped[(scheme,order,arm)].append(call)
    outcomes={};summaries={};costs={};breakdown={}
    for (scheme,order,arm),records in grouped.items():
        label=f'{scheme}{order}/'+arm
        assert len(records)==72 and {r['sample_id'] for r in records}==set(protocol['eval_sample_ids'])
        outcomes[(scheme,order,arm)]=[r['outcome'] for r in records]
        summaries[label]=summarize(outcomes[(scheme,order,arm)])
        if scheme=='balanced':assert summaries[label]==results['arms'][label]
        auxiliary=[] if arm.endswith('/raw') else [cache[(r['sample_id'],'contract')] for r in records]
        costs[label]=dict(planner=totals(records),auxiliary=totals(auxiliary),total=totals(records+auxiliary))
        breakdown[label]=details(records,rows)
    assert len(grouped)==16
    paired_changes={f'order{o}/'+arm:paired(outcomes[('balanced',o,arm)],outcomes[('original',o,arm)]) for o in (42,43) for arm in ARMS}
    stability={arm:{scheme:dict(order43_minus42=paired(outcomes[(scheme,43,arm)],outcomes[(scheme,42,arm)]),
        mean_faithful=sum(summaries[f'{scheme}{o}/'+arm]['faithful'] for o in (42,43))/2,
        worst_faithful=min(summaries[f'{scheme}{o}/'+arm]['faithful'] for o in (42,43))) for scheme in ('original','balanced')} for arm in ARMS}
    b=lambda scheme,o:breakdown[f'{scheme}{o}/contract_sft/contract']
    checks=dict(worse_order_gain_at_least4=b('balanced',43)['constrained']['faithful_success']-b('original',43)['constrained']['faithful_success']>=4,
        mean_not_reduced=sum(b('balanced',o)['constrained']['faithful_success'] for o in (42,43))>=sum(b('original',o)['constrained']['faithful_success'] for o in (42,43)),
        better_order_loss_at_most2=b('balanced',42)['constrained']['faithful_success']>=b('original',42)['constrained']['faithful_success']-2,
        worse_order_nonresource_loss_at_most1=b('balanced',43)['nonresource']['faithful_success']>=b('original',43)['nonresource']['faithful_success']-1,
        both_none_preserved=all(b('balanced',o)['none']['faithful_success']==24 for o in (42,43)))
    audit=dict(status='complete_replay_verified',input_audit=info,files_verified=len(receipt),calibration=calibration,training=trained,runtime=runtime,
        records_replayed=576,old_records_replayed=576,summaries=summaries,paired_changes=paired_changes,stability=stability,
        development_gate=dict(checks=checks,passed=all(checks.values()),note='Predeclared exploratory screening, not statistical significance or final confirmation'),
        system_costs=costs,breakdown=breakdown,parser_sha256=parser_sha,
        input_training_interaction={f'{scheme}{o}':interaction_ci({arm:outcomes[(scheme,o,arm)] for arm in ARMS},'sft') for scheme in ('original','balanced') for o in (42,43)},
        caveats=['Exposed dev, two predeclared orders, fixed Torch seed43; no population generalization.',
                 'Inherited stratified-batching principle, not novel by renaming; batch order and per-sample random-stream association change together.',
                 'Same data/targets/tokens/updates, same deterministic runtime; no new auxiliary inference but deployment compiler cost retained.'])
    write_json(LOCAL/'readout_audit.json',audit)
    print(json.dumps(dict(status=audit['status'],summaries=summaries,stability=stability,development_gate=audit['development_gate']),indent=2))



if __name__ == '__main__':
    main()
