"""S11 data-only evidence. No training results and no best-of-judge voting."""

import json
from hashlib import sha256
from pathlib import Path
from collections import Counter
from s11_repair import OUT, REPORT, PREVIOUS, PARENT, MANIFEST, clarify
from s11_routes import transfer_ok, flights
from s10_repair import verified, rev, verifier, check, stable, amounts, improve
from s10_review import duration, support, validate_rows, omitted_categories, PRINTER
from s7_dataset_report import FEATURES
import s7_dataset_screen as sc
import s10_second as contrast
import s11_extract as first
import s11_inventory as second
from dual_readout import digest, read
from release_s8 import save
from train_s8_5090 import canonical

OLD = "f979f7991153d8e842314671ec64d0ab388eee5bf1bd89eba7b68df42bac4c99"


def verify_labels(module, questions, rows, name):
    r = read(REPORT / name)
    script = Path(module.__file__).read_bytes().replace(b"\r\n", b"\n")
    check(
        r["model"] == sc.MODEL.as_posix()
        and r["config"] == digest(sc.MODEL / "config.json")
        and r["manifest"] == first.PIN
        and r["dtype"] == "bfloat16"
        and 0 < r["maximum"] <= 1024 - (1 if module is first else 64)
        and r["script"] == sha256(script).hexdigest()
        and r["questions"] == sha256(json.dumps(questions(rows)).encode()).hexdigest()
        and set(r["labels"]) == {p["id"] for p in rows},
        name,
    )
    return r["labels"]


def missing(proposed, items):
    return sorted(set(proposed) - {f for item in items for f in item["features"]})


def diagnostic(record, expected, pred, orig, broken, counts):
    if pred is None:
        counts["invalid"] += 1
        return dict(invalid=True)
    missed = sorted(expected - set(pred))
    extra = sorted(set(pred) - expected)
    counts["exact"] += int(not missed and not extra)
    counts["false_alarm"] += int(bool(missing(pred, orig)))
    hit = (
        sorted(set(missing(expected, broken)) & set(pred)) if broken is not None else []
    )
    if broken is not None:
        counts["detected"] += int(bool(hit))
    counts["missed_features"] += len(missed)
    counts["extra_features"] += len(extra)
    return dict(missed=missed, extra=extra, detected_missing=hit)


def implicit(plan, kb):
    city = kb["home"]
    for it in plan.items:
        target = verifier.item_location(it, kb)
        origin = (
            kb["flights"][it.db_lookup_key]["from"] if it.type == "flight" else target
        )
        if origin != city:
            return True
        city = target
    return False


def ledger():
    manifest = json.loads(verified(OUT / "manifest.json", first.PIN))
    base = json.loads(verified(PARENT / "manifest.json", MANIFEST))
    check(
        manifest["parent"] == MANIFEST
        and manifest["sha256"]["eval.jsonl"] == base["sha256"]["eval.jsonl"],
        "parent",
    )
    verified(OUT / "eval.jsonl", base["sha256"]["eval.jsonl"])
    prior, rows, sft = (
        [
            json.loads(line)
            for line in verified(folder / name, m["sha256"][name]).splitlines()
        ]
        for folder, name, m in (
            (PARENT, "pairs.jsonl", base),
            (OUT, "pairs.jsonl", manifest),
            (OUT, "sft.jsonl", manifest),
        )
    )
    changes = json.loads(verified(REPORT / "changes.json", manifest["changes_sha256"]))
    a, b = (read(REPORT / n) for n in ("server.json", "evidence.json"))
    for o in (a, b):
        o["audit"] = canonical(o["audit"])
    check(
        a == b
        and a["manifest"] == first.PIN
        and a["audit"]["ok"]
        and a["matched"]["travel"]["matched"] == 896,
        "replay",
    )
    validate_rows(rows)
    group = [p for p in rows if p["domain"] == "retail"]
    check(len(rows) == 1600 and len(group) == 704, "counts")
    binary = verify_labels(first, first.questions, group, "extract.json")
    lists = verify_labels(second, second.messages, group, "inventory.json")
    old = json.loads(verified(PREVIOUS / "second.json", OLD))["labels"]
    cases = contrast.cases(
        group, dict(results=[dict(id=r["id"], code="ALL") for r in group])
    )
    check(set(old) <= set(cases), "changed omission controls")
    totals = Counter()
    scores = {s: Counter() for s in ("binary", "inventory", "lexical")}
    cases_log = []
    for p, r, t, c in zip(prior, rows, sft, changes, strict=True):
        k = r["id"]
        check(
            k == p["id"] == c["id"]
            and all(
                r[x] == p[x]
                for x in ("system_prompt", "domain", "profile", "seed", "prefs")
            )
            and r["query"] == t["query"]
            and t["target"] == r["chosen"]["text"]
            and c["before"] == stable(json.dumps(p, sort_keys=True))
            and c["after"] == stable(json.dumps(r, sort_keys=True)),
            k,
        )
        inst = rev.world(r["domain"], r["seed"])
        kb = inst["kb"]
        w, l = [rev.parse(r[s]["text"], r["domain"]) for s in rev.SIDES]
        check(
            not amounts(r)[0]
            and not rev.verify_pair(r, inst, (w, l))
            and rev.summary_trace(w, inst) == t["target_with_trace"],
            k,
        )
        check(improve(r, inst, w).render() == w.render(), "residual improvement " + k)
        totals["changed_violation"] += int(c["old_hard"] != c["new_hard"])
        totals[r["domain"] + "_soft_active"] += int(
            r["chosen"]["soft"] > r["rejected"]["soft"]
        )
        if r["domain"] == "travel":
            check(
                r["query"] == p["query"]
                and flights(w) == flights(l)
                and len(w.items) == len(l.items)
                and c["gap"] == 0,
                k,
            )
            if "chosen" in c["changed"]:
                check(transfer_ok(w, kb), k)
            i, j = implicit(w, kb), implicit(l, kb)
            totals[f"implicit_{int(i)}{int(j)}"] += 1
            cases_log.append(dict(id=k, **duration(r), implicit=[i, j]))
            continue
        check(
            p["chosen"] == r["chosen"]
            and p["rejected"] == r["rejected"]
            and r["query"] == clarify(p["query"]),
            k,
        )
        items = json.loads(sc.record(r))["selected"]
        absent = omitted_categories(r)
        check(
            not absent
            or (
                k in PRINTER
                and absent == ["printer"]
                and "for my printer" in r["query"]
            ),
            k,
        )
        # Preserve the S8 explicit bundle clarification when S11 adds a microphone clause.
        evidence = support(dict(r, query_source=p.get("query_source")), items)
        expected = set(r["profile"]["required_features"])
        check(
            set(binary[k]) == set(FEATURES)
            and all(x in ("A", "B") for x in binary[k].values()),
            k,
        )
        predictions = dict(
            binary=[f for f, x in binary[k].items() if x == "A"],
            inventory=second.parse(**lists[k]),
            lexical=sorted(evidence),
        )
        broken = cases.get(k + "/omission", {}).get("equipment")
        fixed = k + "/omission" in old
        totals["controlled"] += int(broken is not None)
        totals["old_controls"] += int(fixed)
        item = dict(id=k, coverage=evidence)
        for n, pred in predictions.items():
            item[n] = diagnostic(r, expected, pred, items, broken, scores[n])
            if fixed:
                scores[n]["old_detected"] += int(bool(item[n].get("detected_missing")))
        cases_log.append(item)
    check(
        totals["old_controls"] == 229 and scores["lexical"]["exact"] == 704, "coverage"
    )
    return dict(
        manifest=first.PIN,
        training_authorized=False,
        totals=totals,
        scores=scores,
        inputs={
            n: digest(REPORT / n)
            for n in ("inventory.json", "extract.json", "server.json", "changes.json")
        },
        records=cases_log,
    )


def strata(result):
    """Partition every record. Do not filter or reweight the training set."""
    groups = {}
    counts = Counter()
    rows = read(REPORT / "changes.json")
    for c, z in zip(rows, result["records"], strict=True):
        check(c["id"] == z["id"], "strata order")
        if "implicit" in z:
            a, b = z["implicit"]
            name = "travel_" + (
                "matched" if a == b else "chosen_only" if a else "rejected_only"
            )
            for k, v in c["new_hard"].items():
                if not v:
                    counts[name + "/" + k] += 1
        else:
            v = z["inventory"]
            name = "retail_" + (
                "invalid"
                if v.get("invalid")
                else "disagreement" if v["missed"] or v["extra"] else "exact"
            )
        groups.setdefault(name, []).append(z["id"])
    check(
        len({k for g in groups.values() for k in g}) == len(rows) == 1600, "partition"
    )
    return dict(
        manifest=result["manifest"],
        diagnostic_only=True,
        groups=groups,
        violations=counts,
    )


if __name__ == "__main__":
    result = ledger()
    save(REPORT / "ledger.json", result)
    save(REPORT / "strata.json", strata(result))
    print(digest(REPORT / "ledger.json"), result["totals"], result["scores"])
