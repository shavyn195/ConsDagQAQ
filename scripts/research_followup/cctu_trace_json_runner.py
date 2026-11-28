"""Remote only: one locked run with equal total decoding ceilings per strategy."""
import argparse
import json
import os
from pathlib import Path
import sys
import time
from cctu_order_probe import read_rows,sha
from cctu_trace_json_grammar import AnswerTrie


def run(panel_dir,out,prepare_only=False):
    sys.path.insert(0,'/root/ConsDagV6Frozen/src')
    from run_e1 import load_model,render_chat
    from transformers import AutoTokenizer
    m=json.loads((panel_dir/'manifest.json').read_text());assert sha(panel_dir/'panel.jsonl')==m['panel_sha256']
    for name,digest in m['implementation_sha256'].items():assert sha(Path(__file__).parent/name)==digest
    tasks=read_rows(panel_dir/'panel.jsonl');assert len(tasks)==176
    model_path=Path('/root/ConsDagV6Frozen/models/Qwen3-4B');tokenizer=AutoTokenizer.from_pretrained(str(model_path),local_files_only=True)
    lengths=[int(render_chat(tokenizer,t['messages'],add_generation_prompt=True)['input_ids'].numel()) for t in tasks]
    assert all(n+t['max_new_tokens']<=16384 for n,t in zip(lengths,tasks))
    grammar_start=time.monotonic();grammars={}
    for task in tasks:
        ids=tuple(p['probe_id'] for p in task['probes'])
        if ids not in grammars:grammars[ids]=AnswerTrie(tokenizer,ids)
        assert grammars[ids].max_tokens<=task['max_new_tokens']
    grammar_seconds=time.monotonic()-grammar_start
    out.mkdir(parents=True,exist_ok=prepare_only)
    preflight=dict(calls=len(tasks),max_prompt_tokens=max(lengths),source_sha256=sha(Path(__file__)),manifest_sha256=sha(panel_dir/'manifest.json'),
        model_sha256={p.name:sha(p) for p in model_path.iterdir() if p.is_file()},loader_sha256=sha(Path('/root/ConsDagV6Frozen/src/run_e1.py')),
        decoding=dict(precision='bf16',do_sample=False,thinking=False,batch_size=1,seed=42),active_seconds_cap=1800,budgets=m['budget'])
    preflight['output_constraint']='all_boolean_vectors_finite_json_trie'
    preflight['grammar_build_seconds']=grammar_seconds
    preflight['grammar']={str(len(ids)):dict(paths=g.paths,nodes=g.nodes,max_tokens=g.max_tokens) for ids,g in grammars.items()}
    (out/'preflight.json').write_text(json.dumps(preflight,indent=2))
    if prepare_only:print(json.dumps(dict(calls=len(tasks),max_prompt_tokens=max(lengths))));return
    assert os.environ.get('CONSDAG_V6_LOCK_FD') and os.environ.get('CONSDAG_V6_GPU_UUID')
    import torch
    assert torch.cuda.is_available() and torch.cuda.is_bf16_supported()
    torch.set_num_threads(1);torch.manual_seed(42);start=time.monotonic()
    model,tokenizer=load_model(str(model_path),'bf16');model.eval();model.config.use_cache=True
    (out/'runtime.json').write_text(json.dumps(dict(torch=torch.__version__,cuda=torch.version.cuda,gpu=torch.cuda.get_device_name(),load_seconds=time.monotonic()-start)))
    with (out/'calls.jsonl').open('x',encoding='utf8') as f:
        for i,task in enumerate(tasks):
            if time.monotonic()-start>1710:raise TimeoutError('Preserve partial results at active cap')
            encoded={k:v.to(model.device) for k,v in render_chat(tokenizer,task['messages'],add_generation_prompt=True).items()}
            n=encoded['input_ids'].numel();assert n==lengths[i];budget=task['max_new_tokens']
            torch.cuda.synchronize();tick=time.monotonic()
            with torch.inference_mode():generated=model.generate(**encoded,do_sample=False,max_new_tokens=budget,pad_token_id=tokenizer.pad_token_id,eos_token_id=tokenizer.eos_token_id,prefix_allowed_tokens_fn=grammars[tuple(p['probe_id'] for p in task['probes'])].callback(n))
            torch.cuda.synchronize();new=generated[0,n:]
            record=dict(**task,raw=tokenizer.decode(new,skip_special_tokens=True),prompt_tokens=n,output_tokens=int(new.numel()),seconds=time.monotonic()-tick,cap_hit=bool(new.numel()==budget and int(new[-1])!=tokenizer.eos_token_id))
            f.write(json.dumps(record,ensure_ascii=False)+'\n');f.flush();print(json.dumps(dict(completed=i+1,expected=len(tasks),seconds=record['seconds'])),flush=True)
    (out/'completion.json').write_text(json.dumps(dict(status='complete',calls=len(tasks),calls_sha256=sha(out/'calls.jsonl'),elapsed_seconds=time.monotonic()-start)))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('op',choices=['run']);p.add_argument('--panel',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--prepare-only',action='store_true');a=p.parse_args();run(a.panel,a.out,a.prepare_only)
