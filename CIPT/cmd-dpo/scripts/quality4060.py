"""Read-only model-data QA. Never promote a robustness subset to the primary manifest."""
from collections import Counter
import json
from pathlib import Path

import _bootstrap
from audit_data import edit_profile
from cmdpo import retail, schema, synthesis, verifier
from local4060_rtmed import Local, TOK, QUOTAS, WEIGHTS, eligible, replay, write


def inspect(pair):
    travel = pair["domain"] == "travel"
    mod = schema if travel else retail
    inst = (synthesis if travel else retail).build_instance(pair["seed"])
    kb = inst["kb"]
    win, lose = [mod.parse_plan(pair[side]["text"])[0] for side in ("chosen", "rejected")]
    issues = []
    if travel:
        v = verifier.verify_travel(win, inst["profile"], kb, validation="robustness")
        if not v.feasible:
            issues.extend(v.reasons or ["robustness_failure"])
    prices = [float(kb[synthesis.TYPE_TABLE[x.type] if travel else "products"][x.db_lookup_key]["price"])
              for x in win.items]
    if abs(sum(prices) - win.total_stated_cost) > 1e-5:
        issues.append("winner_total_differs_from_database")
    if any(abs(x.stated_price-p) > 1e-5 for x, p in zip(win.items, prices)):
        issues.append("winner_item_price_differs_from_database")
    return dict(id=pair["id"], issues=issues, edits=edit_profile(win, lose),
                winner_total=win.total_stated_cost, database_total=round(sum(prices), 2))


def main():
    from transformers import AutoTokenizer
    root = Path("data/processed/cmdpo/local4060_v2")
    identity = json.loads((root / "experiment.identity.json").read_text(encoding="utf8"))
    if identity["weights"] != WEIGHTS or identity["targets"] != QUOTAS:
        raise ValueError("Unexpected source run")
    tok = AutoTokenizer.from_pretrained(TOK, local_files_only=True)
    report = {}
    for domain in QUOTAS:
        issues, reasons, details = Counter(), Counter(), []
        for i, f in enumerate(sorted((root / "raw" / domain).glob("*.json"))):
            if f.stem != f"{i:07d}":
                raise ValueError(f"Missing raw input before {f}")
            row = json.loads(f.read_text(encoding="utf8"))
            verified = replay(row, domain, identity["world_seed"]+i, Local(tok))
            reason = eligible(verified, tok)
            reasons[reason] += 1
            if reason == "accepted":
                audit = inspect(verified["pair"])
                issues.update(audit["issues"])
                details.append(audit)
        report[domain] = dict(trials=sum(reasons.values()), paper=len(details),
                              robust_price_checked=sum(not r["issues"] for r in details),
                              issues=dict(issues), reasons=dict(reasons), details=details)
        print(domain, {k: v for k, v in report[domain].items() if k != "details"})
    write(root / "quality_snapshot.json", report)


if __name__ == "__main__":
    main()
