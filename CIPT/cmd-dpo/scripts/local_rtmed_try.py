"""4060 local-model RT-MED smoke test."""
import json,sys
from pathlib import Path
import torch
from transformers import AutoModelForCausalLM, AutoTokenizer
import common.tongyi_judge as tj
from cmdpo import rtmed
from prepare_rtmed import run

class LocalJudge:
    def __init__(self, model, tok):
        self.model="local-qwen3-0.6b"; self.base_url="local"; self.tok=tok
        self.model_obj=model
        self.usage={"requests":0,"responses":0,"cached":0,"prompt_tokens":0,"completion_tokens":0}
    def complete(self,prompt,*,max_tokens=2048,system=None,history=(),**kwargs):
        self.usage["requests"]+=1
        msgs=[]
        if system: msgs.append({"role":"system","content":system})
        msgs.extend(history);msgs.append({"role":"user","content":prompt})
        text=self.tok.apply_chat_template(msgs,tokenize=False,add_generation_prompt=True,
                                          enable_thinking=False)
        x=self.tok(text,return_tensors="pt").to(self.model_obj.device)
        with torch.inference_mode():
            y=self.model_obj.generate(**x,max_new_tokens=min(max_tokens,1024),do_sample=False,
                                      pad_token_id=self.tok.eos_token_id)
        out=self.tok.decode(y[0,x.input_ids.shape[1]:],skip_special_tokens=True).strip()
        self.usage["responses"]+=1;self.usage["prompt_tokens"]+=x.input_ids.shape[1]
        self.usage["completion_tokens"]+=len(self.tok(out,add_special_tokens=False).input_ids)
        return out

def local_cached(judge,prompt,*,max_tokens=2048,system=None,history=(),**kwargs):
    return judge.complete(prompt,max_tokens=max_tokens,system=system,history=history)

if __name__=="__main__":
    path="models/Qwen3-0.6B"
    tok=AutoTokenizer.from_pretrained(path,local_files_only=True)
    model=AutoModelForCausalLM.from_pretrained(path,local_files_only=True,
        torch_dtype=torch.float16,device_map="auto")
    client=LocalJudge(model,tok)
    tj.cached_complete=local_cached
    out=Path("data/processed/cmdpo/local_qwen3_0.6b_v14")
    result=run(out,(10,10),client,mode="paired",targets=(10,10),seed=16400000,
               editor_client=client)
    (out/"local_usage.json").write_text(json.dumps(client.usage,indent=2),encoding="utf8")
    print(json.dumps(result,ensure_ascii=False))
