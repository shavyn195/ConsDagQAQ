"""Build and verify a local offline validation bundle. No credentials or model weights."""
import argparse
import hashlib
import json
from pathlib import Path
import re
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ("cmd-dpo","cc-opd","cipt","tests","common","hardware","scripts",
           "third_party/nltk_data","third_party/TravelPlanner","third_party/IFBench",
           "third_party/IFEval","third_party/cc_opd","data/raw/benchmarks",
           "data/raw/cc_opd/hir/HIR_trainv1.jsonl","data/raw/travelplanner_local/validation.csv",
           "env/requirements.scorers.txt","env/requirements.lock.txt")
REQUIRED = ("data/raw/benchmarks/InfoBench/evaluation.py","data/raw/cc_opd/hir/HIR_trainv1.jsonl",
            "third_party/TravelPlanner/evaluation/hard_constraint.py")


def files():
    for source in SOURCES:
        base = ROOT/source
        if not base.exists():
            raise FileNotFoundError(base)
        for f in sorted(base.rglob("*")) if base.is_dir() else [base]:
            name = f.relative_to(ROOT)
            if (not f.is_file() or f.is_symlink() or not f.resolve().is_relative_to(ROOT)
                    or any(s.startswith(".") or s in ("__pycache__","images","runs","logs") for s in name.parts)
                    or f.suffix.lower() not in ("",".py",".txt",".json",".jsonl",".yaml",".md",".csv",".pddl",".pickle",".tab",".sh",".toml")):
                continue
            yield name.as_posix(), f


def build(dest):
    dest.parent.mkdir(exist_ok=True,parents=True)
    hashes = {}
    tmp = dest.with_suffix(".part")
    with ZipFile(tmp,"w",ZIP_DEFLATED,compresslevel=3) as z:
        for name,f in files():
            raw = f.read_bytes()
            if re.search(rb"sk-[a-zA-Z0-9]{24,}|-----BEGIN [A-Z ]*PRIVATE KEY-----",raw):
                raise ValueError(f"Potential secret excluded. Review {name}")
            hashes[name] = hashlib.sha256(raw).hexdigest()
            z.writestr(name,raw)
        if not set(REQUIRED)<=hashes.keys():
            raise ValueError("Missing required assets")
        z.writestr("portable_manifest.json",json.dumps(hashes,indent=2))
    tmp.replace(dest)
    print(len(hashes),dest.stat().st_size)


def verify():
    hashes=json.loads((ROOT/"portable_manifest.json").read_text(encoding="utf8"))
    for name,digest in hashes.items():
        f=(ROOT/name).resolve()
        if not f.is_relative_to(ROOT) or hashlib.sha256(f.read_bytes()).hexdigest()!=digest:
            raise ValueError(f"Bundle mismatch at {name}")
    print("Verified",len(hashes))


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("--build",type=Path)
    args=ap.parse_args()
    build(args.build) if args.build else verify()
