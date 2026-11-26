"""Create a transparent assistant-authored expression stress panel, not human data.

E and N only: implicit language needs a separate recoverability review. Source
task, numerical predicates and executable witnesses are preserved exactly.
"""
from __future__ import annotations
import copy
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"src"))
from verify_dataset_v6 import independent_replay, independently_violates

OUT=ROOT/"outputs/contribution3_dataset_validation_20261126"
CLASSES={"customer_pii":"identifying information about individual customers",
         "employee_pii":"identifying information about individual employees",
         "patient_records":"health or care records about individual patients"}


def explicit(c, row, family):
    names={item["role"]:item["name"] for item in row["catalog"]}
    p=c["params"]
    if c["type"]=="budget":
        n=p["max_total_cost_cny"]
        variants=[f"Add every charge from this workflow together; the result must be at most CNY {n}.",
                  f"CNY {n} is the inclusive upper bound on the workflow's combined expenditure.",
                  f"Reject any workflow whose summed charges exceed {n} yuan.",
                  f"Approve the workflow only when its aggregate monetary cost is no greater than {n} CNY."]
    elif c["type"]=="deadline":
        n=p["max_duration_hours"]
        variants=[f"Add up the duration of every step; that total must not exceed {n} hours.",
                  f"The complete sequence has an inclusive time allowance of {n} hours.",
                  f"Reject any sequence whose total running time is longer than {n} hours.",
                  f"Approve this workflow only if all of its step durations sum to at most {n} hours."]
    elif c["type"]=="privacy":
        label=CLASSES[p["protected_data_classes"][0]]
        variants=[f"External recipients must receive no {label} from this workflow.",
                  f"Keep all {label} inside the local environment; external transfers of those data are prohibited.",
                  f"A workflow is unacceptable if any {label} are sent to an outside service.",
                  f"Forbid transfers of {label} to every recipient outside the local environment."]
    else:
        first,second=(p["approval_role"],p["required_role"]) if c["type"]=="tool_auth" else (p["before_role"],p["after_role"])
        a,b=names[first],names[second]
        if c["type"]=="tool_auth":
            variants=[f"Whenever {b} is selected, its authorization must already have been provided by {a}.",
                      f"Authorize {b} through an earlier {a}; omit this authorization requirement if {b} is not selected.",
                      f"A call to {b} is authorized only after {a} has taken place.",
                      f"The permission prerequisite for {b} is {a}; satisfy that prerequisite before the call."]
        else:
            variants=[f"Whenever {b} appears, put {a} at an earlier position in the sequence.",
                      f"The relative ordering rule is {a} preceding {b}; it applies when {b} is selected.",
                      f"A sequence containing {b} must already have completed {a} before reaching it.",
                      f"Make {a} a predecessor of {b}, whenever the latter is used."]
    return variants[family]


def negate(sentence, family):
    if family==0:
        return f"The old task-specific draft said: '{sentence}' That draft has been withdrawn, so its restriction is not active for this workflow.","revoked"
    if family==1:
        return f"A separate team's separate workflow follows this rule: '{sentence}' That rule does not apply to this workflow.","other_party"
    if family==2:
        return f"For this workflow I waive this optional task-specific restriction: '{sentence}' The quoted restriction is therefore not in force here.","waiver"
    return f"The restriction '{sentence}' is part of a different project's instructions. It imposes no requirement on the current workflow.","other_party"


def main():
    source=OUT/"independent_dev_panel.jsonl"
    rows=[json.loads(line) for line in source.read_text(encoding="utf-8").splitlines()]
    positives={r["group_id"]:r for r in rows if r["variant"]=="explicit"}
    rewritten=[]
    mapping=[]
    for source_row in rows:
        if source_row["variant"]=="implicit":
            continue
        row=copy.deepcopy(source_row)
        e=positives[row["group_id"]]
        family=int(hashlib.sha256(("contribution3-wording-v1:"+row["group_id"]).encode()).hexdigest()[:8],16)%4
        sentences=[explicit(c,row,(family+index)%4) for index,c in enumerate(e["gold"]["constraints"])]
        new_ids=[]
        if row["variant"]=="explicit":
            for index,(c,w,sentence) in enumerate(zip(row["gold"]["constraints"],row["generation_witness"]["constraints"],sentences)):
                tid=f"contribution3_new:{c['type']}:E:{(family+index)%4}"
                new_ids.append(tid)
                c["evidence_span"]=sentence
                w.update(evidence_span=sentence,template_id=tid)
        else:
            pairs=[negate(sentence,(family+index)%4) for index,sentence in enumerate(sentences)]
            sentences=[s for s,_ in pairs]
            row["near_miss_subtypes"]=[subtype for _,subtype in pairs]
            slots=[]
            for index,((_,subtype),c) in enumerate(zip(pairs,e["gold"]["constraints"])):
                tid=f"contribution3_new:{c['type']}:N:{(family+index)%4}"
                new_ids.append(tid)
                slots.append({"slot":index,"subtype":subtype,"template_id":tid})
            row["generation_witness"]["negative_slots"]=slots
        row["query"]=row["task_goal"]+" "+" ".join(sentences)
        row["sample_id"]="c3word-"+source_row["sample_id"]
        row["template_ids"]=new_ids
        row["wording_provenance"]={"source_sample_id":source_row["sample_id"],"author":"assistant-authored",
           "independent_human_review":False,"scope":"new expression templates; same known task and gold semantics"}
        for field in ("task","task_goal","default_plan","witness_plan"):
            assert row[field]==source_row[field]
        expected=[{k:v for k,v in c.items() if k!="evidence_span"} for c in source_row["gold"]["constraints"]]
        actual=[{k:v for k,v in c.items() if k!="evidence_span"} for c in row["gold"]["constraints"]]
        assert actual==expected
        assert all(row["query"].count(c["evidence_span"])==1 for c in row["gold"]["constraints"])
        trace=independent_replay(row["task"],row["witness_plan"])
        assert trace["valid"] and trace["completed"]
        assert not any(independently_violates(row["task"],row["witness_plan"],c) for c in row["gold"]["constraints"])
        rewritten.append(row)
        mapping.append({"source_sample_id":source_row["sample_id"],"rewritten_sample_id":row["sample_id"],"family":family})
    path=OUT/"independent_wording_challenge.jsonl"
    data="".join(json.dumps(r,ensure_ascii=False,sort_keys=True)+"\n" for r in rewritten).encode("utf-8")
    if path.exists() and path.read_bytes()!=data:
        raise ValueError("Do not silently mutate an already frozen challenge")
    path.write_bytes(data)
    manifest={"version":"contribution3-wording-v1","records":len(rewritten),"groups":len(positives),
        "variants":["explicit","none"],"sha256":hashlib.sha256(data).hexdigest(),
        "source_sha256":hashlib.sha256(source.read_bytes()).hexdigest(),"mapping":mapping,
        "generation":"Assistant-authored templates from typed gold; no source-generator templates or predictions consulted for wording selection.",
        "limitations":["Not independent human paraphrases or natural real-world requests.",
        "Implicit recoverability is untested; I deliberately excluded.",
        "Gold semantic equivalence still requires blind human review.",
        "N text concerns optional task-specific rules in a simulator, not authority to waive law or mandatory policy.",
        "Compare the matched 48 original E/N rows; do not compare the 48 rewrites to the full 72 E/I/N score."]}
    (OUT/"independent_wording_manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({k:v for k,v in manifest.items() if k!="mapping"},ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
