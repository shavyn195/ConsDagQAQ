"""One-shot pinned S8 deployment or read-only status. Keep historical jobs intact."""

import argparse
from getpass import getpass
from hashlib import sha256
import io
import json
from pathlib import Path
import tarfile

import rtmed_link as link
import train_s8_5090 as run

D = run.LOG.as_posix()
DATA = run.DATA.as_posix()
PROBE = "runs/rtx5090_v1/probe/" + run.TAG
SCRATCH = "/root/cm_s8_probe_" + run.MANIFEST[:12]


def package(run=run, version="s8", extra=()):
    D, DATA = run.LOG.as_posix(), run.DATA.as_posix()
    items = {}
    for name in (
        "scripts/train_s7_5090.py",
        "scripts/train_s8_5090.py",
        "cmd-dpo/scripts/audit_data.py",
        "cmd-dpo/scripts/s8_queries.py",
        *extra,
    ):
        p = Path(name)
        items[D + "/" + p.name] = p.read_bytes().replace(b"\r\n", b"\n")
    evidence = link.INBOX / version / "evidence.json"
    run.require(
        run.digest(evidence) == run.EVIDENCE
        and run.digest(run.DATA / "manifest.json") == run.MANIFEST,
        "Not accepted",
    )
    items[D + "/evidence.json"] = evidence.read_bytes()
    for name, h in {
        **json.loads((run.DATA / "manifest.json").read_bytes())["sha256"],
        "manifest.json": run.MANIFEST,
    }.items():
        data = (run.DATA / name).read_bytes()
        run.require(sha256(data).hexdigest() == h, "Input changed")
        items[DATA + "/" + name] = data
    items[D + "/" + version + ".sha256"] = link.hashes(items)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=4) as tar:
        for name, body in items.items():
            f = tarfile.TarInfo(name)
            f.size = len(body)
            f.mode = 0o600
            tar.addfile(f, io.BytesIO(body))
    return buf.getvalue()


def sync(c, sftp, launch):
    def cmd(script):
        return (
            link.command(c, "cd " + link.BASE + " || exit 97\n" + script)
            .decode()
            .strip()
        )

    if launch:
        payload = package()
        cmd(
            f"""set -eu
umask 077
test -f logs/rtx5090_v1/cipt_after_s7/STOP
test -f logs/rtx5090_v1/s7_data_audit_v1/STOP
test "$(cat logs/rtx5090_v1/rtmed_s7_1600/run.rc)" = 0
test ! -e logs/rtx5090_v1/launch/STOP_AFTER_PHASE
test ! -e logs/rtx5090_v1/launch/dual.cancel
flock -n runs/rtx5090_v1/gpu.lock true
test -z "$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)"
test "$(df -B1 --output=avail .|tail -1)" -gt 12500000000
test "$(df -B1 --output=avail /root|tail -1)" -gt 4000000000
for p in {PROBE} {DATA} {SCRATCH} runs/rtx5090_v1/main/{run.TAG}; do
 test ! -e "$p" && test ! -L "$p" || exit 92
done
mkdir {D}"""
        )
        link.put(sftp, link.BASE + "/" + D + "/release.tar.gz", payload)
        print(
            cmd(
                f"""set -eu
umask 077
echo "{sha256(payload).hexdigest()}  {D}/release.tar.gz" | sha256sum -c -
tar xzfk {D}/release.tar.gz
sha256sum --quiet -c {D}/s8.sha256
mkdir {SCRATCH}
ln -sT {SCRATCH} {PROBE}
export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false OMP_NUM_THREADS=1
export PATH=/root/autodl-tmp/venv/bin:$PATH
export VLLM_WORKER_MULTIPROC_METHOD=spawn VLLM_NO_USAGE_STATS=1
export PYTHONPATH="$PWD:$PWD/cmd-dpo:$PWD/cc-opd:$PWD/cipt"
nohup bash -c 'python -u {D}/train_s8_5090.py --manifest-sha256 {run.MANIFEST}; rc=$?; echo "$rc" > {D}/run.rc; exit "$rc"' </dev/null >{D}/run.log 2>&1 &
echo "$!" >{D}/run.pid
sleep 3"""
            )
        )
    print(
        cmd(
            f"""set -eu
date -Is
sha256sum --quiet -c {D}/s8.sha256
df -h . /root
nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv
for f in {D}/{{run.pid,check.rc,run.rc,STOP}};do if test -e "$f";then echo "$f $(cat "$f")";fi;done
tail -c 650 {D}/run.log
echo
for dir in {PROBE} runs/rtx5090_v1/main/{run.TAG};do if test -d "$dir";then echo "$dir";find -H "$dir" -name "*.done" | wc -l;fi;done
find {D} -name "cmdpo*.log" -printf "%T@ %p\\n"|sort -n|tail -1|cut -d " " -f2-|while read f;do echo "$f";tail -c 520 "$f";echo;done"""
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("host", "instance", "known-hosts"):
        parser.add_argument("--" + key, required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--launch", action="store_true")
    args = parser.parse_args()
    with link.connection(args, getpass("SSH password: ")) as (client, sftp):
        sync(client, sftp, args.launch)
