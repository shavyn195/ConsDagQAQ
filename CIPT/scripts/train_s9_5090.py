"""CM S9 only. Never reuse S8 adapters; require signed-off screening and exact audit replay."""
import json
from pathlib import Path
import shutil
from cm_screen_s9 import DATA, LOG, TAG, MANIFEST, EVIDENCE, digest, require
from train_s8_5090 import canonical, run_checked, LOCK

CONF=LOG/"rtx5090/device.yaml"
D=LOG.parent/"cm_data_first_v1"


def read(p):
    return json.loads(p.read_bytes())


def guard(approval):
    require(digest(LOG/"decision.json")==approval, "Unapproved review")
    decision=read(LOG/"decision.json")
    require(decision["manifest"]==MANIFEST==digest(DATA/"manifest.json") and
        decision["evidence"]==EVIDENCE==digest(LOG/"evidence.json") and
        decision["screen"]==digest(LOG/"screen.json") and
        decision["diagnostic"]==digest(LOG/"diagnostic.json"),"Changed review inputs")
    require(all((p/"STOP").exists() for p in (LOG.parent/"cipt_after_s7",LOG.parent/"s7_data_audit_v1"))
        and (D/"hold").samefile(LOG.parent/"rtmed_s8_1600/STOP"),"Missing hold")
    require(all(p.read_text().strip()=="0" for p in (D/"screen.rc", D/"wording.rc", D/"worker.rc",LOG/"screen.rc")),"Incomplete review")
    require(not any(p.exists() for p in (LOG/"STOP",DATA/"PAUSE",D/"STOP",D/"wording_bf16/STOP",
        LOG.parent/"launch/STOP_AFTER_PHASE",LOG.parent/"launch/dual.cancel")),"Stopped")
    require(shutil.disk_usage(".").free>=5*2**30,"Reserve 5 GiB")
    meta=read(DATA/"manifest.json")
    for k,h in meta["sha256"].items():
        require(digest(DATA/k)==h,k)
    return meta


def compare(remote):
    evidence=read(LOG/"evidence.json")
    require(evidence["manifest"]==MANIFEST and not evidence["supervision"]["pair_review_flags"]
            and canonical(evidence["audit"])==canonical(remote),"Different audit")
    print("S9 data and supervision verified", MANIFEST,flush=True)


if __name__=="__main__":
    import argparse
    import fcntl
    p=argparse.ArgumentParser()
    p.add_argument("--review",required=True)
    args=p.parse_args()
    with LOCK.open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        run_checked(MANIFEST,DATA,LOG,TAG,CONF,lambda _:guard(args.review),LOG/"audit_data.py",compare_audit=compare)
