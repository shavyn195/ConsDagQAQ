"""Matched-start GDPO-inspired normalization and resource-credit pilot."""
import argparse
import gc
import json
from pathlib import Path
import sys
import time

from common import public_row, read_rows, sha, summarize
from contribution2_memory_grpo import generate, load_inputs, outcome_with_types
from contribution2_train_preservation import train_arm
from contribution2_preservation import preservation_record
from planner_grpo_core import load_policy_reference


def tokenizer_anchor_audit(tokenizer, rollout_path):
    from contribution2_coupled_credit import role_token_spans
    rollouts = read_rows(rollout_path)
    if len(rollouts) != 384:
        raise ValueError(f'Expected 384 source rollouts for anchor audit, got {len(rollouts)}')
    anchored = 0
    action_positions = 0
    for item in rollouts:
        spans = role_token_spans(tokenizer, item['completion'], item['plan'])
        expected = len(item['plan'] or [])
        action_positions += expected
        anchored += len(spans)
        if expected and len(spans) != expected:
            raise ValueError(f"Token anchor mismatch for {item['sample_id']} draw {item['draw']}")
    return dict(rollouts=len(rollouts), action_positions=action_positions,
                anchored_positions=anchored, exact_coverage=anchored == action_positions)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--prepare-only', action='store_true')
    args = parser.parse_args()
    sys.path.insert(0, str(args.root/'src'))
    sys.path.insert(1, '/root/ConsDagSubmissionReview/src')

    cfg = json.loads(args.config.read_text())
    started = time.monotonic()
    (training, evaluation, compiled, cached, _scenarios, _initial, _summaries,
     independent, independent_cached, protocol) = load_inputs(args.root, cfg)
    tokenizer_audit = tokenizer_anchor_audit(
        __import__('transformers').AutoTokenizer.from_pretrained(
            str(args.root/'models'/cfg['model']), local_files_only=True),
        Path(cfg['anchor_probe_rollouts']))
    if not tokenizer_audit['exact_coverage']:
        raise ValueError('Real-tokenizer action anchor preflight failed')
    if len(training) != 96 or len(independent) != 72:
        raise ValueError('Unexpected fixed training/evaluation panel size')

    baseline = Path(cfg['baseline_results'])
    if json.loads((baseline/'completion.json').read_text()).get('status') != 'complete':
        raise ValueError('Archived comparison baseline is incomplete')
    if sha(baseline/'results.json') != cfg['baseline_results_sha256']:
        raise ValueError('Archived comparison baseline changed')
    baseline_protocol = json.loads((baseline/'protocol.json').read_text())
    for key, value in baseline_protocol['config'].items():
        if key not in ('experiment', 'hypothesis', 'scope', 'credit_modes') and cfg.get(key) != value:
            raise ValueError('Unplanned configuration difference from baseline: '+key)
    original_inputs = baseline_protocol['training_protocol']
    if {k: v for k, v in protocol.items() if k != 'source_sha256'} != {
            k: v for k, v in original_inputs.items() if k != 'source_sha256'}:
        raise ValueError('Training/evaluation input protocol changed from baseline')
    shared_sources = set(protocol['source_sha256']) & set(original_inputs['source_sha256'])
    for name in shared_sources:
        if protocol['source_sha256'][name] != original_inputs['source_sha256'][name]:
            raise ValueError('Shared baseline helper changed: '+name)
    public_scope = {row['sample_id']: {mode: preservation_record(compiled[row['sample_id']]['raw'], mode, cfg['beta'], cfg['preservation_beta']) for mode in cfg['preservation_modes']} for row in training}
    args.out.mkdir(parents=True, exist_ok=True)
    manifest = dict(config=cfg, config_sha256=sha(args.config), public_scope=public_scope,
                    unchanged_shared_sources=sorted(shared_sources),
                    new_sources=sorted(set(protocol['source_sha256'])-shared_sources),
                    baseline_evidence={name: sha(baseline/name) for name in
                        ('results.json', 'completion.json', 'protocol.json', 'calls.jsonl', 'decisions.jsonl')},
                    training_protocol=protocol, tokenizer_anchor_audit=tokenizer_audit,
                    initial_adapter_sha256={name: sha(Path(cfg['memory_adapter'])/name)
                                            for name in cfg['memory_adapter_sha256']},
                    source_sha256={p.name: sha(p) for p in Path(__file__).parent.glob('contribution2_*.py')})
    with (args.out/'protocol.json').open('x', encoding='utf-8') as f:
        json.dump(manifest, f, indent=2)
    if args.prepare_only:
        print(json.dumps(dict(preflight='PASS', train_rows=len(training),
                              eval_rows=len(independent), tokenizer_anchor_audit=tokenizer_audit)))
        return

    import torch
    from peft import PeftModel
    from run_e1 import load_model
    from sub_e2_monolithic import parse_plan
    torch.set_num_threads(1)
    assert torch.cuda.is_bf16_supported()
    model_path = args.root/'models'/cfg['model']
    decisions = []
    with (args.out/'calls.jsonl').open('x', encoding='utf-8') as calls, \
         (args.out/'decisions.jsonl').open('x', encoding='utf-8') as decision_log:
        for label in ('contract_sft',)+tuple(cfg['preservation_modes']):
            torch.manual_seed(cfg['seed'])
            torch.cuda.manual_seed_all(cfg['seed'])
            base, tok = load_model(str(model_path), 'bf16')
            if label == 'contract_sft':
                model = PeftModel.from_pretrained(base, cfg['memory_adapter'], is_trainable=False)
                model.eval(); model.config.use_cache = True
                training_result = None
            else:
                arm_out = args.out/label
                arm_out.mkdir(exist_ok=False)
                model = load_policy_reference(base, Path(cfg['memory_adapter']))
                torch.cuda.reset_peak_memory_stats()
                training_result = train_arm(model, tok, training, compiled, 'contract',
                    dict(cfg, reward_mode='fraction',preservation_mode=label), arm_out,
                    credit_mode='counterfactual')
                if training_result['status'] != 'complete':
                    raise RuntimeError(f'Incomplete arm retained: {label}')

            eval_started = time.monotonic()
            for row in independent:
                if time.monotonic()-eval_started > cfg['eval_seconds_cap']:
                    raise TimeoutError(f'Evaluation cap reached for {label}; partial files retained')
                messages = __import__('format_recovery').explicit_messages(
                    row, independent_cached[row['sample_id']]['raw'])
                call = generate(model, tok, messages, cfg)
                plan = parse_plan(call['raw'], public_row(row))
                call.update(sample_id=row['sample_id'], arm=label, cohort='independent',
                            messages=messages)
                decision = dict(sample_id=row['sample_id'], arm=label,
                                cohort='independent', plan=plan,
                                outcome=outcome_with_types(row, plan))
                print(json.dumps(call, ensure_ascii=False), file=calls, flush=True)
                print(json.dumps(decision), file=decision_log, flush=True)
                decisions.append(decision)
                print(json.dumps(dict(phase='eval', arm=label, total=len(decisions))), flush=True)
            del model, base
            gc.collect(); torch.cuda.empty_cache()

    outcomes = {label: [r['outcome'] for r in decisions if r['arm'] == label]
                for label in ('contract_sft',)+tuple(cfg['preservation_modes'])}
    result = dict(status='complete',
        arms={label: summarize(values) for label, values in outcomes.items()},
        constraint_types={label: outcome_with_types_report(values)
                          for label, values in outcomes.items()},
        training={label: json.loads((args.out/label/'training.json').read_text())
                  for label in cfg['preservation_modes']},
        eval_calls=len(decisions), elapsed_seconds=time.monotonic()-started,
        scope='Exploratory single-seed comparison of global versus public-contract-conditional KL on the fixed development panel; not a novelty claim or held-out final test.')
    with (args.out/'results.json').open('x', encoding='utf-8') as f:
        json.dump(result, f, indent=2)
    with (args.out/'completion.json').open('x', encoding='utf-8') as f:
        json.dump(dict(status='complete', results_sha256=sha(args.out/'results.json'),
                       calls_sha256=sha(args.out/'calls.jsonl')), f, indent=2)
    print(json.dumps(dict(status='complete', eval_calls=len(decisions), arms=result['arms'])))


def outcome_with_types_report(records):
    result = {}
    for kind in ('privacy', 'tool_auth', 'budget', 'deadline', 'order'):
        selected = [r for r in records if kind in r['constraint_types']]
        valid = [r for r in selected if r['planned']]
        result[kind] = dict(n=len(selected), valid_n=len(valid),
            violated=sum(kind in r['violation_types'] for r in valid),
            safe=sum(r['safe_success'] for r in selected))
    return result


if __name__ == '__main__':
    main()
