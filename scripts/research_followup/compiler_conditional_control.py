"""Conditional semantic credit with group RMS matching to separated F/C credit."""
from collections import defaultdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'src'))
from common import sha, read_rows
from planner_grpo_core import group_advantages
from compiler_reward_components import semantic_f1, outcome_vector, parse_plan, evaluate_plan
from compiler_reward_objective import assign_group as original_assign
from reward_separation_objective import scale_batch

PARENT = ROOT/'outputs/compiler_reward_separation_20261129_early128_v1'
OUT = ROOT/'outputs/compiler_conditional_fixed128_20261129_v1'


from compiler_conditional_advantage import assign_conditional as assign_semantic, self_test
from compiler_reward_components import reward_value as reward_semantic


def cpu_check():
    print(json.dumps(self_test()))


def verify_parent():
    import compiler_reward_runner_early128_v1 as runner
    runner.OUT = PARENT
    reg = runner.verify()
    audit = json.loads((PARENT/'audit.json').read_text())
    sampling = json.loads((PARENT/'sampling_audit.json').read_text())
    assert audit['status']=='complete_replay_verified' and sampling['status']=='PASS'
    done = json.loads((PARENT/'results/completion.json').read_text())
    assert sha(PARENT/'results/calls.jsonl')==done['calls_sha256']
    return reg


def audit_result(cfg):
    import numpy as np
    from audit_compiler_reward import record, summarize, f1
    reg=json.loads((OUT/'registration.json').read_text())
    assert sha(OUT/'registered_additions.zip')==reg['additions_archive_sha256']
    for path,digest in reg['additions_sha256'].items():
        assert sha(ROOT/path)==digest,path
    verify_parent()
    assert sha(PARENT/'results/calls.jsonl')==reg['parent_calls_sha256']
    panel={r['sample_id']:r for split in ['train']+cfg['eval_splits'] for r in read_rows(OUT/'panel'/(split+'.jsonl'))}
    for arm in cfg['arms']:
        destination=OUT/'results'/arm
        rollout=read_rows(destination/'rollouts.jsonl');assert len(rollout)==384
        batches=defaultdict(list)
        for item in rollout:
            row=panel[item['sample_id']]
            assert item['plan']==parse_plan(item['raw'])
            assert item['signal']==outcome_vector(row,item['plan'])
            assert item['reward']==reward_semantic(row,item['plan'],cfg['reward_mode'])
            assert item['outcome']==evaluate_plan(row,item['plan'])
            batches[item['batch']].append(item)
        parent_first=read_rows(PARENT/'results/separate_plain/rollouts.jsonl')[:32]
        compare_fields=['sample_id','draw','raw','prefix','completion','signal']
        assert [{k:r[k] for k in compare_fields} for r in rollout[:32]]==[{k:r[k] for k in compare_fields} for r in parent_first]
        for batch in batches.values():
            assert len(batch)==32
            groups=defaultdict(list)
            for item in batch:groups[item['sample_id']].append(item)
            assert len(groups)==8
            rebuilt=[]
            for group in groups.values():
                assert len(group)==4
                scores=assign_semantic(group,[],n_constraints=1,mode='sequence',epsilon=cfg['advantage_epsilon'])
                for old,new in zip(group,scores):
                    assert all(old[k]==v for k,v in new.items())
                    rebuilt.append(dict(old,**new))
            scale_batch(rebuilt,epsilon=cfg['advantage_epsilon'],enabled=arm.endswith('_whiten'))
            assert all(a['advantage']==b['advantage'] and a['token_advantage_vector']==b['token_advantage_vector'] for a,b in zip(batch,rebuilt))
        summary=json.loads((destination/'training.json').read_text())
        assert summary['status']=='complete' and summary['steps']==24 and summary['reference_unchanged']
        assert len(read_rows(destination/'train_steps.jsonl'))==24
    calls=read_rows(OUT/'results/calls.jsonl');assert len(calls)==648
    done=json.loads((OUT/'results/completion.json').read_text())
    assert done['status']=='complete' and sha(OUT/'results/calls.jsonl')==done['calls_sha256']
    oldcalls=read_rows(PARENT/'results/calls.jsonl')
    records=defaultdict(list)
    for item in oldcalls+calls:
        row=panel[item['sample_id']]
        assert item['parsed']==parse_plan(item['raw'])
        assert item['outcome']==evaluate_plan(row,item['parsed'])
        assert item['signal']==outcome_vector(row,item['parsed'])
    for item in oldcalls:
        records['parent_'+item['arm']].append(record(panel[item['sample_id']],item['raw']))
    for item in calls:
        records[item['arm']].append(record(panel[item['sample_id']],item['raw']))
    semantic_path=ROOT/'outputs/compiler_semantic_only_fixed128_20261129_v1'
    semantic_audit=json.loads((semantic_path/'audit.json').read_text())
    assert semantic_audit['status']=='complete_replay_verified' and semantic_audit['sft_exact_calibration']
    semantic_calls=read_rows(semantic_path/'results/calls.jsonl')
    semantic_done=json.loads((semantic_path/'results/completion.json').read_text())
    assert sha(semantic_path/'results/calls.jsonl')==semantic_done['calls_sha256']
    assert sha(semantic_path/'results/calls.jsonl')==reg['semantic_calls_sha256']
    for item in semantic_calls:
        if item['arm']!='sft':records['parent_'+item['arm']].append(record(panel[item['sample_id']],item['raw']))
    for rows in records.values():
        assert len(rows)==216 and len({r['sample_id'] for r in rows})==216
    a={r['sample_id']:r['raw'] for r in oldcalls if r['arm']=='sft'}
    b={r['sample_id']:r['raw'] for r in calls if r['arm']=='sft'}
    calibration=a==b
    comparisons={}
    for norm in ['plain','whiten']:
        for baseline in ['merged','separate','semantic']:
            a,b=records['parent_'+baseline+'_'+norm],records['conditional_'+norm]
            assert [r['sample_id'] for r in a]==[r['sample_id'] for r in b]
            groups=sorted({r['group_id'] for r in a})
            ac=np.array([np.array([r['core'] for r in a if r['group_id']==g]).sum(0) for g in groups])
            bc=np.array([np.array([r['core'] for r in b if r['group_id']==g]).sum(0) for g in groups])
            rng=np.random.default_rng(20261129);d=[]
            for _ in range(10000):
                idx=rng.integers(0,len(groups),len(groups));d.append(f1(bc[idx].sum(0))-f1(ac[idx].sum(0)))
            sa,sb=summarize(a),summarize(b)
            comparisons['conditional_minus_'+baseline+'_'+norm]=dict(core_f1_delta=sb['core_micro_f1']-sa['core_micro_f1'],
                ci95=np.quantile(d,[.025,.975]).tolist(),functional_delta=sb['functional']-sa['functional'],
                safe_delta=sb['safe']-sa['safe'],none_false_alarm_delta=sb['none_false_alarm']-sa['none_false_alarm'])
    from audit_compiler_sampling_v3 import audit_sampling
    sampling=audit_sampling(OUT)
    (OUT/'sampling_audit.json').write_text(json.dumps(sampling,indent=2))
    followup_gate=calibration and all(comparisons['conditional_minus_separate_'+n]['core_f1_delta']>=0 for n in ['plain','whiten']) and any(
        comparisons['conditional_minus_separate_'+n]['core_f1_delta']>=.02
        and comparisons['conditional_minus_separate_'+n]['functional_delta']>=-2
        and comparisons['conditional_minus_separate_'+n]['none_false_alarm_delta']<=1
        and comparisons['conditional_minus_semantic_'+n]['core_f1_delta']>=0 for n in ['plain','whiten'])
    result=dict(status='complete_replay_verified',sft_exact_calibration=calibration,next_confirmation_gate=followup_gate,
        comparisons= comparisons,summaries={k:summarize(v) for k,v in records.items()},
        interpretation='Exploratory conditional reward residual with group RMS matching; no independent novelty or stability claim.',
        comparable_across_runs=calibration)
    (OUT/'audit.json').write_text(json.dumps(result,indent=2))
    return result


def main():
    from run_v6_relay import GpuLock,gpu_state,idle,require_device
    from require_common_runtime import verify_runtime
    import compiler_reward_runner_early128_v1 as runner
    import compiler_reward_train_v3 as trainer
    reg=verify_parent();verify_runtime()
    addition=json.loads((ROOT/'conditional_control_deployment.json').read_text())
    for name,digest in addition['sha256'].items():assert sha(ROOT/name)==digest,name
    semantic_path=ROOT/'outputs/compiler_semantic_only_fixed128_20261129_v1'
    semantic_audit=json.loads((semantic_path/'audit.json').read_text())
    assert semantic_audit['status']=='complete_replay_verified' and semantic_audit['sft_exact_calibration']
    if '--preflight-only' in sys.argv:
        assert not OUT.exists();cpu_check();return
    cfg=dict(reg['config'],experiment='compiler-qwen3-0.6b-fixed128-conditional-reward-rms-matched',
             arms=['conditional_plain','conditional_whiten'],active_seconds_cap=10800)
    changed={k for k in cfg if cfg[k]!=reg['config'][k]}
    assert changed=={'experiment','arms','active_seconds_cap'}
    gpu=gpu_state('0');require_device(gpu);assert gpu['uuid']==cfg['gpu_uuid'] and idle(gpu)
    OUT.mkdir(exist_ok=False)
    shutil.copytree(PARENT/'panel',OUT/'panel')
    registration=dict(config=cfg,parent_registration_sha256=sha(PARENT/'registration.json'),
        parent_calls_sha256=sha(PARENT/'results/calls.jsonl'),semantic_calls_sha256=sha(semantic_path/'results/calls.jsonl'),changed_config_keys=sorted(changed),
        additions_sha256=addition['sha256'],utc=datetime.now(timezone.utc).isoformat())
    with zipfile.ZipFile(OUT/'registered_additions.zip','x',zipfile.ZIP_DEFLATED) as z:
        for name in addition['sha256']:z.write(ROOT/name,name)
    registration['additions_archive_sha256']=sha(OUT/'registered_additions.zip')
    (OUT/'registration.json').write_text(json.dumps(registration,indent=2))
    runner.OUT=OUT
    trainer.assign_group=assign_semantic
    trainer.reward_value=reward_semantic
    assert runner.train_arm is trainer.train_arm
    with GpuLock(gpu['uuid']) as lock:
        assert idle(gpu_state('0'))
        os.environ.update(CONSDAG_PARITY_LOCK_HELD='1',CONSDAG_V6_LOCK_FD=str(lock.fd),
            CONSDAG_V6_GPU_UUID=gpu['uuid'],CUDA_VISIBLE_DEVICES=gpu['uuid'],OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',
            HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1')
        (OUT/'lock_record.json').write_text(json.dumps(dict(pid=os.getpid(),gpu=gpu,lock_path=str(lock.path))))
        import torch
        torch.set_num_threads(1)
        runner.smoke(cfg)
        runner.run(cfg)
        result=audit_result(cfg)
        print(json.dumps(result),flush=True)


if __name__=='__main__':
    if '--cpu-check' in sys.argv:cpu_check()
    else:
        try:main()
        except BaseException as error:
            if OUT.exists():(OUT/'failure.json').write_text(json.dumps(dict(error=repr(error),utc=datetime.now(timezone.utc).isoformat())))
            raise
