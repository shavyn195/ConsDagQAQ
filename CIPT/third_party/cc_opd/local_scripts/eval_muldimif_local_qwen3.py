"""Paired local CC-OPD probe on official MulDimIF items/scorer.

Uses the existing 80-step Qwen3-0.6B adapters, so this is a substitution probe,
not paper-scale reproduction.
"""
from __future__ import annotations
import argparse, hashlib, json, os, pathlib, subprocess, sys, time
import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer, GenerationConfig, set_seed
ROOT=pathlib.Path(__file__).resolve().parent
PROJECT=ROOT.parents[2]
BENCH=ROOT/'benchmarks'/'MulDimIF'
RUN=ROOT/'runs'/'local_qwen3_repro_v1'
MODEL=PROJECT/'models'/'Qwen3-0.6B'

def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')

def score(arm_dir):
    code=BENCH/'Code'
    src=arm_dir/'official_input.jsonl'; dst=arm_dir/'official_score.json'
    env=dict(os.environ); env['PYTHONPATH']=str(code)+os.pathsep+env.get('PYTHONPATH','')
    cmd=[sys.executable,str(code/'evaluation'/'evaluation.py'),f'--file_path={src}',f'--save_path={dst}']
    with (arm_dir/'official_eval.log').open('w',encoding='utf-8') as log:
        subprocess.run(cmd,cwd=BENCH,env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
    return json.loads(dst.read_text(encoding='utf-8'))

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--per-level',type=int,default=32)
    ap.add_argument('--max-new-tokens',type=int,default=8192)
    ap.add_argument('--out',type=pathlib.Path,default=RUN/'muldimif128_official_v1')
    ap.add_argument('--resume',action='store_true',help='reuse complete arm generations in an existing run directory')
    a=ap.parse_args()
    a.out=a.out.resolve()
    if a.out.exists() and not a.resume: raise FileExistsError(a.out)
    if not torch.cuda.is_available(): raise RuntimeError('CUDA unavailable')
    torch.set_num_threads(4); set_seed(42)
    source=BENCH/'Data'/'test.json'; all_rows=json.loads(source.read_text(encoding='utf-8'))
    groups={}
    for row in all_rows: groups.setdefault(str(row['difficulty']),[]).append(row)
    rows=[]
    for level in sorted(groups):
        ranked=sorted(groups[level],key=lambda r:hashlib.sha256(f"CCOPD_MULDIMIF_20261220|{level}|{r['id']}".encode()).hexdigest())
        if len(ranked)<a.per_level: raise ValueError(f'not enough rows for {level}')
        rows.extend(ranked[:a.per_level])
    order={str(r['id']):i for i,r in enumerate(all_rows)}
    rows.sort(key=lambda r:order[str(r['id'])])
    a.out.mkdir(parents=True,exist_ok=True)
    manifest={'status':'running','scope':'official MulDimIF evaluator; deterministic stratified subset; local Qwen3-0.6B base/80-step OPD/LOO','source_revision':'4b177f0d2fd1ba06ea9c1b193f60899b5d22a8c7','source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),'test_rows':len(all_rows),'per_level':a.per_level,'selected_rows':len(rows),'selected_ids':[str(r['id']) for r in rows],'max_new_tokens':a.max_new_tokens,'decoding':'greedy, do_sample=false, enable_thinking=false','arms':['base','opd','loo'],'limitations':['Qwen3-0.6B substituted','80-step local adapters, not paper-scale training','subset; full 1,200-item test not yet run']}
    manifest_path=a.out/'manifest.json'
    if a.resume:
        previous=json.loads(manifest_path.read_text(encoding='utf-8'))
        for key in ('source_revision','source_sha256','selected_ids','max_new_tokens'):
            if previous.get(key)!=manifest.get(key): raise ValueError(f'resume manifest mismatch: {key}')
    write_json(manifest_path,manifest)
    write_json(a.out/'manifest.json',manifest)
    tok=AutoTokenizer.from_pretrained(MODEL,local_files_only=True)
    gen=GenerationConfig(max_new_tokens=a.max_new_tokens,do_sample=False,eos_token_id=tok.eos_token_id,pad_token_id=tok.eos_token_id,use_cache=True)
    scores={}; caps={}
    for arm in ('base','opd','loo'):
        ad=a.out/arm; ad.mkdir(exist_ok=True)
        generated=ad/'official_input.jsonl'
        if a.resume and generated.exists():
            existing=[json.loads(line) for line in generated.read_text(encoding='utf-8').splitlines() if line]
            got=[str(row['id']) for row in existing]
            expected=[str(row['id']) for row in rows]
            if got!=expected: raise ValueError(f'{arm} existing generation has mismatched or incomplete item order: {len(got)}')
            responses=ad/'responses.jsonl'
            caps[arm]=sum(bool(json.loads(line).get('hit_cap')) for line in responses.read_text(encoding='utf-8').splitlines() if line) if responses.exists() else None
            scores[arm]=score(ad)
            print(json.dumps({'arm':arm,'resumed_scoring':True,'official_score':scores[arm],'cap_hits':caps[arm]}),flush=True)
            continue
        model=AutoModelForCausalLM.from_pretrained(MODEL,local_files_only=True,torch_dtype=torch.bfloat16,attn_implementation='sdpa').to('cuda')
        if arm!='base': model=PeftModel.from_pretrained(model,RUN/arm/'adapter',is_trainable=False)
        model.eval(); t0=time.time(); cap=0
        with (ad/'responses.jsonl').open('w',encoding='utf-8') as genout, (ad/'official_input.jsonl').open('w',encoding='utf-8') as evalout, torch.inference_mode():
            for i,row in enumerate(rows,1):
                ids=tok.apply_chat_template(row['conversations'],add_generation_prompt=True,enable_thinking=False,return_tensors='pt').to('cuda')
                out=model.generate(ids,attention_mask=torch.ones_like(ids),generation_config=gen)
                answer_ids=out[0,ids.shape[-1]:]; answer=tok.decode(answer_ids,skip_special_tokens=True)
                hit=len(answer_ids)>=a.max_new_tokens; cap+=int(hit)
                genout.write(json.dumps({'id':str(row['id']),'difficulty':row['difficulty'],'response':answer,'new_tokens':len(answer_ids),'hit_cap':hit},ensure_ascii=False)+'\n'); genout.flush()
                scored=dict(row); scored['conversations']=list(row['conversations'])+[{'role':'assistant','content':answer}]
                evalout.write(json.dumps(scored,ensure_ascii=False)+'\n'); evalout.flush()
                if i%8==0 or i==len(rows): print(json.dumps({'arm':arm,'done':i,'total':len(rows),'cap_hits':cap,'seconds':round(time.time()-t0,1)}),flush=True)
        del model; torch.cuda.empty_cache(); caps[arm]=cap; scores[arm]=score(ad)
        print(json.dumps({'arm':arm,'official_score':scores[arm],'cap_hits':cap}),flush=True)
    write_json(a.out/'official_scores.json',scores); write_json(a.out/'cap_hits.json',caps)
    manifest.update(status='PASS',official_scores=scores,cap_hits=caps); write_json(a.out/'manifest.json',manifest)
    write_json(a.out/'completion.json',{'status':'PASS','selected_rows':len(rows),'scope':manifest['scope'],'cap_hits':caps})

if __name__=='__main__': main()

