"""V17 split-host monitoring. Run from the project root on each Linux host."""
import os
import sys
import fcntl
import time
import hashlib
import json
import subprocess as sp
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

os.environ.update(CC_PROTOCOL="v17", CC_BENCH_LOCAL="1", CC_STRUCTURED_BITS="1", PYTHONPATH=".")
import run_cc_budget as b

LOG = b.LOG
RUN = b.RUN
TARGET = "root@connect.nmb2.seetacloud.com"
SSH = "ssh -o BatchMode=yes -o ConnectTimeout=15 -o ServerAliveInterval=20 -o UserKnownHostsFile=/root/cc17/hosts -o StrictHostKeyChecking=yes -i /root/cc17/key -p48708"
CHECK = RUN / "handoff.json"


def jobs():
    for seed in range(3):
        for arm in b.ARMS:
            if seed and arm == "base":
                continue
            for suite in b.SUITES:
                args = b.arguments(seed, arm, suite)
                yield f"{arm}{seed}_{suite}", args, Path(args[3])


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def validate():
    files = {}
    for name, args, out in jobs():
        data = Path(args[1])
        response = out / "responses.jsonl"
        expected = [json.loads(line)["id"] for line in data.open()]
        rows = [json.loads(line) for line in response.open()]
        if (not rows or len(rows) != len(expected) or {r["id"] for r in rows} != set(expected)
                or any(r["sample"] != 0 or not isinstance(r["response"], str) for r in rows)):
            raise ValueError(name)
        for p in (data, response, out / "experiment.identity.json"):
            files[str(p)] = digest(p)
    for seed in range(3):
        root = RUN / f"seed{seed}"
        for arm, sub in b.ARMS.items():
            p = root / f"eval_{arm}.json"
            if json.loads(p.read_text())["n"] != 32:
                raise ValueError(p)
            files[str(p)] = digest(p)
            if sub:
                for filename in ("adapter_model.safetensors", "adapter_config.json"):
                    p = root / sub / "adapter" / filename
                    files[str(p)] = digest(p)
    return files


def score(job):
    name, args, out = job
    if (out / "metrics.json").is_file():
        return
    b.execute("score_" + name, [sys.executable, "scripts/evaluate_benchmarks.py", "--stage", "score", *args])


def judge():
    os.environ.update(CC_QWEN_BASE_URL="http://127.0.0.1:8000/v1", CUDA_VISIBLE_DEVICES="",
                      NLTK_DATA=str(Path("third_party/nltk_data").resolve()))
    with ThreadPoolExecutor(3) as pool:
        work = {}
        while True:
            for job in jobs():
                name, args, out = job
                if name in work or not (out / "responses.jsonl").exists():
                    continue
                if sum(1 for _ in (out / "responses.jsonl").open()) == sum(1 for _ in Path(args[1]).open()):
                    work[name] = pool.submit(score, job)
            if CHECK.exists() and len(work) == 70:
                if validate() != json.loads(CHECK.read_text()):
                    raise ValueError("handoff checksum mismatch")
                with urllib.request.urlopen(os.environ["CC_QWEN_BASE_URL"] + "/models", timeout=10) as r:
                    assert any(m["id"] == "qwen2.5-14b-awq" for m in json.load(r)["data"])
                if any((out / "metrics.json").exists() for _, _, out in jobs()):
                    Path("../ready").write_text(digest(CHECK))
                    break
            time.sleep(45)
        for f in work.values():
            if f.exception():
                print("score failure", f.exception(), flush=True)
    if any(not (out / "metrics.json").exists() for _, _, out in jobs()):
        raise RuntimeError("Incomplete scores")
    print("V17_SCORED", flush=True)


def sync():
    sp.run(["rsync", "-rtR", "--timeout=120", "-e", SSH, "--exclude=trainer_state.pt",
            "--exclude=.checkpoint-pending", "--exclude=milestone_*", "--exclude=handoff.json",
            str(RUN), str(LOG), TARGET + ":./"], check=True)


def gpu():
    os.environ["CC_QWEN_BASE_URL"] = "http://127.0.0.1:18175/v1"
    queue = LOG / "queue.log"
    retries = 0
    while True:
        with (LOG / "queue.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                active = True
            else:
                active = False
        if not active and "V17_GPU_COMPLETE" in queue.read_text():
            break
        if not active:
            if retries >= 4:
                raise RuntimeError("repeated training failures")
            retries += 1
            with queue.open("a") as f:
                sp.Popen([sys.executable, "scripts/run_cc_budget.py"], stdout=f, stderr=sp.STDOUT)
        if list(RUN.glob("seed*/external")):
            sync()
        time.sleep(90)
    CHECK.write_text(json.dumps(validate(), sort_keys=True))
    sync()
    sp.run(["rsync", "-rtR", "-e", SSH, str(CHECK), TARGET + ":./"], check=True)
    while True:
        result = sp.run([*SSH.split(), TARGET, "status"], capture_output=True, text=True)
        if result.returncode == 0 and result.stdout.strip() == digest(CHECK):
            break
        time.sleep(45)
    print("V17_HANDOFF_VERIFIED", flush=True)
    if os.getenv("CC_AUTO_OFF") == "1" and os.uname().nodename == os.environ["CC_GPU_HOST"]:
        sp.run(["/usr/bin/shutdown"], check=True)


if __name__ == "__main__":
    LOG.mkdir(parents=True, exist_ok=True)
    role = sys.argv[1]
    with (LOG / (role + ".lock")).open("a") as lockfile:
        fcntl.flock(lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for delay in (30, 60, 120, 300, 600):
            try:
                {"judge": judge, "gpu": gpu}[role]()
                break
            except (sp.CalledProcessError, OSError) as exc:
                print(time.ctime(), exc, flush=True)
                time.sleep(delay)
        else:
            raise RuntimeError("Retry limit reached")
