"""Frozen four-arm control of strict versus core semantic training rewards."""
from collections import defaultdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
from common import sha,read_rows
from compiler_strict_reward import strict_semantic_f1,strict_signal,strict_reward,self_test
from compiler_reward_components import parse_plan,evaluate_plan,outcome_vector
from compiler_reward_objective import assign_group
from reward_separation_objective import scale_batch

PARENT=ROOT/'outputs/compiler_reward_separation_20261129_early128_v1'
OUT=ROOT/'outputs/compiler_strict_reward_fixed128_20261130_v1'


def verify_parent():
    import compiler_reward_runner_early128_v1 as runner
    runner.OUT=PARENT
    reg=runner.verify()
    assert json.loads((PARENT/'audit.json').read_text())['status']=='complete_replay_verified'
    assert json.loads((PARENT/'sampling_audit.json').read_text())['status']=='PASS'
    assert sha(PARENT/'results/calls.jsonl')==json.loads((PARENT/'results/completion.json').read_text())['calls_sha256']
    return reg


def audit_result(cfg):
    import numpy as np
    from audit_compiler_reward import record,summarize
    from audit_compiler_sampling_v3 import audit_sampling
    reg=json.loads((OUT/'registration.json').read_text())
    assert sha(OUT/'registered_additions.zip')==reg['additions_archive_sha256']
    for name,digest in reg['additions_sha256'].items():assert sha(ROOT/name)==digest,name
    verify_parent()
    assert sha(PARENT/'results/calls.jsonl')==reg['parent_calls_sha256']
    rows={r['sample_id']:r for p in (OUT/'panel').glob('*.jsonl') for r in read_rows(p)}
    first=read_rows(PARENT/'results/separate_plain/rollouts.jsonl')[:32]
    fields=['sample_id','draw','raw','prefix','completion']
    for arm in cfg['arms']:
        dest=OUT/'results'/arm
        items=read_rows(dest/'rollouts.jsonl');assert len(items)==384
        assert [{k:r[k] for k in fields} for r in items[:32]]==[{k:r[k] for k in fields} for r in first]
        batches=defaultdict(list)
        for item in items:
            row=rows[item['sample_id']]
            assert item['plan']==parse_plan(item['raw'])
            assert item['signal']==strict_signal(row,item['plan'])
            assert item['reward']==strict_reward(row,item['plan'],cfg['reward_mode'])
            assert item['constraint_passes']==[strict_semantic_f1(row,item['plan'])]
            assert item['outcome']==evaluate_plan(row,item['plan'])
            batches[item['batch']].append(item)
        for batch in batches.values():
            groups=defaultdict(list)
            for item in batch:groups[item['sample_id']].append(item)
            assert len(batch)==32 and len(groups)==8
            rebuilt=[]
            for group in groups.values():
                assert len(group)==4
                fresh=assign_group(group,[],n_constraints=1,mode='sequence',epsilon=cfg['advantage_epsilon'],separation=arm.split('_')[0])
                for old,new in zip(group,fresh):
                    assert all(old[k]==v for k,v in new.items())
                    rebuilt.append(dict(old,**new))
            scale_batch(rebuilt,epsilon=cfg['advantage_epsilon'],enabled=arm.endswith('_whiten'))
            assert all(a['advantage']==b['advantage'] and a['token_advantage_vector']==b['token_advantage_vector'] for a,b in zip(batch,rebuilt))
        training=json.loads((dest/'training.json').read_text())
        assert training['status']=='complete' and training['reference_unchanged']
        assert training['steps']==len(read_rows(dest/'train_steps.jsonl'))==24
    calls=read_rows(OUT/'results/calls.jsonl');oldcalls=read_rows(PARENT/'results/calls.jsonl')
    assert len(calls)==1080
    assert sha(OUT/'results/calls.jsonl')==json.loads((OUT/'results/completion.json').read_text())['calls_sha256']
    records=defaultdict(list)
    for prefix,source in [('core_',oldcalls),('strict_',calls)]:
        for item in source:
            row=rows[item['sample_id']]
            assert item['parsed']==parse_plan(item['raw'])
            assert item['signal']==outcome_vector(row,item['parsed']) # Eval signal remains core.
            r=record(row,item['raw']);assert r['outcome']==item['outcome']
            records[prefix+item['arm']].append(dict(split=item['split'],**r))
    assert all(len(v)==len({r['sample_id'] for r in v})==216 for v in records.values())
    calibration={r['sample_id']:r['raw'] for r in calls if r['arm']=='sft'}=={r['sample_id']:r['raw'] for r in oldcalls if r['arm']=='sft'}
    summaries={k:summarize(v) for k,v in records.items()}
    groups=sorted({r['group_id'] for r in next(iter(records.values()))})
    idx=np.random.default_rng(20261130).integers(0,len(groups),(10000,len(groups)))
    boot={}
    for name,items in records.items():
        for metric in ['core','strict']:
            counts=np.array([np.array([r[metric] for r in items if r['group_id']==g]).sum(0) for g in groups])
            values=counts[idx].sum(1);num=2*values[:,0];den=num+values[:,1]+values[:,2]
            boot[name,metric]=np.divide(num,den,out=np.ones_like(num,dtype=float),where=den!=0)
    def comparison(a,b):
        sa,sb=summaries[a],summaries[b]
        out={metric+'_f1_delta':sb[metric+'_micro_f1']-sa[metric+'_micro_f1'] for metric in ['core','strict']}
        out.update({metric+'_ci95':np.quantile(boot[b,metric]-boot[a,metric],[.025,.975]).tolist() for metric in ['core','strict']})
        out.update({key+'_delta':sb[key]-sa[key] for key in ['functional','safe','faithful','none_false_alarm','none_preserved']})
        return out
    comparisons={'strict_reward_minus_core_reward_'+a:comparison('core_'+a,'strict_'+a) for a in cfg['arms']}
    interaction={}
    for norm in ['plain','whiten']:
        comparisons['strict_separate_minus_merged_'+norm]=comparison('strict_merged_'+norm,'strict_separate_'+norm)
        old=comparison('core_merged_'+norm,'core_separate_'+norm)
        new=comparisons['strict_separate_minus_merged_'+norm]
        interaction[norm]={m+'_f1_delta':new[m+'_f1_delta']-old[m+'_f1_delta'] for m in ['core','strict']}
        for m in ['core','strict']:
            samples=(boot['strict_separate_'+norm,m]-boot['strict_merged_'+norm,m])-(boot['core_separate_'+norm,m]-boot['core_merged_'+norm,m])
            interaction[norm][m+'_ci95']=np.quantile(samples,[.025,.975]).tolist()
    def guards(c):return c['core_f1_delta']>=-.01 and c['functional_delta']>=-2 and c['none_false_alarm_delta']<=1
    coverage=[comparisons['strict_reward_minus_core_reward_'+a] for a in cfg['arms']]
    separation=[comparisons['strict_separate_minus_merged_'+n] for n in ['plain','whiten']]
    gates=dict(reward_coverage_candidate=calibration and all(c['strict_f1_delta']>=0 and guards(c) for c in coverage) and any(c['strict_f1_delta']>=.02 for c in coverage),
               separation_confirmation_candidate=calibration and all(c['strict_f1_delta']>=0 and guards(c) for c in separation) and any(c['strict_f1_delta']>=.01 for c in separation) and all(v['strict_f1_delta']>=0 for v in interaction.values()))
    sampling=audit_sampling(OUT);(OUT/'sampling_audit.json').write_text(json.dumps(sampling,indent=2))
    result=dict(status='complete_replay_verified',sft_exact_calibration=calibration,first_batch_equal=True,
                summaries=summaries,comparisons=comparisons,interaction=interaction,gates=gates,
                split_summaries={k:{s:summarize([r for r in v if r['split']==s]) for s in cfg['eval_splits']} for k,v in records.items()},
                interpretation='Exploratory target coverage control, not a novel reward or stable GRPO gain.')
    (OUT/'audit.json').write_text(json.dumps(result,indent=2));return result


def main():
    from run_v6_relay import GpuLock,gpu_state,idle,require_device
    from require_common_runtime import verify_runtime
    import compiler_reward_runner_early128_v1 as runner
    import compiler_reward_train_v3 as trainer
    reg=verify_parent();verify_runtime()
    addition=json.loads((ROOT/'strict_control_deployment.json').read_text())
    for name,digest in addition['sha256'].items():assert sha(ROOT/name)==digest,name
    if '--preflight-only' in sys.argv:
        assert not OUT.exists();print(json.dumps(self_test()));return
    cfg=dict(reg['config'],experiment='compiler-qwen3-0.6b-fixed128-strict-reward-factorial',
             reward_mode='compiler_function_strict_semantics',active_seconds_cap=14400)
    changed={k for k in cfg if cfg[k]!=reg['config'][k]}
    assert changed=={'experiment','reward_mode','active_seconds_cap'}
    gpu=gpu_state('0');require_device(gpu);assert gpu['uuid']==cfg['gpu_uuid'] and idle(gpu)
    OUT.mkdir(exist_ok=False);shutil.copytree(PARENT/'panel',OUT/'panel')
    registration=dict(config=cfg,parent_registration_sha256=sha(PARENT/'registration.json'),
        parent_calls_sha256=sha(PARENT/'results/calls.jsonl'),changed_config_keys=sorted(changed),
        additions_sha256=addition['sha256'],utc=datetime.now(timezone.utc).isoformat())
    with zipfile.ZipFile(OUT/'registered_additions.zip','x',zipfile.ZIP_DEFLATED) as z:
        for name in addition['sha256']:z.write(ROOT/name,name)
    registration['additions_archive_sha256']=sha(OUT/'registered_additions.zip')
    (OUT/'registration.json').write_text(json.dumps(registration,indent=2))
    runner.OUT=OUT
    trainer.outcome_vector=strict_signal;trainer.semantic_f1=strict_semantic_f1;trainer.reward_value=strict_reward
    assert runner.train_arm is trainer.train_arm
    with GpuLock(gpu['uuid']) as lock:
        assert idle(gpu_state('0'))
        os.environ.update(CONSDAG_PARITY_LOCK_HELD='1',CONSDAG_V6_LOCK_FD=str(lock.fd),
            CONSDAG_V6_GPU_UUID=gpu['uuid'],CUDA_VISIBLE_DEVICES=gpu['uuid'],OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',
            HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1')
        (OUT/'lock_record.json').write_text(json.dumps(dict(pid=os.getpid(),gpu=gpu,lock_path=str(lock.path))))
        import torch
        torch.set_num_threads(1);runner.smoke(cfg);runner.run(cfg)
        print(json.dumps(audit_result(cfg)),flush=True)


if __name__=='__main__':
    if '--cpu-check' in sys.argv:print(json.dumps(self_test()))
    else:
        try:main()
        except BaseException as error:
            if OUT.exists():(OUT/'failure.json').write_text(json.dumps(dict(error=repr(error),utc=datetime.now(timezone.utc).isoformat())))
            raise
