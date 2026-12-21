"""Official IFEval 32-prompt held-out evaluation for the local CC-OPD probe."""
import gc,hashlib,json,pathlib,subprocess,sys,time,os,shutil
import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM,AutoTokenizer,GenerationConfig,set_seed
ROOT=pathlib.Path(__file__).resolve().parent
RUN=ROOT/'runs/local_qwen3_repro_v1'
SOURCE=ROOT/'../../Base/IFEval-official'
OUT=RUN/'ifeval32_final3'; OUT.mkdir(parents=True,exist_ok=False)
raw=SOURCE/'instruction_following_eval/data/input_data.jsonl'
rows=[json.loads(x) for x in raw.read_text(encoding='utf8').splitlines() if x.strip()]
rows=sorted(rows,key=lambda r:hashlib.sha256(('CIPT_LOCAL_QWEN3_IFEVAL|'+str(r['key'])).encode()).hexdigest())[:32]
subset=OUT/'input_data.jsonl'; subset.write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows),encoding='utf8')
tok=AutoTokenizer.from_pretrained(ROOT.parents[2]/'models/Qwen3-0.6B',local_files_only=True)
gen_cfg=GenerationConfig(max_new_tokens=1024,do_sample=False,eos_token_id=tok.eos_token_id,pad_token_id=tok.eos_token_id,use_cache=True,repetition_penalty=1.0,temperature=1.0,top_p=1.0)
for arm in ['base','opd','loo']:
    folder=OUT/arm; folder.mkdir(); path=folder/'responses.jsonl'
    cached=RUN/'ifeval32_retry/base/responses.jsonl'
    if arm=='base' and cached.exists():
        shutil.copy2(cached,path)
    else:
        model=AutoModelForCausalLM.from_pretrained(ROOT.parents[2]/'models/Qwen3-0.6B',local_files_only=True,torch_dtype=torch.bfloat16,attn_implementation='sdpa').to('cuda')
        if arm!='base': model=PeftModel.from_pretrained(model,RUN/arm/'adapter')
        model.eval(); start=time.time()
        with path.open('w',encoding='utf8') as f,torch.inference_mode():
            for i,row in enumerate(rows):
                ids=tok.apply_chat_template([{'role':'user','content':row['prompt']}],add_generation_prompt=True,return_tensors='pt').to('cuda')
                out=model.generate(ids,attention_mask=torch.ones_like(ids),generation_config=gen_cfg); ans=out[0,ids.shape[-1]:]
                f.write(json.dumps({'key':row['key'],'prompt':row['prompt'],'response':tok.decode(ans,skip_special_tokens=True),'response_ids':ans.tolist(),'hit_cap':len(ans)>=1024},ensure_ascii=False)+'\n')
                if (i+1)%4==0: print(json.dumps({'arm':arm,'done':i+1,'seconds':time.time()-start}),flush=True)
        del model;gc.collect();torch.cuda.empty_cache()
    env=dict(os.environ);env['PYTHONPATH']=str(SOURCE)+os.pathsep+env.get('PYTHONPATH',''); env['NLTK_DATA']=str(SOURCE/'nltk_data'); env['PYTHONUTF8']='1'
    cmd=[sys.executable,'-m','instruction_following_eval.evaluation_main',f'--input_data={subset}',f'--input_response_data={path}',f'--output_dir={folder}']
    with (folder/'official_eval.log').open('w') as log: subprocess.run(cmd,cwd=SOURCE,env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
    summary={}
    for mode in ['strict','loose']:
        scored=[json.loads(x) for x in (folder/f'eval_results_{mode}.jsonl').read_text().splitlines()]
        flags=[b for r in scored for b in r['follow_instruction_list']]
        summary[mode]={'prompt_accuracy':sum(r['follow_all_instructions'] for r in scored)/len(scored),'instruction_accuracy':sum(flags)/len(flags),'n_prompts':len(scored),'n_instructions':len(flags)}
    (folder/'summary.json').write_text(json.dumps(summary,indent=2)); print(json.dumps({'arm':arm,'summary':summary}),flush=True)
(OUT/'completion.json').write_text(json.dumps({'status':'PASS','scope':'official IFEval 32 prompt heldout evaluation for local CC-OPD mechanism probe','limitations':['Qwen3 substituted','32 prompts','1024 token cap','not paper table']}),encoding='utf8')
