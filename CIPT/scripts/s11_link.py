"""Isolated S11 rebuild and request-only extraction on the verified 5090."""

import argparse
from getpass import getpass
from pathlib import Path
from hashlib import sha256
import io
import tarfile
import s10_data_link as prev
import s11_repair as repair
from s10_data_link import link, read, digest, canonical, check

D = "logs/rtx5090_v1/s11_review_v1"
LOCAL = repair.REPORT
ROOT = repair.OUT
PARENT = f"{prev.D}/{repair.PARENT.as_posix()}"
HOLD = (
    prev.HOLD
    + f"""
test ! -e {D}/STOP
test ! -e {PARENT}/PAUSE
echo "{repair.MANIFEST}  {PARENT}/manifest.json" | sha256sum --quiet -c -
"""
)
SRC = prev.SRC + [
    "scripts/s11_routes.py",
    "scripts/s11_repair.py",
    "scripts/s11_extract.py",
]


def sources():
    return {k: Path(k).read_bytes().replace(b"\r\n", b"\n") for k in SRC}


def launch(cmd, sftp):
    files = sources()
    files["source.sha256"] = link.hashes(files)
    files["review.sh"] = (
        f"""#!/bin/bash
{HOLD}
exec 9>>runs/rtx5090_v1/gpu.lock
flock -n 9
cd {D}
trap 'echo "$?" > review.rc' EXIT
export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false OMP_NUM_THREADS=1
export VLLM_WORKER_MULTIPROC_METHOD=spawn VLLM_NO_USAGE_STATS=1
export PYTHONPATH="$PWD/scripts:$PWD/cmd-dpo/scripts:{link.BASE}:{link.BASE}/cmd-dpo"
sha256sum --quiet -c source.sha256
date -Is
CUDA_VISIBLE_DEVICES=-1 /root/autodl-tmp/venv/bin/python -u scripts/release_s8.py --s11
test ! -e STOP
test -f {link.BASE}/{prev.L}/STOP
/root/autodl-tmp/envs/vllm/bin/python -u scripts/s11_extract.py
date -Is
""".encode()
    )
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for k, b in files.items():
            f = tarfile.TarInfo(k)
            f.mode = 0o600
            f.size = len(b)
            tar.addfile(f, io.BytesIO(b))
    payload = buf.getvalue()
    cmd(
        HOLD
        + f"""
test ! -e {D}
flock -n runs/rtx5090_v1/gpu.lock true
test -z "$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)"
nvidia-smi --query-gpu=name --format=csv,noheader | grep -q 5090
test "$(df -B1 --output=avail .|tail -1)" -gt 4000000000
mkdir -m 700 {D}"""
    )
    link.put(sftp, link.BASE + "/" + D + "/review.tar.gz", payload)
    cmd(
        HOLD
        + f"""
echo "{sha256(payload).hexdigest()}  {D}/review.tar.gz"|sha256sum --quiet -c -
tar xzfk {D}/review.tar.gz -C {D}
mkdir -p {D}/data/processed/rtx5090_v1
ln -sT "$PWD/{PARENT}" {D}/{repair.PARENT.as_posix()}
ln -sT "$PWD/models" {D}/models
bash -n {D}/review.sh
nohup bash {D}/review.sh >{D}/review.log 2>&1 </dev/null &
echo "$!" >{D}/review.pid
sleep 1"""
    )


def collect(cmd, sftp):
    paths = [
        ROOT / n for n in ("manifest.json", "pairs.jsonl", "sft.jsonl", "eval.jsonl")
    ] + [LOCAL / n for n in ("matched.json", "changes.json")]
    expected = link.hashes({p.as_posix(): p.read_bytes() for p in paths}).decode()
    listing = cmd(
        HOLD
        + f"""
cd {D}
test "$(cat review.rc)" = 0
echo "{sha256(link.hashes(sources())).hexdigest()}  source.sha256"|sha256sum --quiet -c -
sha256sum --quiet -c source.sha256
sha256sum --quiet -c - <<'DATA'
{expected.strip()}
DATA
sha256sum {LOCAL.as_posix()}/evidence.json extract.json"""
    )
    for line, n in zip(
        listing.splitlines(), ("server.json", "extract.json"), strict=True
    ):
        h, src = line.split()
        p = LOCAL / n
        if not p.exists():
            with sftp.open(link.BASE + "/" + D + "/" + src, "rb") as f:
                data = f.read()
            check(sha256(data).hexdigest() == h, "transfer")
            with p.open("xb") as f:
                f.write(data)
        check(digest(p) == h, "wrong file")
    a, b = [read(LOCAL / n) for n in ("evidence.json", "server.json")]
    for obj in (a, b):
        obj["audit"] = canonical(obj["audit"])
    check(
        a == b and a["manifest"] == digest(ROOT / "manifest.json"),
        "different supervision",
    )
    print("matched", a["manifest"])


def inventory(cmd, sftp):
    name = "scripts/s11_inventory.py"
    code = Path(name).read_bytes().replace(b"\r\n", b"\n")
    guard = (
        HOLD
        + f"""
exec 9>>runs/rtx5090_v1/gpu.lock
flock -n 9
cd {D}
test "$(cat review.rc)" = 0
echo "{sha256(link.hashes(sources())).hexdigest()}  source.sha256"|sha256sum --quiet -c -
sha256sum --quiet -c source.sha256
echo "{digest(LOCAL/"extract.json")}  extract.json"|sha256sum --quiet -c -
"""
    )
    cmd(guard + f"test ! -e {name} && test ! -e inventory.json")
    link.put(sftp, link.BASE + "/" + D + "/" + name, code)
    cmd(
        guard
        + f"""
echo "{sha256(code).hexdigest()}  {name}"|sha256sum --quiet -c -
export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false OMP_NUM_THREADS=1
export VLLM_WORKER_MULTIPROC_METHOD=spawn VLLM_NO_USAGE_STATS=1
export PYTHONPATH="$PWD/scripts:$PWD/cmd-dpo/scripts:{link.BASE}:{link.BASE}/cmd-dpo"
/root/autodl-tmp/envs/vllm/bin/python -u {name} >inventory.log 2>&1 || {{ tail -c 550 inventory.log >&2; exit 1; }}"""
    )
    h = cmd(guard + "sha256sum inventory.json").split()[0]
    with sftp.open(link.BASE + "/" + D + "/inventory.json", "rb") as f:
        data = f.read()
    check(sha256(data).hexdigest() == h, "transfer")
    with (LOCAL / "inventory.json").open("xb") as f:
        f.write(data)


def archive(cmd, sftp):
    # Write derived, CPU-only reports beside the inputs, outside all training roots.
    collect(cmd, sftp)
    guard = (
        HOLD
        + f"""
cd {D}
echo "{digest(LOCAL/'inventory.json')}  inventory.json"|sha256sum --quiet -c -
test ! -e review_reports
mkdir -m 700 review_reports
"""
    )
    cmd(guard)
    reports = {n: (LOCAL / n).read_bytes() for n in ("ledger.json", "strata.json")}
    reports["hashes.sha256"] = link.hashes(reports)
    for n, data in reports.items():
        link.put(sftp, link.BASE + "/" + D + "/review_reports/" + n, data)
    print(
        cmd(
            HOLD
            + f"""
cd {D}/review_reports
echo "{sha256(reports['hashes.sha256']).hexdigest()}  hashes.sha256"|sha256sum --quiet -c -
sha256sum -c hashes.sha256
nvidia-smi --query-compute-apps=pid,process_name --format=csv"""
        )
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    for k in ("host", "instance", "known-hosts"):
        ap.add_argument("--" + k, required=True)
    ap.add_argument("--port", required=True, type=int)
    ap.add_argument(
        "action", choices=("build", "status", "collect", "inventory", "archive")
    )
    args = ap.parse_args()
    with link.connection(args, getpass("SSH password: ")) as (client, sftp):

        def cmd(script):
            return (
                link.command(client, "cd " + link.BASE + " || exit 97\n" + script)
                .decode()
                .strip()
            )

        if args.action == "build":
            launch(cmd, sftp)
        if args.action == "inventory":
            inventory(cmd, sftp)
        if args.action == "archive":
            archive(cmd, sftp)
        print(
            cmd(
                HOLD
                + f"""
date -Is
tail -c 550 {D}/review.log
if test -e {D}/review.rc;then echo rc=$(cat {D}/review.rc);fi
nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv"""
            )
        )
        if args.action == "collect":
            collect(cmd, sftp)
