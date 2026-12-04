"""Read server environment; writes only local audit output."""
import json
from pathlib import Path
from manage_structure_supplement import connect,command,PYTHON,ROOT

if __name__=='__main__':
    script=(Path(__file__).with_name('environment_parity_probe.py')).read_text()
    with connect() as client:
        value=json.loads(command(client,['env','CUDA_VISIBLE_DEVICES=','OMP_NUM_THREADS=1',PYTHON,'-c',script]))
        value['available_runtime_paths']=command(client,['bash','-lc','ls -d /root/miniconda3/envs/* /root/miniconda3/pkgs/python-* /root/.cache/pip 2>/dev/null; df -h /root']).strip()
    out=ROOT/'outputs/environment_alignment_20261129_v1';out.mkdir(exist_ok=True)
    (out/'server_before.json').write_text(json.dumps(value,indent=2))
    print(json.dumps(value,indent=2))
