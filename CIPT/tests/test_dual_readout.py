import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
import dual_readout as audit


def test_kept_and_raw_have_separate_budgets():
    r = audit.budget("retail", 704, 187, 10629)
    assert r["gap"] == 517 and r["remaining_cap"] == 5371
    assert r["required_fraction"] == pytest.approx(517/5371)
    r = audit.budget("travel", 895, 394, 20000)
    assert r["insufficient_even_at_full_yield"] and r["required_fraction"] is None
    with pytest.raises(ValueError):
        audit.budget("travel", 895, 896, 20000)


def test_both_replays_must_be_complete(tmp_path):
    for trial in ("first", "repeat"):
        folder = tmp_path/trial
        folder.mkdir()
        src = folder/"source"
        src.write_bytes(b"raw")
        report = folder/"report.json"
        report.write_text(json.dumps({"sha256": {"source": audit.digest(src)}}))
    cert = tmp_path/"verified.json"
    signed = dict(report=audit.digest(report), pilot=False, review_only=True)
    cert.write_text(json.dumps(signed))
    audit.verify_files(tmp_path)
    src.write_bytes(b"changed")
    with pytest.raises(ValueError, match="Changed file"):
        audit.verify_files(tmp_path)
    src.write_bytes(b"raw")
    (tmp_path/"first"/"extra").touch()
    with pytest.raises(ValueError, match="Unbound"):
        audit.verify_files(tmp_path)
    cert.write_text(json.dumps(dict(signed, pilot=True)))
    with pytest.raises(ValueError, match="full joint"):
        audit.verify_files(tmp_path)
