"""Bind the corrected CM data to a complete, independently replayed 5090 screening."""

from hashlib import sha256
import json
from pathlib import Path
import re
from s9_link import L, D, LOCAL, PROBE, SCRATCH, SAFE, link, run, check, read, digest
from cm_data_review import verify_screen, save
from cm_data_link import LOCAL as PREV
from cm_dates import EDITS
from s7_dataset_screen import record

DIAGNOSTIC = "0a5a1f137dd4fae43bbee130a1e18bddb20089c95d02274ada1e813fa08f24c2"


def validate_rows(rows):
    for r in rows:
        q = r["query"].casefold()
        if r["domain"] == "travel":
            check("couple of days" not in q, "Relative duration")
            if r["seed"] in EDITS:
                check(EDITS[r["seed"]][1] in q, "Missing clarification")
            continue
        items = json.loads(record(r))["selected"]
        categories = {i["category"] for i in items}
        check(len(categories) == len(items), "Repeated category")
        for pattern, cat in [
            (r"audio|headphones|earphones|sound|earbuds", "headset"),
            (r"gaming|video game", "console"),
            (r"printing suppl|ink\b|toner", "cartridge"),
        ]:
            check(
                not re.search(pattern, q) or cat in categories,
                "Missing " + cat + " " + r["id"],
            )
        if re.search(
            r"wireless (?:noise|microphone|audio|head|sound)|(?:microphone|audio|headset|sound|noise.cancelling) (?:gear |equipment )?with wireless",
            q,
        ):
            check(
                any(
                    s["category"] == "headset" and "wireless" in s["features"]
                    for s in items
                ),
                "Audio binding",
            )


def review(cmd, sftp, approval):
    diagnostic = PREV / "decision.json"
    check(digest(diagnostic) == DIAGNOSTIC, "Incomplete S7/S8 evidence")
    checks = link.hashes(
        {D + "/" + k: (PREV / k).read_bytes() for k in read(diagnostic)["hashes"]}
    )
    for k, v in read(diagnostic)["hashes"].items():
        check(digest(PREV / k) == v, k)
    source = {
        L + "/" + k: Path("scripts", k).read_bytes().replace(b"\r\n", b"\n")
        for k in (
            "s7_dataset_screen.py",
            "cm_screen_s9.py",
            "train_s7_5090.py",
            "train_s8_5090.py",
        )
    }
    for k in ("audit_data.py", "s8_queries.py"):
        source[L + "/" + k] = (
            Path("cmd-dpo/scripts", k).read_bytes().replace(b"\r\n", b"\n")
        )
    checks += link.hashes(source)
    sha = cmd(
        f"""set -eu
for f in {D}/{{worker,screen,wording}}.rc {L}/screen.rc;do test "$(cat "$f")" = 0;done
sha256sum --quiet -c {L}/s9.sha256
sha256sum --quiet -c - <<'END'
{checks.decode()}END
sha256sum {L}/screen.json"""
    ).split()[0]
    path = LOCAL / "screen.json"
    if not path.exists():
        tmp = path.with_suffix(".incoming")
        sftp.get(link.BASE + "/" + L + "/screen.json", str(tmp))
        check(digest(tmp) == sha, "Transfer")
        tmp.replace(path)
    check(
        digest(path) == sha and digest(LOCAL / "evidence.json") == run.EVIDENCE,
        "Screen or audit changed",
    )
    payload = read(path)
    result = verify_screen(
        payload,
        sha256(source[L + "/s7_dataset_screen.py"]).hexdigest(),
        run.DATA,
        run.MANIFEST,
    )
    rows = [json.loads(l) for l in (run.DATA / "pairs.jsonl").read_bytes().splitlines()]
    validate_rows(rows)
    summary = dict(
        manifest=run.MANIFEST,
        evidence=run.EVIDENCE,
        screen=sha,
        diagnostic=DIAGNOSTIC,
        counts=result["counts"],
        review=save(LOCAL / "review.json", result),
    )
    key = save(LOCAL / "decision.json", summary)
    print(json.dumps(summary), key, flush=True)
    if approval:
        check(approval == key, "Review mismatch")
        launch(cmd, sftp, diagnostic, key, sha)


def launch(cmd, sftp, diagnostic, key, sha):
    files = {
        L
        + "/train_s9_5090.py": Path("scripts/train_s9_5090.py")
        .read_bytes()
        .replace(b"\r\n", b"\n"),
        L + "/decision.json": (LOCAL / "decision.json").read_bytes(),
        L + "/diagnostic.json": diagnostic.read_bytes(),
    }
    checks = link.hashes(files)
    guard = (
        SAFE
        + f"""
test ! -e {L}/run.pid
test ! -e {L}/run.rc
test ! -e {L}/run.log
test ! -e runs/rtx5090_v1/main/{run.TAG}
test ! -e {PROBE} && test ! -L {PROBE} || exit 91
test ! -e {SCRATCH}
sha256sum --quiet -c {L}/s9.sha256
echo "{sha}  {L}/screen.json" | sha256sum --quiet -c -
flock -n runs/rtx5090_v1/gpu.lock true
test -z "$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)"
"""
    )
    cmd(guard + f"mkdir {L}/approved")
    for k, b in files.items():
        link.put(sftp, link.BASE + "/" + k, b)
    link.put(sftp, link.BASE + "/" + L + "/approved/files.sha256", checks)
    cmd(
        guard
        + f"""
sha256sum --quiet -c {L}/approved/files.sha256
mkdir {SCRATCH}
ln -sT {SCRATCH} {PROBE}
nohup bash -c 'python -u {L}/train_s9_5090.py --review {key}; rc=$?; echo "$rc" > {L}/run.rc; exit "$rc"' </dev/null >{L}/run.log 2>&1 &
echo "$!" >{L}/run.pid
sleep 3"""
    )
