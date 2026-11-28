"""Freeze identical tasks with a single output decoding constraint added."""
from datetime import datetime, timezone
import json
from pathlib import Path
from cctu_order_probe import sha
import audit_cctu_trace as parent
from audit_cctu_trace_json import OUTPUT, ROOT


def main():
    old, tasks, cases = parent.verify_frozen()
    p = OUTPUT / 'frozen_panel'
    p.mkdir(parents=True, exist_ok=False)
    (p / 'panel.jsonl').write_bytes((parent.OUTPUT / 'frozen_panel/panel.jsonl').read_bytes())
    runtime = ['cctu_trace_json_runner.py', 'cctu_trace_json_waiter.py', 'cctu_trace_json_grammar.py', 'cctu_order_probe.py']
    scripts = runtime + ['prepare_cctu_trace_json.py', 'audit_cctu_trace_json.py', 'audit_cctu_trace.py', 'cctu_trace_consequences.py']
    source = {'scripts/research_followup/' + n: sha(Path(__file__).with_name(n)) for n in scripts}
    m = dict(utc=datetime.now(timezone.utc).isoformat(), counts=old['counts'], panel_sha256=sha(p / 'panel.jsonl'),
             parent_manifest_sha256=sha(parent.OUTPUT / 'frozen_panel/manifest.json'),
             parent_results_sha256=sha(parent.OUTPUT / 'run_results/calls.jsonl'),
             parent_decisions_sha256=sha(parent.OUTPUT / 'comparison_decisions.json'),
             implementation_sha256={n: sha(Path(__file__).with_name(n)) for n in runtime}, source_sha256=source,
             protocol_sha256=sha(ROOT / 'reports/cctu_trace_json_control_protocol_20261128.md'),
             budget=old['budget'], gates=old['gates'], factor='Finite output JSON trie only; every old input byte retained')
    (p / 'manifest.json').write_text(json.dumps(m, indent=2), encoding='utf8')
    print(json.dumps(m['counts']))


if __name__ == '__main__':
    main()
