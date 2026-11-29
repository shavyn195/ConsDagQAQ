"""Four matched GRPO arms; the compiler cache is held fixed."""
import argparse
import gc
import json
from pathlib import Path
import sys
import time

from common import read_rows, sha, summarize, public_row
from contribution2_memory_grpo import load_inputs, generate, outcome_with_types
from planner_grpo_core import load_policy_reference
from active_reward_train import train_arm


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--config', type=Path, required=True)
    p.add_argument('--prepare-only', action='store_true')
    a = p.parse_args()
    sys.path.insert(0, str(a.root / 'src'))
    sys.path.insert(1, '/root/ConsDagSubmissionReview/src')
    cfg = json.loads(a.config.read_text())
    values = load_inputs(a.root, cfg)
    training, _, compiled, _, _, _, _, evaluation, cache, protocol = values
    assert len(training) == 96 and len(evaluation) == 72
    assert not {r['group_id'] for r in training} & {r['group_id'] for r in evaluation}
    assert cfg['arms'] == ['active_plain', 'active_whiten']
    a.out.mkdir(parents=True, exist_ok=True)
    with (a.out / 'protocol.json').open('x') as f:
        json.dump(dict(config=cfg, config_sha256=sha(a.config), inputs=protocol,
            source_sha256={p.name: sha(p) for p in Path(__file__).parent.glob('*.py')},
            compiler_frozen=True, parser_learning_claim=False), f, indent=2)
    if a.prepare_only:
        print(json.dumps(dict(preflight='PASS', training=96, evaluation=72, arms=cfg['arms'])))
        return
    import os
    import torch
    from peft import PeftModel
    from run_e1 import load_model
    from sub_e2_monolithic import parse_plan
    from format_recovery import explicit_messages
    assert os.environ.get('CONSDAG_V6_LOCK_FD')
    torch.set_num_threads(1)
    assert torch.cuda.is_bf16_supported()
    start = time.monotonic()
    decisions = []
    with (a.out / 'calls.jsonl').open('x', encoding='utf8') as calls, (a.out / 'decisions.jsonl').open('x') as log:
        for arm in cfg['arms']:
            torch.manual_seed(cfg['seed'])
            torch.cuda.manual_seed_all(cfg['seed'])
            base, tok = load_model(str(a.root / 'models' / cfg['model']), 'bf16')
            if arm == 'sft':
                model = PeftModel.from_pretrained(base, cfg['memory_adapter'], is_trainable=False)
            else:
                model = load_policy_reference(base, Path(cfg['memory_adapter']))
                out = a.out / arm
                out.mkdir(exist_ok=False)
                mode, scale = arm.split('_')
                result = train_arm(model, tok, training, compiled, 'contract',
                    dict(cfg, separation_mode=mode, batch_whitening=scale == 'whiten'), out)
                assert result['status'] == 'complete' and result['steps'] == 24
            model.eval()
            model.config.use_cache = True
            tick = time.monotonic()
            for row in evaluation:
                assert time.monotonic() - tick < cfg['eval_seconds_cap']
                messages = explicit_messages(row, cache[row['sample_id']]['raw'])
                call = generate(model, tok, messages, cfg)
                plan = parse_plan(call['raw'], public_row(row))
                outcome = outcome_with_types(row, plan)
                call.update(sample_id=row['sample_id'], arm=arm, messages=messages)
                record = dict(sample_id=row['sample_id'], arm=arm, plan=plan, outcome=outcome)
                print(json.dumps(call, ensure_ascii=False), file=calls, flush=True)
                print(json.dumps(record), file=log, flush=True)
                decisions.append(record)
                print(json.dumps(dict(phase='eval', arm=arm, total=len(decisions))), flush=True)
            del model, base, tok
            gc.collect()
            torch.cuda.empty_cache()
    grouped = {arm: [r['outcome'] for r in decisions if r['arm'] == arm] for arm in cfg['arms']}
    report = dict(status='complete', arms={k: summarize(v) for k, v in grouped.items()},
        eval_calls=len(decisions), seconds=time.monotonic() - start,
        compiler_frozen=True, note='Functional/constraint reward separation; parser is not trained in this planner experiment.')
    (a.out / 'results.json').write_text(json.dumps(report, indent=2))
    (a.out / 'completion.json').write_text(json.dumps(dict(status='complete', results_sha256=sha(a.out / 'results.json'),
        calls_sha256=sha(a.out / 'calls.jsonl'), decisions_sha256=sha(a.out / 'decisions.jsonl'))))
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    main()
