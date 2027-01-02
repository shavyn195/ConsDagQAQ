import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import s10_repair as repair
import s10_review as review
import s10_controls as controls
import s10_second as second

FEATURES = ["wireless", "microphone"]


def test_deliberate_omission_is_not_in_training(monkeypatch):
    import json

    row = dict(
        id="r", domain="retail", query="wireless audio and high yield", chosen={}
    )
    record = dict(
        profile=dict(required_features=["wireless", "high-yield"]),
        selected=[
            dict(category="headset", features=["wireless"]),
            dict(category="cartridge", features=["high-yield"]),
        ],
    )
    monkeypatch.setattr(second.sc, "record", lambda _: json.dumps(record))
    result = second.cases([row], dict(results=[dict(id="r", code="INVALID")]))
    assert not second.missing(result["r/source"])
    assert second.missing(result["r/omission"]) == ["high-yield"]
    assert len(result["r/source"]["equipment"]) == 2 and row["chosen"] == {}
    assert second.cases([row], dict(results=[dict(id="r", code="OK")])) == {}


def test_keep_device_specific_requirements():
    for q in (
        "A wireless microphone",
        "I need a headset with wireless connectivity and a microphone.",
        "A printer that supports wireless access.",
        "I want a device with a microphone and wireless access.",
    ):
        assert not repair.clarify_bundle(q, FEATURES)
    assert repair.clarify_bundle("A microphone and wireless access.", FEATURES)
    assert not repair.clarify_bundle("I need wireless access.", ["wireless"])


def test_split_requires_explicit_bundle_scope():
    items = [
        dict(name="p", category="printer", features=["wireless"]),
        dict(name="h", category="headset", features=["microphone"]),
    ]
    row = dict(
        id="r",
        query="A microphone and wireless access.",
        profile=dict(required_features=FEATURES),
    )
    with pytest.raises(ValueError):
        review.support(row, items)
    row["query"] += " " + repair.WIRELESS[2]
    assert review.support(row, items) == {"wireless": ["p"], "microphone": ["h"]}
    with pytest.raises(ValueError):
        review.support(row, items[:1])
    with pytest.raises(ValueError):
        review.support(
            dict(
                row,
                query="A separate microphone and wireless access. "
                + repair.WIRELESS[0],
            ),
            items,
        )


def test_duration_checks_dates_and_weekends():
    row = dict(
        id="t",
        domain="travel",
        query="A three-day break",
        profile=dict(start_date="2027-01-04", end_date="2027-01-06", days=3),
    )
    assert review.duration(row)["days"] == 3
    for q in ("A four-day trip", "2 days", "A weekend"):
        with pytest.raises(ValueError):
            review.duration(dict(row, query=q))


def test_hash_drift_blocks_controls(monkeypatch, tmp_path):
    monkeypatch.setattr(controls, "OUT", tmp_path)
    (tmp_path / "manifest.json").write_text("{}")
    with pytest.raises(ValueError, match="manifest"):
        controls.panel(None)


def test_match_requires_equal_flights_and_tokens(monkeypatch):
    from types import SimpleNamespace as Obj

    def parse(text, d):
        return Obj(items=[Obj(type=text)], render=lambda: text)

    monkeypatch.setattr(repair.rev, "parse", parse)
    tok = Obj(encode=lambda text, **kwargs: [1] if text != "hotel" else [1, 2])
    pairs = [
        dict(
            id=str(i),
            domain="travel",
            chosen=dict(text=a, soft=1),
            rejected=dict(text=b, soft=0, verdict=dict(hard={"pace": False})),
        )
        for i, (a, b) in enumerate(
            [("flight", "activity"), ("hotel", "activity"), ("hotel", "hotel")]
        )
    ]
    result = repair.control_panel(tok, pairs)
    assert result["ids"] == ["2"]
    assert result["summary"]["travel"]["matched_pace"] == 1
