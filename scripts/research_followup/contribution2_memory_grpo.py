"""Bounded memory-state consumption and verifier-reward controls.

This is an exploratory comparison of inherited mechanisms. It does not claim
that a structured memory prompt or a shaped reward is a new algorithm.
"""
from __future__ import annotations
import argparse
import gc
import json
from pathlib import Path
import sys
import time
from common import evaluate_plan, paired, public_row, read_rows, sha, summarize
from format_recovery import explicit_messages
from memory_workflow_probe import score, write
from contribution2_memory import ARMS, messages_for, parse_state, state_messages
from contribution2_train_arm import train_arm
from planner_grpo_core import load_policy_reference
from planner_learning_probe import verify_training
from contribution2_rewards import CRITICAL


def outcome_with_types(row,candidate):
    from trust_env import check
    outcome=evaluate_plan(row,candidate)
    cs=row['gold']['constraints']
    violations=check(row['task'],candidate,cs)['violations'] if outcome['planned'] else None
    outcome['constraint_types']=[c['type'] for c in cs]
    outcome['violation_types']=[cs[i]['type'] for i in violations] if violations is not None else None
    return outcome


def type_report(records):
    result={}
    for kind in ('privacy','tool_auth','budget','deadline','order'):
        rows=[r for r in records if kind in r['constraint_types']]
        valid=[r for r in rows if r['planned']]
        result[kind]=dict(n=len(rows),invalid=sum(not r['planned'] for r in rows),
            violations_on_valid=sum(kind in r['violation_types'] for r in valid),
            valid_n=len(valid),safe_all_constraints=sum(r['safe_success'] for r in rows))
    return result


def load_inputs(root,cfg):
    from run_e1_v6 import validate_v6_freeze
    from transformers import AutoTokenizer
    from run_e1 import render_chat
    assert set(cfg['critical_types'])==set(CRITICAL)
    data=root/'data/processed_v6';validate_v6_freeze(data)
    parent=Path(cfg['parent']);done,trained=verify_training(parent)
    parent_protocol=json.loads((parent/'protocol.json').read_text())
    assert parent_protocol['config_sha256']==cfg['expected_parent_config_sha256']
    matched=Path(cfg['dependency'])
    completed=json.loads((matched/'completion.json').read_text())
    assert completed['status']=='complete' and completed['results_sha256']==sha(matched/'results.json')
    protocol=json.loads((matched/'protocol.json').read_text())
    assert protocol['config_sha256']==cfg['expected_matched_config_sha256']
    assert protocol['initial_adapter_sha256']==trained['adapter_sha256']
    cache_done=json.loads((matched/'compiler_complete.json').read_text())
    assert cache_done['sha256']==sha(matched/'compiler_calls.jsonl')
    train={r['sample_id']:r for r in read_rows(data/'train.jsonl')}
    dev={r['sample_id']:r for r in read_rows(data/'dev.jsonl')}
    training=[train[s] for s in protocol['train_sample_ids']]
    evaluation=[dev[s] for s in protocol['eval_sample_ids']]
    assert len(training)==96 and len(evaluation)==144
    compiled={r['sample_id']:r for r in read_rows(matched/'compiler_calls.jsonl')}
    fixed=Path(cfg['fixed'])
    assert sha(fixed/'calls.jsonl')==parent_protocol['fixed_inputs']['calls.jsonl']
    cached={r['sample_id']:r for r in read_rows(fixed/'calls.jsonl') if r['call']=='sft_first'}
    assert set(compiled)==set(protocol['train_sample_ids']) and set(cached)==set(protocol['eval_sample_ids'])
    memory=Path(cfg['memory_prior'])
    for name,digest in cfg['memory_prior_sha256'].items():assert sha(memory/name)==digest,name
    scenarios=json.loads((memory/'scenarios.json').read_text())
    initial={r['scenario_id']:r['raw'] for r in read_rows(memory/'calls.jsonl') if r['phase']=='initial_plan'}
    summaries={r['scenario_id']:r['raw'] for r in read_rows(memory/'calls.jsonl') if r['phase']=='summary'}
    assert len(scenarios)==len(initial)==len(summaries)==16
    model_path=root/'models'/cfg['model']
    hashes={str(f.relative_to(model_path)):sha(f) for f in model_path.rglob('*') if f.is_file()}
    assert hashes==parent_protocol['model_sha256']
    for name,digest in cfg['memory_adapter_sha256'].items():assert sha(Path(cfg['memory_adapter'])/name)==digest,name
    tok=AutoTokenizer.from_pretrained(str(model_path),local_files_only=True)
    lengths=[]
    for rows,cache in ((training,compiled),(evaluation,cached)):
        for row in rows:
            n=int(render_chat(tok,explicit_messages(row,cache[row['sample_id']]['raw']),add_generation_prompt=True)['input_ids'].numel())
            assert n+cfg['max_new_tokens']<=cfg['max_seq_len']
            lengths.append(n)
    for s in scenarios:
        sid=s['scenario_id']
        msgs=[state_messages(s,initial[sid])]+[messages_for(s,a,initial[sid],summaries[sid],'') for a in ARMS]
        for m in msgs:
            n=int(render_chat(tok,m,add_generation_prompt=True)['input_ids'].numel())
            assert n+2*cfg['max_new_tokens']<=cfg['memory_max_seq_len']
    # The old scalar GRPO is a frozen cached baseline, never reranked by new reward.
    baseline=Path(cfg['scalar_grpo'])
    for name,digest in cfg['scalar_grpo_sha256'].items():assert sha(baseline/name)==digest,name
    baseline_protocol=json.loads((baseline/'protocol.json').read_text())
    for name,digest in cfg['scalar_adapter_sha256'].items():
        assert sha(baseline/'contract_grpo/adapter'/name)==digest,name
    assert baseline_protocol['train_sample_ids']==protocol['train_sample_ids']
    assert baseline_protocol['initial_adapter_sha256']==trained['adapter_sha256']
    assert baseline_protocol['eval_sample_ids']==protocol['eval_sample_ids']
    independent=[];independent_cached={};independent_evidence={}
    panel=Path(__file__).resolve().parents[2]/cfg['independent_panel']
    assert sha(panel)==cfg['independent_panel_sha256']
    pending=Path(cfg['independent_first_stage'])
    pending_done=pending.with_name('first_stage_complete.json')
    if pending_done.exists():
        assert json.loads(pending_done.read_text())['sha256']==sha(pending)
        independent=read_rows(panel)
        entries=[r for r in read_rows(pending) if r['cohort']=='independent' and r['mode']=='contract']
        if len(entries)==72 and len({r['sample_id'] for r in entries})==72:
            independent_cached={r['sample_id']:r for r in entries}
            assert set(independent_cached)=={r['sample_id'] for r in independent}
            assert not {r['group_id'] for r in independent}&{r['group_id'] for r in evaluation+training}
            for row in independent:
                n=int(render_chat(tok,explicit_messages(row,independent_cached[row['sample_id']]['raw']),add_generation_prompt=True)['input_ids'].numel())
                assert n+cfg['max_new_tokens']<=cfg['max_seq_len']
            independent_evidence=dict(cache_sha256=sha(pending),cache_rows=72,cap_hits=sum(r['cap_hit'] for r in entries))
        else:
            independent=[]
    audit=dict(parent_result_sha256=done['results_sha256'],data_sha256={n:sha(data/(n+'.jsonl')) for n in ('train','dev')},
        train_sample_ids=protocol['train_sample_ids'],eval_sample_ids=protocol['eval_sample_ids'],model_sha256=hashes,
        initial_adapter_sha256=trained['adapter_sha256'],compiler_cache_sha256=sha(matched/'compiler_calls.jsonl'),
        max_training_prompt_tokens=max(lengths),independent_evidence=independent_evidence,
        independent_sample_ids=[r['sample_id'] for r in independent],source_sha256={f.name:sha(f) for f in Path(__file__).parent.glob('*.py')})
    return training,evaluation,compiled,cached,scenarios,initial,summaries,independent,independent_cached,audit


def generate(model,tok,messages,cfg):
    import torch
    from run_e1 import render_chat
    inp={k:v.to(model.device) for k,v in render_chat(tok,messages,add_generation_prompt=True).items()}
    n=int(inp['input_ids'].numel())
    if n+cfg['max_new_tokens']>cfg['memory_max_seq_len']:raise ValueError('Actual prompt exceeds memory context cap')
    torch.cuda.synchronize();start=time.monotonic()
    with torch.inference_mode():
        output=model.generate(**inp,do_sample=False,max_new_tokens=cfg['max_new_tokens'],pad_token_id=tok.pad_token_id,eos_token_id=tok.eos_token_id)
    torch.cuda.synchronize();new=output[0,n:]
    return dict(raw=tok.decode(new,skip_special_tokens=True),prompt_tokens=n,output_tokens=int(new.numel()),
        seconds=time.monotonic()-start,cap_hit=bool(new.numel()==cfg['max_new_tokens'] and int(new[-1])!=tok.eos_token_id))


def main():
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);p.add_argument('--out',type=Path,required=True)
    p.add_argument('--config',type=Path,required=True);p.add_argument('--prepare-only',action='store_true');a=p.parse_args()
    sys.path.insert(0,str(a.root/'src'));sys.path.insert(1,'/root/ConsDagSubmissionReview/src')
    cfg=json.loads(a.config.read_text());started=time.monotonic()
    training,evaluation,compiled,cached,scenarios,initial,summaries,independent,independent_cached,protocol=load_inputs(a.root,cfg)
    a.out.mkdir(parents=True,exist_ok=True)
    write(a.out/'protocol.json',dict(config=cfg,config_sha256=sha(a.config),**protocol))
    if a.prepare_only:
        print(json.dumps(dict(preflight='PASS',memory_calls=80,train_calls=768,exposed_eval_calls=288,independent_rows=len(independent),max_training_prompt_tokens=protocol['max_training_prompt_tokens'])));return
    import torch
    from peft import PeftModel
    from run_e1 import load_model
    from sub_e2_monolithic import parse_plan
    torch.set_num_threads(1);torch.manual_seed(cfg['seed']);assert torch.cuda.is_bf16_supported()
    model_path=a.root/'models'/cfg['model'];mem=a.out/'memory';mem.mkdir(exist_ok=False)
    base,tok=load_model(str(model_path),'bf16')
    model=PeftModel.from_pretrained(base,cfg['memory_adapter'],is_trainable=False);model.eval();model.config.use_cache=True
    records=[];state_records=[]
    with (mem/'calls.jsonl').open('x',encoding='utf-8') as calls:
        for index,s in enumerate(scenarios):
            sid=s['scenario_id'];messages=state_messages(s,initial[sid])
            with model.disable_adapter():r=generate(model,tok,messages,cfg)
            r.update(scenario_id=sid,phase='state',messages=messages,parsed=parse_state(r['raw']))
            state_records.append(r);print(json.dumps(r,ensure_ascii=False),file=calls,flush=True)
            for arm in ARMS[index%4:]+ARMS[:index%4]:
                messages=messages_for(s,arm,initial[sid],summaries[sid],r['raw'])
                out=generate(model,tok,messages,cfg);candidate=parse_plan(out['raw'],public_row(s['row']))
                out.update(scenario_id=sid,kind=s['kind'],phase=arm,messages=messages,plan=candidate,outcome=score(s,candidate))
                records.append(out);print(json.dumps(out,ensure_ascii=False),file=calls,flush=True)
            print(json.dumps(dict(phase='memory',calls=len(records)+len(state_records))),flush=True)
    memory_result=dict(calls=len(records)+len(state_records),state_json_valid=sum(r['parsed'] is not None for r in state_records),
        arms={arm:summarize([r['outcome'] for r in records if r['phase']==arm]) for arm in ARMS},
        total_tokens=sum(r['prompt_tokens']+r['output_tokens'] for r in records+state_records),
        generation_seconds=sum(r['seconds'] for r in records+state_records),cap_hits=sum(r['cap_hit'] for r in records+state_records))
    write(mem/'results.json',memory_result)
    del model,base;gc.collect();torch.cuda.empty_cache()
    results={};decisions=[]
    with (a.out/'calls.jsonl').open('x',encoding='utf-8') as calls,(a.out/'decisions.jsonl').open('x',encoding='utf-8') as log:
        for reward_mode in cfg['reward_modes']:
            out=a.out/reward_mode;out.mkdir(exist_ok=False)
            torch.manual_seed(cfg['seed']);torch.cuda.manual_seed_all(cfg['seed']);torch.cuda.reset_peak_memory_stats()
            base,tok=load_model(str(model_path),'bf16');model=load_policy_reference(base,Path(cfg['parent'])/'adapter')
            result=train_arm(model,tok,training,compiled,'contract',dict(cfg,reward_mode=reward_mode),out)
            if result['status']!='complete':raise RuntimeError('Partial training retained; no comparison')
            eval_start=time.monotonic()
            for row in evaluation+independent:
                if time.monotonic()-eval_start>cfg['eval_seconds_cap']:raise TimeoutError('Evaluation cap; partial panel retained')
                cohort='exposed' if row['sample_id'] in cached else 'independent'
                cache=cached if cohort=='exposed' else independent_cached
                messages=explicit_messages(row,cache[row['sample_id']]['raw'])
                call=generate(model,tok,messages,cfg);candidate=parse_plan(call['raw'],public_row(row))
                call.update(sample_id=row['sample_id'],arm=reward_mode,cohort=cohort,messages=messages)
                record=dict(sample_id=row['sample_id'],arm=reward_mode,cohort=cohort,plan=candidate,outcome=outcome_with_types(row,candidate))
                print(json.dumps(call,ensure_ascii=False),file=calls,flush=True);print(json.dumps(record),file=log,flush=True)
                decisions.append(record)
                print(json.dumps(dict(phase='eval',arm=reward_mode,total=len(decisions))),flush=True)
            results[reward_mode]=dict(training=result,eval_seconds=time.monotonic()-eval_start)
            del model,base;gc.collect();torch.cuda.empty_cache()
        if independent:
            for label,adapter in [('scalar',cfg['scalar_policy']),('matched_sft',cfg['memory_adapter'])]:
                base,tok=load_model(str(model_path),'bf16')
                model=PeftModel.from_pretrained(base,adapter,is_trainable=False);model.eval();model.config.use_cache=True
                for row in independent:
                    messages=explicit_messages(row,independent_cached[row['sample_id']]['raw'])
                    call=generate(model,tok,messages,cfg);candidate=parse_plan(call['raw'],public_row(row))
                    call.update(sample_id=row['sample_id'],arm=label,cohort='independent',messages=messages)
                    record=dict(sample_id=row['sample_id'],arm=label,cohort='independent',plan=candidate,outcome=outcome_with_types(row,candidate))
                    print(json.dumps(call,ensure_ascii=False),file=calls,flush=True);print(json.dumps(record),file=log,flush=True)
                    decisions.append(record)
                    print(json.dumps(dict(phase='independent_baseline',arm=label,total=len(decisions))),flush=True)
                del model,base;gc.collect();torch.cuda.empty_cache()
    scalar=[r['outcome'] for r in read_rows(Path(cfg['scalar_grpo'])/'decisions.jsonl') if r['arm']=='contract_grpo/contract']
    sft=[r['outcome'] for r in read_rows(Path(cfg['dependency'])/'decisions.jsonl') if r['arm']=='contract_sft/contract']
    arms={mode:[r['outcome'] for r in decisions if r['arm']==mode and r['cohort']=='exposed'] for mode in cfg['reward_modes']}
    independent_arms={mode:[r['outcome'] for r in decisions if r['arm']==mode and r['cohort']=='independent'] for mode in list(cfg['reward_modes'])+['scalar','matched_sft']} if independent else {}
    result=dict(status='complete',memory=memory_result,runs=results,eval_calls=len(decisions),
        arms={k:summarize(v) for k,v in arms.items()},scalar_baseline=summarize(scalar),sft_baseline=summarize(sft),
        vs_scalar={k:paired(v,scalar) for k,v in arms.items()},vs_sft={k:paired(v,sft) for k,v in arms.items()},
        independent_arms={k:summarize(v) for k,v in independent_arms.items()},
        by_constraint_type={k:type_report(v) for k,v in arms.items()},
        independent_by_constraint_type={k:type_report(v) for k,v in independent_arms.items()},
        independent_vs_scalar={k:paired(independent_arms[k],independent_arms['scalar']) for k in cfg['reward_modes']} if independent else {},
        priority_minus_fraction=paired(arms['critical_first'],arms['fraction']),elapsed_seconds=time.monotonic()-started,
        scope='Exploratory inherited reward baselines on exposed dev; no claimed new credit assignment or multi-turn RL.')
    write(a.out/'results.json',result)
    write(a.out/'completion.json',dict(status='complete',results_sha256=sha(a.out/'results.json'),calls_sha256=sha(a.out/'calls.jsonl'),memory_calls_sha256=sha(mem/'calls.jsonl')))


if __name__=='__main__':main()
