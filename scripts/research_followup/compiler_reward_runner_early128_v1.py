"""Frozen server 0.6B compiler GRPO; unchanged scientific protocol, outer GPU lock."""
import argparse
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
import gc
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'src'))
from common import read_rows, sha
from compiler_reward_components import explicit_messages, parse_plan, evaluate_plan, outcome_vector
from planner_grpo_core import token_logps, set_policy, clipped_loss
from compiler_policy_loader import load_policy_reference
from compiler_reward_train_v3 import train_arm

OUT = ROOT/'outputs/compiler_reward_separation_20261129_early128_v1'
CONFIG = ROOT/'configs/compiler_reward_separation_20261129_early128_v1.json'


def write(path, value):
    Path(path).write_text(json.dumps(value, indent=2), encoding='utf8')


def sample_groups(rows, count, seed):
    groups = defaultdict(list)
    for r in rows:
        groups[r['group_id']].append(r)
    chosen = random.Random(seed).sample(sorted(groups), count)
    result = []
    for g in chosen:
        assert {r['variant'] for r in groups[g]} == {'explicit','implicit','none'}
        assert len(groups[g]) == 3
        result.extend(sorted(groups[g], key=lambda r:r['sample_id']))
    return result


def prepare(cfg):
    from transformers import AutoTokenizer
    from run_e1 import render_chat
    assert not (OUT/'registration.json').exists(), 'Preserve frozen registration'
    metadata_path = ROOT/'initialization_metadata.json'
    metadata = json.loads(metadata_path.read_text())
    assert metadata['initialization_kind'] == 'fresh_fixed128_sft'
    assert metadata['training_metadata']['optimizer_steps'] == 128
    for name,digest in cfg['initial_source_sha256'].items():
        assert sha(OUT/name) == digest, name
    sources = {}
    panels = {}
    for i,split in enumerate(['train']+cfg['eval_splits']):
        path = ROOT/cfg['data']/(split+'.jsonl')
        assert sha(path) == metadata['data_sha256'][split], split
        sources[str(path.relative_to(ROOT))] = sha(path)
        panels[split] = sample_groups(read_rows(path), cfg['train_groups'] if i==0 else cfg['eval_groups_per_split'], cfg['panel_seed']+i)
    train_ids = {r['group_id'] for r in panels['train']}
    assert all(not train_ids & {r['group_id'] for r in panels[s]} for s in cfg['eval_splits'])
    tok = AutoTokenizer.from_pretrained(ROOT/cfg['model'], local_files_only=True)
    lengths = [int(render_chat(tok,explicit_messages(r),add_generation_prompt=True)['input_ids'].numel())
               for panel in panels.values() for r in panel]
    assert max(lengths)+cfg['max_new_tokens'] <= cfg['max_seq_len']
    panel_dir = OUT/'panel';panel_dir.mkdir(exist_ok=False)
    for split,rows in panels.items():
        reference = ROOT/cfg['reference_panel']/(split+'.jsonl')
        assert sha(reference) == cfg['reference_panel_sha256'][split+'.jsonl']
        assert read_rows(reference) == rows, 'Panel differs from fixed v3 task selection'
        (panel_dir/(split+'.jsonl')).write_bytes(reference.read_bytes())
    paths = list((ROOT/'src').glob('*.py'))+[CONFIG,metadata_path,
        ROOT/'reports/compiler_reward_hierarchical_protocol_20261130_early128_v1.md']
    paths += [Path(__file__).parent/n for n in ['compiler_reward_components.py','compiler_reward_objective.py',
        'compiler_reward_train_v3.py','compiler_reward_runner_early128_v1.py',
        'compiler_reward_hierarchical_orchestrator.py','server_compiler_hierarchical_early128_v1_wrapper.py',
        'audit_compiler_reward.py','audit_compiler_reward_hierarchical_early128_v1.py',
        'audit_compiler_sampling_v3.py','compiler_policy_loader.py','compiler_sampling_contract.py',
        'require_common_runtime.py','planner_grpo_core.py','reward_separation_objective.py','common.py']]
    paths += [ROOT/'tests/test_compiler_reward_separation.py',
        ROOT/'tests/test_compiler_reward_hierarchical_audit.py',ROOT/'configs/common_runtime_20261129.json']
    hashes = {str(p.relative_to(ROOT)):sha(p) for p in paths}
    with zipfile.ZipFile(OUT/'registered_sources.zip','x',zipfile.ZIP_DEFLATED) as z:
        for p in paths: z.write(p,str(p.relative_to(ROOT)))
    model_hashes = {str(p.relative_to(ROOT)):sha(p) for p in (ROOT/cfg['model']).iterdir() if p.is_file()}
    adapter_hashes = {str(p.relative_to(ROOT)):sha(p) for p in (ROOT/cfg['adapter']).iterdir() if p.is_file()}
    record = dict(utc=datetime.now(timezone.utc).isoformat(),config=cfg,source_sha256=hashes,
        archive_sha256=sha(OUT/'registered_sources.zip'),data_sha256=sources,model_sha256=model_hashes,
        adapter_sha256=adapter_hashes,panel_sha256={p.name:sha(p) for p in panel_dir.iterdir()},
        rows={s:len(v) for s,v in panels.items()},max_prompt_tokens=max(lengths),compiler_updated=True,
        initialization_metadata_sha256=sha(metadata_path),
        environment=dict(python=sys.version,executable=sys.executable,
            packages={d.metadata['Name']:d.version for d in importlib.metadata.distributions()}))
    write(OUT/'registration.json',record)
    print(json.dumps(dict(preflight='PASS',rows=record['rows'],max_prompt_tokens=max(lengths))),flush=True)


def verify():
    r=json.loads((OUT/'registration.json').read_text())
    for kind in ['source_sha256','data_sha256','model_sha256','adapter_sha256']:
        for name,digest in r[kind].items(): assert sha(ROOT/name)==digest,name
    assert sha(ROOT/'initialization_metadata.json') == r['initialization_metadata_sha256']
    for name,digest in r['panel_sha256'].items(): assert sha(OUT/'panel'/name)==digest,name
    assert sha(OUT/'registered_sources.zip')==r['archive_sha256']
    return r


@contextmanager
def gpu_lock(cfg):
    # Server wrapper holds the established run_v6_relay.GpuLock across all stages.
    assert os.environ.get('CONSDAG_PARITY_LOCK_HELD') == '1'
    assert os.environ.get('CONSDAG_V6_GPU_UUID') == cfg['gpu_uuid']
    lock_fd = int(os.environ['CONSDAG_V6_LOCK_FD'])
    os.fstat(lock_fd)  # A real inherited lock descriptor is required, not only an environment flag.
    actual = subprocess.check_output(['nvidia-smi','--query-gpu=uuid','--format=csv,noheader'],text=True).strip()
    assert actual == cfg['gpu_uuid'], actual
    yield


def load(cfg,training):
    import torch
    from transformers import AutoModelForCausalLM,AutoTokenizer
    from peft import PeftModel
    torch.manual_seed(cfg['seed']);torch.cuda.manual_seed_all(cfg['seed'])
    tok=AutoTokenizer.from_pretrained(ROOT/cfg['model'],local_files_only=True)
    if tok.pad_token_id is None: tok.pad_token=tok.eos_token
    base=AutoModelForCausalLM.from_pretrained(ROOT/cfg['model'],torch_dtype=torch.bfloat16,
        device_map='cuda',local_files_only=True,attn_implementation='sdpa')
    model=load_policy_reference(base,ROOT/cfg['adapter']) if training else PeftModel.from_pretrained(base,ROOT/cfg['adapter'],is_trainable=False)
    model.eval();model.config.use_cache=True
    return model,tok


def generate(model,tok,row,cfg):
    import torch
    from run_e1 import render_chat
    messages=explicit_messages(row)
    inp={k:v.to(model.device) for k,v in render_chat(tok,messages,add_generation_prompt=True).items()}
    n=int(inp['input_ids'].numel());assert n+cfg['max_new_tokens']<=cfg['max_seq_len']
    torch.cuda.synchronize();tick=time.monotonic()
    with torch.inference_mode():
        out=model.generate(**inp,do_sample=False,max_new_tokens=cfg['max_new_tokens'],pad_token_id=tok.pad_token_id,eos_token_id=tok.eos_token_id)
    torch.cuda.synchronize();tail=out[0,n:]
    return dict(raw=tok.decode(tail,skip_special_tokens=True),prompt_tokens=n,output_tokens=int(tail.numel()),
        seconds=time.monotonic()-tick,cap_hit=int(tail[-1])!=tok.eos_token_id and len(tail)==cfg['max_new_tokens'])


def smoke(cfg):
    import torch
    from run_e1 import render_chat
    model,tok=load(cfg,True)
    from compiler_sampling_contract import checked_generation
    _,effective=checked_generation(model,tok,cfg)
    write(OUT/'smoke_generation.json',effective)
    row=read_rows(OUT/'panel/train.jsonl')[0]
    prefix=render_chat(tok,explicit_messages(row),add_generation_prompt=True)['input_ids'][0].tolist()
    tail=tok.encode('{"query_state":"none","constraints":[]}',add_special_tokens=False)+[tok.eos_token_id]
    with torch.no_grad():
        old=token_logps(model,prefix,tail).detach()
        set_policy(model,'reference');ref=token_logps(model,prefix,tail).detach()
    set_policy(model,'policy')
    assert torch.equal(old,ref)
    selected={n:p.detach().cpu().clone() for n,p in model.named_parameters() if p.requires_grad or '.reference.' in n}
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={'use_reentrant':False});model.train()
    loss,m=clipped_loss(token_logps(model,prefix,tail),old,ref,1.,beta=cfg['beta'],clip_epsilon=cfg['clip_epsilon'])
    assert m['ratio_max_abs_delta']<=cfg['initial_ratio_tolerance']
    opt=torch.optim.AdamW([p for p in model.parameters() if p.requires_grad],lr=cfg['learning_rate'])
    loss.backward();torch.nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad],1.,error_if_nonfinite=True);opt.step()
    changed=0
    for n,p in model.named_parameters():
        if '.reference.' in n: assert torch.equal(selected[n],p.detach().cpu()) and p.grad is None
        elif p.requires_grad: changed+=not torch.equal(selected[n],p.detach().cpu())
    assert changed>0
    write(OUT/'smoke.json',dict(status='PASS',changed_tensors=changed,reference_unchanged=True,loss=float(loss.detach()),
        peak_memory_bytes=torch.cuda.max_memory_allocated(),torch=torch.__version__,cuda=torch.version.cuda,
        device=torch.cuda.get_device_name(0),bf16=torch.cuda.is_bf16_supported()))
    print('PASS local CUDA forward/backward and frozen reference',flush=True)


def run(cfg):
    import torch
    run_dir=OUT/'results';run_dir.mkdir(exist_ok=False)
    start=time.monotonic();write(run_dir/'state.json',dict(status='running',pid=os.getpid(),utc=datetime.now(timezone.utc).isoformat()))
    training=read_rows(OUT/'panel/train.jsonl')
    evaluation=[(s,r) for s in cfg['eval_splits'] for r in read_rows(OUT/'panel'/(s+'.jsonl'))]
    with (run_dir/'calls.jsonl').open('x',encoding='utf8') as log:
        for arm in ['sft']+cfg['arms']:
            assert time.monotonic()-start<cfg['active_seconds_cap']
            model,tok=load(cfg,arm!='sft')
            if arm!='sft':
                dest=run_dir/arm;dest.mkdir()
                mode,scale=arm.split('_')
                remaining=cfg['active_seconds_cap']-(time.monotonic()-start)
                arm_cfg=dict(cfg,separation_mode=mode,batch_whitening=scale=='whiten',
                    train_seconds_cap=min(cfg['train_seconds_cap'],remaining))
                result=train_arm(model,tok,training,{},'compiler',arm_cfg,dest)
                assert result['status']=='complete' and result['steps']==24
            model.eval();model.config.use_cache=True;tick=time.monotonic()
            for i,(split,row) in enumerate(evaluation):
                assert time.monotonic()-tick<cfg['eval_seconds_cap']
                assert time.monotonic()-start<cfg['active_seconds_cap']
                call=generate(model,tok,row,cfg);parsed=parse_plan(call['raw'])
                call.update(arm=arm,split=split,sample_id=row['sample_id'],parsed=parsed,outcome=evaluate_plan(row,parsed),signal=outcome_vector(row,parsed))
                print(json.dumps(call),file=log,flush=True)
                if (i+1)%12==0: print(json.dumps(dict(phase='eval',arm=arm,completed=i+1,total=len(evaluation))),flush=True)
            del model,tok;gc.collect();torch.cuda.empty_cache()
    write(run_dir/'completion.json',dict(status='complete',calls_sha256=sha(run_dir/'calls.jsonl'),seconds=time.monotonic()-start))
    write(run_dir/'state.json',dict(status='complete',utc=datetime.now(timezone.utc).isoformat()))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('op',choices=['prepare','smoke','run']);args=p.parse_args()
    cfg=json.loads(CONFIG.read_text())
    from require_common_runtime import verify_runtime
    runtime=verify_runtime()
    print(json.dumps(dict(runtime=runtime['status'],python=runtime['python'],cuda=runtime['cuda'])),flush=True)
    if args.op=='prepare': prepare(cfg)
    else:
        verify()
        import torch
        torch.set_num_threads(1)
        assert torch.cuda.is_available() and torch.cuda.is_bf16_supported()
        assert not os.environ.get('KMP_DUPLICATE_LIB_OK')
        with gpu_lock(cfg):
            if args.op=='smoke': smoke(cfg)
            else:
                assert json.loads((OUT/'smoke.json').read_text())['status']=='PASS'
                try:
                    run(cfg)
                    import audit_compiler_reward_early128_v1
                    audit_compiler_reward_early128_v1.main()
                except Exception as error:
                    write(OUT/'results/state.json',dict(status='failed',error=repr(error),utc=datetime.now(timezone.utc).isoformat()))
                    raise
