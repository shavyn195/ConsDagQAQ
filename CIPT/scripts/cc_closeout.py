"""Operational stopping rule for the 4B replication. Not a test of convergence."""
import argparse
import json
import math
from pathlib import Path
from statistics import mean, stdev
import sys

SUITES = {"ifeval": 541, "ifbench": 294, "muldimif": 1200}
ARMS = ("cc_opd", "opd", "teacher")
SEEDS = (0, 1, 2)


def check(ok, why):
    if not ok:
        raise ValueError(why)


def decision(scores):
    check(set(scores) == {"base", *ARMS}, "Missing experiment arm")
    for arm in ARMS:
        check(len(scores[arm]) == 3, "Require all three seeds")
    for row in [scores["base"], *(r for arm in ARMS for r in scores[arm])]:
        check(set(row) == set(SUITES) and all(0 <= x <= 1 for x in row.values()), "Incomplete scores")
    deltas = {k: [100*(a[k]-b[k]) for a, b in zip(scores["cc_opd"], scores["opd"])] for k in SUITES}
    by_seed = [mean(col) for col in zip(*deltas.values())]
    by_suite = {k: mean(vals) for k, vals in deltas.items()}
    macro = {arm: 100*mean(mean(row.values()) for row in scores[arm]) for arm in ARMS}
    macro["base"] = 100*mean(scores["base"].values())
    criteria = dict(positive_mean=mean(by_seed) > 0, beats_base=macro["cc_opd"] > macro["base"],
                    two_seeds=sum(x > 0 for x in by_seed) >= 2,
                    two_suites=sum(x > 0 for x in by_suite.values()) >= 2,
                    no_large_regression=min(by_suite.values()) >= -1.0)
    return dict(scope="4B LoRA, 200 student steps, three rule suites; operational decision after two seeds",
                statistical_convergence_claim=False, macro_percent=macro, suite_delta_pp=by_suite,
                paired_delta_pp=deltas, seed_delta_pp=by_seed, mean_delta_pp=mean(by_seed),
                sd_delta_pp=stdev(by_seed), criteria=criteria, release_gpu=all(criteria.values()))


def check_identity(cc, opd, seed):
    check(cc["shaping"] is True and opd["shaping"] is False and cc["self_teacher"] is False
          and cc["teacher"] and cc["seed"] == seed and cc["config"]["budget"]["student_steps"] == 200
          and {**cc, "shaping": False} == opd, f"Unmatched student runs for seed {seed}")


def verify_main(runner):
    for s in SEEDS:
        root = runner.RUN / f"seed{s}"
        check_identity(*(runner.read(root/arm/"experiment.identity.json")
                         for arm in ("distill_cc_opd", "distill_opd")), s)
        expected = {"ccopd_"+k+".done" for k in ("teacher", "distill", "opd_vanilla", "eval",
                                                  "eval_base", "eval_opd", "eval_teacher")}
        check({p.name for p in root.glob("*.done")} == expected, f"Missing stage for {s}")
        for name in expected:
            outputs = runner.read(root/name)["outputs"]
            check(outputs and all(runner.digest(Path(f)) == sha for f, sha in outputs.items()), name)


def audit(runner):
    verify_main(runner)
    runner.summary()  # re-verify input, output and trained adapter digests
    summary = runner.OUT/"summary.json"
    scores = runner.read(summary)["accuracy"]
    keys, count = {}, 0
    for arm, s in [("base", 0)] + [(a, s) for a in ARMS for s in SEEDS]:
        for k, n in SUITES.items():
            folder = runner.OUT / f"seed{s}" / arm / k
            rows = runner.read(folder/"metrics.json")["rows"]
            ids = {(r["id"], r["sample"]) for r in rows}
            check(len(ids) == len(rows) == 3*n and len({r["id"] for r in rows}) == n
                  and {r["sample"] for r in rows} == {0, 1, 2} and ids == keys.setdefault(k, ids)
                  and all(not r["missing"] and r["pass_all"] in (0, 1) for r in rows), str(folder))
            with (folder/"responses.jsonl").open(encoding="utf8") as stream:
                responses = [json.loads(line) for line in stream]
            check(len(responses) == len(rows) and {(r["id"], r["sample"]) for r in responses} == ids,
                  "Score/response mismatch")
            expected = (scores["base"] if arm == "base" else scores[arm][s])[k]
            check(math.isclose(expected, mean(r["pass_all"] for r in rows), abs_tol=1e-10), str(folder))
            count += len(rows)
    check(count == 61050, "Incomplete external evaluation")
    return dict(decision(scores), responses=count, summary_sha256=runner.digest(summary),
                decision_sha256=runner.digest(Path(__file__)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--runner-dir", type=Path, default=Path(__file__).parent)
    parser.add_argument("--check-main", action="store_true")
    args = parser.parse_args()
    sys.path.insert(0, str(args.runner_dir.resolve()))
    import cc_rules_5090 as runner
    if args.check_main:
        verify_main(runner)
        print("21 verified CC stages")
    else:
        result = audit(runner)
        runner.save(runner.OUT/"decision.json", result)
        print(json.dumps(result, indent=2))
        if not result["release_gpu"]:
            raise SystemExit(23)
