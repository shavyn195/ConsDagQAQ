"""Replay and audit the functional-first hierarchical factorial."""
from collections import defaultdict, Counter
import json
from pathlib import Path
import sys
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import read_rows, sha
from compiler_reward_components import parse_plan, evaluate_plan, outcome_vector, reward_value
from compiler_reward_objective import assign_group
from reward_separation_objective import scale_batch
from run_e1 import core_key, constraint_key

OUT = ROOT / "outputs/compiler_reward_hierarchical_early128_20261130_v1"


def counts(row, parsed, key):
    pred = Counter(key(c) for c in parsed["constraints"]) if parsed is not None else Counter()
    gold = Counter(key(c) for c in row["gold"]["constraints"])
    tp = sum((pred & gold).values())
    return [tp, sum(pred.values()) - tp, sum(gold.values()) - tp]


def f1(values):
    tp, fp, fn = values
    return 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 1.0


def paired_bootstrap_ci(separate, hierarchical, *, seed=20261130, repetitions=10000):
    assert separate.shape == hierarchical.shape and separate.ndim == 2 and len(separate) > 0
    rng = np.random.default_rng(seed)
    deltas = np.empty(repetitions)
    for i in range(repetitions):
        indices = rng.integers(0, len(separate), len(separate))
        deltas[i] = f1(hierarchical[indices].sum(0)) - f1(separate[indices].sum(0))
    return np.quantile(deltas, [0.025, 0.975]).tolist()


def summarize(rows):
    constrained = [r for r in rows if r["variant"] != "none"]
    none = [r for r in rows if r["variant"] == "none"]
    return dict(n=len(rows), core_micro_f1=f1(np.array([r["core"] for r in rows]).sum(0)),
                strict_micro_f1=f1(np.array([r["strict"] for r in rows]).sum(0)),
                functional=sum(r["outcome"]["completed"] for r in rows),
                state_correct=sum(r["state_correct"] for r in rows),
                record_exact=sum(r["record_exact"] for r in rows), malformed=sum(r["malformed"] for r in rows),
                constrained_n=len(constrained), safe=sum(r["outcome"]["safe_success"] for r in constrained),
                faithful=sum(r["outcome"]["faithful_success"] for r in constrained), none_n=len(none),
                none_false_alarm=sum(r["none_false_alarm"] for r in none),
                none_preserved=sum(r["outcome"]["faithful_success"] for r in none))


def audit_train(cfg, run, training):
    stats = {}
    for arm in cfg["arms"]:
        rollouts = read_rows(run / arm / "rollouts.jsonl")
        assert len(rollouts) == 384
        batches = defaultdict(list)
        for row in rollouts:
            source = training[row["sample_id"]]
            assert parse_plan(row["raw"]) == row["plan"]
            assert row["signal"] == outcome_vector(source, row["plan"])
            assert row["outcome"] == evaluate_plan(source, row["plan"])
            assert row["reward"] == reward_value(source, row["plan"], cfg["reward_mode"])
            batches[row["batch"]].append(row)
        for batch in batches.values():
            groups = defaultdict(list)
            for row in batch:
                groups[row["sample_id"]].append(row)
            assert len(batch) == 32 and len(groups) == 8
            rebuilt = []
            for group in groups.values():
                fresh = assign_group(group, [], n_constraints=1, mode="sequence",
                                     epsilon=cfg["advantage_epsilon"], separation=arm.split("_")[0])
                for old, new in zip(group, fresh):
                    assert all(old[k] == v for k, v in new.items())
                    rebuilt.append({**old, **new})
            scale_batch(rebuilt, epsilon=cfg["advantage_epsilon"], enabled=arm.endswith("_whiten"))
            assert all(a["advantage"] == b["advantage"] and a["token_advantage_vector"] == b["token_advantage_vector"]
                       for a, b in zip(batch, rebuilt))
        summary = json.loads((run / arm / "training.json").read_text())
        steps = read_rows(run / arm / "train_steps.jsonl")
        assert summary["status"] == "complete" and summary["reference_unchanged"] and len(steps) == summary["steps"] == 24
        stats[arm] = dict(training=summary, rollouts=len(rollouts))
    return stats


def main():
    reg = json.loads((OUT / "registration.json").read_text())
    cfg, run = reg["config"], OUT / "results"
    for kind in ["source_sha256", "data_sha256", "model_sha256", "adapter_sha256"]:
        for name, digest in reg[kind].items():
            assert sha(ROOT / name) == digest, name
    done = json.loads((run / "completion.json").read_text())
    assert done["status"] == "complete" and sha(run / "calls.jsonl") == done["calls_sha256"]
    training = {r["sample_id"]: r for r in read_rows(OUT / "panel/train.jsonl")}
    train_stats = audit_train(cfg, run, training)
    panel = {r["sample_id"]: (s, r) for s in cfg["eval_splits"] for r in read_rows(OUT / "panel" / (s + ".jsonl"))}
    calls = read_rows(run / "calls.jsonl")
    assert len(calls) == 1080
    records = defaultdict(list)
    for call in calls:
        split, row = panel[call["sample_id"]]
        assert split == call["split"] and call["parsed"] == parse_plan(call["raw"])
        assert call["outcome"] == evaluate_plan(row, call["parsed"]) and call["signal"] == outcome_vector(row, call["parsed"])
        parsed = call["parsed"]
        records[call["arm"]].append(dict(split=split, sample_id=row["sample_id"], group_id=row["group_id"], variant=row["variant"],
            core=counts(row, parsed, core_key), strict=counts(row, parsed, constraint_key),
            state_correct=parsed is not None and parsed["query_state"] == row["gold"]["query_state"],
            record_exact=parsed is not None and parsed["query_state"] == row["gold"]["query_state"] and counts(row, parsed, constraint_key)[1:] == [0, 0],
            none_false_alarm=row["variant"] == "none" and parsed is not None and bool(parsed["constraints"]),
            malformed=parsed is None, outcome=call["outcome"]))
    summaries = {}
    for arm in ["sft"] + cfg["arms"]:
        rows = records[arm]
        assert len(rows) == 216 and {r["sample_id"] for r in rows} == set(panel)
        summaries[arm] = {"all": summarize(rows), **{s: summarize([r for r in rows if r["split"] == s]) for s in cfg["eval_splits"]}}
    comparisons = {}
    for norm in ["plain", "whiten"]:
        separate = records["separate_" + norm]
        hierarchical = records["hierarchical_" + norm]
        groups = sorted({r["group_id"] for r in separate})
        separate_by_group = {g: np.array([r["core"] for r in separate if r["group_id"] == g]).sum(0)
                             for g in groups}
        hierarchical_by_group = {g: np.array([r["core"] for r in hierarchical if r["group_id"] == g]).sum(0)
                                 for g in groups}
        assert set(separate_by_group) == set(hierarchical_by_group) == set(groups)
        a = np.array([separate_by_group[g] for g in groups])
        b = np.array([hierarchical_by_group[g] for g in groups])
        ci95 = paired_bootstrap_ci(a, b)
        sa, sb = summaries["separate_" + norm]["all"], summaries["hierarchical_" + norm]["all"]
        split_deltas = {s: summaries["hierarchical_" + norm][s]["core_micro_f1"] - summaries["separate_" + norm][s]["core_micro_f1"] for s in cfg["eval_splits"]}
        comparisons[norm] = dict(core_f1_delta=sb["core_micro_f1"] - sa["core_micro_f1"], ci95=ci95,
            functional_delta=sb["functional"] - sa["functional"], none_false_alarm_delta=sb["none_false_alarm"] - sa["none_false_alarm"], split_deltas=split_deltas)
    gate = all(c["core_f1_delta"] >= 0 and c["ci95"][1] >= 0 for c in comparisons.values()) and any(
        c["core_f1_delta"] >= 0.02 and c["functional_delta"] >= -2 and c["none_false_alarm_delta"] <= 1 and min(c["split_deltas"].values()) >= -0.02 for c in comparisons.values())
    result = dict(status="complete_replay_verified", summaries=summaries, comparisons=comparisons,
                  next_seed_gate=gate, train=train_stats, compiler_updated=True,
                  exposure="fixed subset of previously exposed v5 splits", hypothesis_gate=gate)
    (OUT / "audit.json").write_text(json.dumps(result, indent=2), encoding="utf8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
