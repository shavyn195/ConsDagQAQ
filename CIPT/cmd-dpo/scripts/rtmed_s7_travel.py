"""Independent Q4 travel supplement while the server finishes the same domain."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import time

from filelock import FileLock
import rtmed_s7_local as retail
from rtmed_s7_local import original, rt, s1, s7

ROOT = retail.LOCAL.with_name("local4060_s7_travel")
START, LIMIT = 33000000, 192
PARENT = "8b954c7e81c8efd971ada6bae5273e7a30a8a051799198be5e0b571afcbfa491"
RETAIL_STOP = "1d984cad1c29eb284027683685f3b37c2366645475549fd88b22ae5b0eb96db4"


def identity():
    previous = retail.LOCAL
    rt.check(hashlib.sha256((previous/"complete.json").read_bytes()).hexdigest()==PARENT and
             (previous/"retail.filled").read_text().strip()==RETAIL_STOP,"Unexpected retail boundary")
    return dict(protocol="s7_q4_travel",seed=START,limit=LIMIT,parent=PARENT,retail_stop=RETAIL_STOP,
                prior=retail.identity(),code=original.fingerprint_files([Path(__file__)]))


def replay(row,d,seed):
    rt.check(d=="travel" and START<=seed<START+LIMIT,"Wrong travel stream")
    result=original.replay(row,d,seed,retail.Offline())
    rt.check(row["inference_inputs"]==s7.inputs(result),"Changed travel inputs")
    return result


def run():
    from transformers import AutoTokenizer
    rt.check(not (ROOT/"complete.json").exists(),"Already completed")
    info=identity()
    tag=next(t for t in original.rpc("tags")["models"] if t["name"]==original.MODEL)
    q4=info["prior"]["q4"]
    rt.check(tag["digest"]==q4["digest"] and original.rpc("version")["version"]==q4["version"] and
             original.WEIGHTS in original.rpc("show",{"model":original.MODEL})["modelfile"],"Changed Q4 runtime")
    original.bind_run(ROOT,info)
    os.environ["TONGYI_JUDGE_CACHE"]=str(ROOT/"local.sqlite3")
    tok=AutoTokenizer.from_pretrained(original.TOK,local_files_only=True)
    # This client dispatches through S7's original domain-aware prompt augmentation.
    client=retail.Retail(tok)
    folder=ROOT/"raw/travel"
    folder.mkdir(parents=True,exist_ok=True)
    counts,files=Counter(),{}
    for i in range(LIMIT):
        rt.check_stop(ROOT)
        rt.check_stop(retail.LOCAL)
        path=folder/f"{i:07d}.json"
        seed=START+i
        if not path.exists():
            if (ROOT/"travel.filled").exists():
                break
            client.usage.clear()
            t=time.monotonic()
            row=original.propose("travel",seed,client,literal_json=True)
            row.update(inference_inputs=s7.inputs(row),usage=dict(client.usage),seconds=time.monotonic()-t)
            original.write(path,row)
        raw=path.read_bytes()
        result=replay(json.loads(raw),"travel",seed)
        counts[s1.status(result,tok)]+=1
        files[path.relative_to(ROOT).as_posix()]=hashlib.sha256(raw).hexdigest()
        original.write(ROOT/"progress.json",dict(counts=dict(travel=counts),files=files))
        print(i+1,dict(counts),flush=True)
    original.write(ROOT/"complete.json",dict(counts=dict(travel=counts),files=files))


if __name__=="__main__":
    ROOT.mkdir(exist_ok=True,parents=True)
    with FileLock(str(ROOT/"generator.lock"),timeout=0):
        run()
