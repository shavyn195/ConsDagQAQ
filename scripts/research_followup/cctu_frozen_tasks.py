"""Generic immutable-input runner; uses the existing audited model loader."""
import argparse
import json
from pathlib import Path
from cctu_order_probe import run,sha


def identity_tasks(panel):return panel


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('op',choices=['run']);p.add_argument('--panel',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--prepare-only',action='store_true');a=p.parse_args()
    manifest=json.loads((a.panel/'manifest.json').read_text())
    for name,digest in manifest['implementation_sha256'].items():assert sha(Path(__file__).parent/name)==digest,name
    run(a.panel,a.out,prepare_only=a.prepare_only,task_factory=identity_tasks)
