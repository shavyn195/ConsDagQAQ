"""Deploy once or mirror only the independent post-S7 diagnostic, never the main experiment."""
import argparse
from getpass import getpass
from hashlib import sha256
from pathlib import Path

import rtmed_link as link
import s7_followup as run

HERE=Path(__file__).resolve().parent
REMOTE=run.OUT.as_posix()
LOCAL=link.INBOX/"s7/diagnostic_v1"
VENV="/root/autodl-tmp/envs/vllm/bin"
SCRIPT="s7_followup.py"


def sync(client,sftp,launch=False):
    groups=run.export(LOCAL)
    source=(HERE/SCRIPT).read_bytes().replace(b"\r\n",b"\n")
    signature=sha256(source).hexdigest()
    def cmd(command):
        return link.command(client,"cd "+link.BASE+" && "+command).decode().strip()
    def local_hash(name):
        return cmd(f"sha256sum -- {REMOTE}/{name}").split()[0]
    if launch:
        # mkdir is the one-shot deployment reservation. Never replace running code.
        cmd(f"mkdir {REMOTE}")
        link.put(sftp,link.BASE+"/"+REMOTE+"/"+SCRIPT,source)
    run.check(local_hash(SCRIPT)==signature,"Remote script mismatch")
    if launch:
        # CPU preflight also checks both existing stages against the signed markers.
        cmd(f"CUDA_VISIBLE_DEVICES=-1 OMP_NUM_THREADS=1 {VENV}/python {REMOTE}/{SCRIPT} --export {REMOTE}")
        test=('import s7_followup as f; from vllm import LLM,SamplingParams; '
              'from vllm.lora.request import LoRARequest; from cmdpo.evaluate import score_outputs; '
              'f.adapter("seed0/sft"); f.adapter("seed0/cm_dpo"); '
              'assert not f.paused(); assert f.primary_ready() is False')
        cmd(f"CUDA_VISIBLE_DEVICES=-1 OMP_NUM_THREADS=1 PYTHONPATH={REMOTE} {VENV}/python -c '{test}'")
    for name in ("design.json","eval_calendar.jsonl"):
        run.check(local_hash(name)==run.digest(LOCAL/name),"Remote diagnostic design changed")
    if launch:
        cmd(f"""set -eu
export PATH={VENV}:$PATH
export HF_HUB_OFFLINE=1 OMP_NUM_THREADS=2
nohup bash -c '{VENV}/python -u {REMOTE}/{SCRIPT} --after-primary; rc=$?; echo "$rc" > {REMOTE}/worker.rc; exit "$rc"' </dev/null >{REMOTE}/worker.log 2>&1 &
echo $! > {REMOTE}/worker.pid
""")
    print(cmd(f"""cd {REMOTE} && if test -f worker.rc; then echo rc=$(cat worker.rc);
        elif test -f worker.pid && kill -0 "$(cat worker.pid)" 2>/dev/null; then echo running;
        else echo missing;fi; tail -c 380 worker.log"""),flush=True)
    completed=[]
    for job in run.JOBS:
        file=job+".json"
        if cmd(f"if test -f {REMOTE}/{file};then echo yes;fi")!="yes":
            continue
        path=LOCAL/file
        if not path.exists():
            path.parent.mkdir(parents=True,exist_ok=True)
            temp=path.with_suffix(".partial")
            sftp.get(link.BASE+"/"+REMOTE+"/"+file,str(temp))
            run.check(run.digest(temp)==local_hash(file),"Download changed")
            temp.replace(path)
        run.check(run.digest(path)==local_hash(file),"Changed file")
        d=run.read(path)
        identity=d["identity"]
        run.check(identity["job"]==job and identity["code"]==signature and
                  identity["design"]==run.digest(LOCAL/"design.json"),"Wrong identity")
        if job!="base":
            for name in ("adapter_config.json","adapter_model.safetensors"):
                expected=cmd(f"sha256sum -- {run.MAIN.as_posix()}/{job}/adapter/{name}").split()[0]
                run.check(identity["adapter"][name]==expected,"Wrong weights")
        run.check(run.score(groups,d["outputs"])==d["metrics"],"Scores changed")
        print(job,{k:(v["pr"],v["dr"],v["robust_pr"]) for k,v in d["metrics"].items()})
        completed.append(job)
    print("verified diagnostic jobs",len(completed),"/",len(run.JOBS))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ("host","instance","known-hosts"):
        parser.add_argument("--"+key,required=True)
    parser.add_argument("--port",type=int,required=True)
    parser.add_argument("--launch",action="store_true")
    args=parser.parse_args()
    with link.connection(args,getpass("SSH password: ")) as (client,sftp):
        sync(client,sftp,args.launch)
