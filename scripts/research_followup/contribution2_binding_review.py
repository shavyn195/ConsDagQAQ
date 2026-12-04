"""Public-invalidity selected v6 contract review; frozen diagnostics, no training."""
from __future__ import annotations
import argparse
from collections import defaultdict
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from common import evaluate_plan, public_row, read_rows, sha, summarize
from partial_contract import split_contract
from review_contracts import project_fields
from review_contracts_format import messages as inherited_messages
from run_e1 import chat_messages, strict_parse
from trust_env import default_plan, normalize_constraint, plan

SEEDS = (42, 43, 44)
SPLITS = ('test_tpl_ho', 'test_struct_ho')
POLICIES = ('unreviewed', 'invalid_fields', 'unresolved_bindings',
            'whole_triggered', 'whole_always', 'blind_triggered', 'blind_always')


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')


def invalid(raw, task):
    return bool(split_contract(raw, task)['unknown'])


def select_panel(rows_by_split, predictions, *, salt, controls_per_split=12):
    """All groups with any public-invalid output, plus hash-chosen valid groups.

    Selection reads no gold, scores, variants or reviewer output. Complete sibling
    membership is validated afterwards, separately from the selection criterion.
    """
    selected = []; census = {}; memberships = {}
    for split in SPLITS:
        rows = rows_by_split[split]
        ids = [r['sample_id'] for r in rows]
        groups = {r['group_id'] for r in rows}; triggered = set()
        maps = {}
        for seed in SEEDS:
            records = predictions[(split, seed)]
            assert [r['sample_id'] for r in records] == ids and len(set(ids)) == len(ids)
            maps[seed] = {r['sample_id']: r['raw'] for r in records}
            bad = [r for r in rows if invalid(maps[seed][r['sample_id']], r['task'])]
            triggered.update(r['group_id'] for r in bad)
            census[f'{split}/seed{seed}'] = dict(records=len(rows), invalid=len(bad),
                mixed=sum(bool(split_contract(maps[seed][r['sample_id']], r['task'])['known']) for r in bad))
        controls = sorted(groups-triggered, key=lambda g: hashlib.sha256((salt+g).encode()).digest())[:controls_per_split]
        assert len(controls) == controls_per_split
        memberships[split] = dict(triggered=sorted(triggered), controls=controls)
        chosen = sorted(triggered | set(controls), key=lambda g: hashlib.sha256((salt+g).encode()).digest())
        for group in chosen:
            siblings = [r for r in rows if r['group_id'] == group]
            assert sorted(r['variant'] for r in siblings) == ['explicit', 'implicit', 'none']
            for row in siblings:
                for seed in SEEDS:
                    selected.append(dict(row=row, split=split, compiler_seed=seed,
                        stratum='triggered_group' if group in triggered else 'public_valid_control',
                        compiler_raw=maps[seed][row['sample_id']]))
    return selected, dict(census=census, groups=memberships, salt=salt, selection_uses_gold=False)


def review_messages(row, raw, arm):
    if arm == 'blind_compile':
        # A genuine no-draft control: no previous plan, invalidity flag or output.
        return chat_messages(public_row(row))
    if arm in ('whole_review', 'invalid_fields'):
        return inherited_messages(public_row(row), raw, default_plan(row['task']),
                                  'full_binding' if arm == 'whole_review' else arm)
    assert arm == 'unresolved_bindings'
    result = inherited_messages(public_row(row), raw, default_plan(row['task']), 'full_binding')
    view = split_contract(raw, row['task'])
    indices = [u['index'] for u in view['unknown']]
    result[-1]['content'] += ('\nThis arm limits edits to unresolved clauses at zero-based indices: '
        + json.dumps(indices) + '. Recheck the COMPLETE meaning of each such clause, including its type, '
        'applicability, both roles, direction, parameters and original request evidence. A legal role '
        'inside an unresolved clause may be wrong. Preserve the number and order of clauses and leave '
        'every other clause unchanged. Return the complete contract JSON. If the whole input envelope '
        'is invalid, recompile the complete contract instead. Do not copy review context into the answer.\nContract JSON:')
    return result


def project_bindings(raw, reviewed, task):
    view = split_contract(raw, task)
    if not view['envelope_valid']:
        return reviewed
    before = json.loads(raw)
    if reviewed is None or len(reviewed['constraints']) != len(before['constraints']):
        return None
    result = deepcopy(before)
    for item in view['unknown']:
        result['constraints'][item['index']] = deepcopy(reviewed['constraints'][item['index']])
    return strict_parse(json.dumps(result))


def applied_contract(raw, generated, arm, task):
    before = strict_parse(raw); reviewed = strict_parse(generated)
    if arm == 'invalid_fields':
        projected = project_fields(before, reviewed, task)
        # Prespecified simple fallback fixes the old diagnostic's refusal artifact.
        return (before, True) if projected is None else (projected, False)
    if arm == 'unresolved_bindings':
        projected = project_bindings(raw, reviewed, task)
        return (before, True) if projected is None else (projected, False)
    return reviewed, False


def consume(row, parsed):
    candidate = None
    if parsed is not None and all(normalize_constraint(c, row['task']) is not None for c in parsed['constraints']):
        candidate, _ = plan(row['task'], parsed['constraints'])
    return candidate, evaluate_plan(row, candidate)


def prompt_key(messages):
    return hashlib.sha256(json.dumps(messages, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def tasks_for(panel):
    tasks = {}; assignments = []
    for index, item in enumerate(panel):
        row = item['row']; bad = invalid(item['compiler_raw'], row['task'])
        arms = ['whole_review', 'blind_compile'] + (['invalid_fields', 'unresolved_bindings'] if bad else [])
        arms = arms[index % len(arms):] + arms[:index % len(arms)]
        keys = {}
        for arm in arms:
            messages = review_messages(row, item['compiler_raw'], arm)
            altered = dict(row, gold={'sentinel': 'NO_GOLD'}, variant='NO_VARIANT', witness_plan=['NO_WITNESS'])
            assert messages == review_messages(altered, item['compiler_raw'], arm)
            key = prompt_key(messages)
            tasks.setdefault(key, dict(key=key, arm=arm, messages=messages))
            keys[arm] = key
        assignments.append(dict(sample_id=row['sample_id'], compiler_seed=item['compiler_seed'],
                                triggered=bad, keys=keys))
    return list(tasks.values()), assignments


def replay_decisions(panel, assignments, calls):
    by_key = {c['key']: c for c in calls}; decisions = []
    for item, assignment in zip(panel, assignments):
        row = item['row']; before = strict_parse(item['compiler_raw'])
        for policy in POLICIES:
            arm = {'whole_triggered': 'whole_review', 'whole_always': 'whole_review',
                   'blind_triggered': 'blind_compile', 'blind_always': 'blind_compile'}.get(policy, policy)
            use = policy != 'unreviewed' and (policy.endswith('_always') or assignment['triggered'])
            key = assignment['keys'][arm] if use else None
            parsed, fallback = applied_contract(item['compiler_raw'], by_key[key]['raw'], arm, row['task']) if use else (before, False)
            candidate, outcome = consume(row, parsed)
            decisions.append(dict(sample_id=row['sample_id'], compiler_seed=item['compiler_seed'], split=item['split'],
                stratum=item['stratum'], triggered=assignment['triggered'], policy=policy, call_key=key,
                fallback=fallback, applied_contract=parsed, plan=candidate, outcome=outcome))
    return decisions


def main():
    p = argparse.ArgumentParser()
    for name in ('root', 'config', 'out'): p.add_argument('--'+name, type=Path, required=True)
    p.add_argument('--prepare-only', action='store_true'); a = p.parse_args()
    cfg = json.loads(a.config.read_text()); checkout = a.config.parents[1]
    a.out.mkdir(parents=True, exist_ok=True); assert not (a.out/'protocol.json').exists(), 'Preserve existing run'
    started = time.monotonic()
    try:
        for name, digest in cfg['source_inputs'].items(): assert sha(a.root/name) == digest, name
        rows = {s: read_rows(a.root/'data/processed_v6'/f'{s}.jsonl') for s in SPLITS}
        predictions = {(s, seed): read_rows(a.root/f'outputs/e1_v6/Qwen3-4B-v6-seed{seed}/trained_predictions/{s}.jsonl') for s in SPLITS for seed in SEEDS}
        panel, selection = select_panel(rows, predictions, salt=cfg['selection_salt'], controls_per_split=cfg['controls_per_split'])
        assert sha(checkout/cfg['panel']) == cfg['panel_sha256']
        assert panel == read_rows(checkout/cfg['panel'])
        assert selection == json.loads((checkout/cfg['selection']).read_text())
        assert sha(checkout/cfg['selection']) == cfg['selection_sha256']
        tasks, assignments = tasks_for(panel)
        assert len(tasks) == cfg['expected_unique_calls'] and len(panel) == cfg['expected_contexts']
        model_path = a.root/'models'/cfg['model']
        assert {f.relative_to(model_path).as_posix(): sha(f) for f in model_path.rglob('*') if f.is_file()} == cfg['model_sha256']
        from transformers import AutoTokenizer
        from run_e1 import load_model, render_chat
        tok = AutoTokenizer.from_pretrained(str(model_path), local_files_only=True)
        lengths = {t['key']: int(render_chat(tok,t['messages'],add_generation_prompt=True)['input_ids'].numel()) for t in tasks}
        assert max(lengths.values())+cfg['max_new_tokens'] <= cfg['max_prompt_tokens']
        protocol = dict(config=cfg, config_sha256=sha(a.config), selection=selection,
            contexts=len(panel), unique_calls=len(tasks), assignments=assignments, prompt_lengths=lengths,
            source_sha256={f.relative_to(checkout).as_posix(): sha(f) for folder in ('src','scripts/research_followup') for f in (checkout/folder).glob('*.py')})
        write_json(a.out/'protocol.json',protocol)
        if a.prepare_only:
            print(json.dumps(dict(status='preflight_passed',contexts=len(panel),unique_calls=len(tasks),max_prompt_tokens=max(lengths.values()))),flush=True);return
        dependency = Path(cfg['dependency']); done = json.loads((dependency/'completion.json').read_text())
        assert done['status'] == 'complete' and done['results_sha256'] == sha(dependency/'results.json')
        assert done['calls_sha256'] == sha(dependency/'calls.jsonl')
        write_json(a.out/'dependency_verified.json', dict(completion_sha256=sha(dependency/'completion.json')))
        assert os.environ.get('CONSDAG_V6_LOCK_FD') and os.environ.get('CONSDAG_V6_GPU_UUID')
        import torch
        torch.set_num_threads(1); torch.manual_seed(cfg['seed'])
        active = time.monotonic(); model,tok = load_model(str(model_path),'bf16')
        model.eval(); model.config.use_cache=True
        write_json(a.out/'runtime.json',dict(torch=torch.__version__,cuda=torch.version.cuda,
            gpu=torch.cuda.get_device_name(),precision='bf16',adapter=None,load_seconds=time.monotonic()-active))
        calls=[]
        with (a.out/'calls.jsonl').open('x',encoding='utf-8') as log:
            for task in tasks:
                if time.monotonic()-active > cfg['active_seconds_cap']-90: raise TimeoutError('Active budget; preserve all partial outputs')
                inp = {k:v.to(model.device) for k,v in render_chat(tok,task['messages'],add_generation_prompt=True).items()}
                n=int(inp['input_ids'].numel()); assert n==lengths[task['key']]
                torch.cuda.synchronize(); tick=time.monotonic()
                with torch.inference_mode():
                    output=model.generate(**inp,do_sample=False,max_new_tokens=cfg['max_new_tokens'],pad_token_id=tok.pad_token_id,eos_token_id=tok.eos_token_id)
                torch.cuda.synchronize(); new=output[0,n:]
                record=dict(**task,raw=tok.decode(new,skip_special_tokens=True),
                    cap_hit=bool(new.numel()==cfg['max_new_tokens'] and int(new[-1])!=tok.eos_token_id),
                    cost=dict(calls=1,prompt_tokens=n,output_tokens=int(new.numel()),seconds=time.monotonic()-tick))
                calls.append(record);print(json.dumps(record,ensure_ascii=False),file=log,flush=True)
                print(json.dumps(dict(stage='review',calls=len(calls),expected=len(tasks),arm=task['arm'])),flush=True)
        # Scoring starts only after every model-facing decision is frozen.
        decisions = replay_decisions(panel, assignments, calls)
        with (a.out/'decisions.jsonl').open('x',encoding='utf-8') as log:
            for record in decisions: print(json.dumps(record,ensure_ascii=False),file=log)
        results=dict(status='complete',calls=len(calls),contexts=len(panel),elapsed_seconds=time.monotonic()-started,
            summaries={f'seed{seed}/{policy}':summarize([r['outcome'] for r in decisions if r['compiler_seed']==seed and r['policy']==policy]) for seed in SEEDS for policy in POLICIES})
        write_json(a.out/'results.json',results)
        write_json(a.out/'completion.json',dict(status='complete',results_sha256=sha(a.out/'results.json'),calls_sha256=sha(a.out/'calls.jsonl'),decisions_sha256=sha(a.out/'decisions.jsonl')))
    except Exception as exc:
        write_json(a.out/'failure.json',dict(error=type(exc).__name__,message=str(exc),elapsed_seconds=time.monotonic()-started));raise


if __name__=='__main__':main()
