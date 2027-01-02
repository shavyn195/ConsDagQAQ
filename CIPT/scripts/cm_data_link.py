"""Stage a one-shot CM data evaluation on a pinned 5090 instance."""

import argparse
from getpass import getpass
from pathlib import Path
import json
import rtmed_link as link
import cm_data_first as task
from cm_data_first import check, read, digest, old

D = task.ROOT.as_posix()
L = task.TRAIN.as_posix()
LOCAL = link.INBOX / "cm_data_first_v1"
SOURCES = [
    "cm_data_first.py",
    "cm_data_first.sh",
    "s7_dataset_screen.py",
    "s7_followup.py",
    "s7_wording.py",
    "rtmed_s7_quality.py",
    "dual_readout.py",
]


def package():
    files = {
        D + "/" + f: (Path("scripts") / f).read_bytes().replace(b"\r\n", b"\n")
        for f in SOURCES
    }
    design = task.design()[0]
    check(
        read(link.INBOX / "s7/wording_nf4_v1/design.json")["pairs"] == design["pairs"],
        "Different wording experiment",
    )
    files[D + "/wording_bf16/design.json"] = (
        json.dumps(design, ensure_ascii=False, sort_keys=True) + "\n"
    ).encode()
    files[D + "/source.sha256"] = link.hashes(files)
    return files


def connect(args):
    with link.connection(args, getpass("SSH password: ")) as (client, sftp):

        def cmd(text):
            return (
                link.command(client, "cd " + link.BASE + " || exit 97\n" + text)
                .decode()
                .strip()
            )

        if args.collect:
            from cm_data_review import collect

            collect(cmd, sftp, package())
        if args.queue:
            files = package()
            cmd(
                f"""set -eu
test {D}/hold -ef {L}/STOP
test ! -e {D}/worker.pid
mkdir -m 700 {D}/wording_bf16"""
            )
            for name, b in files.items():
                link.put(sftp, link.BASE + "/" + name, b)
            print(
                cmd(
                    f"""set -eu
sha256sum --quiet -c {D}/source.sha256
bash -n {D}/cm_data_first.sh
CUDA_VISIBLE_DEVICES=-1 HF_HUB_OFFLINE=1 OMP_NUM_THREADS=1 PYTHONPATH="$PWD:$PWD/cmd-dpo" /root/autodl-tmp/envs/vllm/bin/python {D}/cm_data_first.py check
nohup bash {D}/cm_data_first.sh > {D}/worker.log 2>&1 </dev/null &
echo "$!" > {D}/worker.pid
sleep 2"""
                ),
                flush=True,
            )
        print(
            cmd(
                f"""date -Is
for f in {D}/{{*.rc,worker.pid,STOP}} {L}/{{run.rc,STOP}};do if test -f "$f";then echo "$f $(cat "$f")";fi;done
tail -c 300 {D}/worker.log
for f in {D}/screen.log {D}/wording.log; do if test -f "$f";then tail -c 425 "$f";echo;fi;done
find {D}/wording_bf16 -name '*.json'|wc -l
tail -c 230 {L}/main/seed0/cmdpo_dpo.log
nvidia-smi --query-gpu=memory.used,utilization.gpu --format=csv"""
            )
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for key in ("host", "instance", "known-hosts"):
        p.add_argument("--" + key, required=True)
    p.add_argument("--port", required=True, type=int)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--queue", action="store_true")
    mode.add_argument("--collect", action="store_true")
    connect(p.parse_args())
