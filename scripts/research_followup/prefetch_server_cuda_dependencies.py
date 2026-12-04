"""Prefetch the remaining exact torch dependencies into the installer's HTTP cache."""
import concurrent.futures
from datetime import datetime,timezone
from email.parser import Parser
import json
import os
from pathlib import Path
import subprocess
import zipfile

TASK=Path('/root/autodl-tmp/consdag-environment-alignment-20261129-v1')
PY='/root/autodl-tmp/consdag-envs/py310-torch251-cu124-v1/bin/python'

if __name__=='__main__':
    target=TASK/'prefetch';target.mkdir(exist_ok=False)
    wheel=next((TASK/'pip-temp-mirror').glob('pip-unpack-*/torch-2.5.1-cp310-cp310-manylinux1_x86_64.whl'))
    with zipfile.ZipFile(wheel) as z:
        metadata=Parser().parsestr(z.read('torch-2.5.1.dist-info/METADATA').decode())
    done_prefixes=['nvidia-cuda-nvrtc','nvidia-cuda-runtime','nvidia-cuda-cupti','nvidia-cudnn','nvidia-cublas']
    specs=[]
    for line in metadata.get_all('Requires-Dist'):
        spec=line.split(';')[0].strip().replace(' (','').replace(')','').replace(' ','')
        if spec.startswith(('nvidia-','triton')) and not any(spec.startswith(x) for x in done_prefixes):specs.append(spec)
    (target/'specifications.json').write_text(json.dumps(specs,indent=2))
    env=dict(os.environ,PIP_CACHE_DIR=str(TASK/'pip-cache'),CUDA_VISIBLE_DEVICES='',
        TMPDIR=str(target),OMP_NUM_THREADS='1',MKL_NUM_THREADS='1')
    def get(spec):
        started=datetime.now(timezone.utc).isoformat()
        log_path=target/(spec.split('==')[0]+'.log')
        with log_path.open('x') as log:
            result=subprocess.run([PY,'-m','pip','download','--no-deps','--dest',str(target),
                '--index-url','https://mirrors.aliyun.com/pypi/simple','--timeout','60','--retries','2',spec],
                env=env,stdout=log,stderr=subprocess.STDOUT,timeout=1200)
        record=dict(spec=spec,exit=result.returncode,started=started,completed=datetime.now(timezone.utc).isoformat())
        print(json.dumps(record),flush=True)
        return record
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:records=list(ex.map(get,specs))
    (target/'completion.json').write_text(json.dumps(records,indent=2))
