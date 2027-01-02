"""Build a new CM split. Never mutate S7, reuse its held-out worlds or consult scores."""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys
import tempfile

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE / "cmd-dpo/scripts")]
import s7_dataset_screen as screen
from s7_dataset_report import amounts, retail_review, omitted_categories, LOCAL
from rtmed_s7_quality import weekday_conflict, compare, describe
from dual_readout import records, require, read, digest
from s7_supervision import full_audit
import review4060 as rev
from audit_data import audit
import s8_queries

OUT = screen.ROOT.parent / "rtmed_s8_1600"
REPORT = Path("runs/local4060/dual_v1/s8")
PROPOSALS = "ab42f70bdb1af8c557270c8e11b898f68e90e6e7b24bb5034e7d53491b2e283b"
GENERATION = "dual_qwen_s8_reconciled_1600"
START = 58000000


def save(path, obj):
    payload = (
        json.dumps(obj, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False)
        + "\n"
    ).encode()
    if path.exists():
        require(path.read_bytes() == payload, "Refusing to overwrite " + str(path))
    else:
        with path.open("xb") as f:
            f.write(payload)


def training():
    original = screen.records()
    changes = LOCAL / "proposals.json"
    require(digest(changes) == PROPOSALS, "Unexpected proposed changes")
    source = read(changes)
    require(source["parent"] == screen.MANIFEST and not source["applied"], "Parent")
    revisions = {
        r["id"]: r for r in source["changes"] if r["targets"] == ["pairs", "sft"]
    }
    require(len(revisions) == 4, "Wrong revision count")
    pairs = original[:1600]
    targets = {(t["domain"], t["seed"]): t for t in records(screen.ROOT / "sft.jsonl")}
    sft = []
    blocked = set().union(*(rev.signatures(x) for x in original[1600:]))
    for p in pairs:
        t = targets[p["domain"], p["seed"]]
        require(t["query"] == p["query"], "Unpaired inputs")
        if p["id"] in revisions:
            r = revisions.pop(p["id"])
            require(
                p["domain"] == "retail"
                and r["original"] == p["query"]
                and r["seed"] == p["seed"]
                and retail_review(p) == (r["reasons"], r["proposal"]),
                "Revision mismatch",
            )
            for row in [p, t]:
                row["query"] = r["proposal"]
                row["query_source"] = "s8_bundle_clarification"
                row["query_basis"] = "profile_and_optional_prefs"
        require(not amounts(p)[0] and not weekday_conflict(p), "Cost or date")
        if p["domain"] == "retail":
            require(retail_review(p) == ([], None), "Bound features " + p["id"])
            missed = omitted_categories(p)
            require(
                not missed
                or (
                    missed == ["printer"]
                    and "for my printer" in p["query"].lower()
                    and "cartridge" in p["query"].lower()
                ),
                "Category",
            )
        sig = rev.signatures(p)
        require(not blocked.intersection(sig), "Duplicate train or S7 overlap")
        blocked.update(sig)
        sft.append(t)
    require(not revisions and len(targets) == len(sft) == 1600, "Incomplete training")
    return pairs, sft, blocked


def heldout(blocked):
    rows = []
    for domain, n in (("travel", 179), ("retail", 141)):
        seed = START
        for _ in range(n):
            while True:
                inst = rev.world(domain, seed)
                seed += 1
                if inst is not None:
                    break
            row = {
                k: inst[k] for k in ("seed", "profile", "prefs", "kb", "system_prompt")
            }
            q = s8_queries.query(domain, row["seed"], row["profile"], row["prefs"])
            row.update(id=f"s8_{domain}_{seed-1}", domain=domain, query=q)
            sig = rev.signatures(row)
            require(not sig.intersection(blocked), "Holdout overlap")
            blocked.update(s for s in sig if s[0] != "query")
            require(not weekday_conflict(row), "Calendar")
            rows.append(row)
    return rows


def release(model, *, fix_dates=False, s10=False, s11=False, s12=False):
    from transformers import AutoTokenizer
    from cmdpo import data
    from cmdpo.evaluate import score_outputs

    out, report = OUT, REPORT
    if fix_dates:
        out, report = OUT.with_name("rtmed_s9_1600"), REPORT.with_name("s9")
    if s10 or s11 or s12:
        require(not fix_dates and sum((s10, s11, s12)) == 1, "Choose one release")
        if s12:
            import s12_repair as repair
        elif s11:
            import s11_repair as repair
        else:
            import s10_repair as repair
        out, report = repair.OUT, repair.REPORT
        pairs, sft, held, log = repair.build(model) if s11 or s12 else repair.build()
    else:
        pairs, sft, blocked = training()
        held = heldout(blocked)
    report.mkdir(exist_ok=True, parents=True)
    if fix_dates:
        from cm_dates import correct_dates

        correct_dates(pairs, sft, held, OUT)
    print("Verified parent and paired changes", flush=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        directory = Path(temp) / out.name
        directory.mkdir()
        hashes = {}
        for name, split in [("pairs", pairs), ("sft", sft), ("eval", held)]:
            path = directory / (name + ".jsonl")
            path.write_bytes(
                "".join(
                    json.dumps(x, ensure_ascii=False, sort_keys=True, allow_nan=False)
                    + "\n"
                    for x in split
                ).encode()
            )
            hashes[path.name] = digest(path)
        meta = dict(
            protocol="rtmed_v1",
            mode="minimal",
            generation=GENERATION,
            verifier="paper_order_v10",
            target_pairs=len(pairs),
            target_eval=len(held),
            by_domain=Counter(p["domain"] for p in pairs),
            target_reached=True,
            sha256=hashes,
            parent=screen.MANIFEST,
            proposal_sha256=PROPOSALS,
            training_edits=4,
            holdout_start=START,
            holdout_protocol="profile_templates_s8_v1",
            query_sources=Counter(p.get("query_source", "original") for p in pairs),
            trace_sources=Counter(t["trace_source"] for t in sft),
        )
        if fix_dates:
            require(
                hashes["eval.jsonl"]
                == read(OUT / "manifest.json")["sha256"]["eval.jsonl"],
                "Changed evaluation",
            )
            meta.update(
                generation="dual_qwen_s9_dates_1600",
                parent=digest(OUT / "manifest.json"),
                training_edits=2,
                inherited_retail_edits=4,
                training_revision="profile_duration_v1",
            )
        if s10 or s11 or s12:
            require(
                hashes["eval.jsonl"]
                == read(repair.PARENT / "manifest.json")["sha256"]["eval.jsonl"],
                "held-out drift",
            )
            save(report / "changes.json", log)
            meta.update(
                generation=repair.GEN,
                mode=(
                    "balanced_transit"
                    if s12
                    else ("matched_flights" if s11 else "matched_item_count")
                ),
                parent=repair.MANIFEST,
                training_edits=sum(bool(x["changed"]) for x in log),
                changes_sha256=digest(report / "changes.json"),
            )
            del meta["proposal_sha256"]
        save(directory / "manifest.json", meta)
        manifest = digest(directory / "manifest.json")
        print("Replaying labels and lengths", manifest, flush=True)
        verdict = audit(directory, str(model), 4096)
        require(
            verdict["ok"]
            and verdict["sha256"] == hashes
            and not any(verdict["stated_total_mismatches"].values()),
            str(verdict["errors"][:3]),
        )
        v = verdict["travel_verifier_sensitivity"]
        require(
            v["chosen_robustness_pass"] == 896 and v["rejected_robustness_pass"] == 0,
            "Travel sensitivity",
        )
        tok = AutoTokenizer.from_pretrained(model, local_files_only=True)
        refs = [rev.world(p["domain"], p["seed"])["gold"].render() for p in held]
        score = score_outputs(held, refs)
        require(
            score["pr"]
            == score["dr"]
            == score["by_domain"]["travel"]["robust_pr"]
            == 1,
            "Oracle",
        )
        sizes = [
            (
                len(data.prompt_ids(tok, p["system_prompt"], p["query"])),
                len(tok.encode(r, add_special_tokens=False)) + 1,
            )
            for p, r in zip(held, refs, strict=True)
        ]
        require(
            all(x + 2048 <= 8192 and y <= 2048 for x, y in sizes), "Eval truncation"
        )
        print("Replaying 4800 supervised sequences", flush=True)
        old = data.CHAT_KWARGS
        data.CHAT_KWARGS = {"enable_thinking": False}
        try:
            supervision = full_audit(tok, directory, manifest)
        finally:
            data.CHAT_KWARGS = old
        require(not supervision["pair_review_flags"], "Pair review")
        diagnostic = {}
        for d in ("travel", "retail"):
            group = [p for p in held if p["domain"] == d]
            train = [p for p in pairs if p["domain"] == d]
            diagnostic[d] = dict(
                held=describe(group), train=describe(train), pairs=compare(train)
            )
        result = dict(
            manifest=manifest,
            audit=verdict,
            supervision=supervision,
            diagnostic=diagnostic,
            eval_max_prompt=max(x for x, y in sizes),
            eval_max_target=max(y for x, y in sizes),
        )
        if s10 or s11 or s12:
            panel = repair.control_panel(tok, pairs)
            save(report / "matched.json", panel)
            result.update(
                matched=panel["summary"], matched_sha256=digest(report / "matched.json")
            )
        if out.exists():
            require(
                digest(out / "manifest.json") == manifest
                and all(digest(out / n) == h for n, h in hashes.items()),
                "Existing release changed",
            )
        else:
            directory.rename(out)
        save(report / "evidence.json", result)
        print(
            "Checked",
            manifest,
            json.dumps({k: v["held"] for k, v in diagnostic.items()}),
        )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", type=Path, default=screen.MODEL)
    ap.add_argument("--s9", action="store_true")
    ap.add_argument("--s10", action="store_true")
    ap.add_argument("--s11", action="store_true")
    ap.add_argument("--s12", action="store_true")
    args = ap.parse_args()
    release(args.model, fix_dates=args.s9, s10=args.s10, s11=args.s11, s12=args.s12)
