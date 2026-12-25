"""Single A800, reduced-budget CC-OPD mechanism comparison. Run from repo root."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

V17 = os.getenv("CC_PROTOCOL") == "v17"
RUN = Path("runs/cc_budget_v16b")
LOG = Path("logs/cc_budget_v16b")
CFG = Path("hardware/a800/cc_budget_v16b.yaml")
if V17:
    RUN = Path("runs/cc_v17")
    LOG = Path("logs/cc_v17")
    CFG = Path("hardware/a800/cc_v17.yaml")
BENCH = Path("data/processed/benchmarks/official_eval_v6")
SUITES = "ifeval ifbench muldimif infobench complexbench followbench cfbench".split()
ARMS = {"base": None, "teacher": "teacher", "cc_opd": "distill_cc_opd", "opd": "distill_opd"}
VLLM = os.getenv("CC_VLLM_PYTHON", "/root/autodl-tmp/envs/vllm/bin/python")


def config():
    import yaml
    d = yaml.safe_load(CFG.with_name("device.yaml").read_text())
    d["train"]["cc_opd"].update(teacher_batch=8, teacher_response_len=512,
        rollout_batch=8, rollouts_per_prompt=4, mini_batch=16, micro_batch=2, max_response_len=512)
    if V17:
        d["train"]["cc_opd"].update(teacher_batch=16, rollout_batch=16, mini_batch=32,
                                    teacher_mini_batch=32, judge_workers=8)
    d["inference"]["decode"]["eval_batch"] = 16 if V17 else 8
    if CFG.exists() and yaml.safe_load(CFG.read_text()) != d:
        raise RuntimeError("Budget config drift")
    CFG.write_text(yaml.safe_dump(d))


def execute(name, cmd):
    print(time.ctime(), name, "start", flush=True)
    with (LOG / (name + ".log")).open("a") as f:
        subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, check=True)
    print(time.ctime(), name, "done", flush=True)


def train(seed):
    root = RUN / f"seed{seed}"
    cmd = [sys.executable, "cc-opd/scripts/run_cc_opd.py", "--device-config", CFG,
           "--data", "experiment_eval32", "--seed", str(seed), "--run-root", root]
    for arm, steps in (("teacher", 12), ("cc_opd", 24), ("opd", 24)):
        if V17:
            steps = 100 if arm == "teacher" else 200
        name = f"{arm}{seed}"
        log = LOG / (name + ".log")
        dest = root / ARMS[arm]
        def complete():
            if not log.exists() or not (dest / "adapter/adapter_model.safetensors").is_file():
                return False
            try:
                return json.loads(log.read_text().strip().splitlines()[-1]) == {
                    "steps": steps, "run_dir": str(dest)}
            except (ValueError, IndexError):
                return False
        if not complete():
            stage = "teacher" if arm == "teacher" else "distill"
            execute(name, cmd + ["--stage", stage, "--steps", str(steps)] +
                    (["--no-shaping"] if arm == "opd" else []))
        if not complete():
            raise RuntimeError(name + " missing final checkpoint")
    for arm, folder in ARMS.items():
        if (root / f"eval_{arm}.json").exists():
            if len(json.loads((root / f"eval_{arm}.json").read_text())["rows"]) == 32:
                continue
        execute(f"hir_{arm}{seed}", cmd + ["--stage", "eval", "--eval-adapter",
                root / folder if folder else "base", "--eval-label", arm, "--eval-tokens", "512",
                "--eval-model-key", "cc_opd.teacher" if arm == "teacher" else "cc_opd.student"])


def arguments(seed, arm, suite):
    root = RUN / f"seed{seed}"
    out = root / "external" / arm / suite
    return ["--data", str(BENCH / (suite + ".jsonl")), "--out", str(out),
            "--samples", "1", "--temperature", "0", "--max-tokens", "1024",
            "--seed", "0", "--device-config", str(CFG)] + (
        ["--adapter", str(root / ARMS[arm])] if ARMS[arm] else [])


def generate(seed, arm):
    import evaluate_benchmarks as bench
    from common.device_config import load_device_config
    from vllm import LLM
    cfg = load_device_config(str(CFG))
    engine = LLM(model=cfg.model_path("cc_opd.student"), seed=0, max_model_len=32768,
                 enable_lora=arm != "base", max_lora_rank=16)
    for suite in SUITES:
        bench.main(arguments(seed, arm, suite) + ["--stage", "generate"], engine)


def run(pid):
    config()
    if not os.environ.get("CC_QWEN_BASE_URL"):
        raise RuntimeError("Local judge required")
    if not Path(VLLM).is_file():
        raise FileNotFoundError(VLLM)
    while pid:
        try:
            cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
        except FileNotFoundError:
            break
        if b"run_cc_opd.py" not in cmdline:
            break
        time.sleep(10)
    for seed in range(3):
        train(seed)
    if V17:
        for seed in range(3):
            for arm in ARMS:
                if seed and arm == "base":
                    continue
                name = f"{arm}{seed}"
                execute("generate_" + name, [VLLM, __file__, "--generate", str(seed), arm])
        print("V17_GPU_COMPLETE", flush=True)
        return
    jobs = []
    failures = []
    with ThreadPoolExecutor(3) as pool:
        for seed in range(3):
            for arm in ARMS:
                if seed and arm == "base":
                    continue
                name = f"{arm}{seed}"
                execute("generate_" + name, [VLLM, __file__, "--generate", str(seed), arm])
                for suite in SUITES:
                    args = arguments(seed, arm, suite)
                    if (Path(args[3]) / "metrics.json").exists():
                        continue
                    jobs.append(pool.submit(execute, f"score_{name}_{suite}",
                        [sys.executable, "scripts/evaluate_benchmarks.py", "--stage", "score", *args]))
        print("GPU generation complete. CPU / remote judge remaining.", flush=True)
        for job in jobs:
            if job.exception():
                failures.append(str(job.exception()))
    if failures:
        raise RuntimeError(failures)
    print("All stages complete", flush=True)


if __name__ == "__main__":
    os.chdir(Path(__file__).resolve().parents[1])
    os.environ.update(VLLM_WORKER_MULTIPROC_METHOD="spawn", CC_BENCH_LOCAL="1", CC_STRUCTURED_BITS="1",
                      PYTHONUNBUFFERED="1", PYTHONPATH=".:cmd-dpo:cc-opd:cipt")
    parser = argparse.ArgumentParser()
    parser.add_argument("--wait-pid", type=int)
    parser.add_argument("--generate", nargs=2)
    a = parser.parse_args()
    LOG.mkdir(parents=True, exist_ok=True)
    if a.generate:
        generate(int(a.generate[0]), a.generate[1])
    else:
        with (LOG / "queue.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            print("CC queue", RUN, a.wait_pid, flush=True)
            run(a.wait_pid)
