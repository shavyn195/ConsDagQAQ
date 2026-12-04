"""One fixed baseline-strength control: remove irrelevant type definitions only."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
from cctu_order_probe import sha, read_rows, write_rows
from cctu_typed_extraction import COMMON

ROOT = Path(__file__).resolve().parents[2]
PARENT = ROOT / 'outputs/cctu_typed_extraction_20261128_v1'
OUTPUT = ROOT / 'outputs/cctu_type_focus_20261128_v1'
DEFINITIONS = {
    'independent_order': ['edges contains [predecessor,successor]: each successor invocation requires the predecessor to have been called in an earlier turn. '],
    'independent_parallel': [
        'parallel_groups contains lists of tool names that must be called in the same turn; preserve repeated names if the same tool must be called multiple times in that turn. ',
        'For each tool in a parallel group, every invocation must include at least one complete allowed group containing it. ',
        'Separate group entries are alternatives, not a requirement to execute all groups simultaneously. '],
    'independent_caps': ['max_calls maps exact tool names to explicitly stated nonnegative integer maximum total calls per tool. ']}
HEADER = 'The three types are: edges, parallel_groups, and max_calls. '


def focused_tasks(parent_tasks):
    tasks = []
    for old in parent_tasks:
        if old['arm'] == 'joint':
            continue
        task = deepcopy(old)
        instruction = task['messages'][0]['content']
        assert instruction.startswith(COMMON + '\n')
        assert instruction.count(HEADER) == 1
        instruction = instruction.replace(HEADER, '')
        for arm, sentences in DEFINITIONS.items():
            for sentence in sentences:
                assert instruction.count(sentence) == 1
                if arm != old['arm']:
                    instruction = instruction.replace(sentence, '')
        task['messages'][0]['content'] = instruction
        tasks.append(task)
    return tasks


def prepare():
    panel = OUTPUT / 'frozen_panel'
    panel.mkdir(parents=True, exist_ok=False)
    parent_panel = PARENT / 'frozen_panel'
    old = json.loads((parent_panel / 'manifest.json').read_text())
    assert sha(parent_panel / 'panel.jsonl') == old['panel_sha256']
    tasks = focused_tasks(read_rows(parent_panel / 'panel.jsonl'))
    assert len(tasks) == 264 and len({t['id'] for t in tasks}) == 88
    for name in ['source_panel.jsonl', 'labels.jsonl']:
        (panel / name).write_bytes((parent_panel / name).read_bytes())
    write_rows(panel / 'panel.jsonl', tasks)
    scripts = ['cctu_focus_runner.py', 'cctu_focus_waiter.py', 'cctu_order_probe.py']
    manifest = dict(utc=datetime.now(timezone.utc).isoformat(), counts=dict(cases=88, calls=264),
        parent_manifest_sha256=sha(parent_panel / 'manifest.json'), parent_results_sha256=sha(PARENT / 'run_results/calls.jsonl'),
        panel_sha256=sha(panel / 'panel.jsonl'), source_panel_sha256=sha(panel / 'source_panel.jsonl'), labels_sha256=sha(panel / 'labels.jsonl'),
        task_factory_sha256=sha(Path(__file__)), implementation_sha256={n: sha(Path(__file__).with_name(n)) for n in scripts},
        parent_runner_sha256=sha(Path(__file__).with_name('cctu_typed_runner.py')),
        protocol_sha256=sha(ROOT / 'reports/cctu_type_focus_protocol_20261128.md'),
        budget=dict(independent_calls=3, independent_tokens_per_call=256, joint_calls=0, joint_reused=True),
        factor='Delete irrelevant type-definition sentences and common type enumeration, preserving all other instruction text and all user evidence.',
        gate=dict(min_focused_composite_gain=5, joint_remaining_gain=5, max_type_loss=2),
        exposure='Same 88 development cases; baseline validity diagnosis, no heldout confirmation or method expansion.')
    (panel / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf8')
    print(json.dumps(manifest['counts']))


if __name__ == '__main__':
    prepare()
