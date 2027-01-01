"""Retail only on the existing local Q4 worker. Never modify the earlier collectors."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import time

import rtmed_s7 as s7
from rtmed_s7 import rt, s1, LOCAL, LOCAL_START, LOCAL_LIMIT
from filelock import FileLock

original = rt.original
PARENT = LOCAL.with_name("local4060_s1")/"experiment.identity.json"


class Retail(original.Local):
    def complete(self, prompt, *, max_tokens, system=None):
        prompt,system=s7.augment(prompt,system)
        return super().complete(prompt,max_tokens=max_tokens,system=system)


class Offline:
    model=original.MODEL


def replay(row,d,seed):
    rt.check(d=="retail" and LOCAL_START<=seed<LOCAL_START+LOCAL_LIMIT,"Unexpected local seed")
    proposal=original.replay(row,d,seed,Offline())
    rt.check(row["inference_inputs"]==s7.inputs(proposal),"Altered prompt")
    return proposal


def identity():
    here=Path(original.__file__).resolve().parent
    prior=rt.read(PARENT)
    code=[Path(original.__file__),here/"prepare_rtmed.py",here/"audit_data.py",
          here.parents[1]/"common/tongyi_judge.py",*sorted((here.parent/"cmdpo").glob("*.py")),
          *sorted(original.TOK.glob("*.json"))]
    rt.check(prior["code"]==original.fingerprint_files(code),"Changed local dependencies")
    return dict(protocol="local_s7",q4=prior,seed=LOCAL_START,limit=LOCAL_LIMIT,domain="retail",
                supplement=s7.identity({},[])["code"],local=original.fingerprint_files([Path(__file__)]),
                parent=s7.S6_REPORT)


def run():
    from transformers import AutoTokenizer
    rt.check(not (LOCAL/"complete.json").exists(),"Already complete")
    info=identity()
    tag=next(t for t in original.rpc("tags")["models"] if t["name"]==original.MODEL)
    rt.check(tag["digest"]==info["q4"]["digest"] and original.rpc("version")["version"]==info["q4"]["version"]
             and original.WEIGHTS in original.rpc("show",{"model":original.MODEL})["modelfile"],"Wrong local model")
    original.bind_run(LOCAL,info)
    os.environ["TONGYI_JUDGE_CACHE"]=str(LOCAL/"local.sqlite3")
    tok=AutoTokenizer.from_pretrained(original.TOK,local_files_only=True)
    client=Retail(tok)
    folder=LOCAL/"raw/retail"
    folder.mkdir(parents=True,exist_ok=True)
    counts,files=Counter(),{}
    for i in range(LOCAL_LIMIT):
        rt.check_stop(LOCAL)
        path=folder/f"{i:07d}.json"
        seed=LOCAL_START+i
        if not path.exists():
            if (LOCAL/"retail.filled").exists():
                break
            rt.check(i<96 or counts["accepted"]>0,"Zero yield")
            client.usage.clear()
            start=time.monotonic()
            row=original.propose("retail",seed,client,literal_json=True)
            row.update(inference_inputs=s7.inputs(row),usage=dict(client.usage),seconds=time.monotonic()-start)
            original.write(path,row)
        raw=path.read_bytes()
        fresh=replay(json.loads(raw),"retail",seed)
        counts[s1.status(fresh,tok)]+=1
        files[path.relative_to(LOCAL).as_posix()]=hashlib.sha256(raw).hexdigest()
        original.write(LOCAL/"progress.json",dict(counts=dict(retail=counts),files=files))
        print(i+1,dict(counts),flush=True)
    original.write(LOCAL/"complete.json",dict(counts=dict(retail=counts),files=files))


if __name__=="__main__":
    LOCAL.mkdir(exist_ok=True,parents=True)
    with FileLock(str(LOCAL/"generator.lock"),timeout=0):
        run()
