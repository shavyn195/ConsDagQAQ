"""CPU-only environment and effective generation configuration inventory."""
import importlib.metadata as md
import json
import os
from pathlib import Path
import platform
import subprocess
import sys


def inspect():
    import torch
    from transformers import GenerationConfig,Qwen3Config,Qwen3ForCausalLM
    config=Qwen3Config(vocab_size=32,hidden_size=16,intermediate_size=32,num_hidden_layers=1,
        num_attention_heads=2,num_key_value_heads=2,head_dim=8)
    model=Qwen3ForCausalLM(config)
    model.generation_config=GenerationConfig(do_sample=True,temperature=.6,top_p=.95,top_k=20)
    requested=GenerationConfig(do_sample=True,temperature=1.,top_p=1.,top_k=0,
        max_new_tokens=384,num_return_sequences=4,pad_token_id=0,eos_token_id=1,repetition_penalty=1.)
    probes={}
    for label,extra in [('old_call',{}),('explicit_kwargs',dict(temperature=1.,top_p=1.,top_k=0)),('disable_defaults',dict(use_model_defaults=False))]:
        try:
            resolved,_=model._prepare_generation_config(requested,**extra)
            probes[label]={k:getattr(resolved,k) for k in ['do_sample','temperature','top_p','top_k','num_return_sequences']}
        except Exception as e:probes[label]=dict(error=repr(e))
    names=['torch','transformers','peft','tokenizers','accelerate','numpy','safetensors','huggingface_hub','packaging','sympy','triton']
    packages={}
    for name in names:
        try:packages[name]=md.version(name)
        except md.PackageNotFoundError:packages[name]=None
    return dict(python=sys.version,executable=sys.executable,platform=platform.platform(),packages=packages,
        torch_cuda=torch.version.cuda,cudnn=torch.backends.cudnn.version(),generation=probes,
        gpu=subprocess.run(['nvidia-smi','--query-gpu=name,uuid,driver_version,memory.total','--format=csv,noheader'],text=True,capture_output=True).stdout,
        python_executables=[str(p) for base in ([Path('/root/miniconda3/envs'),Path('/root/miniconda3/pkgs')] if os.name!='nt' else []) if base.exists() for p in base.glob('*/bin/python*')][:60])

if __name__=='__main__':
    value=inspect()
    if len(sys.argv)>1:Path(sys.argv[1]).write_text(json.dumps(value,indent=2),encoding='utf8')
    print(json.dumps(value,indent=2))
