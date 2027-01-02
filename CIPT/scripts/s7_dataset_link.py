"""Verify and download the signed-input CM-DPO screen, with pinned SSH host + instance."""

import argparse
from getpass import getpass
import hashlib
import json
from pathlib import Path
import rtmed_link as link
import s7_dataset_screen as screen
from s7_dataset_screen import check, digest

D = screen.OUT.as_posix()
LOCAL = link.INBOX / "s7/data_audit_v1"
SOURCE = Path(screen.__file__).read_bytes().replace(b"\r\n", b"\n")
SCRIPT = Path(screen.__file__).name


def sync(c, sftp):
    def cmd(command):
        return link.command(c, "cd " + link.BASE + " && " + command).decode().strip()

    def sha(path):
        return cmd(f"sha256sum -- {path}").split()[0]

    print(
        cmd(
            f"""cd {D} && date -Is; for f in *.pid *.rc; do if test -f "$f";then echo "$f $(cat "$f")";fi;done
    tail -c 450 handoff.log; if test -f worker.log;then tail -c 800 worker.log;fi
    nvidia-smi --query-gpu=utilization.gpu,memory.used --format=csv"""
        ),
        flush=True,
    )
    if (
        cmd(
            f'if test -f {D}/screen.json && test "$(cat {D}/worker.rc)" = 0;then echo yes;fi'
        )
        != "yes"
    ):
        return
    code = hashlib.sha256(SOURCE).hexdigest()
    check(sha(f"{D}/{SCRIPT}") == code, "worker")
    LOCAL.mkdir(parents=True, exist_ok=True)
    path = LOCAL / "screen.json"
    src = f"{D}/screen.json"
    tmp = path.with_suffix(".incoming")
    if not path.exists():
        sftp.get(link.BASE + "/" + src, str(tmp))
    file = path if path.exists() else tmp
    check(digest(file) == sha(src), "screen hash")
    payload = json.loads(file.read_text(encoding="utf8"))
    identity = payload["identity"]
    check(
        identity["script"] == code
        and identity["manifest"] == screen.MANIFEST
        and identity["model"] == screen.MODEL.as_posix()
        and identity["config"] == sha(screen.MODEL.as_posix() + "/config.json")
        and identity["precision"] == "bf16",
        "identity",
    )
    for p, y in zip(screen.records(), payload["results"], strict=True):
        check(
            y["id"] == p["id"]
            and y["code"]
            == (screen.parse(p, y["raw"]) if y["finish"] == "stop" else "INVALID"),
            "record",
        )
    if file == tmp:
        tmp.replace(path)
    print("Verified", len(payload["results"]), identity, digest(path))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("host", "instance", "known-hosts"):
        parser.add_argument("--" + key, required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    with link.connection(args, getpass("SSH password: ")) as (c, sftp):
        sync(c, sftp)
