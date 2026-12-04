"""Explicitly exploratory trace slices; never changes primary scores or gates."""
import json
from pathlib import Path
from collections import Counter
from cctu_order_probe import read_rows, sha
from cctu_trace_consequences import OUTPUT as BASE
from audit_cctu_trace_json import OUTPUT
from audit_cctu_trace import summarize


def main():
    probes = {(c['id'], p['probe_id']): p for c in read_rows(BASE / 'frozen_panel/probes_with_labels.jsonl') for p in c['probes']}
    decisions = json.loads((OUTPUT / 'comparison_decisions.json').read_text())
    slices = {
        'legal_active_requirements': lambda p: p['allowed'] and bool(p.get('active_requirements')),
        'legal_no_active_requirement': lambda p: p['allowed'] and not p.get('active_requirements'),
        'legal_multiple_turns': lambda p: p['allowed'] and len(p['trace']) > 1,
        'illegal_multiple_turns': lambda p: not p['allowed'] and len(p['trace']) > 1,
        'illegal_same_tool_repeats_in_turn': lambda p: not p['allowed'] and any(len(set(turn)) < len(turn) for turn in p['trace']),
        'first_two_ids': lambda p: p['probe_id'] in ['p01', 'p02'],
        'later_ids': lambda p: p['probe_id'] not in ['p01', 'p02'],
    }
    result = {name: {arm: summarize([r for r in rows if rule(probes[r['id'], r['probe_id']])])
                     for arm, rows in decisions.items()} for name, rule in slices.items()}
    per_case = {}
    for arm, rows in decisions.items():
        grouped = {}
        for r in rows:
            grouped.setdefault(r['id'], []).append(r)
        per_case[arm] = {case: summarize(group) for case, group in grouped.items()}
    errors = {arm: Counter(tuple(r['gold_errors']) for r in rows if r['allowed'] and not r['gold_allowed'])
              for arm, rows in decisions.items()}
    payload = dict(status='exploratory_post_interface_diagnosis_not_primary_gate',
                   decisions_sha256=sha(OUTPUT / 'comparison_decisions.json'),
                   probes_sha256=sha(BASE / 'frozen_panel/probes_with_labels.jsonl'),
                   slices=result, per_case=per_case,
                   false_allow_signature_counts={arm: {','.join(k): v for k, v in counts.items()} for arm, counts in errors.items()})
    (OUTPUT / 'exploratory_slices.json').write_text(json.dumps(payload, indent=2), encoding='utf8')
    print(json.dumps({name: {arm: {k: values[k] for k in ['probes', 'false_allow', 'false_reject', 'correct', 'abstained_probes']}
                                   for arm, values in block.items() if arm.startswith('first_json/')}
                      for name, block in result.items()}, indent=2))


if __name__ == '__main__':
    main()
