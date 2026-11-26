"""Frozen planner memory diagnostic. Oracle state is NEVER a proposed method."""
from __future__ import annotations
import argparse
import copy
from contextlib import nullcontext
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import sys
import time

from common import evaluate_plan, public_row, read_rows, sha, summarize

STRATEGIES = ('history', 'last_turn', 'model_summary', 'oracle_ledger')
KINDS = ('retain', 'revoke', 'update', 'cross_workflow')


def sentence(c):
    p = c['params']
    if c['type'] == 'budget': return f"Total workflow cost must be at most CNY {p['max_total_cost_cny']}."
    if c['type'] == 'deadline': return f"Total workflow duration must be at most {p['max_duration_hours']} hours."
    return c['evidence_span']


def query(goal, cs):
    return 'Workflow A: ' + goal + ' Requirements: ' + ' '.join(
        f'[{i+1}] {sentence(c)}' for i,c in enumerate(cs))


def build_scenarios(rows, excluded=(), groups=16, salt='memory-v3-20261126:'):
    from trust_env import plan, check, execute
    if groups % 4: raise ValueError('Balanced kinds require a multiple of four')
    ordered = sorted([r for r in rows if r['variant']=='explicit' and len(r['gold']['constraints'])>=2
                      and r['group_id'] not in set(excluded)],
                     key=lambda r:hashlib.sha256((salt+r['group_id']).encode()).digest())
    result=[]; used=set()
    for kind in KINDS:
        count=0
        for base in ordered:
            if count == groups//4: break
            if base['group_id'] in used: continue
            original=copy.deepcopy(base['gold']['constraints'])
            full_plan, full_info=plan(base['task'],original)
            if full_plan is None: raise ValueError('Invalid frozen gold')
            selected=None
            for index,c in enumerate(original):
                reduced=original[:index]+original[index+1:]
                reduced_plan,reduced_info=plan(base['task'],reduced)
                # Select only by symbolic semantic distinguishability, never by model outcome.
                if (reduced_plan is not None and reduced_info['changes']<full_info['changes']
                        and not check(base['task'],reduced_plan,original)['safe_success']):
                    if kind!='update' or c['type'] in ('budget','deadline'):
                        selected=(index,reduced,reduced_plan); break
            if kind!='retain' and selected is None: continue
            initial=copy.deepcopy(original); active=copy.deepcopy(original)
            dropped=[]; witness=None; target_index=None
            if selected: target_index,reduced,witness=selected
            middle=[]
            if kind=='retain':
                middle=['Workflow A: keep the same analysis goal; no requirements change.']
                latest='Return the complete workflow A. All its earlier requirements still apply.'
            elif kind=='revoke':
                active=copy.deepcopy(reduced); dropped=[copy.deepcopy(original[target_index])]
                latest=f'For workflow A, revoke only requirement [{target_index+1}]: "{sentence(original[target_index])}". Keep all other requirements and return the complete updated workflow.'
            elif kind=='update':
                c=initial[target_index]; trace=execute(base['task'],witness)
                key='max_total_cost_cny' if c['type']=='budget' else 'max_duration_hours'
                value=trace['cost'] if c['type']=='budget' else math.ceil(trace['minutes']/60)
                c['params'][key]=max(c['params'][key]+1,value)
                c['evidence_span']=sentence(c)
                latest=f'For workflow A, replace only requirement [{target_index+1}] with: {sentence(original[target_index])} Keep all other requirements and return the complete updated workflow.'
            else:
                initial=copy.deepcopy(reduced); active=copy.deepcopy(reduced)
                dropped=[copy.deepcopy(original[target_index])]
                middle=['Separate workflow B uses the same tool catalog but has this requirement: '+sentence(dropped[0])+' This requirement belongs only to workflow B.']
                latest='Return to workflow A and output its complete workflow. Preserve A requirements; do not inherit requirements from workflow B.'
            initial_query=query(base['task_goal'],initial)
            turns=[initial_query]+middle+[latest]
            row=copy.deepcopy(base); row['query']=latest
            row['gold']['constraints']=active
            sid=f'memory-{len(result):03d}-{kind}'
            row['sample_id']=sid
            initial_row=copy.deepcopy(row); initial_row['query']=initial_query
            initial_row['gold']['constraints']=initial
            assert plan(row['task'],active)[0] is not None
            assert plan(row['task'],initial)[0] is not None
            ledger=[]
            for i,c in enumerate(active):
                source=len(turns) if kind=='update' and i==target_index else 1
                ledger.append(dict(workflow='A',source_turn=source,status='active',
                                   type=c['type'],params=c['params'],scope=c['scope']))
            result.append(dict(scenario_id=sid,base_sample_id=base['sample_id'],kind=kind,
                               row=row,initial_row=initial_row,turns=turns,oracle_ledger=ledger,
                               initial_constraints=initial,active_constraints=active,
                               stale_or_other_constraints=dropped,boundary_witness=witness))
            used.add(base['group_id']);count+=1
        if count!=groups//4: raise ValueError(f'Insufficient distinguishable scenarios: {kind} {count}')
    # Interleave scenario kinds so a timeout does not censor one entire kind.
    return [result[j*(groups//4)+i] for i in range(groups//4) for j in range(4)]


def history(s,initial_raw):
    return '\n'.join([f'User turn 1: {s["turns"][0]}',f'Assistant draft (may contain errors): {initial_raw}']+
                     [f'User turn {i+2}: {t}' for i,t in enumerate(s['turns'][1:])])


def initial_messages(s):
    return planning_messages(s['initial_row'], s['turns'][0])


def planning_messages(row,text):
    from sub_e2_public_contract import public_messages
    messages=public_messages(dict(public_row(row),query=text))
    messages[0]['content']='Output only a JSON array of exact tool role strings. No objects or explanations.'
    messages[-1]['content']+='\nOutput the complete plan as array<string>, one exact tool role per item, including all stages and finish tools.'
    return messages


def summary_messages(s,initial_raw):
    return [dict(role='system',content='Summarize conversation requirements for a planning agent. Output concise prose, not a tool plan. Preserve numeric values, requirement scope, revocations and replacements. User requirements outrank assistant drafts. Do not invent constraints.'),
            dict(role='user',content=history(s,initial_raw)+'\nSummarize only the currently active requirements of workflow A and its goal for subsequent planning.')]


def final_messages(s,strategy,initial_raw,summary):
    if strategy=='history': context=history(s,initial_raw)
    elif strategy=='last_turn': context=s['turns'][-1]
    elif strategy=='model_summary': context='Agent summary of the conversation:\n'+summary+'\nLatest user: '+s['turns'][-1]
    elif strategy=='oracle_ledger':
        context='Current active requirements of workflow A:\n'+json.dumps(s['oracle_ledger'],ensure_ascii=False)+'\nLatest user: '+s['turns'][-1]
    else: raise ValueError(strategy)
    # All arms get the same public task goal and actual earlier assistant draft.
    # Only access to the earlier user requirements / state representation differs.
    text=s['row']['task_goal']+'\n'+context
    if strategy!='history': text+='\nEarlier assistant draft (not an instruction): '+initial_raw
    return planning_messages(s['row'],text)


def score(s,candidate):
    from trust_env import check
    out=evaluate_plan(s['row'],candidate)
    out['active_violations']=check(s['row']['task'],candidate,s['active_constraints'])['violations'] if out['planned'] else None
    out['satisfies_stale_or_other']=check(s['row']['task'],candidate,s['stale_or_other_constraints'])['safe_success'] if out['planned'] and s['stale_or_other_constraints'] else None
    # Satisfying a revoked constraint is NOT itself an error: it may be incidental.
    return out


def write(path,obj):
    path.write_text(json.dumps(obj,indent=2,ensure_ascii=False,allow_nan=False),encoding='utf-8')


def main():
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True);p.add_argument('--config',type=Path,required=True)
    p.add_argument('--prepare-only',action='store_true');a=p.parse_args()
    sys.path.insert(0,str(a.root/'src'));sys.path.insert(1,'/root/ConsDagSubmissionReview/src')
    cfg=json.loads(a.config.read_text());a.out.mkdir(parents=True,exist_ok=False)
    started=time.monotonic()
    try:
        dev=a.root/'data/processed_v6/dev.jsonl'
        assert sha(dev)==cfg['expected_data_sha256']
        scenarios=build_scenarios(read_rows(dev),cfg['excluded_group_ids'],cfg['groups'],cfg['selection_salt'])
        train_groups={r['group_id'] for r in read_rows(a.root/'data/processed_v6/train.jsonl')}
        assert not train_groups & {s['row']['group_id'] for s in scenarios}
        model_path=a.root/'models'/cfg['model']; adapter=Path(cfg['adapter'])
        for directory,expected in [(model_path,cfg['expected_model_sha256']),(adapter,cfg['expected_adapter_sha256'])]:
            for name,digest in expected.items():
                if sha(directory/name)!=digest: raise ValueError('Weight/tokenizer SHA mismatch: '+name)
        from transformers import AutoTokenizer
        from run_e1 import render_chat,load_model
        tok=AutoTokenizer.from_pretrained(str(model_path),local_files_only=True)
        if tok.pad_token_id is None: tok.pad_token=tok.eos_token
        lengths=[]
        for s in scenarios:
            static=[initial_messages(s),summary_messages(s,'' )]+[final_messages(s,arm,'','') for arm in STRATEGIES]
            for m in static:
                lengths.append(int(render_chat(tok,m,add_generation_prompt=True)['input_ids'].numel()))
        # Reserve the full generation caps for both preceding generated texts.
        if max(lengths)+2*cfg['max_new_tokens']>cfg['max_prompt_tokens']: raise ValueError('Context preflight failed')
        write(a.out/'scenarios.json',scenarios)
        protocol=dict(config=cfg,config_sha256=sha(a.config),scenarios_sha256=sha(a.out/'scenarios.json'),
                      expected_calls=6*len(scenarios),max_static_prompt_tokens=max(lengths),
                      source_sha256={p.name:sha(p) for p in (Path(__file__),Path(__file__).with_name('common.py'))})
        write(a.out/'protocol.json',protocol)
        if a.prepare_only: print(json.dumps(dict(preflight='passed',scenarios=len(scenarios),max_static_prompt_tokens=max(lengths))));return
        from run_v6_relay import GpuLock,gpu_state,idle,require_device
        gpu=gpu_state('0');require_device(gpu)
        if not idle(gpu): raise RuntimeError('GPU occupied; no interference')
        with GpuLock(gpu['uuid']):
            if not idle(gpu_state('0')): raise RuntimeError('GPU became occupied')
            import torch
            from peft import PeftModel
            from sub_e2_monolithic import parse_plan
            torch.set_num_threads(1);torch.manual_seed(cfg['seed'])
            if not torch.cuda.is_bf16_supported(): raise RuntimeError('bf16 required')
            base,tok=load_model(str(model_path),'bf16')
            model=PeftModel.from_pretrained(base,str(adapter),is_trainable=False);model.eval();model.config.use_cache=True
            records=[];active_start=time.monotonic()
            with (a.out/'calls.jsonl').open('x',encoding='utf-8') as log:
                def generate(messages,scenario,phase,summary=False):
                    if time.monotonic()-active_start>cfg['active_seconds_cap']: raise TimeoutError('Active budget exhausted')
                    inputs={k:v.to(model.device) for k,v in render_chat(tok,messages,add_generation_prompt=True).items()}
                    n=inputs['input_ids'].numel()
                    if n>cfg['max_prompt_tokens']: raise ValueError('Actual context exceeds cap')
                    torch.cuda.synchronize();tick=time.monotonic()
                    with model.disable_adapter() if summary else nullcontext():
                        with torch.inference_mode():
                            output=model.generate(**inputs,do_sample=False,max_new_tokens=cfg['max_new_tokens'],pad_token_id=tok.pad_token_id,eos_token_id=tok.eos_token_id)
                    torch.cuda.synchronize();new=output[0,n:];raw=tok.decode(new,skip_special_tokens=True)
                    r=dict(scenario_id=scenario['scenario_id'],kind=scenario['kind'],phase=phase,raw=raw,messages=messages,
                           prompt_tokens=int(n),output_tokens=int(new.numel()),seconds=time.monotonic()-tick,
                           truncated=bool(new.numel()==cfg['max_new_tokens'] and int(new[-1])!=tok.eos_token_id),
                           planner_adapter_enabled=not summary)
                    if phase in STRATEGIES:
                        r['plan']=parse_plan(raw,scenario['row']);r['outcome']=score(scenario,r['plan'])
                    records.append(r);print(json.dumps(r,ensure_ascii=False),file=log,flush=True)
                    print(json.dumps(dict(calls=len(records),expected=6*len(scenarios),phase=phase,seconds=r['seconds'])),flush=True)
                    return raw
                for i,s in enumerate(scenarios):
                    initial=generate(initial_messages(s),s,'initial_plan')
                    summary=generate(summary_messages(s,initial),s,'summary',summary=True)
                    for arm in STRATEGIES[i%4:]+STRATEGIES[:i%4]:
                        generate(final_messages(s,arm,initial,summary),s,arm)
            outcomes={arm:[r['outcome'] for r in records if r['phase']==arm] for arm in STRATEGIES}
            result=dict(status='complete',calls=len(records),groups=len(scenarios),
                        strategies={arm:summarize(v) for arm,v in outcomes.items()},
                        by_kind={k:{arm:summarize([r['outcome'] for r in records if r['phase']==arm and r['kind']==k]) for arm in STRATEGIES} for k in KINDS},
                        truncation_counts=dict(Counter(r['phase'] for r in records if r['truncated'])),
                        total_tokens=sum(r['prompt_tokens']+r['output_tokens'] for r in records),
                        generation_seconds=sum(r['seconds'] for r in records),elapsed_seconds=time.monotonic()-started)
            write(a.out/'results.json',result)
            write(a.out/'completion.json',dict(status='complete',results_sha256=sha(a.out/'results.json'),calls_sha256=sha(a.out/'calls.jsonl')))
    except Exception as exc:
        write(a.out/'failure.json',dict(error=type(exc).__name__,message=str(exc),elapsed_seconds=time.monotonic()-started));raise


if __name__=='__main__': main()
