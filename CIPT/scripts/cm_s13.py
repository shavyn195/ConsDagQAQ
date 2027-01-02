"""Single-seed S13: condition trace supervision separately from direct planning."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys

PARENT = "rtmed_s12_1600"
PIN = "d64d832519253b1c248929cda32cf6048c12f1eba20ce9d12f910c4fff527004"
APPROVAL = "29ce1ef3f16c3db28701f4940ad6580c2d54f0053619c29bbaaed2951a642bff"
TAG = "cm_s13_direct_seed0"
SRC = Path("data/processed/rtx5090_v1") / PARENT
LOGS = Path("logs/rtx5090_v1")
OLD = LOGS / PARENT
LOG = LOGS / TAG
WORK = Path("/root") / TAG
CFG = OLD / "rtx5090/device.yaml"
RUN = Path("runs/rtx5090_v1/main") / TAG / "seed0"
DIRECT = "Output a single <plan>{...JSON...}</plan> block."
CHECK = (
    "First write one short line starting with Checks: summarizing how the "
    "constraints are met. Then output a single <plan>{...JSON...}</plan> block."
)
MODEL = "models/Qwen3-4B-Instruct-2507"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def save(path, obj):
    with path.open("x", encoding="utf8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, sort_keys=True, indent=2)


def views(row):
    """Both modes share the exact winner. Never feed the check to the direct mode."""
    plan = row["target"]
    require(row["system_prompt"].endswith(DIRECT), "unknown instruction")
    require(re.fullmatch(r"<plan>\{.*\}</plan>", plan), "invalid target")
    summary, delim, suffix = row["target_with_trace"].partition("</think>\n")
    require(
        delim and suffix == plan and re.fullmatch(r"<think>[^<>\r\n]+", summary),
        "trace differs from plan",
    )
    direct = dict(row, target_with_trace=plan, mode="direct", trace_source="none")
    check = dict(
        row,
        mode="check",
        system_prompt=row["system_prompt"][: -len(DIRECT)] + CHECK,
        target_with_trace="Checks: " + summary[len("<think>") :] + "\n" + plan,
    )
    return direct, check


def schedule(rows):
    """Invert the trainer's one 3N permutation to preserve the three S12 epoch orders."""
    from common.training import epoch_slice

    n = len(rows)
    modes = list(range(n))
    random.Random(1300).shuffle(modes)
    stream = epoch_slice(n, 0, 3 * n, 0)
    expanded = [None] * (3 * n)
    for pos, slot in enumerate(epoch_slice(3 * n, 0, 3 * n, 0)):
        i = stream[pos]
        direct, check = views(rows[i])
        expanded[slot] = direct if modes[i] % 3 == pos // n else check
    return expanded


def build(dest, tokenizer=MODEL):
    require(digest(SRC / "manifest.json") == PIN, "parent manifest")
    parent = read(SRC / "manifest.json")
    for k, h in parent["sha256"].items():
        require(digest(SRC / k) == h, "source " + k)
    original = list(map(json.loads, (SRC / "sft.jsonl").read_bytes().splitlines()))
    require(
        len({r["id"] for r in original}) == len(original) == 1600, "source identities"
    )
    from transformers import AutoTokenizer
    from cmdpo.data import prompt_ids

    tok = AutoTokenizer.from_pretrained(tokenizer, local_files_only=True)
    ordered = schedule(original)
    lengths, counts = [], Counter()
    for row in ordered:
        ids = prompt_ids(tok, row["system_prompt"], row["query"])
        tokens = tok.encode(row["target_with_trace"], add_special_tokens=False)
        require(
            tok.decode(tokens, skip_special_tokens=True) == row["target_with_trace"],
            "lossy target",
        )
        require(
            not any(
                k in row["target_with_trace"] for k in ("tool_call>", "think>", "<|im_")
            ),
            "reserved target",
        )
        lengths.append(len(ids) + len(tokens) + 1)
        counts[row["mode"]] += 1
    require(
        max(lengths) <= 4096 and counts == {"direct": 1600, "check": 3200},
        "view counts or length",
    )
    dest.mkdir(exist_ok=False, parents=True)
    for name in ("pairs.jsonl", "eval.jsonl"):
        shutil.copyfile(SRC / name, dest / name)
    with (dest / "sft.jsonl").open("xb") as out:
        for row in ordered:
            out.write(
                (json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n").encode()
            )
    meta = dict(
        protocol="s13_seed0_views",
        generation=TAG,
        parent=PIN,
        verifier=parent["verifier"],
        by_domain=parent["by_domain"],
        seed=0,
        pairs=1600,
        dev=320,
        max_length=max(lengths),
        views=counts,
        sha256={p.name: digest(p) for p in dest.glob("*.jsonl")},
    )
    save(dest / "manifest.json", meta)
    print("views", meta, flush=True)
    return meta


def format_stats(rows):
    """Separate format diagnostic. The primary verifier and denominator stay unchanged."""
    return dict(
        n=len(rows),
        decoded=sum(r["decoded"] for r in rows),
        direct=sum(
            r["decoded"]
            and r["response"].strip().startswith("<plan>")
            and r["response"].strip().endswith("</plan>")
            and not any(t in r["response"] for t in ("tool_call>", "think>"))
            for r in rows
        ),
        tool=sum("tool_call>" in r["response"] for r in rows),
    )


def guard():
    for label in (
        "cipt_after_s7",
        "s7_data_audit_v1",
        "rtmed_s8_1600",
        "rtmed_s9_1600",
        PARENT,
    ):
        require((LOGS / label / "STOP").exists(), "missing hold " + label)
    for p in (
        LOG / "STOP",
        SRC / "PAUSE",
        LOGS / "launch/STOP_AFTER_PHASE",
        LOGS / "launch/dual.cancel",
    ):
        require(not p.exists(), "paused " + str(p))
    require(
        digest(OLD / "decision.json") == APPROVAL
        and digest(SRC / "manifest.json") == PIN,
        "release",
    )
    require(
        shutil.disk_usage(".").free > 6 * 2**30
        and shutil.disk_usage("/root").free > 4 * 2**30,
        "reserve",
    )
    subprocess.run(
        ["sha256sum", "--quiet", "-c", str(OLD / "training.sha256")], check=True
    )


def run(expected):
    import fcntl
    from cmdpo.evaluate import score_outputs
    from common.device_config import load_device_config

    lock = (Path("runs/rtx5090_v1") / "gpu.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    guard()
    require(
        "5090"
        in subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"], text=True
        ),
        "GPU",
    )
    require(
        not subprocess.check_output(
            ["nvidia-smi", "--query-compute-apps=pid", "--format=csv,noheader"]
        ).strip(),
        "busy",
    )
    require(not RUN.exists() and not WORK.exists(), "fresh run only")
    cfg = load_device_config(str(CFG))
    for k in ["cmd_dpo_sft", "cmd_dpo"]:
        c = cfg.get("train." + k)
        require(
            c["per_device_batch"] * c["grad_accum"] == 32 and c["max_len"] == 4096,
            "budget",
        )
    require(cfg.get("train.cmd_dpo_sft.trace") is True, "missing views")
    WORK.mkdir()
    RUN.mkdir(parents=True)
    data = WORK / "data"
    meta = build(data)
    require(digest(data / "manifest.json") == expected, "local/server data mismatch")
    shutil.copyfile(data / "manifest.json", LOG / "manifest.json")
    # Re-audit the 1,600 unexpanded examples, both preference sides and dev worlds.
    subprocess.run(
        [
            sys.executable,
            str(OLD / "audit_data.py"),
            "--data",
            str(SRC),
            "--tokenizer",
            MODEL,
            "--max-len",
            "4096",
            "--output",
            str(LOG / "audit.json"),
        ],
        check=True,
    )
    a = read(LOG / "audit.json")
    require(
        a["ok"]
        and a["pairs"] == a["sft"] == 1600
        and a["eval"] == 320
        and a["oracle_pr"] == 1
        and not a["train_eval_overlap"]
        and a["sha256"] == read(SRC / "manifest.json")["sha256"]
        and not any(a["stated_total_mismatches"].values()),
        "audit",
    )
    dev = list(map(json.loads, (data / "eval.jsonl").read_bytes().splitlines()))
    freeze = {str(p): digest(p) for p in (CFG, Path(__file__), data / "manifest.json")}
    save(
        LOG / "protocol.json",
        dict(
            files=freeze,
            seed=0,
            steps=[150, 50, 50],
            minimum_direct=304,
            arms=["sft", "dpo_plain", "cm_dpo"],
            base="reuse verified S12 seed0",
        ),
    )
    root = WORK / "seed0"

    def stage(name, *args):
        guard()
        require(all(digest(Path(p)) == h for p, h in freeze.items()), "protocol drift")
        require(
            all(digest(data / p) == h for p, h in meta["sha256"].items()), "data drift"
        )
        cmd = [
            sys.executable,
            "-u",
            "cmd-dpo/scripts/run_cm_dpo.py",
            "--device-config",
            str(CFG),
            "--data",
            str(data),
            "--run-root",
            str(root),
            "--seed",
            "0",
            *args,
        ]
        print(name, cmd, flush=True)
        with (LOG / (name + ".log")).open("x") as log:
            subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, check=True)

    def verify(arm, path):
        e = read(path)
        replay = score_outputs(dev, [x["response"] for x in e["rows"]])
        rows = replay.pop("rows")
        require(rows == e["rows"] and replay == e["metrics"], "replay " + arm)
        stats = format_stats(rows)
        stats.update(pr=replay["pr"], strict=replay["robust_pr"], sha256=digest(path))
        save(LOG / (arm + ".json"), stats)
        print(arm, stats, flush=True)
        return stats

    previous = RUN.parent.parent / PARENT / "seed0"
    marker = read(previous / "cmdpo_eval.done")
    base = previous / "cm_dpo/eval_base.json"
    require(
        any(
            Path(name).resolve() == base.resolve() and digest(base) == h
            for name, h in marker["outputs"].items()
        ),
        "base identity",
    )
    verify("base", base)
    for arm, train in [
        ("sft", ["--stage", "sft", "--steps", "150"]),
        ("dpo_plain", ["--stage", "dpo", "--steps", "50", "--no-margin", "--no-soft"]),
        ("cm_dpo", ["--stage", "dpo", "--steps", "50"]),
    ]:
        stage("train_" + arm, *train, "--label", arm)
        source = root / arm
        # Keep optimizer scratch on the system volume and persist adapters immediately.
        shutil.copytree(
            source, RUN / arm, ignore=shutil.ignore_patterns("trainer_state.pt")
        )
        weights = source / "adapter/adapter_model.safetensors"
        h = digest(weights)
        require(
            h == digest(RUN / arm / "adapter/adapter_model.safetensors"), "adapter copy"
        )
        save(LOG / (arm + ".trained.json"), dict(adapter=h))
        stage(
            "eval_" + arm,
            "--stage",
            "eval",
            "--eval-adapter",
            str(source),
            "--label",
            arm,
        )
        name = "eval_" + arm + ".json"
        shutil.copyfile(source / name, RUN / arm / name)
        stats = verify(arm, RUN / arm / name)
        if arm == "sft":
            require(
                stats["n"] == 320 and stats["direct"] >= 304 and not stats["tool"],
                "format failure " + arm,
            )
    print("Single seed complete", flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "build":
        build(Path(sys.argv[2]))
    elif sys.argv[1] == "run":
        run(sys.argv[2])
    else:
        raise SystemExit("build DEST | run MANIFEST_SHA256")
