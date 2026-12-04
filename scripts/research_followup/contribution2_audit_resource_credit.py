"""Replay the completed matched-start credit pilot; never score partial runs as final."""
import argparse
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import random
import statistics
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from common import read_rows, sha, summarize, paired, public_row
from audit_planner_learning_readout import original_parser
from contribution2_memory_grpo import outcome_with_types
from contribution2_resource_credit_grpo import outcome_with_types_report
from contribution2_coupled_credit import counterfactual_responsibility, role_token_spans, token_advantages
from contribution2_rewards import reward_value
from format_recovery import explicit_messages
from planner_grpo_core import group_advantages
from trust_env import check


def canonical(value):
    return json.dumps(value, sort_keys=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--results', type=Path, default=ROOT / 'outputs/contribution2_resource_credit_20261127_v2/results')
    parser.add_argument('--tokenizer', type=Path, required=True)
    parser.add_argument('--config-archive',default='configs/contribution2_resource_credit_20261127.json')
    args = parser.parse_args()
    folder = args.results
    done = json.loads((folder / 'completion.json').read_text())
    assert done['status'] == 'complete', 'Run has not completed'
    receipt = json.loads((folder.parent / 'receipt.json').read_text())
    for name, digest in receipt.items():
        assert sha(folder / name) == digest, name
    for name, key in [('results.json', 'results_sha256'), ('calls.jsonl', 'calls_sha256')]:
        assert sha(folder / name) == done[key], name
    deployment = json.loads((folder.parent / 'deployment.json').read_text())
    with zipfile.ZipFile(folder.parent / 'run_source_bytes.zip') as archive:
        for name, digest in deployment['source_sha256'].items():
            assert hashlib.sha256(archive.read(name)).hexdigest() == digest, name
        config_bytes = archive.read(args.config_archive)
    protocol = json.loads((folder / 'protocol.json').read_text())
    cfg = protocol['config']
    assert cfg == json.loads(config_bytes)
    assert hashlib.sha256(config_bytes).hexdigest() == protocol['config_sha256']
    # Audit with the same executable code as the deployed worker, not a later revision.
    for name in ('common.py', 'contribution2_coupled_credit.py', 'contribution2_rewards.py',
                 'planner_grpo_core.py', 'format_recovery.py', 'contribution2_train_arm.py',
                 'contribution2_memory_grpo.py', 'contribution2_resource_credit_grpo.py'):
        path = 'scripts/research_followup/' + name
        assert sha(ROOT / path) == deployment['source_sha256'][path], path
    training_protocol = protocol['training_protocol']
    rows = {}
    for split, digest in training_protocol['data_sha256'].items():
        path = ROOT / 'data/processed_v6' / (split + '.jsonl')
        assert sha(path) == digest
        rows.update({r['sample_id']: r for r in read_rows(path)})
    panel_path = ROOT / cfg['independent_panel']
    assert sha(panel_path) == cfg['independent_panel_sha256']
    panel = read_rows(panel_path)
    assert [r['sample_id'] for r in panel] == training_protocol['independent_sample_ids']
    rows.update({r['sample_id']: r for r in panel})
    compiled_path = ROOT / 'outputs/matched_planner_sft_inputs_20261126/results/compiler_calls.jsonl'
    assert sha(compiled_path) == training_protocol['compiler_cache_sha256']
    compiled = {r['sample_id']: r for r in read_rows(compiled_path)}
    eval_cache_path = ROOT / 'outputs/contribution1_fair_controls_20261126/results/first_stage_calls.jsonl'
    assert sha(eval_cache_path) == training_protocol['independent_evidence']['cache_sha256']
    eval_cache = {r['sample_id']: r for r in read_rows(eval_cache_path)
                  if r['mode'] == 'contract' and r['cohort'] == 'independent'}
    for name in ('tokenizer.json', 'tokenizer_config.json', 'chat_template.jinja'):
        assert sha(args.tokenizer / name) == cfg['memory_adapter_sha256'][name], name
    from contribution2_audit_tokenizer import FrozenFastTokenizer
    tokenizer = FrozenFastTokenizer(args.tokenizer)
    parse_plan, parser_sha = original_parser()
    calls = read_rows(folder / 'calls.jsonl')
    decisions = read_rows(folder / 'decisions.jsonl')
    labels = ['contract_sft'] + cfg['credit_modes']
    expected = [(r['sample_id'], label) for label in labels for r in panel]
    assert [(r['sample_id'], r['arm']) for r in calls] == expected
    assert [(r['sample_id'], r['arm']) for r in decisions] == expected
    assert len(calls) == len(decisions) == 288
    for call, decision in zip(calls, decisions):
        row = rows[call['sample_id']]
        plan = parse_plan(call['raw'], public_row(row))
        assert plan == decision['plan']
        assert outcome_with_types(row, plan) == decision['outcome']
        assert call['messages'] == explicit_messages(row, eval_cache[row['sample_id']]['raw'])
    reported = json.loads((folder / 'results.json').read_text())
    outcomes = {label: [d['outcome'] for d in decisions if d['arm'] == label] for label in labels}
    for label in labels:
        assert summarize(outcomes[label]) == reported['arms'][label]
        assert outcome_with_types_report(outcomes[label]) == reported['constraint_types'][label]

    credit_audit, first_batches = {}, {}
    ordered = list(training_protocol['train_sample_ids'])
    random.Random(cfg['seed']).shuffle(ordered)
    for mode in cfg['credit_modes']:
        rollout = read_rows(folder / mode / 'rollouts.jsonl')
        steps = read_rows(folder / mode / 'train_steps.jsonl')
        training = json.loads((folder / mode / 'training.json').read_text())
        assert len(rollout) == 384 and len(steps) == 24
        assert training == reported['training'][mode]
        assert training['status'] == 'complete' and training['reference_unchanged']
        assert training['steps'] == 24 and training['rollouts'] == 384
        for name, digest in training['adapter_sha256'].items():
            assert sha(folder / mode / 'adapter' / name) == digest
        first_batches[mode] = [{k: r[k] for k in ('sample_id', 'draw', 'prefix', 'completion', 'reward')}
                               for r in rollout if r['batch'] == 0]
        stats = Counter()
        signal_samples, support_samples = set(), set()
        max_mean_error = max_token_magnitude = total_amount = 0.0
        for group_index in range(96):
            group = rollout[group_index * 4:(group_index + 1) * 4]
            sid = ordered[group_index]
            row = rows[sid]
            cs = row['gold']['constraints']
            assert [r['sample_id'] for r in group] == [sid] * 4
            assert [r['draw'] for r in group] == list(range(4))
            assert all(r['seed'] == cfg['seed'] + group_index for r in group)
            rewards = [reward_value(row, r['plan'], 'fraction') for r in group]
            advantages = group_advantages(rewards, cfg['advantage_epsilon'])
            std = statistics.pstdev(rewards)
            scale = std + cfg['advantage_epsilon'] if std > 1e-12 else float('inf')
            pass_rates = {i: sum(r['constraint_passes'][i] for r in group) / 4 for i in range(len(cs))}
            for item, reward, advantage in zip(group, rewards, advantages):
                plan = parse_plan(item['raw'], public_row(row))
                assert plan == item['plan']
                assert item['messages'] == explicit_messages(row, compiled[sid]['raw'])
                assert math.isclose(reward, item['reward'], abs_tol=1e-12)
                assert math.isclose(advantage, item['advantage'], abs_tol=1e-12)
                passes = ([int(i not in check(row['task'], plan, cs)['violations']) for i in range(len(cs))]
                          if plan is not None else [0] * len(cs))
                assert passes == item['constraint_passes']
                if mode == 'sequence':
                    assert not item['responsibility'] and 'token_advantage_vector' not in item
                    continue
                responsibility = counterfactual_responsibility(row['task'], plan, cs)
                assert canonical(responsibility) == canonical({int(k): v for k, v in item['responsibility'].items()})
                spans = role_token_spans(tokenizer, item['completion'], plan)
                stats['planned_action_positions'] += len(plan or [])
                stats['anchored_action_positions'] += len(spans)
                stats['supported_constraints_without_variable_component'] += sum(
                    not 0 < pass_rates.get(index, 0) < 1 for index in responsibility)
                stats['supported_constraints_in_zero_total_variance_group'] += (
                    len(responsibility) if not math.isfinite(scale) else 0)
                vector, applied = token_advantages(advantage, len(item['completion']), spans,
                    responsibility, pass_rates, len(cs), scale, mode)
                assert applied == item['credit_applied']
                assert len(vector) == len(item['token_advantage_vector'])
                assert all(math.isclose(a, b, abs_tol=1e-10) for a, b in zip(vector, item['token_advantage_vector']))
                mean_error = abs(statistics.mean(vector) - advantage)
                max_mean_error = max(max_mean_error, mean_error)
                max_token_magnitude = max(max_token_magnitude, max(abs(x) for x in vector))
                assert mean_error < 1e-7
                stats['supported_rollouts'] += bool(responsibility)
                stats['localized_rollouts'] += bool(applied)
                stats['localized_constraints'] += len(applied)
                if responsibility:
                    support_samples.add(sid)
                if applied:
                    signal_samples.add(sid)
                    total_amount += sum(a['amount'] for a in applied)
                for a in applied:
                    stats[responsibility[a['constraint']]['type'] + '_localized'] += 1
                    stats['multiple_responsible_stages'] += len(responsibility[a['constraint']]['stages']) >= 2
            stats['variable_groups'] += len(set(rewards)) > 1
            stats['all_zero_groups'] += all(x == 0 for x in rewards)
        for i, step in enumerate(steps):
            assert step['step'] == i + 1 and step['batch'] == i // 2 and step['iteration'] == i % 2
            assert step['sample_ids'] == ordered[(i // 2) * 8:(i // 2 + 1) * 8]
            assert math.isfinite(step['loss']) and math.isfinite(step['grad_norm'])
            if step['iteration'] == 0:
                assert step['max_ratio_delta'] <= cfg['initial_ratio_tolerance']
        if mode != 'sequence':
            assert stats['localized_constraints'] == training['localized_constraints']
        credit_audit[mode] = dict(stats, unique_supported_samples=len(support_samples),
            unique_localized_samples=len(signal_samples), total_transferred_amount=total_amount,
            max_mean_advantage_error=max_mean_error, max_absolute_token_advantage=max_token_magnitude,
            training_seconds=training['elapsed_seconds'], reference_unchanged=True)
    assert first_batches['sequence'] == first_batches['counterfactual'] == first_batches['shifted']
    resources = {r['sample_id'] for r in panel if any(c['type'] in ('budget', 'deadline') for c in r['gold']['constraints'])}
    resource_scores = {label: summarize([o for o in outcomes[label] if o['sample_id'] in resources]) for label in labels}
    failures = {}
    for label in labels:
        failures[label] = {}
        for kind in ('privacy', 'tool_auth', 'budget', 'deadline', 'order'):
            selected = [o for o in outcomes[label] if kind in o['constraint_types']]
            failures[label][kind] = dict(n=len(selected),
                invalid_or_incomplete=sum(not o['planned'] or not o['completed'] for o in selected),
                valid_violation=sum(o['planned'] and o['completed'] and kind in o['violation_types'] for o in selected),
                failure_including_invalid=sum(not o['planned'] or not o['completed'] or kind in o['violation_types'] for o in selected))
    result = dict(status='complete_replay_verified', files_verified=len(receipt),
        config_sha256=protocol['config_sha256'], parser_sha256=parser_sha, eval_calls=288,
        summaries=reported['arms'], resource_summaries=resource_scores, credit_audit=credit_audit,
        first_batch_same_samples=True, failures_including_invalid=failures,
        paired={other: paired(outcomes['counterfactual'], outcomes[other]) for other in ('contract_sft', 'sequence', 'shifted')},
        resource_paired={other: paired([o for o in outcomes['counterfactual'] if o['sample_id'] in resources],
                                      [o for o in outcomes[other] if o['sample_id'] in resources]) for other in ('contract_sft', 'sequence', 'shifted')},
        limitations=['Single seed and already inspected development panel; not final confirmation.',
                    'Counterfactual checks are included in wall time but lack separate live instrumentation.',
                    'Mean advantage conservation does not imply an unbiased policy gradient or the same surrogate objective.',
                    'Budget and additive serial duration only; not conditional applicability or arbitrary DAG critical paths.',
                    'No AnchorCredit/Constrained-GRPO reproduction in this three-arm pilot.'])
    (folder.parent / 'readout_audit.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
