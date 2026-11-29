"""Save a fresh, fixed-128-step SFT adapter using the unchanged training function."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import random
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
from common import sha, read_rows


def order_ids(rows, cfg):
    ordered=list(rows);random.Random(cfg['seed']).shuffle(ordered)
    return [r['sample_id'] for r in ordered[:cfg['optimizer_steps']*cfg['gradient_accumulation_steps']]]


def order_sha(ids):
    return hashlib.sha256(('\n'.join(ids)+'\n').encode('utf8')).hexdigest()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--config',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    assert os.environ.get('CONSDAG_PARITY_LOCK_HELD')=='1'
    os.fstat(int(os.environ['CONSDAG_V6_LOCK_FD']))
    from require_common_runtime import verify_runtime
    runtime=verify_runtime()
    cfg=json.loads(args.config.read_text());out=args.output
    out.mkdir(parents=True,exist_ok=False)
    started=time.monotonic()
    try:
        import torch
        from transformers import AutoTokenizer,AutoModelForCausalLM
        from run_e1 import train_lora,render_chat,chat_messages,target_json
        assert sha(ROOT/cfg['data'])==cfg['train_sha256']
        assert sha(ROOT/cfg['model']/'model.safetensors')==cfg['model_sha256']
        assert sha(ROOT/cfg['model']/'tokenizer.json')==cfg['tokenizer_sha256']
        rows=read_rows(ROOT/cfg['data']);assert len(rows)==cfg['expected_train_rows']
        ids=order_ids(rows,cfg);assert order_sha(ids)==cfg['expected_order_prefix_sha256']
        tok=AutoTokenizer.from_pretrained(ROOT/cfg['model'],local_files_only=True)
        if tok.pad_token_id is None:tok.pad_token=tok.eos_token
        lengths=[]
        for row in rows:
            prefix=render_chat(tok,chat_messages(row),add_generation_prompt=True)['input_ids'][0].tolist()
            tail=tok(target_json(row)+tok.eos_token,add_special_tokens=False)['input_ids']
            lengths.append(len(prefix)+len(tail))
        assert max(lengths)<=cfg['max_seq_len'], 'No silent truncation/drop allowed'
        probe_ids={r['sample_id'] for r in read_rows(ROOT/'reference_panel/train.jsonl')}
        assert sha(ROOT/'reference_panel/train.jsonl')==cfg['panel_sha256']
        (out/'data_receipt.json').write_text(json.dumps(dict(train_rows=len(rows),
            max_sequence_length=max(lengths),dropped=0,order_prefix_ids=ids,
            order_prefix_sha256=order_sha(ids),probe_overlap=sorted(set(ids)&probe_ids)),indent=2))
        torch.set_num_threads(1);torch.manual_seed(cfg['seed']);torch.cuda.manual_seed_all(cfg['seed'])
        assert torch.cuda.is_available() and torch.cuda.is_bf16_supported()
        base=AutoModelForCausalLM.from_pretrained(ROOT/cfg['model'],local_files_only=True,
            torch_dtype=torch.bfloat16,device_map='cuda',attn_implementation='sdpa')
        train_args=argparse.Namespace(**{k:cfg[k] for k in ['epochs','seed','learning_rate','lora_rank',
            'lora_alpha','gradient_accumulation_steps','max_seq_len']},
            smoke_train_steps=cfg['optimizer_steps'],_t0=time.time())
        # Public optimizer hook records successful steps; it does not alter the update.
        original_adamw=torch.optim.AdamW
        steps=[];optimizers=[]
        with (out/'steps.jsonl').open('x') as log:
            def after_step(optimizer, positional, keyword):
                record=dict(step=len(steps)+1,seconds=time.monotonic()-started)
                steps.append(record);print(json.dumps(record),file=log,flush=True)
                assert record['seconds']<cfg['sft_seconds_cap']
            def counted_adamw(*positional,**keyword):
                optimizer=original_adamw(*positional,**keyword)
                optimizer.register_step_post_hook(after_step)
                optimizers.append(optimizer)
                return optimizer
            torch.optim.AdamW=counted_adamw
            try:model=train_lora(base,tok,rows,train_args)
            finally:torch.optim.AdamW=original_adamw
        assert len(optimizers)==1 and len(steps)==cfg['optimizer_steps']
        parameters={n:p for n,p in model.named_parameters() if p.requires_grad}
        assert parameters and all(torch.isfinite(p).all() for p in parameters.values())
        assert any(torch.count_nonzero(p)>0 for n,p in parameters.items() if 'lora_B' in n)
        model.save_pretrained(out/'adapter');tok.save_pretrained(out/'adapter')
        metadata=dict(status='complete',initialization_kind='fresh_fixed_step_sft',seed=cfg['seed'],
            config=cfg,optimizer_steps=len(steps),actual_training_examples=len(ids),
            data_sha256=dict(train=cfg['train_sha256']),runtime=runtime,
            source_train_lora_sha256=sha(ROOT/'src/run_e1.py'),
            adapter_sha256={p.name:sha(p) for p in (out/'adapter').iterdir() if p.is_file()},
            seconds=time.monotonic()-started,peak_cuda_bytes=torch.cuda.max_memory_allocated(),
            utc=datetime.now(timezone.utc).isoformat())
        assert metadata['seconds']<cfg['sft_seconds_cap']
        (out/'metadata.json').write_text(json.dumps(metadata,indent=2))
        print(json.dumps({k:metadata[k] for k in ['status','optimizer_steps','seconds','peak_cuda_bytes']}),flush=True)
    except BaseException as error:
        (out/'failure.json').write_text(json.dumps(dict(error=repr(error),seconds=time.monotonic()-started)))
        raise


if __name__=='__main__':main()
