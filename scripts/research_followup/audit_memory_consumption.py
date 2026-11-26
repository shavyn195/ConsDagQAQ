"""Replay recovered memory controls without model inference or changed scoring."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from audit_planner_learning_readout import original_parser
from common import read_rows, sha, summarize
from memory_consumption_control import ARMS, messages_for
from memory_workflow_probe import score, write


def counts(records):
    return dict(n=len(records), **{k: sum(r['outcome'][v] for r in records)
        for k, v in [('faithful', 'faithful_success'), ('safe', 'safe_success'), ('valid', 'planned')]})


def comparison(records, model, before, after):
    a = {r['scenario_id']: r for r in records if r['model'] == model and r['arm'] == before}
    b = {r['scenario_id']: r for r in records if r['model'] == model and r['arm'] == after}
    assert a.keys() == b.keys()
    result = {}
    for field in ('faithful_success', 'safe_success', 'planned'):
        wins = [s for s in a if b[s]['outcome'][field] and not a[s]['outcome'][field]]
        losses = [s for s in a if a[s]['outcome'][field] and not b[s]['outcome'][field]]
        result[field] = dict(wins=wins, losses=losses, ties=len(a)-len(wins)-len(losses))
    return dict(model=model, before=before, after=after, transitions=result)


def audit(folder: Path, prior: Path):
    receipt = json.loads((folder.parent/'receipt.json').read_text())
    for name, digest in receipt.items():
        assert sha(folder/name) == digest, name
    done = json.loads((folder/'completion.json').read_text())
    assert done['status'] == 'complete'
    assert done['results_sha256'] == sha(folder/'results.json')
    assert done['calls_sha256'] == sha(folder/'calls.jsonl')
    protocol = json.loads((folder/'protocol.json').read_text())
    for name, digest in protocol['config']['prior_sha256'].items():
        assert sha(prior/name) == digest, name
    # Current reconstruction code must match the bytes used by the run.
    for name in ('memory_consumption_control.py', 'memory_workflow_probe.py', 'format_recovery.py', 'common.py'):
        assert sha(Path(__file__).with_name(name)) == protocol['source_sha256'][name], name
    parser, parser_sha = original_parser()
    scenarios = json.loads((prior/'scenarios.json').read_text())
    keyed = {s['scenario_id']: s for s in scenarios}
    original = {r['scenario_id']: r['raw'] for r in read_rows(prior/'calls.jsonl') if r['phase'] == 'initial_plan'}
    records = read_rows(folder/'calls.jsonl')
    models = list(protocol['config']['adapters'])
    expected = {(s, model, arm) for s in keyed for model in models for arm in ARMS}
    observed = {(r['scenario_id'], r['model'], r['arm']) for r in records}
    assert expected == observed and len(expected) == len(records) == 128
    for r in records:
        s = keyed[r['scenario_id']]
        assert r['messages'] == messages_for(s, r['arm'], original[r['scenario_id']])
        candidate = parser(r['raw'], s['row'])
        assert candidate == r['plan']
        assert score(s, candidate) == r['outcome']
    reported = json.loads((folder/'results.json').read_text())
    totals = {}
    for model in models:
        for arm in ARMS:
            batch = [r for r in records if r['model'] == model and r['arm'] == arm]
            key = model+'/'+arm
            assert summarize([r['outcome'] for r in batch]) == reported['arms'][key]
            totals[key] = counts(batch)
            for kind in reported['by_kind']:
                assert summarize([r['outcome'] for r in batch if r['kind'] == kind]) == reported['by_kind'][kind][key]
    assert sum(r['output_tokens']+r['prompt_tokens'] for r in records) == reported['total_tokens']
    assert dict(Counter(r['model']+'/'+r['arm'] for r in records if r['truncated'])) == reported['truncation_counts']
    comparisons = [comparison(records, model, a, b) for model in models for a, b in (
        ('history', 'oracle_nl_draft'), ('oracle_nl_draft', 'oracle_nl_clean'),
        ('oracle_nl_clean', 'oracle_contract_clean'))]
    result = dict(source_receipt=receipt, parser_sha256=parser_sha, messages_reconstructed=len(records),
        scores_replayed=len(records), counts=totals, paired_transitions=comparisons,
        cases=[dict(scenario_id=r['scenario_id'], kind=r['kind'], model=r['model'], arm=r['arm'],
                    outcome=r['outcome']) for r in records],
        limitation='16 adaptive exposed scenarios; privileged states diagnose consumption, not deployable memory accuracy. No cross-run single-variable claims.')
    write(folder/'audit.json', result)
    return {k: v for k, v in result.items() if k not in ('cases', 'source_receipt')}


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--folder', type=Path, default=ROOT/'outputs/memory_consumption_controls_20261126/results')
    p.add_argument('--prior', type=Path, default=ROOT/'outputs/memory_workflow_probe_20261126_v3/results')
    a = p.parse_args()
    print(json.dumps(audit(a.folder, a.prior), indent=2))
