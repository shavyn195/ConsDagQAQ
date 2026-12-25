"""Recover the minimal-edit cohort independently of rewrite success, without API access."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from prepare_rtmed import export, propose
from common.provenance import bind_run


def recover(source, out, targets=(8400, 6600), *, verify_paired=False, tokenizer=None):
    if tokenizer:
        from transformers import AutoTokenizer
        from cmdpo.data import prompt_ids
        tok = AutoTokenizer.from_pretrained(tokenizer, local_files_only=True)
    if out.resolve() == source.resolve() or (out / "manifest.json").exists():
        raise ValueError("Use a separate unfinished output")
    identity = json.loads((source / "experiment.identity.json").read_text(encoding="utf-8"))
    single = identity["protocol"] == "rtmed_one_v15"
    strict = single or identity["protocol"] == "rtmed_strict_v15"
    if identity["protocol"] not in ("rtmed_chat_v15","rtmed_strict_v15","rtmed_one_v15") or identity["mode"] != "paired":
        raise ValueError("Expected v15 paired input. Replay legacy data with its generation commit.")
    seed = identity["seed"]
    draft = SimpleNamespace(model=identity["model"])
    editor = SimpleNamespace(model=identity["editor"], thinking=identity.get("editor_thinking", False))
    pairs, sft, stats = [], [], {}
    digest = hashlib.sha256()
    budget = identity.get("raw_draft_targets")
    for i, domain in enumerate(("travel", "retail")):
        reasons = Counter()
        kept = drafts = 0
        audit = Counter()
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
            primary = propose(domain, seed+j, draft, replay=calls, editor_client=editor, offline=True, strict_travel=strict, single_item=single)
            if primary["status"] != row["minimal_status"]:
                raise ValueError(f"Minimal verdict changed at {file}")
            if verify_paired:
                variants = [("minimal", "", primary)]
                if primary["status"] == "accepted":
                    rewrite = propose(domain, seed+j, draft, mode="rewrite", replay=primary["calls"][:-1] + calls[len(primary["calls"]):],
                                      editor_client=editor, offline=True, strict_travel=strict, single_item=single)
                    variants.append(("rewrite", "rewrite_", rewrite))
                    expected = "accepted" if rewrite["status"] == "accepted" else "rewrite_"+rewrite["status"]
                    if row["rewrite_status"] != rewrite["status"] or row["status"] != expected:
                        raise ValueError(f"Rewrite verdict changed at {file}")
                elif row["status"] != primary["status"]:
                    raise ValueError(f"Unexpected paired outcome at {file}")
                if len(calls) != sum(len(x["calls"]) if "calls" in x else 0 for _,_,x in variants) - (len(primary.get("calls", []))-1)*(len(variants)-1):
                    raise ValueError(f"Unexpected number of API responses at {file}")
                for label, prefix, variant in variants:
                    if variant["status"] != "accepted":
                        continue
                    if any(json.loads(json.dumps(variant[k])) != row[prefix+k] for k in ("pair","sft")):
                        raise ValueError(f"Cached {label} text or label differs from replay at {file}")
                    audit[label+"_verified"] += 1
                    pair = variant["pair"]
                    from audit_data import edit_profile, token_distance
                    from cmdpo import schema, retail, synthesis, verifier
                    parse = schema.parse_plan if domain=="travel" else retail.parse_plan
                    win, lose = (parse(pair[k]["text"])[0] for k in ("chosen","rejected"))
                    delta = edit_profile(win, lose)
                    for field, distance in delta.items():
                        audit[f"{label}_{field}_{distance}"] += 1
                    robust = True
                    if domain=="travel":
                        inst = synthesis.build_instance(seed+j)
                        robust = verifier.verify_travel(win,inst["profile"],inst["kb"],validation="robustness").feasible
                    audit[label+"_robust"] += int(robust)
                    audit[label+"_robust_single_item"] += int(robust and delta["items"]==1)
                    if tokenizer:
                        n = len(prompt_ids(tok, pair["system_prompt"],pair["query"]))
                        chosen_ids, rejected_ids = tok([pair[k]["text"] for k in ("chosen","rejected")],
                                                       add_special_tokens=False)["input_ids"]
                        distance = token_distance(chosen_ids,rejected_ids)
                        audit[label+"_token_distance_sum"] += distance
                        if label == "minimal":
                            primary_distance = distance
                        else:
                            audit["paired_minimal_token_distance_sum"] += primary_distance
                            audit["paired_minimal_shorter"] += int(primary_distance < distance)
                        for field, text in [("trace",variant["sft"]["target_with_trace"]),
                                            ("chosen",pair["chosen"]["text"]),("rejected",pair["rejected"]["text"])]:
                            length = n + len(tok(text,add_special_tokens=False)["input_ids"]) + 1
                            key = label+"_"+field
                            audit[key+"_max"] = max(audit[key+"_max"],length)
                            audit[key+"_over_4096"] += int(length>4096)
            drafts += int(any(c.get("role")=="draft" for c in calls))
            reasons[primary["status"]] += 1
            if primary["status"] == "accepted" and kept < targets[i]:
                pairs.append(primary["pair"])
                sft.append(primary["sft"])
                kept += 1
        stats[domain] = dict(world_trials=len(files), raw_drafts=drafts, retained=kept, reasons=dict(reasons),
                             acceptance_per_draft=reasons["accepted"] / max(1, drafts))
        if verify_paired:
            stats[domain]["paired_audit"] = dict(audit)
    counts = [stats[d]["raw_drafts"] for d in ("travel", "retail")]
    done = len(pairs) == sum(targets) and (budget is None or counts == budget)
    summary = dict(protocol="rtmed_v1", world_seed=seed, generation=identity["protocol"],
                   verifier="paper_order_v10", editor_model=editor.model, editor_thinking=editor.thinking,
                   draft_model=draft.model, paired=False, selection="minimal_before_rewrite",
                   source_raw_sha256=digest.hexdigest(), replay_api_requests=0, domains=stats,
                   draft_budget=budget, target_reached=done)
    if verify_paired:
        summary["audit_tokenizer"] = tokenizer
    bind_run(out, {"source":identity,"selection":summary["selection"],"targets":list(targets)})
    return export(out, summary, "minimal", sft, pairs)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--verify-paired", action="store_true", help="Rebuild and verify both editor responses")
    ap.add_argument("--tokenizer", help="Local tokenizer for --verify-paired. Includes trace, prompt and EOS.")
    a = ap.parse_args()
    if a.tokenizer and not a.verify_paired:
        ap.error("--tokenizer requires --verify-paired")
    print(json.dumps(recover(a.source, a.out, verify_paired=a.verify_paired, tokenizer=a.tokenizer)))
