"""Rebuild and screen S10 on the pinned instance. No training commands."""

import argparse
import io
import json
import tarfile
from getpass import getpass
from hashlib import sha256
from pathlib import Path
import rtmed_link as link
import s10_repair as repair
from s9_preference_audit import check, verified
from dual_readout import read, digest
from cm_data_review import verify_screen, save
from cm_s9_gate import validate_rows
from train_s8_5090 import canonical

PIN = "30bbbc9118215f863f25b9eb572e3ac791c40a63c53c981a1754337f579d434b"
D = "logs/rtx5090_v1/s10_review_v3"
L = "logs/rtx5090_v1/rtmed_s9_1600"
LOCAL = repair.REPORT
SRC = [
    "scripts/" + s + ".py"
    for s in (
        "s10_repair",
        "s10_controls",
        "s9_preference_audit",
        "release_s8",
        "dual_readout",
        "rtmed_s7_quality",
        "s7_dataset_screen",
        "s7_dataset_report",
        "s7_supervision",
    )
] + [
    "cmd-dpo/scripts/" + s + ".py"
    for s in (
        "_bootstrap",
        "review4060",
        "local4060_rtmed",
        "prepare_rtmed",
        "s8_queries",
        "audit_data",
    )
]
HOLD = f"""set -eu
umask 077
test -f {L}/STOP
test "$(cat {L}/run.rc)" = 1
grep -q 'ValueError: Stopped' {L}/run.log
for x in cipt_after_s7 s7_data_audit_v1 rtmed_s8_1600;do test -f logs/rtx5090_v1/$x/STOP;done
test ! -e logs/rtx5090_v1/launch/STOP_AFTER_PHASE
test ! -e logs/rtx5090_v1/launch/dual.cancel
test ! -e {D}/STOP
test ! -e {repair.PARENT.as_posix()}/PAUSE
sha256sum --quiet -c {L}/s9.sha256
"""


def sources():
    check(digest(repair.OUT / "manifest.json") == PIN, "unexpected release")
    return {s: Path(s).read_bytes().replace(b"\r\n", b"\n") for s in SRC}


def payload():
    files = sources()
    files["source.sha256"] = link.hashes(files)
    files["data.sha256"] = link.hashes(
        {
            p.as_posix(): p.read_bytes()
            for p in [
                repair.OUT / n
                for n in ("manifest.json", "sft.jsonl", "pairs.jsonl", "eval.jsonl")
            ]
            + [LOCAL / n for n in ("changes.json", "matched.json")]
        }
    )
    files["screen.py"] = (
        f"""import s7_dataset_screen as s
from pathlib import Path
if __name__=='__main__':
    s.MANIFEST='{PIN}'
    s.ROOT=Path('{repair.OUT.as_posix()}')
    s.OUT=Path('.')
    s.run()
""".encode()
    )
    files["check.sh"] = (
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
CUDA_VISIBLE_DEVICES=-1 /root/autodl-tmp/venv/bin/python -u scripts/release_s8.py --s10
sha256sum --quiet -c data.sha256
test ! -e STOP
test -f {link.BASE}/{L}/STOP
date -Is
/root/autodl-tmp/envs/vllm/bin/python -u screen.py
test ! -e STOP
CUDA_VISIBLE_DEVICES=-1 /root/autodl-tmp/venv/bin/python -u scripts/s10_controls.py
date -Is
""".encode()
    )
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for key, b in files.items():
            f = tarfile.TarInfo(key)
            f.mode = 0o600
            f.size = len(b)
            tar.addfile(f, io.BytesIO(b))
    return buf.getvalue()


def launch(cmd, sftp):
    data = payload()
    cmd(
        HOLD
        + f"""
test ! -e {D}
flock -n runs/rtx5090_v1/gpu.lock true
test -z "$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)"
nvidia-smi --query-gpu=name --format=csv,noheader | grep -q 5090
test "$(df -B1 --output=avail .|tail -1)" -gt 7000000000
mkdir -m 700 {D}"""
    )
    link.put(sftp, link.BASE + "/" + D + "/review.tar.gz", data)
    cmd(
        HOLD
        + f"""
echo "{sha256(data).hexdigest()}  {D}/review.tar.gz"|sha256sum --quiet -c -
tar xzfk {D}/review.tar.gz -C {D}
mkdir -p {D}/data/processed/rtx5090_v1
ln -sT "$PWD/{repair.PARENT.as_posix()}" {D}/{repair.PARENT.as_posix()}
ln -sT "$PWD/models" {D}/models
bash -n {D}/check.sh
nohup bash {D}/check.sh >{D}/review.log 2>&1 </dev/null &
echo "$!" >{D}/review.pid
sleep 2"""
    )


def collect(cmd, sftp):
    panel = link.hashes(
        {
            (LOCAL / n).as_posix(): (LOCAL / n).read_bytes()
            for n in ("controls.jsonl", "controls.json")
        }
    ).decode()
    pinned = sha256(link.hashes(sources())).hexdigest()
    hashes = cmd(
        HOLD
        + f"""
cd {D}
test "$(cat review.rc)" = 0
sha256sum --quiet -c - <<'PANEL'
{panel.strip()}
PANEL
echo "{pinned}  source.sha256"|sha256sum --quiet -c -
sha256sum --quiet -c source.sha256
sha256sum --quiet -c data.sha256
sha256sum screen.json {LOCAL.as_posix()}/evidence.json"""
    ).splitlines()
    for line, name in zip(hashes, ("screen.json", "server.json"), strict=True):
        h, src = line.split()
        check(
            src in ("screen.json", LOCAL.as_posix() + "/evidence.json"),
            "unexpected path",
        )
        dest = LOCAL / name
        if not dest.exists():
            tmp = dest.with_suffix(".incoming")
            sftp.get(link.BASE + "/" + D + "/" + src, str(tmp))
            verified(tmp, h)
            tmp.replace(dest)
        verified(dest, h)
    a, b = [read(LOCAL / f) for f in ("evidence.json", "server.json")]
    for obj in (a, b):
        obj["audit"] = canonical(obj["audit"])
    check(a == b and a["manifest"] == PIN, "different CPU checks")
    result = verify_screen(
        read(LOCAL / "screen.json"),
        sha256(sources()["scripts/s7_dataset_screen.py"]).hexdigest(),
        repair.OUT,
        PIN,
    )
    validate_rows(
        [
            json.loads(line)
            for line in (repair.OUT / "pairs.jsonl").read_bytes().splitlines()
        ]
    )
    print(
        "Verified",
        save(LOCAL / "review.json", result),
        json.dumps(result["counts"]),
        flush=True,
    )


def second(cmd, sftp):
    name = "scripts/s10_second.py"
    code = Path(name).read_bytes().replace(b"\r\n", b"\n")
    guard = (
        HOLD
        + f"""
exec 9>>runs/rtx5090_v1/gpu.lock
flock -n 9
cd {D}
test "$(cat review.rc)" = 0
sha256sum --quiet -c source.sha256
sha256sum --quiet -c data.sha256
echo "{digest(LOCAL/'screen.json')}  screen.json"|sha256sum --quiet -c -
"""
    )
    cmd(guard + f"test ! -e {name} && test ! -e second.json")
    link.put(sftp, link.BASE + "/" + D + "/" + name, code)
    print(
        cmd(
            guard
            + f"""
echo "{sha256(code).hexdigest()}  {name}"|sha256sum --quiet -c -
export HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false OMP_NUM_THREADS=1
export VLLM_WORKER_MULTIPROC_METHOD=spawn VLLM_NO_USAGE_STATS=1
export PYTHONPATH="$PWD/scripts:$PWD/cmd-dpo/scripts:{link.BASE}:{link.BASE}/cmd-dpo"
/root/autodl-tmp/envs/vllm/bin/python -u {name} >second.log 2>&1 || {{ tail -c 600 second.log >&2; exit 1; }}
tail -c 250 second.log
"""
        )
    )
    h = cmd(guard + "sha256sum second.json").split()[0]
    with sftp.open(link.BASE + "/" + D + "/second.json", "rb") as f:
        data = f.read()
    check(sha256(data).hexdigest() == h, "recheck transfer")
    with (LOCAL / "second.json").open("xb") as f:
        f.write(data)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    for k in ("host", "instance", "known-hosts"):
        ap.add_argument("--" + k, required=True)
    ap.add_argument("--port", required=True, type=int)
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--verify-data", action="store_true")
    group.add_argument("--collect", action="store_true")
    group.add_argument("--second", action="store_true")
    args = ap.parse_args()
    with link.connection(args, getpass("SSH password: ")) as (client, sftp):

        def cmd(script):
            return (
                link.command(client, "cd " + link.BASE + " || exit 97\n" + script)
                .decode()
                .strip()
            )

        if args.verify_data:
            launch(cmd, sftp)
        if args.second:
            cmd(
                HOLD
                + f"""
for i in {{1..90}}; do
  test ! -e {D}/STOP
  if test -s {D}/review.rc; then break; fi
  sleep 1
done
test -s {D}/review.rc || {{ echo "Data review still pending" >&2; exit 1; }}
"""
            )
            collect(cmd, sftp)
            second(cmd, sftp)
        print(
            cmd(
                f"""date -Is
tail -c 790 {D}/review.log
if test -e {D}/review.rc; then echo rc=$(cat {D}/review.rc);fi
nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv"""
            )
        )
        if args.collect:
            collect(cmd, sftp)
