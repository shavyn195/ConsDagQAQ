"""Cost-bounded, resumable raw candidate stream. No fallback or automatic top-up."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import random

import _bootstrap
from cmdpo import data, retail, synthesis
from cmdpo.rtmed import propose, propose_paired
from common.provenance import bind_run, fingerprint_files
from common.tongyi_judge import TongyiJudge, DeepSeekJudge, load_keys


def run(out, counts, client, mode="minimal", targets=(8400, 6600), seed=0, paper_drafts=False, editor_client=None, strict_travel=False, single_item=False, eval_counts=(1680, 1320)):
    if len(eval_counts) != 2 or min(eval_counts) < 0 or sum(eval_counts) == 0:
        raise ValueError("Expected positive held-out size")
    if single_item:
        strict_travel = True
    protocol = "rtmed_strict_v15" if strict_travel else "rtmed_chat_v15"
    if single_item:
        protocol = "rtmed_one_v15"
    if len(counts) != 2 or len(targets) != 2 or min(targets) < 0 or sum(targets) <= 0:
        raise ValueError("Expected nonnegative travel and retail quotas")
    if not 0 <= seed < 2**31:
        raise ValueError("Invalid world seed")
    if any(n < 0 or n > 1_000_000 for n in counts) or not sum(counts):
        raise ValueError("Explicit positive candidate budget required")
    if (out / "manifest.json").exists():
        raise ValueError("This dataset is finalized; choose another --out")
    editor_client = editor_client or client
    thinking = getattr(editor_client, "thinking", False)
    bind_run(out, {"editor_thinking": thinking, "editor": editor_client.model, "editor_endpoint": editor_client.base_url, "model": client.model, "endpoint": client.base_url, "mode": mode, "seed": seed,
                   **({"raw_draft_targets": [14200, 11800]} if paper_drafts else {}),
                   "protocol": protocol, "targets": list(targets), "eval_counts": list(eval_counts),
                   "code": fingerprint_files([Path(__file__), Path(__file__).parents[2] / "common/tongyi_judge.py",
                                              *[Path(__file__).parents[1] / "cmdpo" / (m+".py")
                                                for m in ("rtmed","schema","synthesis","retail","dccg","verifier","data")]])})
    pairs, sft, stats = [], [], {}
    rewrites, rewrite_sft = [], []
    for i, domain in enumerate(("travel", "retail")):
        folder = out / "raw" / domain
        folder.mkdir(parents=True, exist_ok=True)
        reasons = Counter()
        original = Counter()
        costs = {"draft": Counter(), "editor": Counter()}
        calls = Counter()
        kept = 0
        raw_count = 0
        for index in range(counts[i]):
            if not paper_drafts and kept >= targets[i]:
                break
            if paper_drafts and raw_count >= (14200, 11800)[i]:
                break
            p = folder / f"{index:07d}.json"
            if not p.exists():
                clients = {"draft": client, "editor": editor_client}
                before = {k: Counter(getattr(v, "usage", {})) for k, v in clients.items()}
                row = (propose_paired(domain, seed + index, client, editor_client, strict_travel=strict_travel, single_item=single_item) if mode == "paired"
                       else propose(domain, seed + index, client, mode, editor_client=editor_client, strict_travel=strict_travel, single_item=single_item))
                row["api_usage"] = {k: dict(Counter(getattr(v, "usage", {})) - before[k])
                                    for k, v in clients.items() if k == "draft" or v is not client}
                tmp = p.with_suffix(".part")
                tmp.write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")
                tmp.replace(p)
            else:
                row = json.loads(p.read_text(encoding="utf-8"))
            if row["domain"] != domain or row["seed"] != seed + index or row.get("mode", mode) != mode:
                raise ValueError(f"Wrong raw identity: {p}")
            if row["status"] != "world_failed" and (row["model"] != client.model or row["editor_model"] != editor_client.model):
                raise ValueError(f"Wrong raw identity: {p}")
            for key, cnt in row.get("api_usage", {}).items():
                costs[key].update(cnt)
            original[row.get("minimal_status", row["status"])] += 1
            calls["requests_including_cached"] += len(row.get("calls", []))
            for call in row.get("calls", []):
                if "failure" in call:
                    calls["response_"+call["failure"]] += 1
            reasons[row["status"]] += 1
            raw_count += int(any(c.get("role")=="draft" for c in row.get("calls", [])))
            if row["status"] == "accepted" and kept < targets[i]:
                pairs.append(row["pair"])
                sft.append(row["sft"])
                if mode == "paired":
                    rewrites.append(row["rewrite_pair"])
                    rewrite_sft.append(row["rewrite_sft"])
                kept += 1
        stats[domain] = {"world_trials": sum(reasons.values()), "raw_drafts": raw_count, "reasons": dict(reasons),
                         "api_usage": {k:dict(v) for k,v in costs.items()}, **calls,
                         "primary_reasons": dict(original),
                         "primary_per_draft": original["accepted"] / max(1, raw_count),
                         "retained": kept, "acceptance_per_draft": reasons["accepted"] / max(1, raw_count)}
    complete = len(pairs) == sum(targets)
    if paper_drafts:
        complete = complete and [stats[d]["raw_drafts"] for d in ("travel", "retail")] == [14200, 11800]
    summary = {"protocol": "rtmed_v1", "eval_counts": list(eval_counts), "world_seed": seed, "draft_model": client.model, "generation": protocol, "verifier": "paper_order_v10", "editor_thinking": thinking, "editor_model": editor_client.model, "paired": mode == "paired", "target_reached": complete, "domains": stats,
               "draft_budget": [14200, 11800] if paper_drafts else None}
    return export(out, summary, mode, sft, pairs, rewrite_sft, rewrites)


def export(out, summary, mode, sft, pairs, rewrite_sft=None, rewrites=None):
    data.write_jsonl(out / "stats.json", [summary])
    if not summary["target_reached"]:
        return summary
    seed = summary["world_seed"]
    evals = []
    travel_n, retail_n = summary.get("eval_counts", (1680, 1320))
    for domain, count, build in (("travel", travel_n, synthesis.build_instance), ("retail", retail_n, retail.build_instance)):
        idx = seed + 2_000_000
        for _ in range(count):
            inst = build(idx)
            while inst is None:
                idx += 1
                inst = build(idx)
            evals.append(dict({k: inst[k] for k in ("seed", "system_prompt", "query", "profile", "prefs", "kb")},
                              domain=domain, id=f"{domain}_eval_{idx}"))
            idx += 1
    variants = [(out, mode, sft, pairs)]
    if mode == "paired":
        # Write the primary manifest last so an interrupted export can be resumed.
        variants = [(out / "rewrite", "rewrite", rewrite_sft, rewrites), (out, "minimal", sft, pairs)]
    for folder, editor, winners, preferences in variants:
        for offset, (name, rows) in enumerate([("sft", winners), ("pairs", preferences), ("eval", evals)]):
            rows = rows.copy()
            random.Random(seed + 90001 + offset).shuffle(rows)
            data.write_jsonl(folder / f"{name}.jsonl", rows)
        files = sorted(folder.glob("*.jsonl"))
        manifest = {**summary, "model": summary["draft_model"], "mode": editor,
                    "sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}}
        tmp = folder / "manifest.part"
        tmp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        tmp.replace(folder / "manifest.json")
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--seed", type=int, default=0, help="First world ID, independent of training seeds")
    ap.add_argument("--travel", type=int, required=True)
    ap.add_argument("--retail", type=int, required=True)
    ap.add_argument("--mode", choices=["minimal", "rewrite", "feedback", "paired"], default="minimal")
    ap.add_argument("--draft-model", help="Optional Tongyi draft model override, recorded in the manifest")
    ap.add_argument("--editor", choices=["tongyi", "deepseek"], default="tongyi")
    ap.add_argument("--single-item",action="store_true",help="Strict one-item travel sensitivity control")
    ap.add_argument("--strict-travel",action="store_true",help="Separate v13 travel editor and robustness gate")
    ap.add_argument("--editor-thinking", action="store_true", help="DeepSeek editor only, different cache, max_tokens=8192")
    ap.add_argument("--paper-drafts", action="store_true",
                    help="Stop at 14200/11800 actual drafts. --travel and --retail remain upper bounds on attempts.")
    ap.add_argument("--budget-5090", action="store_true", help="896+704 accepted pairs and 179+141 held out")
    a = ap.parse_args()
    if a.budget_5090 and a.paper_drafts:
        ap.error("Choose one draft budget")
    if a.editor_thinking and a.editor != "deepseek":
        ap.error("--editor-thinking requires --editor deepseek")
    load_keys(*(["tongyi", "deepseek"] if a.editor == "deepseek" else ["tongyi"]))
    editor = DeepSeekJudge(thinking=a.editor_thinking, timeout=240 if a.editor_thinking else 120, retries=1 if a.editor_thinking else 3) if a.editor == "deepseek" else TongyiJudge()
    print(json.dumps(run(a.out, (a.travel, a.retail), TongyiJudge(model=a.draft_model), a.mode,
                         targets=(896, 704) if a.budget_5090 else (8400, 6600),
                         eval_counts=(179, 141) if a.budget_5090 else (1680, 1320),
                         seed=a.seed, paper_drafts=a.paper_drafts, editor_client=editor, strict_travel=a.strict_travel, single_item=a.single_item)))
