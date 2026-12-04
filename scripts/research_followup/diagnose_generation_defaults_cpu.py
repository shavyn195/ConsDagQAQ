"""Inspect installed generation-config resolution without loading model weights."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--model',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    os.environ['CUDA_VISIBLE_DEVICES']=''
    import transformers
    from transformers import GenerationConfig
    from transformers.generation.utils import GenerationMixin
    original=GenerationConfig.from_pretrained(args.model,local_files_only=True)
    owner=SimpleNamespace(generation_config=original)
    requested=GenerationConfig(do_sample=True,temperature=1.,top_p=1.,top_k=0,
        max_new_tokens=384,num_return_sequences=4,pad_token_id=151643,
        eos_token_id=151645,repetition_penalty=1.)
    names=['do_sample','temperature','top_p','top_k','max_new_tokens',
        'num_return_sequences','pad_token_id','eos_token_id','bos_token_id']
    compact=lambda c:{n:getattr(c,n) for n in names}
    effective,_=GenerationMixin._prepare_generation_config(owner,requested)
    explicit,_=GenerationMixin._prepare_generation_config(owner,requested,
        temperature=1.,top_p=1.,top_k=0)
    # The protocol explicitly requests untempered/untruncated sampling. Check
    # the library's resolved fields against those parameters, not against logs.
    assert explicit.temperature==1. and explicit.top_p==1. and explicit.top_k==0
    source=Path(transformers.__file__).parent/'generation/utils.py'
    result=dict(python=sys.version,transformers=transformers.__version__,
        model_generation_config_sha256=hashlib.sha256((args.model/'generation_config.json').read_bytes()).hexdigest(),
        resolution_source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        requested=compact(requested),effective=compact(effective),
        fixed_explicit_kwargs=compact(explicit),
        protocol_matches=(effective.temperature==1. and effective.top_p==1. and effective.top_k==0),
        scope='Installed generation-config resolution only; no model weights, inference, training, or GPU')
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open('x',encoding='utf8') as f:json.dump(result,f,indent=2)
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
