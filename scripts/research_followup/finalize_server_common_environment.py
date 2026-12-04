"""Pin shared transitive packages after the isolated core installation completes."""
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import subprocess
import time

TASK=Path('/root/autodl-tmp/consdag-environment-alignment-20261129-v1')
PY=Path('/root/autodl-tmp/consdag-envs/py310-torch251-cu124-v1/bin/python')

def state(phase,**extra):
    value=dict(phase=phase,utc=datetime.now(timezone.utc).isoformat(),pid=os.getpid(),**extra)
    (TASK/'shared_state.json').write_text(json.dumps(value,indent=2))
    print(json.dumps(value),flush=True)

if __name__=='__main__':
    assert not (TASK/'shared_state.json').exists()
    state('waiting_for_core')
    env=dict(os.environ,PIP_CACHE_DIR=str(TASK/'pip-cache'),CUDA_VISIBLE_DEVICES='',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1')
    try:
        deadline=time.monotonic()+3600
        while time.monotonic()<deadline:
            current=json.loads((TASK/'state.json').read_text())
            if current['phase']=='installed':break
            if current['phase']=='failed':raise RuntimeError('Core install failed: '+current.get('error',''))
            time.sleep(5)
        else:raise TimeoutError('Core setup not complete after one hour')
        state('install_shared')
        with (TASK/'install_shared.log').open('x') as log:
            subprocess.run([str(PY),'-m','pip','install','--index-url','https://pypi.org/simple',
                '--timeout','60','--retries','3','--report',str(TASK/'shared_install_report.json'),
                '-r',str(TASK/'requirements-shared.txt')],env=env,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=1800)
        for label,cmd in [('pip_check_final',[str(PY),'-m','pip','check']),
                          ('pip_freeze_final',[str(PY),'-m','pip','freeze']),
                          ('environment_after',[str(PY),str(TASK/'environment_parity_probe.py'),str(TASK/'environment_after.json')])]:
            with (TASK/(label+'.log')).open('x') as log:
                subprocess.run(cmd,env=env,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=180)
        state('verified_core_and_shared')
    except Exception as error:
        state('failed',error=repr(error));raise
