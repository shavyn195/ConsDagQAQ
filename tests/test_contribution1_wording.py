"""The challenge must alter language without silently changing the task truth."""
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts/research_followup'))
from common import read_rows
from contribution1_wording_challenge import validate_pairs
from contribution1_wait_wording import active_processes, dependency_state
from common import sha


def inputs():
    folder = ROOT / 'outputs/contribution3_dataset_validation_20261126'
    rows = read_rows(folder / 'independent_wording_challenge.jsonl')
    manifest = json.loads((folder / 'independent_wording_manifest.json').read_text())
    source = {r['sample_id']: r for r in read_rows(folder / 'independent_dev_panel.jsonl')}
    return rows, manifest['mapping'], source


def test_fixed_wording_pairs_preserve_task_truth():
    rows, mapping, source = inputs()
    # Reference is the frozen original panel, selected before any challenge prediction.
    assert len(validate_pairs(rows, mapping, source)) == 48


def test_silent_task_change_rejected():
    rows, mapping, source = inputs()
    changed = deepcopy(rows)
    changed[0]['task']['data_class'] = 'UNDECLARED_TEST_MUTATION'
    try:
        validate_pairs(changed, mapping, source)
    except AssertionError:
        return
    raise AssertionError('Changing task truth must not be accepted as a wording intervention')


def test_changed_constraint_parameter_rejected():
    rows, mapping, source = inputs()
    changed = deepcopy(rows)
    row = next(r for r in changed if r['gold']['constraints'])
    row['gold']['constraints'][0]['params']['UNDECLARED_TEST_MUTATION'] = True
    try:
        validate_pairs(changed, mapping, source)
    except AssertionError:
        return
    raise AssertionError('Changing a constraint parameter must fail before inference')


def test_running_waiter_is_not_mistaken_for_finished_worker():
    with TemporaryDirectory() as folder:
        proc = Path(folder)
        for pid, command in [(12, b'python /job/contribution2_wait.py'),
                             (13, b'python /other/contribution2_memory_grpo.py')]:
            (proc / str(pid)).mkdir()
            (proc / str(pid) / 'cmdline').write_bytes(command.replace(b' ', b'\0'))
        assert active_processes('/job', ('contribution2_wait.py', 'contribution2_memory_grpo.py'), proc) == [12]


def test_incomplete_main_run_prevents_wording_launch():
    with TemporaryDirectory() as folder:
        root = Path(folder)
        fair = root / 'main/results'; fair.mkdir(parents=True)
        (fair.parent / 'launch.json').write_text('{}')
        proc = root / 'proc'; proc.mkdir()
        state = dependency_state(fair, root / 'later', proc)
        assert not state['ready'] and state['fatal'] and state['reason'] == 'main_terminated_incomplete'


def test_complete_main_waits_until_second_queue_was_launched():
    with TemporaryDirectory() as folder:
        root = Path(folder)
        fair = root / 'main/results'; fair.mkdir(parents=True)
        (fair.parent / 'launch.json').write_text('{}')
        (fair / 'results.json').write_text('{"status":"complete"}')
        (fair / 'calls.jsonl').write_text('{}\n')
        (fair / 'completion.json').write_text(json.dumps(dict(status='complete',
            results_sha256=sha(fair / 'results.json'), calls_sha256=sha(fair / 'calls.jsonl'))))
        predecessor = root / 'later'; predecessor.mkdir()
        proc = root / 'proc'; proc.mkdir()
        state = dependency_state(fair, predecessor, proc)
        assert not state['ready'] and state['reason'] == 'memory_rl_not_launched'
        (predecessor / 'launch.json').write_text('{}')
        assert dependency_state(fair, predecessor, proc)['ready']
