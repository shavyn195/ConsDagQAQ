"""Recompute all saved v6 4B three-seed scores on CPU, without regenerating text."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
from run_e1 import load_jsonl, score, eval_subsets
from eval_exec_v6 import evaluate_v6


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def read(path):return json.loads(Path(path).read_text(encoding='utf8'))


def main():
    source=ROOT/'outputs/v6_4b_recovery_20261126'
    out=ROOT/'outputs/contribution1_reuse_replay_20261129_v1';out.mkdir(exist_ok=False)
    receipt=read(source/'receipt.json')['sha256']
    for name,digest in receipt.items():assert sha(source/name)==digest,name
    dependencies=['src/run_e1.py','src/eval_exec.py','src/eval_exec_v6.py','src/trust_env.py']
    result=dict(started_utc=datetime.now(timezone.utc).isoformat(),status='running',
        scope='All three trained seeds and five splits; no model inference or zeroshot rerun',
        source_sha256={name:sha(ROOT/name) for name in dependencies},
        receipt_sha256=sha(source/'receipt.json'),sets=[],different_keys=[])
    tick=time.monotonic();total=0
    for seed in [42,43,44]:
        folder=source/f'seed{seed}';meta=read(folder/'metrics.json');prov=read(folder/'provenance.json')
        for name in dependencies:assert result['source_sha256'][name]==prov['source_sha256'][name],name
        for split in eval_subsets(ROOT/'data/processed_v6'):
            data=ROOT/'data/processed_v6'/(split+'.jsonl')
            assert sha(data)==meta['data_sha256'][split]
            rows=load_jsonl(data);pred=load_jsonl(folder/'trained_predictions'/(split+'.jsonl'))
            by_id={p['sample_id']:p for p in pred}
            assert len(by_id)==len(pred)==len(rows)
            assert set(by_id)=={r['sample_id'] for r in rows}
            aligned=[by_id[r['sample_id']] for r in rows]
            raw=[p['raw'] for p in aligned]
            scores=score(rows,[p['prediction'] for p in aligned],raw)
            scores['exec'],outcomes=evaluate_v6(rows,raw)
            expected={k:v for k,v in meta['trained'][split].items() if k!='eval_seconds'}
            different=[k for k in set(scores)|set(expected) if scores.get(k)!=expected.get(k)]
            result['different_keys'].extend(dict(seed=seed,split=split,key=k) for k in different)
            record=dict(seed=seed,split=split,n=len(rows),identical=not different,
                predictions_sha256=sha(folder/'trained_predictions'/(split+'.jsonl')),scores=scores,
                counts=dict(faithful=sum(r['faithful_success'] for r in outcomes),
                    constrained_n=sum(r['variant']!='none' for r in outcomes),
                    constrained_faithful=sum(r['faithful_success'] for r in outcomes if r['variant']!='none')))
            result['sets'].append(record);total+=len(rows)
            (out/f'seed{seed}_{split}.json').write_text(json.dumps(record,indent=2))
            print(json.dumps(dict(seed=seed,split=split,rows=len(rows),identical=not different,elapsed_seconds=time.monotonic()-tick)),flush=True)
    result.update(status='complete_replay_verified' if not result['different_keys'] else 'mismatch',
        total_rows=total,seconds=time.monotonic()-tick,completed_utc=datetime.now(timezone.utc).isoformat())
    (out/'audit.json').write_text(json.dumps(result,indent=2))
    print(json.dumps({k:result[k] for k in ['status','total_rows','seconds','different_keys']}),flush=True)

if __name__=='__main__':main()
