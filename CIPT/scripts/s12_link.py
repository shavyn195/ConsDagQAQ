"""One-shot CM S12 review followed by a separately authorized training job."""

import argparse
from getpass import getpass
from hashlib import sha256
import io
import tarfile
from pathlib import Path
from dual_readout import digest, read
import s11_link as prev
from s12_repair import OUT, REPORT, PARENT, MANIFEST, check
from s9_link import ENV
from s11_link import link, canonical

PIN = "d64d832519253b1c248929cda32cf6048c12f1eba20ce9d12f910c4fff527004"
TAG = OUT.name
L = "logs/rtx5090_v1/" + TAG
D = L + "/review"
OLD = prev.D + "/" + PARENT.as_posix()
DATA = OUT.as_posix()
HOLD = (
    ENV
    + prev.HOLD
    + f"""
test ! -e {D}/STOP
test ! -e {L}/STOP
test ! -e {DATA}/PAUSE
test ! -e {OLD}/PAUSE
echo "{MANIFEST}  {OLD}/manifest.json"|sha256sum --quiet -c -
nvidia-smi --query-gpu=name --format=csv,noheader|grep -q 5090
"""
)
IDLE = """flock -n runs/rtx5090_v1/gpu.lock true
test -z "$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)"
"""


def sources():
    files = prev.sources()
    for key in ("scripts/s12_repair.py", "scripts/s11_inventory.py"):
        files[key] = Path(key).read_bytes().replace(b"\r\n", b"\n")
    files["inventory.py"] = (
        f"""from pathlib import Path
import s11_inventory as inv
if __name__=='__main__':
    inv.ROOT=Path('{DATA}')
    inv.PIN='{PIN}'
    inv.run()
""".encode()
    )
    return files


def checks():
    check(digest(OUT / "manifest.json") == PIN, "local manifest")
    files = [
        OUT / k for k in ("manifest.json", "pairs.jsonl", "sft.jsonl", "eval.jsonl")
    ] + [REPORT / k for k in ("changes.json", "matched.json")]
    return link.hashes({k.as_posix(): k.read_bytes() for k in files})


def deploy(cmd, sftp):
    files = sources()
    files["src.sha256"] = link.hashes(files)
    files["data.sha256"] = checks()
    files["verify.sh"] = (
        f"""#!/bin/bash
{HOLD}
exec 9>>runs/rtx5090_v1/gpu.lock
flock -n 9
cd {D}
trap 'echo "$?" > review.rc' EXIT
export PYTHONPATH="$PWD/scripts:$PWD/cmd-dpo/scripts:{link.BASE}:{link.BASE}/cmd-dpo"
sha256sum --quiet -c src.sha256
CUDA_VISIBLE_DEVICES=-1 python -u scripts/release_s8.py --s12
sha256sum --quiet -c data.sha256
test ! -e STOP
test ! -e ../STOP
/root/autodl-tmp/envs/vllm/bin/python -u inventory.py
date -Is
""".encode()
    )
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for k, b in files.items():
            f = tarfile.TarInfo(k)
            f.size = len(b)
            f.mode = 0o600
            tar.addfile(f, io.BytesIO(b))
    data = buf.getvalue()
    cmd(
        HOLD
        + IDLE
        + f"""
test ! -e {L}
test ! -e {DATA}
test "$(df -B1 --output=avail .|tail -1)" -gt 8000000000
mkdir -m 700 {L}
mkdir -m 700 {D}"""
    )
    link.put(sftp, f"{link.BASE}/{D}/bundle.tar.gz", data)
    cmd(
        HOLD
        + IDLE
        + f"""
echo "{sha256(data).hexdigest()}  {D}/bundle.tar.gz"|sha256sum --quiet -c -
tar xzfk {D}/bundle.tar.gz -C {D}
mkdir -p {D}/data/processed/rtx5090_v1
ln -sT "$PWD/{OLD}" {D}/{PARENT.as_posix()}
ln -sT "$PWD/models" {D}/models
bash -n {D}/verify.sh
nohup bash {D}/verify.sh >{D}/review.log 2>&1 </dev/null &
echo "$!" > {D}/review.pid
sleep 1"""
    )


def collect(cmd, sftp):
    listing = cmd(
        HOLD
        + f"""
cd {D}
test "$(cat review.rc)" = 0
echo "{sha256(link.hashes(sources())).hexdigest()}  src.sha256"|sha256sum --quiet -c -
echo "{sha256(checks()).hexdigest()}  data.sha256"|sha256sum --quiet -c -
sha256sum --quiet -c src.sha256
sha256sum --quiet -c data.sha256
sha256sum {REPORT.as_posix()}/evidence.json inventory.json"""
    )
    for line, n in zip(
        listing.splitlines(), ("server.json", "inventory.json"), strict=True
    ):
        h, src = line.split()
        dest = REPORT / n
        if not dest.exists():
            with sftp.open(f"{link.BASE}/{D}/{src}", "rb") as f:
                data = f.read()
            check(sha256(data).hexdigest() == h, "wrong file")
            with dest.open("xb") as f:
                f.write(data)
        check(digest(dest) == h, "mismatch " + n)
    a, b = [read(REPORT / n) for n in ("evidence.json", "server.json")]
    for obj in (a, b):
        obj["audit"] = canonical(obj["audit"])
    check(a == b and a["manifest"] == PIN, "remote audit mismatch")
    print("S12 data match", PIN)


def status(cmd):
    print(
        cmd(
            ENV
            + f"""
date -Is
for name in review/review run check;do if test -e {L}/$name.rc;then echo $name $(cat {L}/$name.rc);fi;done
if test -f {L}/run.log;then
tail -c 550 {L}/run.log
find {L} -name "cmdpo*.log" -printf "%T@ %p\n"|sort -n|tail -1|cut -d " " -f2-|while read f;do echo "$f";tail -c 450 "$f";echo;done
else tail -c 370 {D}/review.log;fi
nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv"""
        )
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for key in ("host", "instance", "known-hosts"):
        p.add_argument("--" + key, required=True)
    p.add_argument("--port", required=True, type=int)
    p.add_argument("action", choices=["deploy", "collect", "status", "launch"])
    p.add_argument("--decision")
    args = p.parse_args()
    with link.connection(args, getpass("SSH password: ")) as (client, sftp):

        def cmd(script):
            return (
                link.command(client, "cd " + link.BASE + " || exit 97\n" + script)
                .decode()
                .strip()
            )

        if args.action == "deploy":
            deploy(cmd, sftp)
        if args.action in ("collect", "launch"):
            collect(cmd, sftp)
        if args.action == "launch":
            from s12_gate import launch

            launch(cmd, sftp, args.decision)
        status(cmd)
