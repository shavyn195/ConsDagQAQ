"""Preserve partial local baseline when the registered evaluation budget is unattainable."""
from datetime import datetime, timezone
import json
from pathlib import Path
import psutil

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT/'outputs/compiler_reward_separation_20261129_v3'

if __name__ == '__main__':
    state = json.loads((OUT/'results/state.json').read_text())
    rows = [json.loads(line) for line in (OUT/'results/calls.jsonl').read_text().splitlines()]
    assert rows and all(row['arm'] == 'sft' for row in rows)
    assert not any((OUT/'results'/arm/'training.json').exists() for arm in (
        'merged_plain','separate_plain','merged_whiten','separate_whiten'))
    evidence = dict(utc=datetime.now(timezone.utc).isoformat(), original_state=state,
        completed_baseline_calls=len(rows), baseline_target=216,
        generation_seconds=sum(row['seconds'] for row in rows),
        registered_eval_seconds_cap=1800,
        reason='Observed local throughput cannot complete the registered baseline within 1800 seconds; preserve partial outputs and rerun complete comparisons on the server.',
        scientific_result=False, training_updates=0)
    if state['status'] == 'running':
        process = psutil.Process(state['pid'])
        command = process.cmdline()
        assert command[-2:] == ['scripts/research_followup/compiler_reward_runner_v3.py','run'], command
        evidence['terminated_command'] = command
        process.terminate()
        process.wait(timeout=30)
        evidence['status'] = 'stopped_local_budget_unattainable'
        (OUT/'results/state.json').write_text(json.dumps(evidence,indent=2))
    else:
        evidence['status'] = 'already_ended_local_budget_unattainable'
    with (OUT/'local_budget_stop.json').open('x') as handle:
        json.dump(evidence,handle,indent=2)
    print(json.dumps(evidence,indent=2))
