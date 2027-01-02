"""Single-card comparison. The default action only writes the plan."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import run_stage as stage
from common.device_config import load_device_config
from common.preflight import preflight
from common.provenance import bind_run, fingerprint_files

CFG = "hardware/rtx5090/device.yaml"
ROOT = Path("runs/rtx5090_v1")
DATA = Path("data/processed/rtx5090_v1")
LINES = ("cmdpo", "ccopd", "cipt")


def build(cfg, lines, seeds, tokenizer, rtmed=None, frozen=False, probe=False):
    b = cfg.get("budget")
    jobs = []
    for line in lines:
        tag = ("rtmed" if line == "cmdpo" and rtmed else
               "cipt_frozen" if line == "cipt" and frozen else line)
        data = str(rtmed) if tag == "rtmed" else (DATA / tag).as_posix()
        for seed in seeds:
            for name, cmd in stage.steps_for(line, "rtx5090", True, seed):
                if name in ("ccopd_snapshot_opd3000", "ccopd_opd_saturate", "ccopd_eval_opd_6000"):
                    continue
                if name.endswith("_prepare"):
                    if seed != seeds[0] or tag == "rtmed":
                        continue
                    if line == "ccopd":
                        cmd = [sys.executable, "scripts/prepare_hir_budget.py", "--device-config", CFG,
                               "--data", data, "--tokenizer", tokenizer]
                    elif line == "cmdpo":
                        cmd = [sys.executable, "cmd-dpo/scripts/prepare_data.py", "--device-config", CFG,
                               "--out", data, "--domains", "mixed", "--target-pairs", str(b["cm_pairs"]),
                               "--target-eval", str(b["cm_eval"]), "--seed", str(b["cm_seed"])]
                    elif frozen:
                        cmd = [sys.executable, "cipt/scripts/frozen_proposals.py", "--device-config", CFG,
                               "--out", data, "--start", str(b["cipt_seed"]), "--n", str(b["cipt_worlds"]),
                               "--max-worlds", str(8*b["cipt_worlds"])]
                    else:
                        for flag, value in [("--seed", b["cipt_seed"]), ("--n", b["cipt_worlds"]), ("--data", data)]:
                            cmd[cmd.index(flag)+1] = str(value)
                    jobs.append((tag, 0, name, cmd))
                    continue
                task = cmd[cmd.index("--stage")+1]
                if probe and (task == "eval" or name not in {"ccopd_teacher", "ccopd_distill",
                        "cmdpo_sft", "cmdpo_dpo", "cipt_compiler", "cipt_sft", "cipt_train"}):
                    continue
                root = ROOT / ("probe" if probe else "main") / tag / f"seed{seed}"
                old = cmd[cmd.index("--run-root")+1]
                cmd = [x.replace(old, root.as_posix()).replace("distill_opd_3000", "distill_opd") for x in cmd]
                cmd[cmd.index("--data")+1] = data
                if "--steps" in cmd:
                    i = cmd.index("--steps")
                    del cmd[i:i+2]
                if probe:
                    # A two-step compiler cannot supply reliable predictions. Isolate this memory check.
                    cmd.extend(["--steps", "2"])
                    if line == "cipt":
                        cmd[cmd.index("--constraints")+1] = "gold"
                elif line == "ccopd":
                    if task == "eval":
                        cmd.extend(["--eval-tokens", str(b["eval_tokens"])])
                    else:
                        cmd.extend(["--steps", str(b["teacher_steps" if task == "teacher" else "student_steps"])])
                jobs.append((tag, seed, name, cmd))
    return jobs


def check_data(cfg, tag, folder, tokenizer):
    d = Path(folder)
    b = cfg.get("budget")
    def read(name):
        with (d / name).open(encoding="utf8") as file:
            return [json.loads(s) for s in file if s.strip()]
    def require(ok):
        if not ok:
            raise ValueError(f"Invalid or incomplete {tag} split: {d}")
    if tag in ("cmdpo", "rtmed"):
        meta = json.loads((d/"manifest.json").read_text(encoding="utf8"))
        require(meta["verifier"] == "paper_order_v10")
        if tag == "rtmed":
            require(meta["protocol"] == "rtmed_v1" and meta["target_reached"] and meta["mode"] == "minimal")
            for name in ("sft.jsonl", "pairs.jsonl", "eval.jsonl"):
                require(hashlib.sha256((d/name).read_bytes()).hexdigest() == meta["sha256"][name])
        else:
            require(meta["protocol"] == "dual_domain_v10" and meta["seed"] == b["cm_seed"])
        require(len(read("sft.jsonl")) == len(read("pairs.jsonl")) == b["cm_pairs"])
        require(len(read("eval.jsonl")) == b["cm_eval"])
        for split, count in [("pairs", b["cm_pairs"]), ("eval", b["cm_eval"])]:
            travel = round(count * 0.56)
            require(Counter(r["domain"] for r in read(split+".jsonl")) == {"travel": travel, "retail": count-travel})
        cmd = ["cmd-dpo/scripts/audit_data.py", "--data", folder, "--tokenizer", tokenizer,
               "--max-len", str(cfg.get("train.cmd_dpo.max_len")), "--output", str(ROOT/f"{tag}_audit.json")]
    elif tag.startswith("cipt"):
        rows = read("pairs.jsonl")
        require(len(rows) == b["cipt_worlds"])
        require(all(bool(row.get("proposal_source")) == (tag == "cipt_frozen") for row in rows))
        for part in (rows[:len(rows)//5], rows[len(rows)//5:]):
            kinds = Counter(r["kind"] for r in part)
            require(len(kinds) == 6 and len(set(kinds.values())) == 1)
        planner = cfg.model_path("cipt.planner")
        if Path(planner).is_dir():
            tokenizer = planner
        cmd = ["cipt/scripts/audit_data.py", "--data", str(d/"pairs.jsonl"),
               "--device-config", CFG, "--tokenizer", tokenizer, "--out", str(ROOT/f"{tag}_audit.json")]
    else:
        train, held = read("train.jsonl"), read("eval.jsonl")
        require(Counter(r["kind"] for r in train) == b["hir_quotas"])
        require(len(held) == b["hir_eval"] and all(r["kind"] == "ifeval_like" for r in held))
        require(read("hir.jsonl") == train + held)
        require(json.loads((d/"eval_ids.json").read_text()) == [r["id"] for r in held])
        require(len({r["id"] for r in train + held}) == len(train + held))
        require(len({" ".join(r["prompt"].split()) for r in train + held}) == len(train + held))
        stats = json.loads((d/"stats.json").read_text())
        require(stats["seed"] == b["hir_seed"] and stats["max_prompt_including_loo"] <= cfg.get("train.cc_opd.max_prompt_len"))
        return
    subprocess.run([sys.executable, *cmd], check=True, env=stage.ENV)


def main():
    os.chdir(stage.ROOT)
    p = argparse.ArgumentParser()
    p.add_argument("--action", choices=["plan", "prepare", "check", "probe", "train", "eval", "all"], default="plan")
    p.add_argument("--lines", nargs="+", choices=LINES, default=list(LINES))
    p.add_argument("--seeds", nargs="+", type=int, default=[0, 1, 2])
    p.add_argument("--rtmed-data", type=Path)
    p.add_argument("--frozen-cipt", action="store_true")
    a = p.parse_args()
    if len(set(a.seeds)) != len(a.seeds) or len(set(a.lines)) != len(a.lines):
        p.error("duplicate seeds or lines")
    if a.rtmed_data and "cmdpo" not in a.lines or a.frozen_cipt and "cipt" not in a.lines:
        p.error("data option requires its corresponding line")
    cfg = load_device_config(CFG)
    tok = cfg.model_path("cmd_dpo.backbone")
    local = Path("models/.hf_home/tokenizer-Qwen3-4B-Instruct-2507")
    if not Path(tok).is_dir() and (local/"tokenizer.json").exists():
        tok = local.as_posix()
    jobs = build(cfg, a.lines, a.seeds[:1] if a.action == "probe" else a.seeds, tok,
                 a.rtmed_data, a.frozen_cipt, a.action == "probe")
    ROOT.mkdir(parents=True, exist_ok=True)
    plan = ROOT / (a.action + ".json")
    plan.write_text(json.dumps({"budget": cfg.get("budget"), "jobs": jobs}, indent=2), encoding="utf8")
    print(f"Plan: {plan}", flush=True)
    if a.action == "plan":
        return
    if a.action not in ("prepare", "check") or (a.frozen_cipt and a.action == "prepare"):
        preflight(cfg, "single_gpu")
        model = Path(cfg.model_path("cmd_dpo.backbone"))
        index = model / "model.safetensors.index.json"
        shards = set(json.loads(index.read_text())["weight_map"].values()) if index.exists() else {"model.safetensors"}
        if not shards or not all((model / f).is_file() and (model / f).stat().st_size for f in shards):
            p.error("Install Qwen3-4B-Instruct-2507 in the configured models directory before GPU work")
        if "ccopd" in a.lines and a.action != "eval" and not os.environ.get("CC_QWEN_BASE_URL"):
            p.error("Set CC_QWEN_BASE_URL for the independent teacher judge. No automatic paid fallback.")
        if "ccopd" in a.lines and a.action not in ("eval", "prepare"):
            from urllib.parse import urlparse
            url = urlparse(os.environ["CC_QWEN_BASE_URL"])
            if url.scheme not in ("http", "https") or not url.hostname or url.username or url.query:
                p.error("Use a judge base URL without embedded credentials")
            from common.tongyi_judge import TongyiJudge, judged_bits
            judge = TongyiJudge(model=os.getenv("CC_QWEN_MODEL", "qwen2.5-14b-awq"),
                                api_key=os.getenv("CC_QWEN_API_KEY", "local"),
                                base_url=os.environ["CC_QWEN_BASE_URL"], timeout=30, retries=1)
            if judged_bits(judge, "Output exactly [1,0] as a JSON array.", 2, max_tokens=64) != [1,0]:
                p.error("Judge format probe failed")
    logs = stage.ROOT / "logs/rtx5090_v1" / time.strftime("%Y%m%d-%H%M%S")
    checked = set()
    for tag, seed, name, cmd in jobs:
        if name.endswith("_prepare"):
            if a.action in ("prepare", "all"):
                subprocess.run(cmd, check=True, env=stage.ENV)
            continue
        folder = cmd[cmd.index("--data")+1]
        if tag not in checked:
            check_data(cfg, tag, folder, tok)
            checked.add(tag)
        task = cmd[cmd.index("--stage")+1]
        if a.action in ("prepare", "check") or (a.action == "train" and task == "eval") or (a.action == "eval" and task != "eval"):
            continue
        root = Path(cmd[cmd.index("--run-root")+1])
        bind_run(root / "budget_identity", {"config": cfg.raw, "seed": seed, "tag": tag,
                 "files": fingerprint_files(sorted(Path(folder).glob("*.jsonl")))})
        if not stage.run(name, cmd, f"rtx5090_v1/{root.parts[2]}/{tag}", logs / tag / f"seed{seed}", False, seed):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
