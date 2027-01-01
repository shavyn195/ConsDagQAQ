"""Read-only backup of completed probes and legacy procedural CM checkpoints.

Keep the original relative paths and verify remote and local hashes. Never
deserialize training states, remove remote files or touch current main runs.
"""
import argparse
from getpass import getpass
import hashlib
import json
from pathlib import Path
import re
import time

import rtmed_link as link


ROOTS = ("probe/cipt", "probe/ccopd", "probe/cmdpo", "probe/rtmed", "main/cmdpo")
PREFIX = "runs/rtx5090_v1/"
FILES = ("trainer_state.pt", "adapter/adapter_model.safetensors", "adapter/adapter_config.json")


def inventory(lines):
    result = {}
    for line in lines:
        match = re.fullmatch(r"([0-9a-f]{64})  (runs/rtx5090_v1/([a-z0-9_]+/[a-z0-9_]+)/seed[012]/[a-z0-9_]+/(.+))", line)
        if not match:
            raise ValueError("Invalid inventory record")
        sha, key, root, suffix = match.groups()
        milestone = root == "probe/ccopd" and suffix in {"milestone_1/"+f for f in FILES[1:]}
        if root not in ROOTS or (suffix not in FILES and not milestone) or key in result:
            raise ValueError("Unexpected checkpoint path")
        result[key] = sha
    parents = {key.removesuffix("/trainer_state.pt") for key in result if key.endswith("/trainer_state.pt")}
    expected = {p+"/"+name for p in parents for name in FILES}
    expected.update(p+"/milestone_1/"+f for p in parents if "/probe/ccopd/" in p for f in FILES[1:])
    if not parents or set(result) != expected:
        raise ValueError("Incomplete checkpoint")
    return result


def scan(client):
    roots = " ".join(PREFIX+name for name in ROOTS)
    cmd = (f"cd {link.BASE} && find {roots} -type f "
           r"\( -name trainer_state.pt -o -name adapter_model.safetensors -o -name adapter_config.json \) "
           r"-exec sha256sum -- {} +")
    return inventory(link.command(client, cmd).decode().splitlines())


def digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(2**20), b""):
            sha.update(block)
    return sha.hexdigest()


def collect(client, sftp, dest):
    entries = scan(client)
    total = 0
    for i, (key, sha) in enumerate(sorted(entries.items()), 1):
        src = link.BASE+"/"+key
        path = dest/key
        path.parent.mkdir(exist_ok=True, parents=True)
        size = sftp.stat(src).st_size
        if not path.exists():
            part = path.with_name(path.name+".partial")
            sftp.get(src, str(part))
            if part.stat().st_size != size or digest(part) != sha:
                raise ValueError("Transfer mismatch: "+key)
            part.replace(path)
        if path.stat().st_size != size or digest(path) != sha:
            raise ValueError("Local checkpoint mismatch: "+key)
        total += size
        print(i, "/", len(entries), total, key, flush=True)
    if scan(client) != entries:
        raise ValueError("Remote inventory changed during backup")
    report = dest/f"verified-{time.time_ns()}.json"
    with report.open("x", encoding="utf8") as f:
        json.dump(dict(files=entries, bytes=total), f, sort_keys=True, indent=2)
    print(report, total, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("host", "instance", "known-hosts"):
        parser.add_argument("--"+name, required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    if not re.fullmatch("[A-Za-z0-9_-]+", args.instance):
        parser.error("Invalid instance name")
    with link.connection(args, getpass("SSH password: ")) as (client, sftp):
        collect(client, sftp, link.INBOX/"legacy_checkpoint_backup"/args.instance)
