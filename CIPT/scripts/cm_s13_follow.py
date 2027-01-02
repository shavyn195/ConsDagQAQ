"""Bounded S13 continuation. The original seed-zero job owns its own lock and files."""

from collections import Counter
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import time

import cm_s13 as src
from cm_s13 import read, save, digest, require, format_stats

LOG = src.LOG / "follow"
WORK = src.WORK / "follow"
OUTPUT = src.RUN.parent / "follow"
ZERO = src.WORK / "data"
MANIFEST = "ea240be536589385707bc19cc15594ac8c39aad8e993630ff72536053b39df2e"
ARMS = ("sft", "dpo_plain", "cm_dpo")
FLAGS = {
    "sft": [],
    "dpo_plain": ["--no-margin", "--no-soft"],
    "cm_dpo": [],
    "cm_dpo_raw": ["--severity-mode", "raw"],
    "cm_dpo_nosoft": ["--no-soft"],
}
STEPS = {"sft": 150, **{a: 50 for a in FLAGS if a != "sft"}}


def allow_expand(scores):
    """A practical screen for spending, not a significance test."""
    return all(
        scores[a]["n"] == 320 and scores[a]["direct"] >= 304 and scores[a]["tool"] == 0
        for a in ARMS
    ) and all(
        scores["cm_dpo"][metric] > max(scores[a][metric] for a in ARMS[:2])
        for metric in ("pr", "strict")
    )


def reordered(rows, seed):
    """Move the very same training views to their slots under the new seed."""
    from common.training import epoch_slice

    require(seed in (1, 2), "unexpected replication seed")
    n = len(rows)
    require(n > 0 and n % 3 == 0, "bad stream")

    # The source file is the inverse permutation for seed 0. Reconstruct its
    # (world, epoch) -> view mapping, then apply the new seed to both orders.
    def order(k):
        return zip(epoch_slice(n, 0, n, k), epoch_slice(n // 3, 0, n, k))

    table = {(pos // (n // 3), i): rows[slot] for pos, (slot, i) in enumerate(order(0))}
    result = [None] * n
    for pos, (slot, i) in enumerate(order(seed)):
        result[slot] = table[pos // (n // 3), i]
    return result


def prepare(seed):
    data = WORK / f"data{seed}"
    data.mkdir()
    for name in ("pairs.jsonl", "eval.jsonl"):
        shutil.copyfile(ZERO / name, data / name)
    lines = (ZERO / "sft.jsonl").read_bytes().splitlines(keepends=True)
    seq = reordered(lines, seed)
    require(len(seq) == 4800 and Counter(seq) == Counter(lines), "changed views")
    (data / "sft.jsonl").write_bytes(b"".join(seq))
    meta = read(ZERO / "manifest.json")
    meta.update(protocol="s13_seed_views", generation="cm_s13_direct", seed=seed)
    meta["sha256"]["sft.jsonl"] = digest(data / "sft.jsonl")
    save(data / "manifest.json", meta)
    save(LOG / f"manifest{seed}.json", meta)
    return data


def compare(a, b):
    require(
        len(a) == len(b) > 0
        and len(set(r["id"] for r in a)) == len(a)
        and all(x["id"] == y["id"] for x, y in zip(a, b)),
        "unpaired records",
    )
    result = {}
    for mode in ("feasible", "robust_feasible"):
        both = [
            (x.get(mode, x["feasible"]), y.get(mode, y["feasible"]))
            for x, y in zip(a, b)
        ]
        result[mode] = dict(
            wins=sum(u and not v for u, v in both),
            losses=sum(v and not u for u, v in both),
        )
    return result


def summary(arms):
    out = {}
    for arm, rows in arms.items():
        out[arm] = {}
        for domain in ("all", "travel", "retail"):
            group = [r for r in rows if domain == "all" or r["domain"] == domain]
            out[arm][domain] = dict(
                n=len(group),
                passes=sum(r["feasible"] for r in group),
                strict=sum(r.get("robust_feasible", r["feasible"]) for r in group),
                failures=Counter(
                    k for r in group for k, ok in r.get("hard", {}).items() if not ok
                ),
                parse_failures=sum(not r["decoded"] for r in group),
                comparisons={
                    name: compare(
                        group,
                        [r for r in other if domain == "all" or r["domain"] == domain],
                    )
                    for name, other in arms.items()
                    if name != arm
                },
            )
    return out


def replay(dev, path):
    from cmdpo.evaluate import score_outputs

    e = read(path)
    m = score_outputs(dev, [x["response"] for x in e["rows"]])
    rows = m.pop("rows")
    require(
        len(rows) == 320 and rows == e["rows"] and m == e["metrics"],
        "replay " + str(path),
    )
    return rows, dict(
        format_stats(rows), pr=m["pr"], strict=m["robust_pr"], sha256=digest(path)
    )


def check(data):
    src.guard()
    require(not (LOG / "STOP").exists(), "follow stopped")
    require(digest(ZERO / "manifest.json") == MANIFEST, "seed0 manifest")
    meta = read(data / "manifest.json")
    if data != ZERO:
        require(
            meta == read(LOG / ("manifest" + str(meta["seed"]) + ".json")),
            "manifest mismatch",
        )
    for name, h in meta["sha256"].items():
        require(digest(data / name) == h, "changed " + name)
    for path, h in read(src.LOG / "protocol.json")["files"].items():
        require(digest(Path(path)) == h, "seed0 drift " + path)
    require(
        digest(Path(__file__)) == read(LOG / "policy.json")["runner"], "follow drift"
    )


def verify_identity(root, arm, seed, data):
    info = read(root / arm / "experiment.identity.json")
    require(info["seed"] == seed and len(info["data"]) == 1, "seed or inputs")
    require(
        info["data"][0]["sha256"]
        == digest(data / ("sft.jsonl" if arm == "sft" else "pairs.jsonl")),
        "training input",
    )
    if arm != "sft":
        require(
            info["soft"] == (arm not in ("cm_dpo_nosoft", "dpo_plain"))
            and info["margin"] == (arm != "dpo_plain")
            and info["severity"] == ("raw" if arm == "cm_dpo_raw" else "normalized"),
            "wrong arm",
        )
        bound = {f["name"]: f["sha256"] for f in info["sft"]}
        require(
            bound["adapter_model.safetensors"]
            == digest(root / "sft/adapter/adapter_model.safetensors"),
            "SFT weights",
        )


def stage(seed, arm, data, root, dev):
    log = LOG / f"seed{seed}"
    out = OUTPUT / f"seed{seed}" / arm
    log.mkdir(exist_ok=True)
    out.mkdir(parents=True)
    require(not (root / arm).exists(), "unplanned resume")

    def execute(kind, extra):
        check(data)
        cmd = [
            sys.executable,
            "-u",
            "cmd-dpo/scripts/run_cm_dpo.py",
            "--device-config",
            str(src.CFG),
            "--run-root",
            str(root),
            "--data",
            str(data),
            "--seed",
            str(seed),
            "--label",
            arm,
            *extra,
        ]
        print(time.strftime("%F %T"), kind, seed, arm, cmd, flush=True)
        with (log / f"{kind}_{arm}.log").open("x") as f:
            subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT, check=True)

    execute(
        "train",
        [
            "--stage",
            "sft" if arm == "sft" else "dpo",
            "--steps",
            str(STEPS[arm]),
            *FLAGS[arm],
        ],
    )
    verify_identity(root, arm, seed, data)
    model = root / arm / "adapter/adapter_model.safetensors"
    h = digest(model)
    shutil.copyfile(
        root / arm / "experiment.identity.json", out / "experiment.identity.json"
    )
    save(log / (arm + ".trained.json"), dict(adapter=h))
    execute("eval", ["--stage", "eval", "--eval-adapter", str(root / arm)])
    require(h == digest(model), "changed adapter")
    file = "eval_" + arm + ".json"
    shutil.copyfile(root / arm / file, out / file)
    rows, stats = replay(dev, out / file)
    save(log / (arm + ".json"), stats)
    print("verified", seed, arm, stats, flush=True)
    if arm == "sft":
        require(stats["direct"] >= 304 and not stats["tool"], "SFT format failed")
    return rows


def archive():
    # Keep all active checkpoints on the system volume until the last preflight.
    # Never purge or move a previous experiment to obtain space.
    for log in sorted(LOG.glob("seed?/*.trained.json")):
        seed = log.parent.name
        arm = log.name.split(".")[0]
        dest = OUTPUT / seed / arm / "adapter"
        if dest.exists():
            continue
        root = WORK / seed / arm / "adapter"
        require(
            shutil.disk_usage(".").free
            > 5 * 2**30 + sum(p.stat().st_size for p in root.iterdir()),
            "export space",
        )
        shutil.copytree(root, dest)
        require(
            digest(dest / "adapter_model.safetensors") == read(log)["adapter"],
            "export failed",
        )


def zero_results(dev):
    rows, scores = {}, {}
    for name in ARMS:
        verify_identity(src.RUN, name, 0, ZERO)
        require(
            digest(src.RUN / name / "adapter/adapter_model.safetensors")
            == read(src.LOG / (name + ".trained.json"))["adapter"],
            "seed0 checkpoint",
        )
        rows[name], scores[name] = replay(dev, src.RUN / name / f"eval_{name}.json")
        require(scores[name] == read(src.LOG / (name + ".json")), "seed0 summary")
    return rows, scores


def training_signals():
    pairs = list(map(json.loads, (ZERO / "pairs.jsonl").read_bytes().splitlines()))
    out = {}
    for domain in ("travel", "retail"):
        subset = [r for r in pairs if r["domain"] == domain]
        soft = [
            max(0, r["chosen"]["soft"] - r["rejected"]["soft"]) * r["hard_ok"]
            for r in subset
        ]
        out[domain] = dict(
            n=len(soft),
            positive_soft=sum(s > 0 for s in soft),
            edit_kinds=Counter(r["edit_kind"] for r in subset),
        )
        for key in ("delta_v_norm", "delta_v"):
            margin = [1.5 * math.tanh(0.01 * r[key]) for r in subset]
            extra = [math.tanh(m / 2) + 0.3 * s for m, s in zip(margin, soft)]
            out[domain][key] = dict(
                mean_margin=sum(margin) / len(margin),
                mean_extra_weight_at_zero=sum(extra) / len(extra),
                extra_below_1pct=sum(e < 0.01 for e in extra),
            )
    return out


def main():
    import fcntl

    require(not (LOG / "policy.json").exists(), "already queued")
    check_initial = dict(
        runner=digest(Path(__file__)),
        original=MANIFEST,
        expansion="all arms direct>=304/320, tool=0, CM strictly beats SFT and DPO on both PR and robust PR",
        success=[1, 2],
        diagnosis=["cm_dpo_raw", "cm_dpo_nosoft"],
        steps=STEPS,
    )
    save(LOG / "policy.json", check_initial)
    print("Waiting for seed 0", flush=True)
    deadline = time.monotonic() + 7200
    while not (src.LOG / "run.rc").exists():
        require(
            not (LOG / "STOP").exists() and not (src.LOG / "STOP").exists(), "paused"
        )
        require(time.monotonic() < deadline, "seed 0 timed out")
        time.sleep(10)
    require((src.LOG / "run.rc").read_text().strip() == "0", "seed 0 did not complete")
    lock = Path("runs/rtx5090_v1/gpu.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    check(ZERO)
    require(
        "5090"
        in subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"], text=True
        ),
        "hardware",
    )
    require(
        not subprocess.check_output(
            ["nvidia-smi", "--query-compute-apps=pid", "--format=csv,noheader"]
        ).strip(),
        "GPU busy",
    )
    require(not WORK.exists() and not OUTPUT.exists(), "fresh follow-up only")
    dev = list(map(json.loads, (ZERO / "eval.jsonl").read_bytes().splitlines()))
    zero, scores = zero_results(dev)
    expand = allow_expand(scores)
    save(
        LOG / "decision.json",
        dict(
            expand=expand,
            seed0=scores,
            paired=summary(zero),
            signals=training_signals(),
        ),
    )
    print("expand", expand, scores, flush=True)
    WORK.mkdir()
    OUTPUT.mkdir(parents=True)
    results = {"seed0": summary(zero)}
    try:
        if expand:
            for seed in (1, 2):
                data = prepare(seed)
                root = WORK / f"seed{seed}"
                arms = {a: stage(seed, a, data, root, dev) for a in ARMS}
                results[f"seed{seed}"] = summary(arms)
                save(LOG / f"seed{seed}/paired.json", results[f"seed{seed}"])
        else:
            if all(v["direct"] >= 304 and not v["tool"] for v in scores.values()):
                root = WORK / "seed0"
                root.mkdir()
                shutil.copytree(src.RUN / "sft", root / "sft")
                for arm in check_initial["diagnosis"]:
                    zero[arm] = stage(0, arm, ZERO, root, dev)
                results["seed0"] = summary(zero)
            else:
                print(
                    "Formatting regressed, stopping before extra training", flush=True
                )
    finally:
        archive()
    save(LOG / "summary.json", results)
    print("bounded follow-up finished", flush=True)


if __name__ == "__main__":
    main()
