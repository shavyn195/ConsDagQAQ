"""Replay rewards, normalization, common starting samples and execution outcomes."""
from collections import defaultdict
import json
from pathlib import Path
import sys
import zipfile
import hashlib
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from common import read_rows, evaluate_plan, sha
from reward_separation_objective import assign_group, scale_batch, reward_value
from sub_e2_monolithic import parse_plan


def read(path):
    return json.loads(Path(path).read_text(encoding='utf8'))


def main():
    out = ROOT / 'outputs/reward_separation_20261129_v1'
    run = out / 'results'
    deploy = read(out / 'deployment.json')
    with zipfile.ZipFile(out / 'run_source_bytes.zip') as archive:
        for name, digest in deploy['source_sha256'].items():
            assert hashlib.sha256(archive.read(name)).hexdigest() == digest
            assert sha(ROOT / name) == digest
    for name, digest in read(out / 'receipt.json').items():
        assert sha(run / name) == digest
    cfg = read(ROOT / 'configs/reward_separation_20261129.json')
    protocol = read(run / 'protocol.json')
    assert protocol['config_sha256'] == sha(ROOT / 'configs/reward_separation_20261129.json')
    assert protocol['compiler_frozen'] and not protocol['parser_learning_claim']
    done = read(run / 'completion.json')
    assert done['status'] == 'complete'
    for field, name in [('results_sha256', 'results.json'), ('calls_sha256', 'calls.jsonl'), ('decisions_sha256', 'decisions.jsonl')]:
        assert done[field] == sha(run / name)
    training = {r['sample_id']: r for r in read_rows(ROOT / 'data/processed_v6/train.jsonl')}
    evaluation = {r['sample_id']: r for r in read_rows(ROOT / cfg['independent_panel'])}
    first_batches, train_stats = [], {}
    for arm in cfg['arms']:
        rows = read_rows(run / arm / 'rollouts.jsonl')
        assert len(rows) == 384
        batches = defaultdict(list)
        for r in rows:
            assert r['sample_id'] in protocol['inputs']['train_sample_ids']
            assert abs(r['reward'] - reward_value(training[r['sample_id']], r['plan'], cfg['reward_mode'])) < 1e-12
            assert r['outcome'] == evaluate_plan(training[r['sample_id']], r['plan'])
            batches[r['batch']].append(r)
        mode, norm = arm.split('_')
        fv = cv = both = 0
        for batch in batches.values():
            rebuilt = []
            by_id = defaultdict(list)
            for r in batch:
                by_id[r['sample_id']].append(r)
            assert len(by_id) == 8 and len(batch) == 32
            for group in by_id.values():
                assert len(group) == 4
                scores = assign_group(group, [], n_constraints=len(training[group[0]['sample_id']]['gold']['constraints']),
                    mode='sequence', separation=mode, epsilon=cfg['advantage_epsilon'])
                for old, score in zip(group, scores):
                    assert all(old[k] == v for k, v in score.items())
                    rebuilt.append({**old, **score})
                f = len({r['functional_reward'] for r in scores}) > 1
                c = len({r['constraint_reward'] for r in scores}) > 1
                fv += f; cv += c; both += f and c
            scale_batch(rebuilt, epsilon=cfg['advantage_epsilon'], enabled=norm == 'whiten')
            assert all(a['advantage'] == b['advantage'] and a['token_advantage_vector'] == b['token_advantage_vector']
                       for a, b in zip(batch, rebuilt))
        steps = read_rows(run / arm / 'train_steps.jsonl')
        summary = read(run / arm / 'training.json')
        assert summary['status'] == 'complete' and summary['reference_unchanged'] and len(steps) == summary['steps'] == 24
        first_batches.append([{k: r[k] for k in ['sample_id', 'draw', 'raw', 'prefix', 'completion', 'reward']} for r in batches[0]])
        train_stats[arm] = dict(function_variable_groups=fv, constraint_variable_groups=cv, both_variable_groups=both,
            training=summary)
    assert all(batch == first_batches[0] for batch in first_batches)
    calls = read_rows(run / 'calls.jsonl')
    decisions = read_rows(run / 'decisions.jsonl')
    assert len(calls) == len(decisions) == 360
    grouped = defaultdict(list)
    for call, decision in zip(calls, decisions):
        assert call['sample_id'] == decision['sample_id'] and call['arm'] == decision['arm']
        row = evaluation[call['sample_id']]
        plan = parse_plan(call['raw'], row)
        assert plan == decision['plan']
        outcome = evaluate_plan(row, plan)
        assert all(decision['outcome'][k] == v for k, v in outcome.items())
        grouped[call['arm']].append(outcome)
    summary, comparisons = {}, {}
    for arm, rows in grouped.items():
        assert {r['sample_id'] for r in rows} == set(evaluation)
        ei = [r for r in rows if r['variant'] != 'none']
        n = [r for r in rows if r['variant'] == 'none']
        summary[arm] = dict(n=72, functional=sum(r['planned'] and r['completed'] for r in rows),
            constrained_n=48, safe=sum(r['safe_success'] for r in ei), faithful=sum(r['faithful_success'] for r in ei),
            none_n=24, none_preserved=sum(r['faithful_success'] for r in n))
    for norm in ['plain', 'whiten']:
        before, after = grouped['merged_' + norm], grouped['separate_' + norm]
        deltas = defaultdict(list)
        for a, b in zip(before, after):
            assert a['sample_id'] == b['sample_id']
            if a['variant'] != 'none':
                deltas[a['group_id']].append(int(b['safe_success']) - int(a['safe_success']))
        values = np.array([sum(v) / len(v) for v in deltas.values()])
        rng = np.random.default_rng(20261129)
        boot = values[rng.integers(0, len(values), (10000, len(values)))].mean(1) * 100
        x, y = summary['merged_' + norm], summary['separate_' + norm]
        comparisons[norm] = dict(safe_delta=y['safe']-x['safe'], functional_delta=y['functional']-x['functional'],
            none_delta=y['none_preserved']-x['none_preserved'], safe_delta_ci95_pp=np.quantile(boot, [.025,.975]).tolist())
    direction = all(r['safe_delta'] >= 0 for r in comparisons.values())
    gate = direction and any(r['safe_delta'] >= 3 and r['functional_delta'] >= -1 and r['none_delta'] >= -1
                             for r in comparisons.values())
    report = dict(status='complete_replay_verified', summaries=summary, comparisons=comparisons,
        train=train_stats, next_seed_gate=gate, compiler_frozen=True,
        parser_effect='not measured: compiler was not updated', exposure='previously exposed synthetic dev')
    (out / 'audit.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(dict(summaries=summary, comparisons=comparisons, next_seed_gate=gate), indent=2))


if __name__ == '__main__':
    main()
