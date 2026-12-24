"""Offline, tiny 4060 probe on accepted API pairs, separate from any formal manifest."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

import _bootstrap
from cmdpo import data, retail, synthesis

ROOT = Path(__file__).resolve().parents[2]


def export(source, out, limit):
    if not 1 <= limit <= 48:
        raise ValueError("Probe requires 1..48 pairs")
    records = []
    for file in sorted((source / "raw").glob("*/*.json")):
        row = json.loads(file.read_text(encoding="utf-8"))
        if row.get("mode") != "paired" or row.get("status") != "accepted":
            continue
        if any(row["pair"][key] != row["rewrite_pair"][key] for key in
               ("domain", "seed", "query", "system_prompt", "rejected", "delta_v_norm")):
            raise ValueError("Unmatched pair")
        records.append(row)
        if len(records) == limit:
            break
    if not records:
        raise ValueError("No accepted API pairs, cannot probe")
    evals = []
    for domain, module in (("travel", synthesis), ("retail", retail)):
        idx = 2_000_000
        while sum(r["domain"] == domain for r in evals) < 2:
            inst = module.build_instance(idx)
            if inst and all(r["domain"] != domain or r["seed"] != idx for r in records):
                evals.append(dict({k: inst[k] for k in ("seed", "system_prompt", "query", "profile", "prefs", "kb")},
                                  domain=domain, id=f"{domain}_eval_{idx}"))
            idx += 1
    for arm, prefix in [("minimal", ""), ("rewrite", "rewrite_")]:
        for name, key in [("pairs", "pair"), ("sft", "sft")]:
            data.write_jsonl(out / arm / (name + ".jsonl"), [r[prefix + key] for r in records])
        data.write_jsonl(out / arm / "eval.jsonl", evals)
    return len(records)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--run-root", type=Path, required=True)
    ap.add_argument("--limit", type=int, default=1)
    ap.add_argument("--evaluate-only", action="store_true")
    args = ap.parse_args()
    from common.provenance import bind_run, fingerprint_files
    out = args.source / "smoke"
    n = export(args.source, out, args.limit)
    print(f"Local smoke only, {n} matched API pairs", flush=True)
    bind_run(args.run_root / "probe_identity", {"data": fingerprint_files(sorted(out.glob("*/*.jsonl")))})
    cli = [sys.executable, "cmd-dpo/scripts/run_cm_dpo.py", "--device-config", "hardware/rtx4060/device.yaml",
           "--run-root", str(args.run_root), "--seed", "0", "--steps", "1"]
    def run(*options):
        subprocess.run([*cli, *options], cwd=ROOT, check=True)
    if not args.evaluate_only:
        run("--stage", "sft", "--data", str(out/"minimal"))
    for arm in ("cm_dpo", "dpo_plain", "rewrite_cm_dpo", "rewrite_dpo_plain"):
        common = ["--data", str(out/("rewrite" if arm.startswith("rewrite") else "minimal")), "--label", arm]
        if not args.evaluate_only:
            flags = ["--no-margin", "--no-soft"] if arm.endswith("plain") else []
            run("--stage", "dpo", *common, *flags)
        run("--stage", "eval", "--eval-adapter", str(args.run_root/arm), *common)


if __name__ == "__main__":
    main()
