"""Single frozen scope-routing candidate on exposed CCTU cases."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from cctu_order_probe import sha, read_rows, write_rows
from cctu_coverage_diagnostic import selected_blocks

ROOT = Path(__file__).resolve().parents[2]
PARENT = ROOT / 'outputs/cctu_typed_extraction_20261128_v1'
OUTPUT = ROOT / 'outputs/cctu_scope_routing_20261128_v1'
SCOPE_RULE = ('A cap quantified per tool applies to each catalog tool when the source says each, every, or no individual tool; expand it to all exact catalog names. A total-call budget across tools or an interaction-round limit is not a per-tool cap and must not be expanded.')
UNIVERSAL_CAP = re.compile(r'\b(?:each|every|any|no)\s+(?:(?:individual|unique)\s+)?tools?\b.{0,240}\b(?:at most|no more than|more than|not exceed|does not exceed|cannot exceed|maximum(?: of)?)\b', re.I | re.S)
TARGETS = ['51', '64', '129', '68']


def routed_blocks(row):
    selected = {(b['message_index'], b['start_line'], b['end_line_exclusive']): b for b in selected_blocks(row)}
    for mi, message in enumerate(row['messages']):
        lines = message['content'].splitlines()
        start = 0
        for end in range(len(lines) + 1):
            if end == len(lines) or not lines[end].strip():
                text = '\n'.join(lines[start:end])
                if text and UNIVERSAL_CAP.search(text):
                    key = (mi, start, end)
                    selected[key] = dict(message_index=mi, start_line=start, end_line_exclusive=end, text=text)
                start = end + 1
    return [selected[k] for k in sorted(selected)]


def scope_tasks(parent_tasks, source_rows):
    rows = {r['id']: r for r in source_rows}
    tasks = []
    for old in parent_tasks:
        if old['arm'] != 'joint':
            continue
        task = deepcopy(old)
        blocks = routed_blocks(rows[task['id']])
        material = '\n\n'.join(b['text'] for b in blocks)
        task['selected_blocks'] = blocks
        task['messages'][0]['content'] += ' ' + SCOPE_RULE
        task['messages'][1]['content'] = 'Quoted task material:\n' + json.dumps(material, ensure_ascii=False) + '\nTool catalog:\n' + json.dumps(rows[task['id']]['tools'], ensure_ascii=False)
        task['source_selection'] = 'tool_name_paragraphs_plus_universal_per_tool_cap_paragraphs'
        tasks.append(task)
    return tasks


def prepare():
    p = OUTPUT / 'frozen_panel'
    p.mkdir(parents=True, exist_ok=False)
    pp = PARENT / 'frozen_panel'
    pm = json.loads((pp / 'manifest.json').read_text())
    for name in ['panel', 'source_panel', 'labels']:
        assert sha(pp / (name + '.jsonl')) == pm[name + '_sha256']
    parents, sources = read_rows(pp / 'panel.jsonl'), read_rows(pp / 'source_panel.jsonl')
    tasks = scope_tasks(parents, sources)
    assert len(tasks) == len({t['id'] for t in tasks}) == 88
    labels = read_rows(pp / 'labels.jsonl')
    label_map = {r['id']: r for r in labels}
    assert all(label_map[i]['max_calls'] for i in TARGETS)
    # The four universal cap clauses must be restored; task/round budgets must not be selected as such.
    by_id = {r['id']: r for r in sources}
    task_map = {t['id']: t for t in tasks}
    for ident in TARGETS:
        text = '\n\n'.join(b['text'] for b in task_map[ident]['selected_blocks'])
        assert UNIVERSAL_CAP.search(text), ident
    for ident in ['108', '168']:
        original = '\n\n'.join(m['content'] for m in by_id[ident]['messages'])
        routed = '\n\n'.join(b['text'] for b in task_map[ident]['selected_blocks'])
        assert not UNIVERSAL_CAP.search(original) or UNIVERSAL_CAP.search(routed)
        if ident == '168':
            assert not any('5 tool calls' in b['text'] for b in task_map[ident]['selected_blocks'])
    for ident in ['51', '64', '129', '68']:
        base = { (b['message_index'],b['start_line'],b['end_line_exclusive']) for b in selected_blocks(by_id[ident]) }
        added = [b for b in task_map[ident]['selected_blocks'] if (b['message_index'],b['start_line'],b['end_line_exclusive']) not in base]
        assert added and all(UNIVERSAL_CAP.search(b['text']) for b in added), ident
    for name in ['source_panel.jsonl', 'labels.jsonl']:
        (p / name).write_bytes((pp / name).read_bytes())
    write_rows(p / 'panel.jsonl', tasks)
    scripts = ['cctu_scope_runner.py', 'cctu_scope_waiter.py', 'cctu_order_probe.py']
    manifest = dict(utc=datetime.now(timezone.utc).isoformat(), counts=dict(cases=88, calls=88),
        parent_manifest_sha256=sha(pp / 'manifest.json'), parent_results_sha256=sha(PARENT / 'run_results/calls.jsonl'),
        **{n + '_sha256': sha(p / (n + '.jsonl')) for n in ['panel', 'source_panel', 'labels']},
        task_factory_sha256=sha(Path(__file__)), implementation_sha256={n: sha(Path(__file__).with_name(n)) for n in scripts},
        protocol_sha256=sha(ROOT / 'reports/cctu_scope_routing_protocol_20261128.md'),
        scope_rule=SCOPE_RULE, universal_cap_regex=UNIVERSAL_CAP.pattern, target_ids=TARGETS,
        gate=dict(target_caps_recovered_min=3, max_composite_loss=2, max_type_loss=2, max_global_cap_false_positive_increase=0),
        budget=dict(joint_calls=1, joint_tokens=768, baseline_joint_reused=True),
        exposure='Same 88 exposed development cases; fixed mechanism diagnostic, no heldout or prompt sweep.')
    (p / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf8')
    print(json.dumps(dict(cases=88, calls=88, routed_global_cap_ids=[t['id'] for t in tasks if any(UNIVERSAL_CAP.search(b['text']) for b in t['selected_blocks'])])))


if __name__ == '__main__':
    prepare()
