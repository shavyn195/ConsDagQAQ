"""Recover the minimal-edit cohort independently of rewrite success, without API access."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from prepare_rtmed import export, propose
from common.provenance import bind_run


def recover(source, out, targets=(8400, 6600)):
    if out.resolve() == source.resolve() or (out / "manifest.json").exists():
        raise ValueError("Use a separate unfinished output")
    identity = json.loads((source / "experiment.identity.json").read_text(encoding="utf-8"))
    if identity["protocol"] != "rtmed_chat_v4" or identity["mode"] != "paired":
        raise ValueError("Expected v10 paired input")
    seed = identity["seed"]
    draft = SimpleNamespace(model=identity["model"])
    editor = SimpleNamespace(model=identity["editor"], thinking=identity.get("editor_thinking", False))
    pairs, sft, stats = [], [], {}
    digest = hashlib.sha256()
    budget = identity.get("raw_draft_targets")
    for i, domain in enumerate(("travel", "retail")):
        reasons = Counter()
        kept = drafts = 0
        files = sorted((source / "raw" / domain).glob("*.json"))
        for j, file in enumerate(files):
            raw = file.read_bytes()
            digest.update(raw)
            row = json.loads(raw)
            if (file.name != f"{j:07d}.json" or row["seed"] != seed+j or row["domain"] != domain
                    or row["mode"] != "paired"):
                raise ValueError(f"Missing or inconsistent world at {file}")
            calls = row.get("calls", [])
            if calls and (row["model"], row["editor_model"], row.get("editor_thinking", False)) != (
                    draft.model, editor.model, editor.thinking):
                raise ValueError(f"Changed teacher at {file}")
            # Reconstruct the query, prompt, plan and label. Never trust a cached pair.
            primary = propose(domain, seed+j, draft, replay=calls[:3], editor_client=editor, offline=True)
            if primary["status"] != row["minimal_status"]:
                raise ValueError(f"Minimal verdict changed at {file}")
            drafts += int(len(calls) >= 2)
            reasons[primary["status"]] += 1
            if primary["status"] == "accepted" and kept < targets[i]:
                pairs.append(primary["pair"])
                sft.append(primary["sft"])
                kept += 1
        stats[domain] = dict(world_trials=len(files), raw_drafts=drafts, retained=kept, reasons=dict(reasons),
                             acceptance_per_draft=reasons["accepted"] / max(1, drafts))
    counts = [stats[d]["raw_drafts"] for d in ("travel", "retail")]
    done = len(pairs) == sum(targets) and (budget is None or counts == budget)
    summary = dict(protocol="rtmed_v1", world_seed=seed, generation=identity["protocol"],
                   verifier="paper_order_v10", editor_model=editor.model, editor_thinking=editor.thinking,
                   draft_model=draft.model, paired=False, selection="minimal_before_rewrite",
                   source_raw_sha256=digest.hexdigest(), replay_api_requests=0, domains=stats,
                   draft_budget=budget, target_reached=done)
    bind_run(out, {"source":identity,"selection":summary["selection"],"targets":list(targets)})
    return export(out, summary, "minimal", sft, pairs)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    print(json.dumps(recover(a.source, a.out)))
