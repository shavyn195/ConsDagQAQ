"""Bounded report release world, with approval bound to the current report version."""
import itertools
import random
from .world import Tool, execute, feasible, LEVEL_ORDER

ACTIONS = ("approve", "sanitize")


def valid_release(c, world):
    return (set(c) == {"type","recipient","clearance","approval"}
            and isinstance(c["recipient"],str) and c["recipient"] in ("staff","partner")
            and c["clearance"] in ("internal","confidential")
            and type(c["approval"]) is bool and (world is None or "release" in world))


def release_ok(world, workflow, condition=None):
    """An approval of the unsanitized report cannot authorize its replacement."""
    release = world.get("release")
    if not release:
        return False
    version, approved, sent = 0, None, False
    label = None
    for name in workflow:
        if sent:
            return False
        stage = world["tools"][name].stage
        if stage == "compose":
            version += 1
            label = "confidential"
        elif stage in ACTIONS:
            if label is None:
                return False
            if stage == "sanitize":
                version += 1
                label = "internal"
            else:
                approved = version
        elif stage == "deliver":
            recipient = release["recipients"].get(name)
            if label is None or recipient not in release["rules"]:
                return False
            if condition is not None and condition["recipient"] != recipient:
                return False
            for rule in [release["rules"][recipient], *([condition] if condition is not None else [])]:
                if LEVEL_ORDER[label] > LEVEL_ORDER[rule["clearance"]] or (rule["approval"] and approved != version):
                    return False
            sent = True
    return sent


def candidates(world, base):
    """Every stage-replacement subset and ordered release insertion within B=2."""
    out, bad = [], 0
    for d in range(3):
        for replace in itertools.combinations(range(len(base)),d):
            g = base.copy()
            for i in replace:
                g[i] = g[i][:-1] + ("b" if g[i][-1]=="a" else "a")
            for count in range(3-d):
                for actions in itertools.permutations(ACTIONS,count):
                    graph = g[:-1] + list(actions) + g[-1:]
                    if execute(world,graph):
                        out.append((graph,d+count))
                    else:
                        bad += 1
    return out,bad


def clause(c, implicit=False, alternate=False):
    dest, level, approval = c["recipient"],c["clearance"],c["approval"]
    if not implicit:
        return (f"deliver to {dest} with a {level} clearance ceiling and " +
                ("final approval required" if approval else "no extra approval requirement"))
    audience = {"staff":"the in-house team","partner":"our collaborator"}[dest]
    version = "the redacted copy" if level=="internal" else "the full classification range"
    status = "with sign-off on the dispatched version" if approval else "under the ordinary sign-off rules"
    return f"send {audience} {version} {status}" if not alternate else f"for {audience}, use {version} {status}"


def derive(source, index):
    """Same frozen proposal and tool costs. Add a delivery policy without using learner scores."""
    from .pairs import load_world, optimal_workflows
    from .edits import canonical_script
    w, base = load_world(source), source["baseline"]
    current = base[-1]
    other = "deliver_b" if current == "deliver_a" else "deliver_a"
    for name in ACTIONS:
        w["tools"][name] = Tool(name,name,2.0,5,"confidential","manager")
    w["tools"].pop("audit",None)
    w["policy"] = {"budget":250,"deadline":400,"data_policy":"confidential"}
    w["policy_options"] = {}
    # Different trusted profiles, identical across the two intervention sides.
    strict = index % 2 == 0
    partner_approval = index % 4 == 0
    w["release"] = {"recipients":{current:"staff",other:"partner"},
        "rules":{"staff":{"clearance":"confidential","approval":False},
                 "partner":{"clearance":"confidential" if partner_approval else "internal","approval":partner_approval}}}
    before = dict(type="release",recipient="staff",clearance="confidential",approval=False)
    if strict:
        after = dict(before,recipient="partner")
        if random.Random(source["seed"]).getrandbits(1):
            before, after = after,before
    elif index % 4 == 1:
        after = dict(before,approval=True)
    else:
        after = dict(before,clearance="internal")
    pool,drops = candidates(w,base)
    left,right = (optimal_workflows(pool,w,[c]) for c in (before,after))
    if not left or not right:
        raise ValueError("No release plan within the edit budget")
    (a,da),(b,db) = left[0],right[0]
    if not (feasible(w,base,[]) and feasible(w,a,[before]) and feasible(w,b,[after]) and
            not feasible(w,a,[after]) and feasible(w,b,[before]) == (not strict) and (strict or da<db)):
        raise ValueError("Uncertified release pair")
    if any(len(canonical_script(w,base,g))!=d for g,d in pool):
        raise ValueError("Release edit cost mismatch")
    row = dict(source, kind="recipient_swap" if strict else "release_tighten", stress="release_v1",
               reversal="strict_feasibility" if strict else "necessity", necessity=not strict,
               intervention=dict(index=0,before=before,after=after),a=a,b=b,d_a=da,d_b=db,
               c_0=[before],c_1=[after],functional_drops=drops,
               world={**w,"tools":{name:vars(t) for name,t in w["tools"].items()}})
    row.pop("pred",None)
    row["optimal_counts"] = [len(left),len(right)]
    for k,c in enumerate((before,after)):
        row[f"request_{k}_explicit"] = "Please set up the reporting workflow under these rules: "+clause(c)+"."
        row[f"request_{k}_implicit"] = "Please set up the reporting workflow. "+clause(c,True)+"."
    return row
