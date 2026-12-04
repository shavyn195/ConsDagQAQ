"""One coverage control: restore all source paragraphs for the frozen joint arm."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
from cctu_order_probe import sha, read_rows, write_rows

ROOT = Path(__file__).resolve().parents[2]
PARENT = ROOT / 'outputs/cctu_typed_extraction_20261128_v1'
OUTPUT = ROOT / 'outputs/cctu_typed_full_source_20261128_v1'


def full_tasks(parent_tasks, source_rows):
    sources = {r['id']: r for r in source_rows}
    tasks = []
    for old in parent_tasks:
        if old['arm'] != 'joint':
            continue
        t = deepcopy(old)
        r = sources[t['id']]
        full_text = '\n\n'.join(m['content'] for m in r['messages'])
        t['messages'][1]['content'] = 'Quoted task material:\n' + json.dumps(full_text, ensure_ascii=False) + '\nTool catalog:\n' + json.dumps(r['tools'], ensure_ascii=False)
        del t['selected_blocks']
        t['source_selection'] = 'all_original_message_content'
        tasks.append(t)
    return tasks


def prepare():
    p = OUTPUT / 'frozen_panel'
    p.mkdir(parents=True, exist_ok=False)
    pp = PARENT / 'frozen_panel'
    pm = json.loads((pp / 'manifest.json').read_text())
    for name in ['panel', 'source_panel', 'labels']:
        assert sha(pp / (name + '.jsonl')) == pm[name + '_sha256']
    source = read_rows(pp / 'source_panel.jsonl')
    tasks = full_tasks(read_rows(pp / 'panel.jsonl'), source)
    assert len(tasks) == len({t['id'] for t in tasks}) == 88
    for name in ['source_panel.jsonl', 'labels.jsonl']:
        (p / name).write_bytes((pp / name).read_bytes())
    write_rows(p / 'panel.jsonl', tasks)
    scripts = ['cctu_full_runner.py', 'cctu_full_waiter.py', 'cctu_order_probe.py']
    manifest = dict(utc=datetime.now(timezone.utc).isoformat(), counts=dict(cases=88, calls=88),
        parent_manifest_sha256=sha(pp / 'manifest.json'), parent_results_sha256=sha(PARENT / 'run_results/calls.jsonl'),
        **{name + '_sha256': sha(p / (name + '.jsonl')) for name in ['panel', 'source_panel', 'labels']},
        task_factory_sha256=sha(Path(__file__)), implementation_sha256={n: sha(Path(__file__).with_name(n)) for n in scripts},
        protocol_sha256=sha(ROOT / 'reports/cctu_typed_full_source_protocol_20261128.md'),
        budget=dict(joint_calls=1, joint_tokens=768, old_joint_reused=True),
        factor='All original message contents replace selected paragraphs; system prompt, catalog, output schema, weights and decoding unchanged.',
        gate=dict(missing_global_caps_ids=['51', '64', '129', '68'], min_recovered_caps=3, max_composite_loss=2, max_type_loss=2),
        exposure='Same 88 already exposed development cases; source coverage diagnosis only; not a new joint-vs-independent comparison.')
    (p / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf8')
    print(json.dumps(manifest['counts']))


if __name__ == '__main__':
    prepare()
