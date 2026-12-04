"""Replay completed public-contract KL preservation arms and their frozen controls.

Calibration replays only known-good component data. It never creates a completed
preservation audit or treats the queued experiment as having produced results.
"""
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
from common import evaluate_plan, paired, public_row, read_rows, sha, summarize
from audit_planner_learning_readout import original_parser
from contribution2_audit_tokenizer import FrozenFastTokenizer
from contribution2_component_advantage import assign_group, whiten_batch
from contribution2_component_grpo import outcome_with_types_report
from contribution2_credit_transitions import state
from contribution2_coupled_credit import counterfactual_responsibility, role_token_spans
from contribution2_memory_grpo import outcome_with_types
from contribution2_preservation import preservation_record
from contribution2_rewards import reward_value
from format_recovery import explicit_messages
from planner_grpo_core import group_advantages
from planner_reward_probe import outcome_vector
from trust_env import check

COMMON_SOURCES = ('common.py', 'contribution2_coupled_credit.py', 'contribution2_rewards.py',
                  'planner_grpo_core.py', 'format_recovery.py', 'planner_reward_probe.py',
                  'contribution2_component_advantage.py', 'contribution2_memory_grpo.py')
BASELINE_CONFIG = 'configs/contribution2_component_credit_20261127.json'
PRESERVATION_CONFIG = 'configs/contribution2_preservation_20261127.json'
MODES = ('global_kl', 'conditional_kl')


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def close(left, right):
    return math.isclose(left, right, rel_tol=0., abs_tol=1e-10)


def archive_config(folder, config_name, extra_sources):
    deployment = read_json(folder.parent / 'deployment.json')
    with zipfile.ZipFile(folder.parent / 'run_source_bytes.zip') as archive:
        for name, digest in deployment['source_sha256'].items():
            assert hashlib.sha256(archive.read(name)).hexdigest() == digest, name
        config_bytes = archive.read(config_name)
    for name in COMMON_SOURCES + tuple(extra_sources):
        relative = 'scripts/research_followup/' + name
        assert sha(ROOT / relative) == deployment['source_sha256'][relative], relative
    return json.loads(config_bytes), hashlib.sha256(config_bytes).hexdigest(), deployment


def completed_files(folder, config_name, extra_sources):
    completion_path = folder / 'completion.json'
    if not completion_path.exists() or read_json(completion_path).get('status') != 'complete':
        raise ValueError(f'Completed results required; actual replay is pending: {folder}')
    cfg, config_sha, deployment = archive_config(folder, config_name, extra_sources)
    receipt = read_json(folder.parent / 'receipt.json')
    actual_files = {p.relative_to(folder).as_posix() for p in folder.rglob('*') if p.is_file()}
    assert set(receipt) == actual_files, 'Receipt must cover every result file'
    for name, digest in receipt.items():
        assert sha(folder / name) == digest, name
    done = read_json(completion_path)
    for name, key in (('results.json', 'results_sha256'), ('calls.jsonl', 'calls_sha256')):
        assert sha(folder / name) == done[key], name
    protocol = read_json(folder / 'protocol.json')
    reported = read_json(folder / 'results.json')
    assert reported['status'] == 'complete'
    assert protocol['config'] == cfg and protocol['config_sha256'] == config_sha
    assert protocol['initial_adapter_sha256'] == cfg['memory_adapter_sha256']
    for catalog in (protocol['source_sha256'], protocol['training_protocol']['source_sha256']):
        for name, digest in catalog.items():
            assert deployment['source_sha256']['scripts/research_followup/' + name] == digest, name
    anchor = protocol['tokenizer_anchor_audit']
    assert anchor['rollouts'] == 384 and anchor['exact_coverage']
    assert anchor['action_positions'] == anchor['anchored_positions']
    return cfg, protocol, reported, receipt


def input_evidence(cfg, protocol, tokenizer_directory):
    training = protocol['training_protocol']
    rows = {}
    for split, digest in training['data_sha256'].items():
        path = ROOT / 'data/processed_v6' / (split + '.jsonl')
        assert sha(path) == digest, split
        rows.update({r['sample_id']: r for r in read_rows(path)})
    panel_path = ROOT / cfg['independent_panel']
    assert sha(panel_path) == cfg['independent_panel_sha256']
    panel = read_rows(panel_path)
    assert len(panel) == 72 and [r['sample_id'] for r in panel] == training['independent_sample_ids']
    assert len(training['train_sample_ids']) == len(set(training['train_sample_ids'])) == 96
    rows.update({r['sample_id']: r for r in panel})
    compiled_path = ROOT / 'outputs/matched_planner_sft_inputs_20261126/results/compiler_calls.jsonl'
    assert sha(compiled_path) == training['compiler_cache_sha256']
    compiled = {r['sample_id']: r for r in read_rows(compiled_path)}
    cache_path = ROOT / 'outputs/contribution1_fair_controls_20261126/results/first_stage_calls.jsonl'
    assert sha(cache_path) == training['independent_evidence']['cache_sha256']
    cache = {r['sample_id']: r for r in read_rows(cache_path)
             if r['mode'] == 'contract' and r['cohort'] == 'independent'}
    assert len(cache) == training['independent_evidence']['cache_rows'] == 72
    for name in ('tokenizer.json', 'tokenizer_config.json', 'chat_template.jinja'):
        assert sha(tokenizer_directory / name) == cfg['memory_adapter_sha256'][name], name
    tokenizer = FrozenFastTokenizer(tokenizer_directory)
    parse_plan, parser_sha = original_parser()
    return rows, panel, compiled, cache, tokenizer, parse_plan, parser_sha


def public_preservation(raw, mode, cfg):
    actual = preservation_record(raw, mode, cfg['beta'], cfg['preservation_beta'])
    # Independent check against the preregistered public-only beta rule.
    types = sorted({constraint['type'] for constraint in json.loads(raw)['constraints']})
    resource = bool({'budget', 'deadline'} & set(types))
    expected = dict(mode=mode, beta=.2 if mode == 'global_kl' or not resource else .04,
                    public_resource_present=resource, public_constraint_types=types,
                    source='frozen_public_compiler_output')
    assert actual == expected
    return expected


def public_scope(cfg, sample_ids, rows, compiled):
    manifest, mismatches = {}, []
    counts = Counter()
    for sid in sample_ids:
        manifest[sid] = {mode: public_preservation(compiled[sid]['raw'], mode, cfg) for mode in MODES}
        public = manifest[sid]['conditional_kl']
        gold_types = sorted({c['type'] for c in rows[sid]['gold']['constraints']})
        gold_resource = bool({'budget', 'deadline'} & set(gold_types))
        counts['samples'] += 1
        counts['public_resource'] += public['public_resource_present']
        counts['gold_resource'] += gold_resource
        counts['resource_agreement'] += public['public_resource_present'] == gold_resource
        counts['type_set_agreement'] += public['public_constraint_types'] == gold_types
        counts['conditional_strong_beta'] += public['beta'] == cfg['preservation_beta']
        if public['public_constraint_types'] != gold_types:
            mismatches.append(dict(sample_id=sid, public_types=public['public_constraint_types'],
                                   gold_types=gold_types, resource_agrees=public['public_resource_present'] == gold_resource))
    return manifest, dict(counts=counts, mismatches=mismatches,
                          resource_agreement_rate=counts['resource_agreement'] / counts['samples'],
                          type_set_agreement_rate=counts['type_set_agreement'] / counts['samples'])


def evaluation(folder, labels, panel, rows, cache, parse_plan, reported):
    calls, decisions = read_rows(folder / 'calls.jsonl'), read_rows(folder / 'decisions.jsonl')
    expected = [(r['sample_id'], label) for label in labels for r in panel]
    assert [(r['sample_id'], r['arm']) for r in calls] == expected
    assert [(r['sample_id'], r['arm']) for r in decisions] == expected
    assert len(calls) == len(decisions) == reported['eval_calls'] == 72 * len(labels)
    for call, decision in zip(calls, decisions):
        row = rows[call['sample_id']]
        plan = parse_plan(call['raw'], public_row(row))
        assert plan == decision['plan']
        assert outcome_with_types(row, plan) == decision['outcome']
        assert call['messages'] == explicit_messages(row, cache[row['sample_id']]['raw'])
    for label in labels:
        outcomes = [d['outcome'] for d in decisions if d['arm'] == label]
        assert summarize(outcomes) == reported['arms'][label]
        assert outcome_with_types_report(outcomes) == reported['constraint_types'][label]
    return calls, decisions


def replay_arm(folder, arm, mode, cfg, protocol, rows, compiled, tokenizer, parse_plan, reported,
               *, preservation=False):
    rollout = read_rows(folder / arm / 'rollouts.jsonl')
    steps = read_rows(folder / arm / 'train_steps.jsonl')
    training = read_json(folder / arm / 'training.json')
    assert training == reported['training'][arm]
    assert training['status'] == 'complete' and training['reference_unchanged']
    assert len(rollout) == training['rollouts'] == 384
    assert len(steps) == training['steps'] == training['planned_steps'] == 24
    for name, digest in training['adapter_sha256'].items():
        assert sha(folder / arm / 'adapter' / name) == digest, name
    ordered = list(protocol['training_protocol']['train_sample_ids'])
    random.Random(cfg['seed']).shuffle(ordered)
    stats, beta_counts = Counter(), Counter()
    signal_samples = set()
    max_mean_error = max_token_magnitude = 0.
    for batch_index in range(12):
        batch = rollout[batch_index * 32:(batch_index + 1) * 32]
        expected_scores = []
        for offset in range(8):
            group_index = batch_index * 8 + offset
            group = batch[offset * 4:(offset + 1) * 4]
            sid = ordered[group_index]
            row, constraints = rows[sid], rows[sid]['gold']['constraints']
            assert [r['sample_id'] for r in group] == [sid] * 4
            assert [r['draw'] for r in group] == list(range(4))
            assert all(r['seed'] == cfg['seed'] + group_index for r in group)
            replay_items, spans = [], []
            for item in group:
                assert item['batch'] == batch_index and item['input'] == 'contract'
                assert item['group_id'] == row['group_id'] and item['variant'] == row['variant']
                assert tokenizer.decode(item['completion']) == item['raw']
                assert item['cap_hit'] == (len(item['completion']) == cfg['max_new_tokens'])
                assert item['messages'] == explicit_messages(row, compiled[sid]['raw'])
                if preservation:
                    expected = public_preservation(compiled[sid]['raw'], arm, cfg)
                    assert item['preservation'] == expected, (sid, arm, 'public beta record')
                    assert protocol['public_scope'][sid][arm] == expected
                    beta_counts[str(expected['beta'])] += 1
                plan = parse_plan(item['raw'], public_row(row))
                assert plan == item['plan']
                outcome = evaluate_plan(row, plan)
                assert outcome == item['outcome'] and outcome_vector(row, plan) == item['signal']
                reward = reward_value(row, plan, 'fraction')
                assert close(reward, item['reward'])
                passes = ([int(i not in check(row['task'], plan, constraints)['violations'])
                           for i in range(len(constraints))] if plan is not None else [0] * len(constraints))
                assert passes == item['constraint_passes']
                responsibility = counterfactual_responsibility(row['task'], plan, constraints) if mode != 'sequence' else {}
                assert responsibility == {int(k): v for k, v in item['responsibility'].items()}
                replay_items.append(dict(item, outcome=outcome, constraint_passes=passes, responsibility=responsibility))
                span = role_token_spans(tokenizer, item['completion'], plan)
                spans.append(span)
                stats['planned_action_positions'] += len(plan or [])
                stats['anchored_action_positions'] += len(span)
                stats['sample_prompt_tokens'] += len(item['prefix'])
                stats['sample_completion_tokens'] += len(item['completion'])
            scalar = group_advantages([x['reward'] for x in group], cfg['advantage_epsilon'])
            assert all(close(a, item['scalar_grpo_advantage']) for a, item in zip(scalar, group))
            scores = assign_group(replay_items, spans, n_constraints=len(constraints), mode=mode,
                                  epsilon=cfg['advantage_epsilon'])
            expected_scores.extend(scores)
            stats['variable_reward_groups'] += len({x['reward'] for x in group}) > 1
            stats['zero_reward_groups'] += all(x['reward'] == 0 for x in group)
            for item, score in zip(group, scores):
                stats['credit_zero_signal_constraints'] += sum(
                    not any(score['component_advantages'][index] != other['component_advantages'][index]
                            for other in scores) for index in map(int, item['responsibility']))
        whiten_batch(expected_scores, epsilon=cfg['advantage_epsilon'])
        stats['batch_whitening_fallbacks'] += expected_scores[0]['batch_whitening']['neutral_fallback']
        for item, expected in zip(batch, expected_scores):
            for key in ('advantage_pre_whiten', 'advantage', 'faithful_component_advantage'):
                assert close(item[key], expected[key]), key
            for key in ('token_advantage_pre_whiten', 'token_advantage_vector', 'component_advantages'):
                assert len(item[key]) == len(expected[key]), key
                assert all(close(a, b) for a, b in zip(item[key], expected[key])), key
            assert item['credit_applied'] == expected['credit_applied']
            assert item['batch_whitening'] == expected['batch_whitening']
            vector = item['token_advantage_vector']
            error = abs(statistics.mean(vector) - item['advantage'])
            assert error < 1e-7
            max_mean_error = max(max_mean_error, error)
            max_token_magnitude = max(max_token_magnitude, max(abs(x) for x in vector))
            stats['localized_constraints'] += len(item['credit_applied'])
            stats['localized_rollouts'] += bool(item['credit_applied'])
            if item['credit_applied']:
                signal_samples.add(item['sample_id'])
        for iteration in range(2):
            index = batch_index * 2 + iteration
            step = steps[index]
            assert step['step'] == index + 1 and step['batch'] == batch_index and step['iteration'] == iteration
            assert step['sample_ids'] == ordered[batch_index * 8:(batch_index + 1) * 8]
            assert step['rollouts'] == 32 and close(step['reward_mean'], statistics.mean(x['reward'] for x in batch))
            assert math.isfinite(step['loss']) and math.isfinite(step['grad_norm'])
            assert all(math.isfinite(value) for value in step['metrics'].values())
            if iteration == 0:
                assert step['max_ratio_delta'] <= cfg['initial_ratio_tolerance']
    stats['credit_zero_signal_groups'] = 96 - stats['variable_reward_groups']
    for key in ('variable_reward_groups', 'zero_reward_groups', 'credit_zero_signal_groups',
                'credit_zero_signal_constraints', 'localized_constraints', 'batch_whitening_fallbacks',
                'sample_prompt_tokens', 'sample_completion_tokens'):
        assert stats[key] == training[key], (arm, key)
    assert stats['anchored_action_positions'] == stats['planned_action_positions']
    assert training['credit_anchor_misses'] == 0
    assert training['backward_completion_tokens'] == 2 * stats['sample_completion_tokens']
    assert close(training['reward_sum'], sum(x['reward'] for x in rollout))
    first = [{k: item[k] for k in ('sample_id', 'draw', 'raw', 'prefix', 'completion', 'reward')}
             for item in rollout if item['batch'] == 0]
    return dict(stats, unique_localized_samples=len(signal_samples), beta_rollout_counts=beta_counts,
                max_mean_advantage_error=max_mean_error, max_absolute_token_advantage=max_token_magnitude,
                training_seconds=training['elapsed_seconds'], counterfactual_seconds=training['counterfactual_seconds'],
                assignment_seconds=training['credit_assignment_seconds'], reference_unchanged=True), first


def cohort_analysis(decisions, panel):
    resource_ids = {r['sample_id'] for r in panel
                    if any(c['type'] in ('budget', 'deadline') for c in r['gold']['constraints'])}
    selected = {
        'all': decisions,
        'constrained': [d for d in decisions if d['outcome']['variant'] != 'none'],
        'resource': [d for d in decisions if d['sample_id'] in resource_ids],
        'nonresource': [d for d in decisions if d['sample_id'] not in resource_ids and d['outcome']['variant'] != 'none'],
        'none': [d for d in decisions if d['outcome']['variant'] == 'none'],
    }
    result = {}
    for cohort, records in selected.items():
        outcomes = [r['outcome'] for r in records]
        result[cohort] = dict(summary=summarize(outcomes), counts=dict(n=len(records),
            faithful=sum(o['faithful_success'] for o in outcomes), safe=sum(o['safe_success'] for o in outcomes),
            safe_extra_edits=sum(o['safe_success'] and not o['faithful_success'] for o in outcomes),
            invalid_or_incomplete=sum(not o['planned'] or not o['completed'] for o in outcomes)))
    return result, selected


def comparison(left, right):
    indexed = {r['sample_id']: r for r in right}
    assert set(indexed) == {r['sample_id'] for r in left}
    transitions, changes = Counter(), []
    for row in left:
        other = indexed[row['sample_id']]
        before, after = state(other['outcome']), state(row['outcome'])
        transitions[before + ' -> ' + after] += 1
        if before != after:
            changes.append(dict(sample_id=row['sample_id'], group_id=row['outcome']['group_id'],
                before=before, after=after, before_plan=other['plan'], after_plan=row['plan'],
                before_extra_changes=other['outcome']['extra_changes'], after_extra_changes=row['outcome']['extra_changes']))
    outcomes = [[r['outcome'] for r in records] for records in (left, right)]
    safe = [[dict(r, faithful_success=r['safe_success']) for r in records] for records in outcomes]
    return dict(faithful=paired(*outcomes), safe=paired(*safe), transitions=dict(transitions), changes=changes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results', type=Path, default=ROOT / 'outputs/contribution2_preservation_20261127_v2/results')
    parser.add_argument('--baseline-results', type=Path, default=ROOT / 'outputs/contribution2_component_credit_20261127_v1/results')
    parser.add_argument('--tokenizer', type=Path, required=True)
    parser.add_argument('--config-archive', default=PRESERVATION_CONFIG)
    parser.add_argument('--calibrate-baseline', action='store_true', help='Replay known-good baseline only; actual preservation replay stays pending')
    args = parser.parse_args()
    baseline = args.baseline_results
    base_cfg, base_protocol, base_reported, base_receipt = completed_files(
        baseline, BASELINE_CONFIG, ('contribution2_train_component.py', 'contribution2_component_grpo.py'))
    inputs = input_evidence(base_cfg, base_protocol, args.tokenizer)
    rows, panel, compiled, cache, tokenizer, parse_plan, parser_sha = inputs
    base_calls, base_decisions = evaluation(baseline, ('contract_sft', 'sequence', 'counterfactual', 'shifted'),
                                           panel, rows, cache, parse_plan, base_reported)
    base_audit, base_first = {}, {}
    for arm in ('sequence', 'counterfactual', 'shifted'):
        base_audit[arm], base_first[arm] = replay_arm(baseline, arm, arm, base_cfg, base_protocol,
                                                     rows, compiled, tokenizer, parse_plan, base_reported)
    assert base_first['sequence'] == base_first['counterfactual'] == base_first['shifted']
    extra_sources = ('contribution2_train_preservation.py', 'contribution2_preservation.py',
                     'contribution2_preservation_grpo.py')
    cfg, config_sha, deployment = archive_config(args.results, args.config_archive, extra_sources)
    for key in ('tests', 'component_tests', 'preservation_tests'):
        assert deployment[key].strip().startswith('PASS '), key
    for key in ('torch_smoke', 'preservation_torch'):
        smoke = json.loads(deployment[key])
        assert smoke['status'] == 'PASS', key
        assert all(value is True for name, value in smoke.items() if name not in ('status', 'cases')), key
    preflight = json.loads(deployment['preflight'])
    assert preflight['preflight'] == 'PASS' and preflight['train_rows'] == 96 and preflight['eval_rows'] == 72
    assert cfg['seed'] == 42 and cfg['beta'] == .04 and cfg['preservation_beta'] == .2
    assert tuple(cfg['preservation_modes']) == MODES
    assert sha(baseline / 'results.json') == cfg['baseline_results_sha256']
    for key, value in base_cfg.items():
        if key not in ('experiment', 'hypothesis', 'scope', 'credit_modes'):
            assert cfg.get(key) == value, ('Unplanned baseline config difference', key)
    expected_scope, train_agreement = public_scope(cfg, base_protocol['training_protocol']['train_sample_ids'], rows, compiled)
    _eval_scope, eval_agreement = public_scope(cfg, [r['sample_id'] for r in panel], rows, cache)
    if args.calibrate_baseline:
        print(json.dumps(dict(status='baseline_calibration_verified_preservation_replay_pending',
            baseline_files_verified=len(base_receipt), baseline_eval_calls=len(base_calls),
            baseline_rollouts_replayed=1152, baseline_credit_audit=base_audit,
            preservation_deployment_sources_verified=True, preservation_config_sha256=config_sha,
            expected_public_train_agreement=train_agreement, expected_public_eval_agreement=eval_agreement,
            actual_preservation_rollouts_replayed=0, actual_preservation_eval_calls_replayed=0)))
        return
    cfg, protocol, reported, receipt = completed_files(args.results, args.config_archive, extra_sources)
    assert protocol['public_scope'] == expected_scope
    training, original = protocol['training_protocol'], base_protocol['training_protocol']
    assert {k: v for k, v in training.items() if k != 'source_sha256'} == {
        k: v for k, v in original.items() if k != 'source_sha256'}
    shared = set(training['source_sha256']) & set(original['source_sha256'])
    assert protocol['unchanged_shared_sources'] == sorted(shared)
    assert protocol['new_sources'] == sorted(set(training['source_sha256']) - shared)
    assert all(training['source_sha256'][name] == original['source_sha256'][name] for name in shared)
    evidence_names = ('results.json', 'completion.json', 'protocol.json', 'calls.jsonl', 'decisions.jsonl')
    assert protocol['baseline_evidence'] == {name: sha(baseline / name) for name in evidence_names}
    assert protocol['initial_adapter_sha256'] == base_protocol['initial_adapter_sha256']
    calls, decisions = evaluation(args.results, ('contract_sft',) + MODES, panel, rows, cache, parse_plan, reported)
    assert [(r['sample_id'], r['raw'], r['messages']) for r in calls if r['arm'] == 'contract_sft'] == [
        (r['sample_id'], r['raw'], r['messages']) for r in base_calls if r['arm'] == 'contract_sft']
    assert [d for d in decisions if d['arm'] == 'contract_sft'] == [d for d in base_decisions if d['arm'] == 'contract_sft']
    credit_audit = {}
    for arm in MODES:
        credit_audit[arm], first = replay_arm(args.results, arm, 'counterfactual', cfg, protocol,
                                              rows, compiled, tokenizer, parse_plan, reported, preservation=True)
        assert first == base_first['counterfactual'], (arm, 'Initial raw samples changed')
    arms = {label: [d for d in decisions if d['arm'] == label] for label in ('contract_sft',) + MODES}
    for label in ('counterfactual', 'sequence', 'shifted'):
        arms['archived_component_' + label] = [d for d in base_decisions if d['arm'] == label]
    cohorts, selected, failures = {}, {}, {}
    for label, records in arms.items():
        cohorts[label], selected[label] = cohort_analysis(records, panel)
        failures[label] = {}
        for kind in ('privacy', 'tool_auth', 'budget', 'deadline', 'order'):
            values = [d['outcome'] for d in records if kind in d['outcome']['constraint_types']]
            failures[label][kind] = dict(n=len(values),
                invalid_or_incomplete=sum(not o['planned'] or not o['completed'] for o in values),
                valid_violation=sum(o['planned'] and o['completed'] and kind in o['violation_types'] for o in values),
                failure_including_invalid=sum(not o['planned'] or not o['completed'] or kind in o['violation_types'] for o in values))
    comparisons = {}
    for target in MODES:
        controls = ('contract_sft', 'archived_component_counterfactual', 'archived_component_sequence', 'archived_component_shifted')
        if target == 'conditional_kl':
            controls = ('global_kl',) + controls
        comparisons[target] = {control: {cohort: comparison(selected[target][cohort], selected[control][cohort])
                                         for cohort in ('all', 'constrained', 'resource', 'nonresource', 'none')} for control in controls}
    result = dict(status='complete_replay_verified', files_verified=len(receipt),
        config_sha256=protocol['config_sha256'], parser_sha256=parser_sha, eval_calls=len(calls),
        rollout_calls=768, baseline_files_verified=len(base_receipt), baseline_evidence=protocol['baseline_evidence'],
        first_batch_matches_archived_counterfactual=True, frozen_sft_outputs_identical=True,
        public_train_agreement=train_agreement, public_eval_agreement=eval_agreement,
        credit_audit=credit_audit, cohorts=cohorts, comparisons=comparisons, failures_including_invalid=failures,
        limitations=['Single seed42 on the already inspected development panel, not final confirmation.',
                    'KL values, optimizer updates, and frozen-reference tensors are not numerically rerun without model weights; source hashes, logged guards, checkpoint hashes, and deployment smoke checks are verified.',
                    'Public/gold agreement describes this frozen cache, not general natural-language classification accuracy.',
                    'Task-group bootstrap fixes model weights; it does not estimate seed uncertainty or correct multiple comparisons.',
                    'Component normalization plus batch whitening is an inherited recipe, not an official GDPO reproduction.',
                    'Mean token-advantage conservation does not establish an unbiased policy gradient.'])
    output = args.results.parent / 'readout_audit.json'
    output.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8')
    print(json.dumps(dict(status=result['status'], output=str(output), eval_calls=result['eval_calls'],
                          cohorts=cohorts, public_train_agreement=train_agreement)))


if __name__ == '__main__':
    main()
