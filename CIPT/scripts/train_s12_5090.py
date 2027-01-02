"""CM S12 only. Require reviewed data, server replay and unchanged stop flags."""

from pathlib import Path
import argparse
import json
import shutil
import subprocess
from train_s8_5090 import digest, require, run_checked, LOCK, canonical

TAG = "rtmed_s12_1600"
LOG = Path("logs/rtx5090_v1") / TAG
DATA = Path("data/processed/rtx5090_v1") / TAG
CONF = LOG / "rtx5090/device.yaml"
MANIFEST = "d64d832519253b1c248929cda32cf6048c12f1eba20ce9d12f910c4fff527004"
PARENT = "c990611efcf909a69de2f96e4c3aa73cbc1d23d41559e8d80efa62ae5211d16a"


def read(p):
    return json.loads(p.read_bytes())


def validate(d, meta):
    require(
        d["manifest"] == MANIFEST
        and meta["parent"] == PARENT
        and meta["generation"] == "dual_qwen_s12_transit_balanced_1600"
        and meta["target_pairs"] == 1600
        and meta["target_eval"] == 320
        and meta["target_reached"] is True
        and meta["by_domain"] == dict(travel=896, retail=704)
        and meta["verifier"] == "paper_order_v10"
        and set(meta["sha256"]) == {"pairs.jsonl", "sft.jsonl", "eval.jsonl"},
        "wrong dataset",
    )
    require(
        d["changed_winners"] == d["changed_hard"] == 0
        and d["matched_travel"] == 896
        and d["retail_supported"] == 704
        and d["supervision"] == 4800
        and d["held"] == 320
        and set(d["strata"]) == {"2/3", "2/4", "3/4", "3/5"}
        and all(x["10"] == x["01"] for x in d["strata"].values())
        and sum(sum(x.values()) for x in d["strata"].values()) == 896
        and d["reviewed"] == d["flags"]
        and d["unresolved"] == 0,
        "review incomplete",
    )


def guard(key):
    require(
        all(
            (LOG.parent / k / "STOP").is_file()
            for k in (
                "rtmed_s9_1600",
                "rtmed_s8_1600",
                "cipt_after_s7",
                "s7_data_audit_v1",
            )
        ),
        "missing hold",
    )
    require(
        not any(
            p.exists()
            for p in (
                LOG / "STOP",
                LOG / "review/STOP",
                DATA / "PAUSE",
                LOG.parent / "launch/STOP_AFTER_PHASE",
                LOG.parent / "launch/dual.cancel",
            )
        ),
        "Stopped",
    )
    require((LOG / "review/review.rc").read_text().strip() == "0", "incomplete review")
    require(shutil.disk_usage(".").free > 4 * 2**30, "reserve 4 GiB")
    require(
        digest(LOG / "decision.json") == key
        and digest(DATA / "manifest.json") == MANIFEST,
        "unapproved release",
    )
    d = read(LOG / "decision.json")
    meta = read(DATA / "manifest.json")
    validate(d, meta)
    for k, h in meta["sha256"].items():
        require(digest(DATA / k) == h, k)
    for k, h in d["evidence"].items():
        require(digest(LOG / k) == h, k)
    subprocess.run(
        ["sha256sum", "--quiet", "-c", str(LOG / "training.sha256")], check=True
    )
    return meta


def compare(a):
    v = read(LOG / "evidence.json")
    require(
        v["manifest"] == MANIFEST
        and not v["supervision"]["pair_review_flags"]
        and canonical(v["audit"]) == canonical(a),
        "audit mismatch",
    )
    print("S12 supervision and labels match", MANIFEST, flush=True)


if __name__ == "__main__":
    import fcntl

    ap = argparse.ArgumentParser()
    ap.add_argument("--review", required=True)
    args = ap.parse_args()
    with LOCK.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run_checked(
            MANIFEST,
            DATA,
            LOG,
            TAG,
            CONF,
            lambda _: guard(args.review),
            LOG / "audit_data.py",
            compare_audit=compare,
        )
