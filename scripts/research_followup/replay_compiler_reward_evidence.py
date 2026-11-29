"""Rescore the downloaded factorial and C-only evaluations without GPUs."""
from collections import defaultdict
import json
from pathlib import Path
from common import sha,read_rows
from audit_compiler_reward import record,summarize

ROOT=Path(__file__).resolve().parents[2]
LOCAL=ROOT/'outputs/compiler_reward_evidence_20261129_v1'


def main():
    manifest=json.loads((LOCAL/'manifest.json').read_text())
    for label,files in manifest.items():
        for name,value in files.items():assert sha(LOCAL/label/name)==value['sha256'],(label,name)
    # Use exactly the registered scoring sources, not silently revised local versions.
    registration=json.loads((LOCAL/'factorial/registration.json').read_text())
    for name,digest in registration['source_sha256'].items():assert sha(ROOT/name)==digest,name
    checked={};raw_sft={}
    for label in ['factorial','semantic']:
        folder=LOCAL/label
        rows={r['sample_id']:r for p in (folder/'panel').glob('*.jsonl') for r in read_rows(p)}
        calls=read_rows(folder/'results/calls.jsonl')
        done=json.loads((folder/'results/completion.json').read_text())
        assert sha(folder/'results/calls.jsonl')==done['calls_sha256']
        records=defaultdict(list)
        for item in calls:
            rebuilt=record(rows[item['sample_id']],item['raw'])
            assert rebuilt['outcome']==item['outcome']
            records[item['arm']].append(rebuilt)
        audit=json.loads((folder/'audit.json').read_text())
        for arm,items in records.items():
            assert len(items)==216 and len({r['sample_id'] for r in items})==216
            expected=audit['summaries'][arm]['all'] if label=='factorial' else audit['summaries'][arm]
            actual=summarize(items);assert actual==expected,(label,arm)
            checked[label+'/'+arm]=actual
        raw_sft[label]={r['sample_id']:r['raw'] for r in calls if r['arm']=='sft'}
    assert raw_sft['factorial']==raw_sft['semantic']
    result=dict(status='PASS',files_verified=sum(map(len,manifest.values())),
                eval_calls=1728,panels=8,sft_exact_calibration=True,summaries=checked)
    (LOCAL/'local_eval_replay.json').write_text(json.dumps(result,indent=2))
    print(json.dumps({k:v for k,v in result.items() if k!='summaries'}))


if __name__=='__main__':main()
