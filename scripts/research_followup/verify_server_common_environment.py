"""Inspect and validate the isolated shared runtime without touching GPU jobs."""
import argparse
import json
from pathlib import Path

from manage_structure_supplement import connect, command, PYTHON, ROOT

REMOTE = '/root/autodl-tmp/consdag-environment-alignment-20261129-v1'
NEW_PY = '/root/autodl-tmp/consdag-envs/py310-torch251-cu124-v1/bin/python'
LOCAL = ROOT / 'outputs/environment_alignment_20261129_v1'


def inspect(client):
    code = '''import json,subprocess,time,shutil
from pathlib import Path
p=Path(REMOTE)
r={'utc_epoch':time.time()}
r['uv_path']=shutil.which('uv')
for name in ['state.json','shared_state.json','resume_state.json']:
 r[name]=json.loads((p/name).read_text()) if (p/name).exists() else None
r['processes']=subprocess.run(['ps','-eo','pid,ppid,etime,%cpu,%mem,args'],capture_output=True,text=True).stdout
r['processes']='\n'.join(x for x in r['processes'].splitlines() if ' -c ' not in x and any(s in x for s in ['setup_server_common','finalize_server_common','resume_server_common','pip install']))
r['downloads']=[dict(path=str(x),size=x.stat().st_size,mtime=x.stat().st_mtime) for base in [Path('/tmp'),p/'pip-temp-mirror'] for x in base.glob('pip-unpack-*/*.whl') if x.is_file()]
r['disk']=subprocess.run(['df','-h','/root/autodl-tmp','/tmp'],capture_output=True,text=True).stdout
r['gpu']=subprocess.run(['nvidia-smi','--query-gpu=timestamp,utilization.gpu,memory.used,memory.total','--format=csv,noheader'],capture_output=True,text=True).stdout
for name in ['install_core.log','install_shared.log','install_mirror.log','prefetch.log','pip_check_final.log','environment_after.log']:
 r[name]=(p/name).read_text(errors='replace')[-1500:] if (p/name).exists() else None
print(json.dumps(r))
'''.replace('p=Path(REMOTE)', 'p=Path(' + repr(REMOTE) + ')').replace("'\n'.join", "'\\n'.join")
    value = json.loads(command(client, [PYTHON, '-c', code]))
    LOCAL.mkdir(exist_ok=True)
    (LOCAL / 'server_inspection.json').write_text(json.dumps(value, indent=2), encoding='utf8')
    print(json.dumps(value, indent=2))


def parity(client):
    status = json.loads(command(client, [PYTHON, '-c', 'import json;from pathlib import Path;print((Path(' + repr(REMOTE) + ')/"shared_state.json").read_text())']))
    assert status['phase'] == 'verified_core_and_shared', status
    source_names = ['test_common_runtime_parity.py', 'compiler_policy_loader.py', 'planner_grpo_core.py']
    with client.open_sftp() as sftp:
        for name in source_names:
            sftp.put(str(Path(__file__).with_name(name)), REMOTE + '/' + name)
        sftp.put(str(ROOT / 'configs/common_runtime_20261129.json'), REMOTE + '/common_runtime.json')
        sftp.put(str(Path(__file__).with_name('require_common_runtime.py')), REMOTE + '/require_common_runtime.py')
    validation = command(client, ['env', 'CUDA_VISIBLE_DEVICES=', 'OMP_NUM_THREADS=1', NEW_PY, '-c',
        'import sys,json;sys.path.insert(0,'+repr(REMOTE)+');from require_common_runtime import verify_runtime;print(json.dumps(verify_runtime('+repr(REMOTE+'/common_runtime.json')+')))'])
    (LOCAL / 'server_runtime_validation.json').write_text(validation, encoding='utf8')
    requirements=(LOCAL/'requirements-shared.txt').read_text().splitlines()
    common_versions=command(client,['env','CUDA_VISIBLE_DEVICES=',NEW_PY,'-c',
        'import importlib.metadata as md,json;rs='+repr(requirements)+';print(json.dumps({s.split("==")[0]:md.version(s.split("==")[0]) for s in rs if s}))'])
    shared=json.loads(common_versions)
    for spec in requirements:
        name,version=spec.split('==')
        actual=shared[name].split('+')[0] if name=='torch' else shared[name]
        assert actual==version,(name,actual,version)
    (LOCAL/'server_shared_packages.json').write_text(json.dumps(shared,indent=2),encoding='utf8')
    output = command(client, ['env', 'CUDA_VISIBLE_DEVICES=', 'OMP_NUM_THREADS=1', 'MKL_NUM_THREADS=1', NEW_PY,
        REMOTE+'/test_common_runtime_parity.py', '--output', REMOTE+'/parity_server_cpu_v1.json'])
    value=json.loads(output)
    (LOCAL / 'parity_server_cpu_v1.json').write_text(json.dumps(value,indent=2),encoding='utf8')
    local=json.loads((LOCAL/'parity_local_cpu_v1.json').read_text())
    assert value['status']==local['status']=='PASS'
    assert value['source_sha256']==local['source_sha256']
    with client.open_sftp() as sftp:
        for name in ['environment_after.json','pip_freeze_final.log','pip_check_final.log','shared_state.json']:
            sftp.get(REMOTE+'/'+name,str(LOCAL/('server_'+name)))
    state_code='\n'.join(['import json','from pathlib import Path','from datetime import datetime,timezone',
        'p=Path('+repr(REMOTE)+')',
        'assert json.loads((p/"resume_state.json").read_text())["phase"]=="verified_core_and_shared"',
        'assert json.loads((p/"parity_server_cpu_v1.json").read_text())["status"]=="PASS"',
        'assert (p/"pre_mirror_resume_states.json").exists()',
        'value=dict(phase="installed",utc=datetime.now(timezone.utc).isoformat(),recovered=True,cpu_parity="PASS",old_state_archive="pre_mirror_resume_states.json")',
        '(p/"state.json").write_text(json.dumps(value,indent=2))',
        'print(json.dumps(value))'])
    state=json.loads(command(client,[PYTHON,'-c',state_code]))
    (LOCAL/'server_final_state.json').write_text(json.dumps(state,indent=2),encoding='utf8')
    print(json.dumps(dict(status='PASS',source_sha256_match=True,server=value['result']),indent=2))


def mirror_probe(client):
    code = '''import json,time,urllib.request,urllib.parse,concurrent.futures
urls=['https://pypi.tuna.tsinghua.edu.cn/simple/torch/','https://mirrors.aliyun.com/pypi/simple/torch/']
def probe(url):
 t=time.monotonic()
 try:
  with urllib.request.urlopen(url,timeout=20) as response: body=response.read().decode()
  import re
  links=re.findall(r'href="([^"]+)"',body)
  links=[x for x in links if 'torch-2.5.1-cp310-cp310-manylinux1_x86_64.whl' in x and '.metadata' not in x]
  if not links: return dict(url=url,error='wheel_not_listed',elapsed=time.monotonic()-t)
  link=urllib.parse.urljoin(url,links[0])
  request=urllib.request.Request(link.split('#')[0],headers={'Range':'bytes=0-1048575'})
  t2=time.monotonic()
  with urllib.request.urlopen(request,timeout=20) as response: sample=response.read(1048576)
  return dict(url=url,wheel_url=link,metadata_seconds=t2-t,download_seconds=time.monotonic()-t2,sample_bytes=len(sample))
 except Exception as e:return dict(url=url,error=repr(e),elapsed=time.monotonic()-t)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex: print(json.dumps(list(ex.map(probe,urls))))
'''
    value=json.loads(command(client,[PYTHON,'-c',code]))
    (LOCAL/'server_mirror_probe.json').write_text(json.dumps(value,indent=2),encoding='utf8')
    print(json.dumps(value,indent=2))


def resume(client):
    with client.open_sftp() as sftp:
        sftp.put(str(Path(__file__).with_name('resume_server_common_environment.py')),REMOTE+'/resume_server_common_environment.py')
    code='\n'.join(['import subprocess,json','from pathlib import Path','p=Path('+repr(REMOTE)+')',
        'assert not (p/"resume_launch.json").exists()',
        'f=(p/"resume_setup.log").open("x")',
        'child=subprocess.Popen(["/root/miniconda3/bin/python",str(p/"resume_server_common_environment.py")],stdout=f,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True)',
        '(p/"resume_launch.json").write_text(json.dumps(dict(pid=child.pid)))','print(json.dumps(dict(pid=child.pid)))'])
    value=json.loads(command(client,[PYTHON,'-c',code]))
    (LOCAL/'server_resume_launch.json').write_text(json.dumps(value,indent=2),encoding='utf8')
    print(json.dumps(value))


def prefetch(client):
    name='prefetch_server_cuda_dependencies.py'
    with client.open_sftp() as sftp:sftp.put(str(Path(__file__).with_name(name)),REMOTE+'/'+name)
    code='\n'.join(['import subprocess,json','from pathlib import Path','p=Path('+repr(REMOTE)+')',
        'assert not (p/"prefetch_launch.json").exists()',
        'f=(p/"prefetch.log").open("x")',
        'child=subprocess.Popen(["/root/miniconda3/bin/python",str(p/'+repr(name)+')],stdout=f,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True)',
        '(p/"prefetch_launch.json").write_text(json.dumps(dict(pid=child.pid)))','print(json.dumps(dict(pid=child.pid)))'])
    print(command(client,[PYTHON,'-c',code]))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('operation',choices=['inspect','parity','mirror_probe','resume','prefetch']);a=p.parse_args()
    with connect() as client:
        {'inspect':inspect,'parity':parity,'mirror_probe':mirror_probe,'resume':resume,'prefetch':prefetch}[a.operation](client)
