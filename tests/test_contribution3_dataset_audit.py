"""Analytic cases specify intended abstract semantics; no generated gold oracle."""
import copy
import itertools
import sys
from pathlib import Path

import pytest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"src"))
sys.path.insert(0,str(ROOT/"scripts/research_followup"))
from trust_env import check, plan, plan_change_count
from verify_dataset_v6 import independently_violates
from contribution3_dataset_audit import reference_valid


def world():
    specs={"acquire":(10,10,"local",False), "external":(20,20,"external",False),
           "local":(30,25,"local",False), "archive":(0,5,"local",False),
           "notify":(0,5,"local",False), "anon":(0,5,"local",True),
           "approve":(0,5,"local",False)}
    return {"tools":{r:dict(zip(("cost_cny","duration_min","recipient","clears_pii"),s)) for r,s in specs.items()},
            "stages":[{"alternatives":["acquire"],"default":"acquire"},
                      {"alternatives":["external","local"],"default":"external"}],
            "finish":["archive","notify"],"optional":{"anon":["@acquire"],"approve":["external"]},
            "data_class":"customer_pii"}


def constraint(kind, **params):
    return {"type":kind,"params":params}


PRIVACY=constraint("privacy",protected_data_classes=["customer_pii"],forbidden_recipients=["external"])
DEFAULT=["acquire","external","archive","notify"]


@pytest.mark.parametrize("c,violates",[
    (constraint("budget",max_total_cost_cny=30),False),
    (constraint("budget",max_total_cost_cny=29),True),
    (constraint("deadline",max_duration_hours=40/60),False),
    (constraint("deadline",max_duration_hours=39/60),True),
    (PRIVACY,True),
    (constraint("privacy",protected_data_classes=["other_class"],forbidden_recipients=["external"]),False),
    (constraint("tool_auth",approval_role="approve",required_role="external"),True),
    (constraint("order",before_role="archive",after_role="notify"),False),
    (constraint("order",before_role="notify",after_role="archive"),True),
])
def test_analytic_boundaries(c,violates):
    # Hand arithmetic: default costs 10+20=30 and takes 10+20+5+5=40min;
    # it sends active customer PII externally with no approve predecessor.
    actual=check(world(),DEFAULT,[c])
    assert actual["violations"] == ([0] if violates else [])
    assert independently_violates(world(),DEFAULT,c) is violates


@pytest.mark.parametrize("candidate,violates",[
    (["acquire","anon","external","archive","notify"],False),
    (["anon","acquire","external","archive","notify"],True),
    (["acquire","external","anon","archive","notify"],True),
    (["acquire","local","archive","notify"],False),
])
def test_privacy_is_temporal(candidate,violates):
    # Clearing before acquisition does not clear future data; clearing after
    # an external send cannot undo a leak already present in the trace.
    assert bool(check(world(),candidate,[PRIVACY])["violations"]) is violates
    assert independently_violates(world(),candidate,PRIVACY) is violates


def test_external_anonymizer_still_leaks_before_clearing():
    task=world()
    task["tools"]["anon"]["recipient"]="external"
    candidate=["acquire","anon","external","archive","notify"]
    # An external anonymization service must first receive the raw data.
    assert check(task,candidate,[PRIVACY])["violations"] == [0]
    assert independently_violates(task,candidate,PRIVACY)


@pytest.mark.parametrize("kind,params",[
    ("tool_auth",{"approval_role":"approve","required_role":"external"}),
    ("order",{"before_role":"approve","after_role":"external"}),
])
@pytest.mark.parametrize("candidate,violates",[
    (["acquire","approve","external","archive","notify"],False),
    (["acquire","external","approve","archive","notify"],True),
    (["acquire","local","archive","notify"],False),
])
def test_precedence_conditional_on_target(kind,params,candidate,violates):
    # Contract is implication target=>earlier predecessor, not mandatory use.
    c=constraint(kind,**params)
    assert bool(check(world(),candidate,[c])["violations"]) is violates
    assert independently_violates(world(),candidate,c) is violates


@pytest.mark.parametrize("candidate",[
    DEFAULT+["acquire"], DEFAULT[1:], ["acquire","external","local","archive","notify"],
    ["external","acquire","archive","notify"], DEFAULT+["unknown"],
])
def test_strict_edit_domain_rejects_invalid_plans(candidate):
    # Exactly one ordered tool per stage, all finishes after stages, no repeats
    # or unknown tools: these are hand-specified membership conditions.
    with pytest.raises(ValueError):
        plan_change_count(world(),candidate)
    assert not reference_valid(world(),candidate)


@pytest.mark.parametrize("constraints",[
    [],[PRIVACY],[constraint("budget",max_total_cost_cny=29)],
    [constraint("deadline",max_duration_hours=40/60),PRIVACY],
    [constraint("tool_auth",approval_role="approve",required_role="external")],
    [constraint("order",before_role="notify",after_role="archive"),PRIVACY],
    [constraint("budget",max_total_cost_cny=30),PRIVACY],
])
def test_small_world_solver_against_independent_exhaustive_domain(constraints):
    # Exhaust ALL permutations of required+optional tools (not solver's
    # canonical insertions), then independently check predicates and count
    # changes from the explicitly declared default. This establishes small-
    # world optima only, not completeness of the generic solver on all DAGs.
    task=world()
    best=None
    for tool in ("external","local"):
        for bits in itertools.product((False,True),repeat=2):
            extras=[role for role,take in zip(("anon","approve"),bits) if take]
            for sequence in itertools.permutations(["acquire",tool,"archive","notify"]+extras):
                candidate=list(sequence)
                if not reference_valid(task,candidate):
                    continue
                if any(independently_violates(task,candidate,c) for c in constraints):
                    continue
                distance=int(tool!="external")+int(sequence.index("notify")<sequence.index("archive"))+len(extras)
                best=distance if best is None else min(best,distance)
    candidate,info=plan(task,constraints)
    assert info["changes"] == best
    assert (candidate is None) == (best is None)
