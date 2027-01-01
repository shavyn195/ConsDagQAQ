"""Local coordinator. Only counts cross to the 5090, and its raw evidence flies back."""
import argparse
from contextlib import contextmanager
from getpass import getpass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import tarfile
import time

sys.path.insert(0, str(Path("cmd-dpo/scripts").resolve()))
import rtmed5090 as remote
from rtmed5090 import check, read, write, QUOTAS

LOCAL = Path("data/processed/cmdpo/local4060_v2")
BASE = "/root/autodl-tmp/CIPT"
SETUP = "/root/autodl-tmp/setup/dual_v1"
REMOTE = f"{BASE}/{remote.ROOT.as_posix()}"
INBOX = Path("runs/local4060/dual_v1")


def package():
    """Only generation dependencies. Never copy secrets, outputs, caches or the model."""
    files = [Path("cmd-dpo/scripts")/name for name in
             ("_bootstrap.py", "local4060_rtmed.py", "prepare_rtmed.py", "audit_data.py")]
    files += sorted(Path("cmd-dpo/cmdpo").glob("*.py"))
    files += [Path("common")/name for name in ("__init__.py", "provenance.py", "tongyi_judge.py")]
    items = {"src/"+p.as_posix(): p.read_bytes() for p in files}
    for path in ["cmd-dpo/scripts/rtmed5090.py", "scripts/cc_closeout.py", "scripts/cc_to_rtmed.sh"]:
        items[Path(path).name] = Path(path).read_bytes().replace(b"\r\n", b"\n")
    return items


def hashes(items):
    return "".join(f"{hashlib.sha256(buf).hexdigest()}  {name}\n"
                   for name, buf in sorted(items.items())).encode()


def command(client, cmd):
    _, out, err = client.exec_command(cmd, timeout=300)
    buf = out.read()
    msg = err.read().decode(errors="replace")
    check(out.channel.recv_exit_status() == 0, msg[:350] or "SSH command failed")
    return buf


@contextmanager
def connection(args, password):
    import paramiko
    with paramiko.SSHClient() as client:
        client.load_host_keys(str(args.known_hosts))
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
        client.connect(args.host, port=args.port, username="root", password=password,
                       allow_agent=False, look_for_keys=False, timeout=20, auth_timeout=25)
        client.get_transport().set_keepalive(30)
        check(command(client, f"cd {BASE} && pwd && hostname").decode().splitlines()
              == [BASE, args.instance], "Wrong instance")
        with client.open_sftp() as sftp:
            sftp.get_channel().settimeout(45)
            yield client, sftp


def put(sftp, name, buf):
    with sftp.open(name+".partial", "wb") as stream:
        stream.write(buf)
    sftp.posix_rename(name+".partial", name)


def fetch(sftp, path):
    try:
        with sftp.open(path, "rb") as f:
            return json.loads(f.read())
    except FileNotFoundError:
        return None


def deploy(client, sftp):
    import review4060
    review4060.identity(LOCAL)
    items = package()
    command(client, f"mkdir -p {SETUP} {REMOTE} && test ! -e {REMOTE}/experiment.identity.json "
            f"&& test ! -e {SETUP}/READY.sha256")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, body in items.items():
            info = tarfile.TarInfo(name)
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    put(sftp, SETUP+"/source.tgz", buf.getvalue())
    put(sftp, SETUP+"/pending.sha256", hashes(items))
    put(sftp, REMOTE+"/local_prefix.json", json.dumps(remote.local_prefix(LOCAL)).encode())
    cmd = (f"set -eu; cd {SETUP}; tar xzf source.tgz; sha256sum --quiet -c pending.sha256; "
           f"cd {BASE}; CUDA_VISIBLE_DEVICES='' HF_HUB_OFFLINE=1 ../envs/vllm/bin/python "
           f"{SETUP}/rtmed5090.py check >{SETUP}/preflight.json; cat {SETUP}/preflight.json")
    info = json.loads(command(client, cmd))
    check(info["code"] == remote.fingerprint_files(remote.source_files()), "Source parity error")
    weights = {w["name"]:w["sha256"] for w in info["weights"]}
    for f in ("tokenizer.json", "tokenizer_config.json"):
        check(hashlib.sha256((remote.original.TOK/f).read_bytes()).hexdigest() == weights[f], f)
    INBOX.mkdir(parents=True, exist_ok=True)
    write(INBOX/"preflight.json", info)
    print("CPU preflight passed; activate only after the replay test", info["versions"])


def activate(client, sftp):
    """No GPU access here. Reproduce the offline responses in the target environment."""
    import test_rtmed_replay
    import tempfile
    from transformers import AutoTokenizer
    check(command(client, f"cat {SETUP}/pending.sha256") == hashes(package()), "Unexpected bundle")
    rows = test_rtmed_replay.sample(LOCAL)
    tok = AutoTokenizer.from_pretrained(remote.original.TOK, local_files_only=True)
    with tempfile.TemporaryDirectory() as folder:
        os.environ["TONGYI_JUDGE_CACHE"] = str(Path(folder)/"preflight.sqlite3")
        reference = test_rtmed_replay.replay_sample(rows, tok)
    put(sftp, SETUP+"/test_rtmed_replay.py", Path(test_rtmed_replay.__file__).read_bytes())
    put(sftp, SETUP+"/fixture.json", json.dumps(rows).encode())
    result = command(client, f"cd {BASE} && CUDA_VISIBLE_DEVICES='' HF_HUB_OFFLINE=1 "
                     f"../envs/vllm/bin/python {SETUP}/test_rtmed_replay.py {SETUP}/fixture.json")
    check(json.loads(result) == list(reference), "Replay mismatch")
    put(sftp, SETUP+"/replay.json", result)
    command(client, f"cd {SETUP} && sha256sum --quiet -c pending.sha256 && "
            "test ! -e READY.sha256 && cp pending.sha256 READY.sha256")
    print("Batch replay passed on both hosts", reference, flush=True)


def safe_extract(stream, dest, selection):
    expected = {"experiment.identity.json":selection["identity_sha256"], **selection["raw_sha256"]}
    check(len(expected) <= sum(remote.CAP.values())+1, "Unexpected archive size")
    with tarfile.open(fileobj=stream, mode="r|gz") as archive:
        for item in archive:
            if item.isdir():
                continue
            name = item.name
            check(item.isfile() and item.size <= 4*1024**2 and name in expected and
                  (name == "experiment.identity.json" or re.fullmatch(r"raw/(travel|retail)/[0-9]{7}\.json", name)),
                  "Unexpected archive member")
            buf = archive.extractfile(item).read()
            check(hashlib.sha256(buf).hexdigest() == expected.pop(name), "Bad raw file hash")
            path = dest/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(buf)
    check(not expected, "Incomplete archive")


def download(client, selection):
    dest = INBOX/"remote"
    if dest.exists():
        check(read(dest/"selection.json") == selection, "Remote selection changed")
        return
    stage = INBOX/"incoming"
    stage.mkdir(parents=True, exist_ok=True)
    _, out, err = client.exec_command(f"cd {REMOTE} && tar czf - experiment.identity.json raw", timeout=300)
    safe_extract(out, stage, selection)
    check(out.channel.recv_exit_status() == 0, "Incomplete download")
    check(read(stage/"experiment.identity.json") == read(INBOX/"preflight.json"), "Server identity changed")
    write(stage/"selection.json", selection)
    stage.rename(dest)


def relay(client, sftp):
    local = remote.local_prefix(LOCAL)
    if (LOCAL/"PAUSE").exists():
        print("Local pause present. Stop relaying.")
        return True
    selected = fetch(sftp, REMOTE+"/selection.json")
    if selected:
        remote.validate_prefix(selected["local"])
        for d, n in QUOTAS.items():
            count = selected["local"][d]["retained"]
            check(count <= local[d]["retained"] and selected["take_remote"][d] == n-count
                  <= selected["remote"][d]["retained"], "Bad selection boundary")
        download(client, selected)
        with (LOCAL/"PAUSE").open("x", encoding="utf8") as f:
            f.write("DUAL_QUOTA_COMPLETE\n")
        print("Both raw quotas covered. Download checked. Wait for local workers to flush, then audit.")
        return True
    state = fetch(sftp, REMOTE+"/progress.json")
    previous = remote.validate_prefix(fetch(sftp, REMOTE+"/local_prefix.json"))
    for d in QUOTAS:
        check(all(local[d][k] >= previous[d][k] for k in ("retained", "world_trials")), "Local regression")
    if state:
        write(INBOX/"progress.json", state)
    put(sftp, REMOTE+"/local_prefix.json", json.dumps(local).encode())
    print(time.strftime("%F %T"), "4060", [local[d]["retained"] for d in QUOTAS],
          "5090", [state["remote"][d]["retained"] for d in QUOTAS] if state else "waiting", flush=True)
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["deploy", "activate", "watch", "once"])
    ap.add_argument("--host", required=True)
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--instance", required=True)
    ap.add_argument("--known-hosts", type=Path, required=True)
    args = ap.parse_args()
    password = getpass("SSH password: ")
    if args.action in ("deploy", "activate"):
        with connection(args, password) as (client, sftp):
            (deploy if args.action == "deploy" else activate)(client, sftp)
        return
    from filelock import FileLock
    from paramiko import AuthenticationException, SSHException
    with FileLock(str(INBOX/"relay.lock"), timeout=0):
        for attempt in range(4):
            try:
                with connection(args, password) as (client, sftp):
                    while not relay(client, sftp) and args.action == "watch":
                        time.sleep(90)
                return
            except (AuthenticationException, FileExistsError):
                raise
            except (EOFError, ConnectionError, TimeoutError, SSHException) as e:
                if attempt == 3 or args.action != "watch":
                    raise
                print("Link interrupted", type(e).__name__, flush=True)
                time.sleep(60)


if __name__ == "__main__":
    main()
