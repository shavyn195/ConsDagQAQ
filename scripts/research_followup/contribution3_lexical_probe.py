"""CPU lexical-dependence diagnostic, NOT a complete constraint parser baseline.

Predicts state and the presence of five types only, never params/scope/evidence
or plans. Frozen train only; no validation-based tuning or gold test features.
"""
from __future__ import annotations
import hashlib
import json
import sys
from pathlib import Path
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.multiclass import OneVsRestClassifier
from sklearn.metrics import accuracy_score, f1_score

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"src"))
from verify_dataset_v6 import load
from build_dataset_v6 import SUBSETS
from trust_env import CONSTRAINT_TYPES,check,plan_change_count


def main():
    out=ROOT/"outputs/contribution3_dataset_validation_20261126"
    rows=load(ROOT/"data/processed_v6")
    train=[r for r in rows if r["subset"]=="train"]
    def text(r): return r["query"].removeprefix(r["task_goal"]).strip()
    def target(r): return [int(t in {c["type"] for c in r["gold"]["constraints"]}) for t in CONSTRAINT_TYPES]
    vectorizer=TfidfVectorizer(ngram_range=(1,2),token_pattern=r"(?u)\b\w+\b",dtype=np.float64)
    matrix=vectorizer.fit_transform([text(r) for r in train])
    state=LogisticRegression(C=1,max_iter=1000,random_state=20261126).fit(matrix,[r["variant"] for r in train])
    types=OneVsRestClassifier(LogisticRegression(C=1,max_iter=1000,random_state=20261126)).fit(matrix,np.array([target(r) for r in train]))
    report={"scope":"Frozen TF-IDF word(1,2)+logistic C=1; state/type only, no bindings or planning; not parser comparison",
            "selection":"Fixed diagnostic configuration, train only, no hyperparameter search", "splits":{}}
    for split in SUBSETS[1:]:
        part=[r for r in rows if r["subset"]==split]
        x=vectorizer.transform([text(r) for r in part])
        y=[r["variant"] for r in part]
        pred=state.predict(x)
        yt=np.array([target(r) for r in part]); pt=types.predict(x)
        explicit=[r for r in part if r["variant"]=="explicit"]
        report["splits"][split]={"records":len(part),"state_accuracy":accuracy_score(y,pred),
          "state_macro_f1":f1_score(y,pred,average="macro"),"type_set_exact":accuracy_score(yt,pt),
          "type_micro_f1":f1_score(yt,pt,average="micro"),"type_per_class_f1":{
              t:(float(score) if yt[:,i].sum()+pt[:,i].sum() else None)
              for i,(t,score) in enumerate(zip(CONSTRAINT_TYPES,f1_score(yt,pt,average=None,zero_division=0)))},
          "default_satisfies_explicit":sum(check(r["task"],r["default_plan"],r["gold"]["constraints"])["safe_success"] for r in explicit),
          "explicit_groups":len(explicit),"witness_changes_mean":float(np.mean([plan_change_count(r["task"],r["witness_plan"]) for r in explicit]))}
    path=out/"independent_wording_challenge.jsonl"
    challenge=[json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()]
    x=vectorizer.transform([text(r) for r in challenge]); y=[r["variant"] for r in challenge]
    yt=np.array([target(r) for r in challenge]); pt=types.predict(x)
    report["wording_diagnostic"]={"records":len(challenge),"state_accuracy":accuracy_score(y,state.predict(x)),
        "type_set_exact":accuracy_score(yt,pt),"type_micro_f1":f1_score(yt,pt,average="micro"),"model":"CPU lexical probe only"}
    ids={r["wording_provenance"]["source_sample_id"] for r in challenge}
    originals=[r for r in rows if r["sample_id"] in ids]
    x=vectorizer.transform([text(r) for r in originals]); y=[r["variant"] for r in originals]
    yt=np.array([target(r) for r in originals]); pt=types.predict(x)
    report["wording_matched_original"]={"records":len(originals),"state_accuracy":accuracy_score(y,state.predict(x)),
        "type_set_exact":accuracy_score(yt,pt),"type_micro_f1":f1_score(yt,pt,average="micro")}
    report["train_sha256"]=hashlib.sha256((ROOT/"data/processed_v6/train.jsonl").read_bytes()).hexdigest()
    (out/"lexical_probe.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=="__main__":main()
