"""Run S9 data checks first. Training requires a separate explicit review digest."""

import argparse
from getpass import getpass
from hashlib import sha256
from pathlib import Path
import rtmed_link as link
import cm_screen_s9 as run
from s8_link import package
from cm_data_first import check, read, digest

L = run.LOG.as_posix()
D = "logs/rtx5090_v1/cm_data_first_v1"
LOCAL = link.INBOX / "s9"
PROBE = "runs/rtx5090_v1/probe/" + run.TAG
SCRATCH = "/root/cm_s9_probe_" + run.MANIFEST[:12]
ENV = """set -eu
umask 077
export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false OMP_NUM_THREADS=1
export PATH=/root/autodl-tmp/venv/bin:$PATH
export VLLM_WORKER_MULTIPROC_METHOD=spawn VLLM_NO_USAGE_STATS=1
export PYTHONPATH="$PWD:$PWD/cmd-dpo:$PWD/cc-opd:$PWD/cipt"
"""
SAFE = (
    ENV
    + f"""
test -e logs/rtx5090_v1/cipt_after_s7/STOP
test -e logs/rtx5090_v1/s7_data_audit_v1/STOP
test {D}/hold -ef logs/rtx5090_v1/rtmed_s8_1600/STOP
for p in {L}/STOP {D}/STOP {D}/wording_bf16/STOP {run.DATA.as_posix()}/PAUSE logs/rtx5090_v1/launch/{{STOP_AFTER_PHASE,dual.cancel}};do
 if test -e "$p";then echo "Paused $p" >&2;exit 92;fi
done
test "$(df -B1 --output=avail .|tail -1)" -gt 11500000000
test "$(df -B1 --output=avail /root|tail -1)" -gt 4000000000
nvidia-smi --query-gpu=name --format=csv,noheader | grep -q 5090
"""
)


def deploy(cmd, sftp):
    payload = package(
        run, "s9", ("scripts/s7_dataset_screen.py", "scripts/cm_screen_s9.py")
    )
    cmd(
        SAFE
        + f"""
for p in {PROBE} {run.DATA.as_posix()} {SCRATCH} runs/rtx5090_v1/main/{run.TAG} {L}; do
 test ! -e "$p" && test ! -L "$p" || exit 92
done
mkdir {L}"""
    )
    link.put(sftp, link.BASE + "/" + L + "/release.tar.gz", payload)
    cmd(
        SAFE
        + f"""
echo "{sha256(payload).hexdigest()}  {L}/release.tar.gz" | sha256sum -c -
tar xzfk {L}/release.tar.gz
sha256sum --quiet -c {L}/s9.sha256
nohup bash -c 'set -eu
trap "echo \\$? > {L}/screen.rc" EXIT
exec 9>>runs/rtx5090_v1/gpu.lock
flock -w 600 9
test "$(cat {D}/worker.rc)" = 0
test ! -e {L}/STOP
/root/autodl-tmp/envs/vllm/bin/python -u {L}/cm_screen_s9.py' >{L}/screen.log 2>&1 </dev/null &
echo "$!" >{L}/screen.pid
sleep 1"""
    )


def main(args):
    with link.connection(args, getpass("SSH password: ")) as (client, sftp):

        def cmd(text):
            return (
                link.command(client, "cd " + link.BASE + " || exit 97\n" + text)
                .decode()
                .strip()
            )

        if args.screen:
            deploy(cmd, sftp)
        if args.review or args.launch:
            from cm_s9_gate import review

            review(cmd, sftp, args.launch)
        print(
            cmd(
                f"""set -eu
date -Is
sha256sum --quiet -c {L}/s9.sha256
df -h . /root
nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv
for f in {L}/{{screen.pid,screen.rc,run.pid,check.rc,run.rc,STOP}};do if test -e "$f";then echo "$f $(cat "$f")";fi;done
for f in {L}/screen.log {L}/run.log;do if test -f "$f";then tail -c 470 "$f";echo;fi;done
for dir in {PROBE} runs/rtx5090_v1/main/{run.TAG};do if test -d "$dir";then echo "$dir";find -H "$dir" -name "*.done" | wc -l;fi;done
find {L} -name "cmdpo*.log" -printf "%T@ %p\\n"|sort -n|tail -1|cut -d " " -f2-|while read f;do echo "$f";tail -c 440 "$f";echo;done"""
            )
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for key in ("host", "instance", "known-hosts"):
        p.add_argument("--" + key, required=True)
    p.add_argument("--port", required=True, type=int)
    m = p.add_mutually_exclusive_group()
    m.add_argument("--screen", action="store_true")
    m.add_argument("--review", action="store_true")
    m.add_argument("--launch", metavar="DECISION_SHA256")
    main(p.parse_args())
