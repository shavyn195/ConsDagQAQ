"""Derive a separate policy transfer test on pre-existing frozen G0 worlds."""
import argparse
from collections import Counter
from pathlib import Path
import _bootstrap
from ciptlib.release import derive
from cmdpo.data import read_jsonl, write_jsonl
from common.provenance import bind_run, fingerprint_files
from frozen_proposals import PROTOCOL


def build(source, dest):
    inputs = source / "pairs.jsonl"
    rows = read_jsonl(inputs)
    if not rows or any(row.get("proposal_source") != PROTOCOL for row in rows):
        raise ValueError("Use frozen proposals for the transfer split")
    if len(set(r["seed"] for r in rows)) != len(rows):
        raise ValueError("Duplicate world seeds")
    bind_run(dest, {"protocol":"release_v1","input":fingerprint_files([inputs]),
                    "code":fingerprint_files([Path(__file__),*[Path(__file__).parents[1]/"ciptlib"/n
                                               for n in ("pairs.py","release.py","world.py","edits.py")]])})
    data = [derive(row,i) for i,row in enumerate(rows)]
    stats = {"protocol":"release_v1","worlds":len(data),"by_kind":dict(Counter(x["kind"] for x in data)),
             "source":fingerprint_files([inputs]),"purpose":"policy transfer on frozen proposals, same worlds"}
    write_jsonl(dest/"stats.json",[stats])
    write_jsonl(dest/"pairs.jsonl",data)
    return stats


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--data",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    args = p.parse_args()
    print(build(args.data,args.out))
