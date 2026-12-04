"""Resume the isolated common runtime using verified same-version mirror wheels."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import signal
import subprocess
import time

TASK=Path('/root/autodl-tmp/consdag-environment-alignment-20261129-v1')
PREFIX=Path('/root/autodl-tmp/consdag-envs/py310-torch251-cu124-v1')
PY=PREFIX/'bin/python'


def state(phase, **extra):
    value=dict(phase=phase,utc=datetime.now(timezone.utc).isoformat(),pid=os.getpid(),**extra)
    (TASK/'resume_state.json').write_text(json.dumps(value,indent=2))
    print(json.dumps(value),flush=True)


if __name__=='__main__':
    assert not (TASK/'resume_state.json').exists(), 'Do not duplicate recovery'
    state('checking_previous_install')
    try:
        previous={n:json.loads((TASK/n).read_text()) for n in ['state.json','shared_state.json']}
        assert previous['state.json']['phase']=='install_core',previous
        assert previous['shared_state.json']['phase']=='waiting_for_core',previous
        (TASK/'pre_mirror_resume_states.json').write_text(json.dumps(previous,indent=2))
        setup_pid=previous['state.json']['pid'];shared_pid=previous['shared_state.json']['pid']
        matches={setup_pid:'setup_server_common_environment.py',shared_pid:'finalize_server_common_environment.py'}
        children=[]
        for path in Path('/proc').iterdir():
            if not path.name.isdigit():continue
            try:
                fields=(path/'stat').read_text().split()
                if int(fields[3])==setup_pid:
                    cmd=(path/'cmdline').read_text().replace('\0',' ')
                    if str(PY)+' -m pip install ' in cmd:children.append(int(path.name))
            except (FileNotFoundError,PermissionError,ProcessLookupError):pass
        assert len(children)==1,children
        matches[children[0]]=str(PY)+' -m pip install '
        process_evidence={}
        for pid,needle in matches.items():
            cmd=(Path('/proc')/str(pid)/'cmdline').read_text().replace('\0',' ')
            assert needle in cmd,(pid,cmd)
            process_evidence[str(pid)]=cmd
        (TASK/'stopped_setup_processes.json').write_text(json.dumps(process_evidence,indent=2))
        # Only the three inspected setup processes; no training process is touched.
        for pid in [shared_pid,setup_pid,children[0]]:os.kill(pid,signal.SIGTERM)
        time.sleep(2)
        for pid in matches:
            p=Path('/proc')/str(pid)/'stat'
            assert not p.exists() or p.read_text().split()[2]=='Z',pid
        temp=TASK/'pip-temp-mirror';temp.mkdir()
        env=dict(os.environ,PIP_CACHE_DIR=str(TASK/'pip-cache'),TMPDIR=str(temp),
                 CUDA_VISIBLE_DEVICES='',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1')
        state('install_shared_mirror',index='https://mirrors.aliyun.com/pypi/simple')
        with (TASK/'install_mirror.log').open('x') as log:
            subprocess.run([str(PY),'-m','pip','install','--index-url','https://mirrors.aliyun.com/pypi/simple',
                '--timeout','60','--retries','3','--report',str(TASK/'mirror_install_report.json'),
                '-r',str(TASK/'requirements-shared.txt')],env=env,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=2400)
        for label,args in [('pip_check_final',[str(PY),'-m','pip','check']),
                           ('pip_freeze_final',[str(PY),'-m','pip','freeze']),
                           ('environment_after',[str(PY),str(TASK/'environment_parity_probe.py'),str(TASK/'environment_after.json')])]:
            state(label)
            with (TASK/(label+'.log')).open('x') as log:
                subprocess.run(args,env=env,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=180)
        final=dict(phase='verified_core_and_shared',utc=datetime.now(timezone.utc).isoformat(),pid=os.getpid(),recovered=True)
        (TASK/'shared_state.json').write_text(json.dumps(final,indent=2))
        state('verified_core_and_shared')
    except Exception as e:
        state('failed',error=repr(e));raise
