"""Build an isolated, version-matched Linux runtime without modifying live jobs."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys

TASK=Path('/root/autodl-tmp/consdag-environment-alignment-20261129-v1')
PREFIX=Path('/root/autodl-tmp/consdag-envs/py310-torch251-cu124-v1')
CORE=['torch==2.5.1','transformers==4.57.1','peft==0.17.1','tokenizers==0.22.1',
      'accelerate==1.13.0','numpy==2.2.6','safetensors==0.7.0','huggingface_hub==0.36.2',
      'sympy==1.13.1','packaging==25.0']

def state(phase,**extra):
    value=dict(phase=phase,utc=datetime.now(timezone.utc).isoformat(),pid=os.getpid(),prefix=str(PREFIX),**extra)
    (TASK/'state.json').write_text(json.dumps(value,indent=2))
    print(json.dumps(value),flush=True)

def run(args,phase,env,timeout):
    state(phase,command=args)
    with (TASK/(phase+'.log')).open('x') as log:
        p=subprocess.run(args,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=timeout)
    if p.returncode:raise RuntimeError(f'{phase} exit {p.returncode}; see {phase}.log')

if __name__=='__main__':
    TASK.mkdir(parents=True,exist_ok=True)
    assert not PREFIX.exists(),'Preserve prior environment; inspect it before resuming'
    (TASK/'requirements-core.txt').write_text('\n'.join(CORE)+'\n')
    env=dict(os.environ,CONDA_PKGS_DIRS=str(TASK/'conda-pkgs'),PIP_CACHE_DIR=str(TASK/'pip-cache'),
             CUDA_VISIBLE_DEVICES='',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1')
    try:
        run(['/root/miniconda3/bin/conda','create','--prefix',str(PREFIX),'--override-channels',
             '-c','https://repo.anaconda.com/pkgs/main','python=3.10.19','pip','-y'],
            'create_python',env,1800)
        run([str(PREFIX/'bin/python'),'-m','pip','install','--index-url','https://pypi.org/simple',
             '--timeout','60','--retries','3','-r',str(TASK/'requirements-core.txt')],
            'install_core',env,3600)
        run([str(PREFIX/'bin/python'),'-m','pip','check'],'pip_check',env,120)
        with (TASK/'pip_freeze.txt').open('x') as f:
            subprocess.run([str(PREFIX/'bin/python'),'-m','pip','freeze'],stdout=f,env=env,check=True)
        state('installed')
    except Exception as e:
        state('failed',error=repr(e))
        raise
