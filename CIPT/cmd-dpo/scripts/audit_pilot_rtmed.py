"""Rebuild pilot data offline, without issuing a formal training manifest."""
from collections import Counter
import hashlib
import json
from statistics import median
from types import SimpleNamespace

from pilot_rtmed import ROOT
from prepare_rtmed import propose, data, retail, synthesis
from cmdpo import schema, verifier
from cmdpo.data import prompt_ids
from audit_data import edit_profile, token_distance


def audit(root, tok, *, partial=False):
    pairs, sft, metrics = [], [], []
    report = {"split": "development", "mode": "minimal", "domains": {}}
    digest = hashlib.sha256()
    for domain in ("travel", "retail"):
        reasons, usage, quality = Counter(), {"draft": Counter(), "editor": Counter()}, Counter()
        violations = {"draft": Counter(), "editor": Counter()}
        distances = []
        for index in range(100):
            batch, offset = divmod(index, 10)
            path = root / f"batch_{batch:02d}" / "raw" / domain / f"{offset:07d}.json"
            if partial and not path.exists():
                continue
            raw = path.read_bytes()
            digest.update(raw)
            r = json.loads(raw)
            seed = 16350000 + index
            if (r["seed"], r["domain"], r.get("mode", "minimal")) != (seed, domain, "minimal"):
                raise ValueError(path)
            calls = r.get("calls", [])
            draft = SimpleNamespace(model="qwen-max")
            editor = SimpleNamespace(model=r.get("editor_model"))
            if calls and (r["model"] != draft.model or r.get("editor_thinking")):
                raise ValueError(path)
            if calls:
                if report.setdefault("editor_model", editor.model) != editor.model:
                    raise ValueError(path)
            v = propose(domain, seed, draft, editor_client=editor, replay=calls, offline=True)
            if v["status"] != r["status"] or len(calls) != len(v.get("calls", [])):
                raise ValueError(path)
            reasons[v["status"]] += 1
            quality["draft_calls"] += int(len(calls) >= 2)
            quality["editor_calls"] += int(len(calls) >= 3)
            quality["response_failures"] += sum("failure" in c for c in calls)
            for who, count in r["api_usage"].items():
                usage[who].update(count)
            travel = domain == "travel"
            parse = schema.parse_plan if travel else retail.parse_plan
            verify = verifier.verify_travel if travel else retail.verify_retail
            if len(calls) >= 2:
                world = (synthesis if travel else retail).build_instance(seed)
                for key, call in zip(("draft", "editor"), calls[1:]):
                    plan, err = parse(call["response"].strip())
                    if err:
                        violations[key]["parse_error"] += 1
                        continue
                    result = verify(plan, world["profile"], world["kb"])
                    for constraint, ok in result.hard.items():
                        if not ok:
                            violations[key][constraint] += 1
            if r["status"] != "accepted":
                continue
            if any(json.loads(json.dumps(v[k])) != r[k] for k in ("pair", "sft")):
                raise ValueError(path)
            p = v["pair"]
            pairs.append(p)
            sft.append(v["sft"])
            texts = [p[k]["text"] for k in ("chosen", "rejected")]
            win, lose = [parse(t)[0] for t in texts]
            profile = edit_profile(win, lose)
            if domain == "travel":
                w = synthesis.build_instance(seed)
                robust = verifier.verify_travel(win, w["profile"], w["kb"], validation="robustness")
                quality["robust_winners"] += int(robust.feasible)
                profile["robust"] = robust.feasible
                profile["strict_reasons"] = robust.reasons
            ids = tok(texts + [v["sft"]["target_with_trace"]], add_special_tokens=False)["input_ids"]
            n = len(prompt_ids(tok, p["system_prompt"], p["query"]))
            longest = n + max(map(len, ids)) + 1
            quality["over_4096"] += int(longest > 4096)
            quality["one_item"] += int(profile["items"] == 1)
            quality["winner_total_mismatch"] += int(v["stated_total_mismatch"]["winner"])
            distances.append(token_distance(*ids[:2]))
            metrics.append(dict(id=p["id"], **profile, token_distance=distances[-1], longest=longest))
        report["domains"][domain] = dict(worlds=sum(reasons.values()), reasons=dict(reasons),
            usage=usage, quality=quality, violations=violations, median_token_distance=median(distances) if distances else None)
    report["source_sha256"] = digest.hexdigest()
    if not partial:
        for name, rows in [("dev_pairs", pairs), ("dev_sft", sft), ("dev_edits", metrics)]:
            data.write_jsonl(root / (name + ".jsonl"), rows)
        (root / "dev_report.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    return report


if __name__ == "__main__":
    import sys
    from transformers import AutoTokenizer
    tokenizer = AutoTokenizer.from_pretrained("models/.hf_home/tokenizer-Qwen3-4B-Instruct-2507", local_files_only=True)
    print(json.dumps(audit(ROOT, tokenizer, partial="--partial" in sys.argv)))
