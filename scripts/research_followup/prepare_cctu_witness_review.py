"""Freeze label-free inputs and all scoring sources before model inference."""
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess

from cctu_witness_review import ROOT, OUT, PARENT, read_rows, digest, build_case, make_tasks

SOURCES = ['cctu_witness_review.py', 'prepare_cctu_witness_review.py', 'audit_cctu_witness_review.py',
           'cctu_witness_runner.py', 'cctu_witness_waiter.py', 'manage_cctu_witness_review.py',
           'audit_cctu_trace.py', 'audit_cctu_typed.py', 'cctu_temporal_semantics.py',
           'cctu_trace_consequences.py', 'cctu_order_probe.py', 'cctu_typed_extraction.py',
           'audit_cctu_order_results.py', 'cctu_coverage_diagnostic.py']
PROTOCOL = 'reports/cctu_witness_review_protocol_20261128.md'
INPUTS = ['outputs/cctu_typed_extraction_20261128_v1/frozen_panel/source_panel.jsonl',
          'outputs/cctu_typed_extraction_20261128_v1/run_results/calls.jsonl',
          'outputs/cctu_typed_extraction_20261128_v1/frozen_panel/manifest.json']
EVALUATION = ['outputs/cctu_typed_extraction_20261128_v1/frozen_panel/labels.jsonl',
              'outputs/cctu_trace_consequences_20261128_v1/frozen_panel/probes_with_labels.jsonl']


def regenerate() -> tuple[list, list]:
    pm = json.loads((PARENT / 'frozen_panel/manifest.json').read_text())
    assert digest(PARENT / 'frozen_panel/source_panel.jsonl') == pm['source_panel_sha256']
    done = json.loads((PARENT / 'run_results/completion.json').read_text())
    assert digest(PARENT / 'run_results/calls.jsonl') == done['calls_sha256']
    sources = read_rows(PARENT / 'frozen_panel/source_panel.jsonl')
    calls = {c['id']: c for c in read_rows(PARENT / 'run_results/calls.jsonl') if c['arm'] == 'joint'}
    cases = [build_case(source, calls[source['id']]) for source in sources]
    return cases, make_tasks(sources, cases)


def verify_frozen() -> tuple[dict, list, list]:
    panel = OUT / 'frozen_panel'
    manifest = json.loads((panel / 'manifest.json').read_text())
    for name, value in manifest['hashes'].items():
        assert digest(panel / name) == value, name
    for name, value in {**manifest['inputs_sha256'], **manifest['source_sha256']}.items():
        assert digest(ROOT / name) == value, name
    assert digest(ROOT / PROTOCOL) == manifest['protocol_sha256']
    cases, tasks = regenerate()
    assert cases == read_rows(panel / 'cases.jsonl')
    assert tasks == read_rows(panel / 'panel.jsonl')
    return manifest, cases, tasks


def prepare() -> None:
    cases, tasks = regenerate()
    assert cases == json.loads((OUT / 'cpu_cases.json').read_text(encoding='utf8'))
    assert sum(bool(c['candidates']) for c in cases) >= 20
    panel = OUT / 'frozen_panel'
    panel.mkdir(exist_ok=False)
    for name, rows in [('cases.jsonl', cases), ('panel.jsonl', tasks)]:
        (panel / name).write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows), encoding='utf8')
    sources = {'scripts/research_followup/' + n: digest(Path(__file__).with_name(n)) for n in SOURCES}
    sources['tests/test_cctu_witness_review.py'] = digest(ROOT / 'tests/test_cctu_witness_review.py')
    manifest = dict(utc=datetime.now(timezone.utc).isoformat(),
                    code_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
                    hashes={n: digest(panel / n) for n in ['cases.jsonl', 'panel.jsonl']},
                    source_sha256=sources, inputs_sha256={n: digest(ROOT / n) for n in INPUTS},
                    evaluation_sha256={n: digest(ROOT / n) for n in EVALUATION},
                    implementation_sha256={n: sources['scripts/research_followup/' + n] for n in ['cctu_witness_runner.py', 'cctu_witness_waiter.py']},
                    protocol_sha256=digest(ROOT / PROTOCOL),
                    counts=dict(cases=len(cases), calls=len(tasks), candidates=sum(len(c['candidates']) for c in cases),
                                eligible_cases=sum(bool(c['candidates']) for c in cases)),
                    budget=dict(calls=len(tasks), max_new_tokens=768, active_seconds_cap=3600, parent_reused=True),
                    gate=dict(min_exact_gain_pair=3, min_exact_gain_parent=3, max_parent_correct_damage=2,
                              no_worse_than_fresh_and_source=True, max_fa_increase=0, max_fr_increase_pp=2),
                    source_disputed_ids=['47', '114', '168', '178', '179', '183', '189', '186'],
                    labels_used_in_generation=False, independent_confirmation=False,
                    note='88 exposed cases; one fixed candidate per tool, cap membership only; no label or oracle-probe upload.')
    (panel / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf8')
    verify_frozen()
    print(json.dumps(manifest['counts']))


if __name__ == '__main__':
    prepare()
