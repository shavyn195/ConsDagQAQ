from pathlib import Path
import sys
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import rtmed_s7_quality as q


def trip(start, end, query="Plan a long weekend away."):
    return dict(domain="travel",id=start,query=query,
                profile=dict(start_date=start,end_date=end,days=3))


def test_calendar_conflict_only_without_any_weekend_day():
    assert q.weekday_conflict(trip("2027-09-08","2027-09-10"))
    assert not q.weekday_conflict(trip("2027-09-09","2027-09-11"))
    assert not q.weekday_conflict(trip("2027-09-12","2027-09-14"))
    assert not q.weekday_conflict(trip("2027-09-08","2027-09-10","Plan a short trip."))
    with pytest.raises(ValueError, match="date range"):
        q.weekday_conflict(trip("2027-09-08","2027-09-13"))


def test_near_neighbour_counts_each_row_once():
    assert q.similar_rows(["Plan a quiet trip."]*3+["go to the beach"]) == 3
    assert q.similar_rows(["a b c d e f g", "A B C D E F!"]) == 2
    assert q.similar_rows(["a b c d e f g", "A B C D E"]) == 0


def test_secondary_breakdown_keeps_all_failures_and_order():
    held=[trip("2027-09-08","2027-09-10"),trip("2027-09-09","2027-09-11"),
          dict(domain="retail",query="Bundle please",id="shop")]
    rows=[dict(id=h["id"],domain=h["domain"],response="invalid") for h in held]
    out=q.slices(held,rows)
    assert out["full"]["n"]==3 and out["without_weekday_conflicts"]["n"]==2
    assert out["weekday_conflicts"]["n"]==out["travel_without_weekday_conflicts"]["n"]==1
    assert all(x["pr"]==x["dr"]==0 for x in out.values())
    with pytest.raises(ValueError,match="order"):
        q.slices(held,rows[::-1])
