import sys
from pathlib import Path
from types import SimpleNamespace as Obj
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import s11_routes as routes
import s11_repair as repair
import s11_extract as extract
import s11_inventory as inventory
import s11_review as review
from collections import Counter


def test_request_scope_and_unambiguous_mic():
    q = "Could I get a microphone with high-yield printing supplies?"
    altered = repair.clarify(q)
    assert "headset" in altered and "high-yield cartridges" in altered
    assert repair.clarify(altered) == altered
    assert repair.clarify("A recyclable printing supply.") == "A recyclable cartridge."
    with pytest.raises(ValueError):
        repair.clarify("I must have a separate microphone.")
    assert (
        repair.clarify("I need a headset with a microphone.")
        == "I need a headset with a microphone."
    )


def test_extractors_are_blind_to_winners_and_requirements():
    row = dict(id="row", query="Streaming and noise cancellation")
    for fn in (inventory.messages, extract.questions):
        assert fn([row]) == fn(
            [dict(row, chosen="abc", profile="secret", rejected="xyz")]
        )
    assert len(extract.questions([row])) == 10


def test_duplicate_or_incomplete_inventory_is_not_a_pass():
    assert inventory.parse("portable,offline-play", "stop") == [
        "offline-play",
        "portable",
    ]
    for txt, finish in [
        ("portable", "length"),
        ("mic", "stop"),
        ("portable,portable", "stop"),
        ("", "stop"),
    ]:
        assert inventory.parse(txt, finish) is None
    stats = Counter()
    review.diagnostic({}, {"portable"}, None, [], [], stats)
    assert stats == {"invalid": 1}


def test_missing_control_requires_identifying_actual_loss():
    counts = Counter()
    full = [dict(features=["portable"]), dict(features=["streaming"])]
    expected = {"streaming", "portable"}
    review.diagnostic({}, expected, ["streaming", "wireless"], full, full[1:], counts)
    assert counts["detected"] == 0 and counts["false_alarm"] == 1
    review.diagnostic({}, expected, ["portable"], full, full[1:], counts)
    assert counts["detected"] == 1


def test_transit_checks_origin_and_hotel_night(monkeypatch):
    monkeypatch.setattr(routes.verifier, "item_location", lambda x, kb: x.city)
    kb = dict(
        home="H",
        flights={"a": dict(**{"from": "H"}), "b": dict(**{"from": "B"})},
        travel_time={"H|H": 0, "A|B": 75, "A|A": 0, "B|B": 0},
    )
    plan = Obj(
        items=[
            Obj(
                type="flight",
                db_lookup_key="a",
                day=1,
                start_time="08:00",
                end_time="10:00",
                city="A",
            ),
            Obj(type="hotel", day=1, start_time=None, end_time=None, city="A"),
            Obj(
                type="flight",
                db_lookup_key="b",
                day=2,
                start_time="07:14",
                end_time="09:14",
                city="H",
            ),
        ]
    )
    assert not routes.transfer_ok(plan, kb)
    assert review.implicit(plan, kb)
    plan.items[-1].start_time = "07:15"
    assert routes.transfer_ok(plan, kb)


def test_mismatch_or_lost_pace_cannot_pass(monkeypatch):
    r = dict(n=896, equal_flights=896, equal_tokens=896)
    monkeypatch.setattr(repair, "summarize", lambda *_: dict(summary=dict(travel=r)))
    pairs = [
        dict(
            domain="travel",
            profile=dict(eta=eta),
            rejected=dict(verdict=dict(hard=dict(pace=False))),
        )
        for eta in (2, 3)
    ]
    repair.control_panel(None, pairs)
    with pytest.raises(ValueError, match="pace"):
        repair.control_panel(None, pairs[:1])
    for col in ("equal_flights", "equal_tokens"):
        r[col] -= 1
        with pytest.raises(ValueError, match="unmatched"):
            repair.control_panel(None, pairs)
        r[col] += 1
