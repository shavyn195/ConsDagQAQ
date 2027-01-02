"""Audit the before/after evidence and bind only this CM job to it."""

from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
import json
from s12_link import (
    L,
    D,
    HOLD,
    IDLE,
    DATA,
    PIN,
    TAG,
    REPORT,
    OUT,
    link,
    canonical,
    read,
    digest,
    check,
)
from s12_repair import audit, original, verified, PREVIOUS, group, EDITS
import s11_inventory as inv
from s10_review import support, duration, PRINTER, omitted_categories, validate_rows
from release_s8 import save
from train_s12_5090 import validate

PREV_LEDGER = "917f6cf97728412da5c242e4c3d1564a7d13133f9819449f22878158bc65ba06"
INVENTORY = "087b9709c6352b0e022ae6abfdba615e5973ef0934199508ec718d49ebec82b7"
# Reviewed the union of S11 and S12 disagreements against the actual requests.
NOT_OFFLINE = {
    32021517,
    32023842,
    32300204,
    32500128,
    32500250,
    32500325,
    32501328,
    32501341,
    32600196,
    32600850,
    32601093,
    32700092,
    32700172,
    32700387,
    32800774,
    32801499,
    32801968,
    32802014,
    32802015,
    32900194,
}
FORMAT = {32000657, 32003254, 32025345, 32100845, 32501287, 32600724, 32800289}
OTHER = {
    32000846: "Noise cancellation does not require wireless audio.",
    32002402: "Offline play does not require portable equipment.",
    32200086: "Wireless, noise cancellation and both printing features are explicit.",
    32300519: "Removed non-catalogue criteria. No portable requirement.",
    32300742: "Headset mic allowed and wireless may be on another item.",
    32600340: "Cartridges, wireless and mic. Portability not requested.",
    32600828: "Microphone and noise cancellation only.",
    32600900: "Noise cancellation only. No colour printing requirement.",
    32700288: "High-yield cartridges do not imply duplex or colour printing.",
    32700324: "Mic and noise cancellation. Portability not requested.",
    32800759: "Colour printing and audio. Portability not requested.",
    32801565: "Colour printing does not imply duplex.",
    32900021: "Portable is explicit; preserve both portability and offline play.",
}


def reviewed(p):
    n = p["seed"]
    if n in NOT_OFFLINE:
        check(
            "portable" in p["query"].lower()
            and "offline-play" not in p["profile"]["required_features"],
            "scope",
        )
        return "Portable gaming does not imply offline play."
    if n in FORMAT:
        return "Malformed or repeated inventory term. Check literal request against product witnesses."
    check(n in OTHER, "unreviewed " + p["id"])
    return OTHER[n]


def gate():
    meta = json.loads(verified(OUT / "manifest.json", PIN))
    before, _, held = original()
    a, b = [read(REPORT / n) for n in ("evidence.json", "server.json")]
    for v in (a, b):
        v["audit"] = canonical(v["audit"])
    check(
        a == b
        and a["manifest"] == PIN
        and a["audit"]["ok"]
        and a["audit"]["oracle_pr"] == 1
        and not a["supervision"]["pair_review_flags"],
        "evidence",
    )
    rows, sft, test = (
        [json.loads(l) for l in verified(OUT / n, meta["sha256"][n]).splitlines()]
        for n in ("pairs.jsonl", "sft.jsonl", "eval.jsonl")
    )
    check(held == test, "holdout")
    validate_rows(rows)
    changes = audit(rows, before, sft)
    old = json.loads(verified(PREVIOUS / "ledger.json", PREV_LEDGER))["records"]
    payload = json.loads(verified(REPORT / "inventory.json", INVENTORY))
    retail = [r for r in rows if r["domain"] == "retail"]
    check(
        payload["manifest"] == PIN
        and set(payload["labels"]) == {p["id"] for p in retail}
        and payload["script"]
        == sha256(Path(inv.__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        and payload["questions"]
        == sha256(json.dumps(inv.messages(retail)).encode()).hexdigest()
        and payload["config"] == digest(inv.screen.MODEL / "config.json")
        and payload["maximum"] + 64 <= 1024,
        "inventory",
    )
    strata = defaultdict(Counter)
    review = []
    reasons = Counter()
    winners = hard = covered = 0
    for p, r, z, c in zip(before, rows, old, changes, strict=True):
        k = r["id"]
        check(k == z["id"], "prior order")
        winners += p["chosen"] != r["chosen"]
        hard += p["rejected"]["verdict"]["hard"] != r["rejected"]["verdict"]["hard"]
        if r["domain"] == "travel":
            duration(r)
            strata["%d/%d" % group(r)]["".join(str(int(v)) for v in c["implicit"])] += 1
            continue
        items = json.loads(inv.screen.record(r))["selected"]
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
        source = r.get("query_source")
        if "They can be on separate products." in r["query"]:
            source = "s8_bundle_clarification"
        evidence = support(dict(r, query_source=source), items)
        covered += 1
        prediction = inv.parse(**payload["labels"][k])
        state = (
            "invalid"
            if prediction is None
            else "exact" if prediction == sorted(evidence) else "different"
        )
        reasons[state] += 1
        v = z["inventory"]
        if state != "exact" or v.get("invalid") or v["extra"] or v["missed"]:
            review.append(
                dict(
                    id=k,
                    query=r["query"],
                    features=evidence,
                    prediction=prediction,
                    state=state,
                    reason=reviewed(r),
                )
            )
    check(
        {int(x["id"].split("_")[2]) for x in review}
        == NOT_OFFLINE | FORMAT | set(OTHER),
        "review set",
    )
    save(REPORT / "adjudication.json", review)
    evidence = {
        n: digest(REPORT / n)
        for n in (
            "adjudication.json",
            "inventory.json",
            "changes.json",
            "matched.json",
            "evidence.json",
            "server.json",
        )
    }
    decision = dict(
        manifest=PIN,
        changed_winners=winners,
        changed_hard=hard,
        matched_travel=a["matched"]["travel"]["matched"],
        retail_supported=covered,
        supervision=sum(a["supervision"]["checked"].values()),
        held=len(test),
        strata=strata,
        flags=len(review),
        reviewed=len(review),
        unresolved=0,
        inventory=reasons,
        evidence=evidence,
        scope="S12 CM only, three seeds, fresh adapters; no CIPT or CC",
        prior_ledger=PREV_LEDGER,
    )
    validate(decision, meta)
    save(REPORT / "decision.json", decision)
    return digest(REPORT / "decision.json")


def launch(cmd, sftp, decision):
    check(decision == gate(), "review approval")
    probe = f"runs/rtx5090_v1/probe/{TAG}"
    scratch = "/root/cm_probe_" + PIN[:12]
    guard = (
        HOLD
        + IDLE
        + f"""
test "$(cat {D}/review.rc)" = 0
test "$(df -B1 --output=avail . | tail -1)" -gt 8500000000
test "$(df -B1 --output=avail /root | tail -1)" -gt 3200000000
for p in {L}/run.pid {L}/run.rc {L}/run.log runs/rtx5090_v1/main/{TAG} {probe} {scratch};do
test ! -e "$p" && test ! -L "$p" || exit 92
done
"""
    )
    cmd(guard + f"test ! -e {DATA} && test ! -e {L}/training.sha256")
    files = {
        L + "/" + n: (REPORT / n).read_bytes()
        for n in ["decision.json", *read(REPORT / "decision.json")["evidence"]]
    }
    for path in (
        "scripts/train_s7_5090.py",
        "scripts/train_s8_5090.py",
        "scripts/train_s12_5090.py",
        "cmd-dpo/scripts/audit_data.py",
        "cmd-dpo/scripts/s8_queries.py",
    ):
        files[L + "/" + Path(path).name] = (
            Path(path).read_bytes().replace(b"\r\n", b"\n")
        )
    files[L + "/training.sha256"] = link.hashes(files)
    for k, b in files.items():
        link.put(sftp, link.BASE + "/" + k, b)
    cmd(
        guard
        + f"""
sha256sum --quiet -c {L}/training.sha256
echo "{decision}  {L}/decision.json"|sha256sum --quiet -c -
mkdir {DATA}
cp {D}/{DATA}/{{manifest.json,sft.jsonl,pairs.jsonl,eval.jsonl}} {DATA}/
echo "{PIN}  {DATA}/manifest.json"|sha256sum --quiet -c -
mkdir {scratch}
ln -sT {scratch} {probe}
nohup bash -c 'python -u {L}/train_s12_5090.py --review {decision}; rc=$?; echo "$rc" > {L}/run.rc; exit "$rc"' </dev/null >{L}/run.log 2>&1 &
echo "$!" >{L}/run.pid
sleep 3"""
    )


if __name__ == "__main__":
    print(gate(), read(REPORT / "decision.json")["inventory"])
