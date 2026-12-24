#!/usr/bin/env python
"""Materialize released evaluation sets without putting answers in model inputs.

IFEval/IFBench/MulDimIF use all released test rows. NaturalPlan uses 20 rows
per number-of-people stratum: the CM-DPO authors did not release their 200 IDs.
Source files and resulting selections are content-addressed in manifest.json.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import random
import sys
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
BENCHMARKS = ROOT / "data/raw/benchmarks"

RTT_COMMIT = "b1ab2fba9bece98674e5fa6e6c808d9d63235778"
NP_COMMIT = "ca76db336072ff8931db43bc1ca8d381038cf073"
COMPLEX_COMMIT = "749f4575d5dc981182ecaebb8c292b2a61213cf3"
FOLLOW_COMMIT = "6278f4c1377b4eafab737267b8b21acd52ea0e52"
CFBENCH_COMMIT = "0bcbf9b0bcf21113a9813f86ed51a2135b328e41"


def fetch_assets():
    assets = {
        f"data/raw/benchmarks/rtt/Benchmark/IFBench/{name}":
        f"https://raw.githubusercontent.com/TURLEing/Rubrics-To-Tokens/{RTT_COMMIT}/Benchmark/IFBench/{name}"
        for name in ("data/IFBench_test.jsonl", "evaluation_lib.py", "instructions.py",
                     "instructions_registry.py", "instructions_util.py")
    }
    assets.update({f"data/raw/benchmarks/natural-plan/{name}":
                   f"https://raw.githubusercontent.com/google-deepmind/natural-plan/{NP_COMMIT}/{name}"
                   for name in ("data/meeting_planning.json", "evaluate_meeting_planning.py", "LICENSE")})
    assets["data/raw/benchmarks/ComplexBench/data_final.json"] = (
        f"https://raw.githubusercontent.com/thu-coai/ComplexBench/{COMPLEX_COMMIT}/data/data_final.json")
    for name in ("content", "example", "format", "mixed", "situation", "style"):
        assets[f"data/raw/benchmarks/FollowBench/{name}_constraints.json"] = (
            f"https://raw.githubusercontent.com/YJiangcm/FollowBench/{FOLLOW_COMMIT}/data/{name}_constraints.json")
    assets["data/raw/benchmarks/CFBench/cfbench_data.json"] = (
        f"https://raw.githubusercontent.com/PKU-Baichuan-MLSystemLab/CFBench/" +
        f"{CFBENCH_COMMIT}/data/cfbench_data.json")
    assets["data/raw/benchmarks/InfoBench/InfoBench.json"] = (
        "https://huggingface.co/datasets/kqsong/InFoBench/resolve/cef03a2830944bfb0d201107895ddd0e0e90bf0e/InfoBench.json")
    for project, repo, rev, files in (
        ("InfoBench", "qinyiwei/InfoBench", "557fba025e7d570464fe47d7ead8d81019d05992", ["evaluation.py"]),
        ("complex_upstream", "thu-coai/ComplexBench", COMPLEX_COMMIT, [
            "evaluation/rule_based_evaluation.py", "evaluation/con_rule.py",
            "evaluation/prompts/RAL_evaluator.py", "evaluation/prompts/RAL_extractor.py"]),
        ("follow_upstream", "YJiangcm/FollowBench", FOLLOW_COMMIT, [
            "code/utils.py", "code/gpt4_based_evaluation.py", "code/rule_based_evaluation.py"]),
    ):
        for f in files:
            assets[f"data/raw/benchmarks/{project}/{f}"] = f"https://raw.githubusercontent.com/{repo}/{rev}/{f}"
    for local, url in assets.items():
        path = ROOT / local
        if path.exists():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url, timeout=60) as response:
            content = response.read()
        tmp = path.with_suffix(path.suffix + ".part")
        tmp.write_bytes(content)
        tmp.replace(path)


def prepare(out: Path, seed: int = 0):
    if (ROOT / "third_party/IFEval/instruction_following_eval/data/input_data.jsonl").is_file():
        ifeval_source = ROOT / "third_party/IFEval/instruction_following_eval/data/input_data.jsonl"
    else:
        ifeval_source = BENCHMARKS / "rtt/Benchmark/instruction_following_eval/data/input_data.jsonl"
    muldim_source = ROOT / "third_party/cc_opd/benchmarks/MulDimIF/Data/test.json"
    if not muldim_source.is_file():
        muldim_source = BENCHMARKS / "rtt/Benchmark/MulDimIF/Data/test.json"
    sources = {
        "ifeval": ifeval_source,
        "ifbench": ROOT / "data/raw/benchmarks/rtt/Benchmark/IFBench/data/IFBench_test.jsonl",
        "muldimif": muldim_source,
        "naturalplan": ROOT / "data/raw/benchmarks/natural-plan/data/meeting_planning.json",
    }
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"protocol": "official_eval_v6", "selection_seed": seed, "benchmarks": {}}
    for name, path in sources.items():
        if not path.is_file():
            raise FileNotFoundError(f"Missing {path}; use --fetch for released remote assets")
        raw = path.read_text(encoding="utf-8")
        data = [json.loads(line) for line in raw.splitlines() if line.strip()] if path.suffix == ".jsonl" else json.loads(raw)
        rows = []
        if name == "naturalplan":
            strata = defaultdict(list)
            for key, value in data.items():
                strata[value["num_people"]].append(key)
            if sorted(strata) != list(range(1, 11)):
                raise ValueError("Unexpected NaturalPlan strata")
            rng = random.Random(seed)
            selected = []
            for level in sorted(strata):
                selected.extend(rng.sample(sorted(strata[level]), 20))
            for key in selected:
                item = data[key]
                # Only prompt_0shot enters inference. No released model predictions.
                source = {k: item[k] for k in ("num_people", "constraints", "dist_matrix", "golden_plan")}
                prompt = item["prompt_0shot"] + (
                    "\nUse sentences in this format (fill placeholders): You start at LOCATION at TIME. "
                    "You travel to LOCATION in N minutes and arrive at TIME. You wait until TIME. "
                    "You meet PERSON for N minutes from TIME to TIME.")
                rows.append({"id": str(key), "benchmark": name, "prompt": prompt, "source": source})
        else:
            for item in data:
                key = item["id"] if name == "muldimif" else item["key"]
                if name == "muldimif":
                    conversations = item["conversations"]
                    if len(conversations) != 1 or conversations[0]["role"] != "user":
                        raise ValueError("Unexpected multi-turn MulDimIF test item")
                    prompt = conversations[0]["content"]
                else:
                    prompt = item["prompt"]
                rows.append({"id": str(key), "benchmark": name, "prompt": prompt, "source": item})
        if len({r["id"] for r in rows}) != len(rows):
            raise ValueError(f"Duplicate IDs in {name}")
        dest = out / f"{name}.jsonl"
        dest.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")
        manifest["benchmarks"][name] = {
            "n": len(rows), "source": str(path.relative_to(ROOT)),
            "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "selection_sha256": hashlib.sha256(dest.read_bytes()).hexdigest(),
            "ids": [r["id"] for r in rows],
            "upstream_revision": {"ifbench": RTT_COMMIT, "naturalplan": NP_COMMIT}.get(name, "vendored; see source_sha256"),
            "selection": "20 per num_people stratum; local reproducible 200, not authors' IDs" if name == "naturalplan" else "all released test items",
        }
    extended = {
        "complexbench": [ROOT / "data/raw/benchmarks/ComplexBench/data_final.json"],
        "followbench": sorted((ROOT / "data/raw/benchmarks/FollowBench").glob("*_constraints.json")),
        "cfbench": [ROOT / "data/raw/benchmarks/CFBench/cfbench_data.json"],
    }
    for name, paths in extended.items():
        if not paths or any(not path.is_file() for path in paths):
            continue
        rows = []
        for path in paths:
            data = json.loads(path.read_text(encoding="utf-8"))
            if name == "followbench":
                by_example = defaultdict(list)
                for entry in data:
                    by_example[str(entry["example_id"])].append(entry)
                for group in by_example.values():
                    group.sort(key=lambda entry: int(entry["level"]))
            for index, item in enumerate(data):
                if name == "complexbench":
                    ident, prompt = str(item["main_id"]), item["instruction_en"]
                elif name == "followbench":
                    # The released evaluator only sends levels > 0 to the model;
                    # level 0 is the unmodified baseline instruction.
                    if int(item["level"]) == 0:
                        continue
                    category = path.stem.removesuffix("_constraints")
                    ident = f"{category}:{item['example_id']}:{item['level']}"
                    prompt = item["instruction"]
                    item = dict(item, suite=category)
                    item["evolve_instructions"] = [entry["instruction"] for entry in
                        by_example[str(item["example_id"])] if int(entry["level"]) <= int(item["level"])]
                else:
                    ident, prompt = str(item["idx"]), item["prompt"]
                rows.append({"id": ident, "benchmark": name, "prompt": prompt, "source": item})
        if len({row["id"] for row in rows}) != len(rows):
            raise ValueError(f"Duplicate IDs in {name}")
        dest = out / f"{name}.jsonl"
        dest.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
                        encoding="utf-8", newline="\n")
        manifest["benchmarks"][name] = {
            "n": len(rows), "sources": [str(path.relative_to(ROOT)) for path in paths],
            "source_sha256": {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in paths},
            "selection_sha256": hashlib.sha256(dest.read_bytes()).hexdigest(),
            "upstream_revision": {"complexbench": COMPLEX_COMMIT, "followbench": FOLLOW_COMMIT,
                                  "cfbench": CFBENCH_COMMIT}[name],
            "selection": "all released English records",
        }
    from common.planning_benchmarks import TP, travel_rows, block_rows
    info = BENCHMARKS / "InfoBench/InfoBench.json"
    data = [json.loads(line) for line in info.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(data) != 500 or sum(len(x["decomposed_questions"]) for x in data) != 2250:
        raise ValueError("Unexpected InFoBench revision")
    info_rows = [{"id": str(x["id"]), "benchmark": "infobench", "source": x,
                  "prompt": (x["instruction"] + "\n" + (x.get("input") or "")).strip()} for x in data]
    blocks, paths = block_rows(seed)
    for name, rows, assets, selection in [
        ("infobench", info_rows, [info], "all 500 questions, 2250 requirements"),
        ("planbench", blocks, paths, "50 each of 3/4/5 blocks from 600, local seed, authors' IDs unpublished"),
        ("travelplanner", travel_rows(), [TP], "180 validation in CSV order")]:
        if len({row["id"] for row in rows}) != len(rows):
            raise ValueError(f"Duplicate {name} ID")
        dest = out / f"{name}.jsonl"
        dest.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8", newline="\n")
        manifest["benchmarks"][name] = {"n": len(rows), "selection": selection, "ids": [r["id"] for r in rows],
            "selection_sha256": hashlib.sha256(dest.read_bytes()).hexdigest(),
            "source_sha256": {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in assets}}
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "data/processed/benchmarks/official_eval_v6")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--fetch", action="store_true")
    args = ap.parse_args()
    if args.fetch:
        fetch_assets()
    result = prepare(args.out, args.seed)
    print(json.dumps({k: v["n"] for k, v in result["benchmarks"].items()}))
