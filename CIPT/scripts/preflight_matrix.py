"""Validate inputs and environments before starting any training job in the matrix."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from common.provenance import file_sha256

CC = {"ifeval": 541, "ifbench": 294, "muldimif": 1200, "complexbench": 1150,
      "infobench": 500, "followbench": 820, "cfbench": 1000}
CM = {"travelplanner": 180, "naturalplan": 200, "planbench": 150}


def check_dataset(path):
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("verifier") != "paper_order_v10":
        raise ValueError("Require paper_order_v10 travel verifier. Revalidate any older labels.")
    for name, n in (("pairs", 15000), ("sft", 15000), ("eval", 3000)):
        file = path / f"{name}.jsonl"
        with file.open("rb") as f:
            digest = file_sha256(f).hexdigest()
        if manifest["sha256"][file.name] != digest:
            raise ValueError(f"Changed dataset: {file}")
        with file.open("rb") as f:
            if sum(1 for line in f if line.strip()) != n:
                raise ValueError(f"Unexpected count: {file}")
    if [manifest["domains"][d]["retained"] for d in ("travel", "retail")] != [8400, 6600]:
        raise ValueError("Incorrect CM domain mix")
    if manifest["protocol"] != "rtmed_v1" or not manifest["target_reached"]:
        raise ValueError("Incomplete or incompatible RT-MED run")


def check_paired(path):
    rewrite = path / "rewrite"
    check_dataset(rewrite)
    left, right = [json.loads((p / "manifest.json").read_text(encoding="utf-8")) for p in (path, rewrite)]
    if not left.get("paired") or not right.get("paired") or (left["mode"], right["mode"]) != ("minimal", "rewrite"):
        raise ValueError("Require a paired RT-MED export")
    if any(left.get(key) != right.get(key) for key in ("model", "editor_model", "editor_thinking", "generation", "draft_budget")):
        raise ValueError("Paired editors must share models and generation settings")
    if left["sha256"]["eval.jsonl"] != right["sha256"]["eval.jsonl"]:
        raise ValueError("Evaluation sets differ")
    with (path / "pairs.jsonl").open(encoding="utf-8") as a, (rewrite / "pairs.jsonl").open(encoding="utf-8") as b:
        for idx, (l, r) in enumerate(zip(a, b, strict=True)):
            m, w = json.loads(l), json.loads(r)
            if (m["edit_kind"], w["edit_kind"]) != ("minimal", "rewrite") or any(
                    m[k] != w[k] for k in ("domain", "seed", "system_prompt", "query", "rejected", "delta_v", "delta_v_norm")):
                raise ValueError(f"Different paired draft at row {idx}")


def check(args):
    from common.device_config import load_device_config
    from common.tongyi_judge import load_keys
    from run_stage import ENV
    cfg = load_device_config(args.device)
    config = f"hardware/{args.device}/device.yaml"
    def run(argv):
        subprocess.run(argv, cwd=ROOT, env=ENV, check=True)
    if "cmdpo" in args.lines and args.rtmed_data:
        check_dataset(args.rtmed_data)
        cm = json.loads((args.rtmed_data / "manifest.json").read_text(encoding="utf-8"))
        if bool(cm.get("paired")) != args.paired_editors:
            raise ValueError("Paired intersection requires --paired-editors. Use replay_primary.py for minimal-only results.")
        if args.paired_editors:
            check_paired(args.rtmed_data)
    if args.device != "a800":
        raise ValueError("The full matrix requires the formal profile; use run_stage.py --stage demo for local checks")
    run([args.training_python, "-m", "common.preflight", "--device-config", config, "--stage", "matrix"])
    run([args.training_python, "-c", "import torch, peft, transformers, accelerate; "
         "assert torch.cuda.is_bf16_supported() and torch.cuda.get_device_properties(0).total_memory >= 70*2**30"])
    needed = {}
    if "ccopd" in args.lines:
        load_keys("tongyi")
        if not ENV.get("CC_QWEN_BASE_URL"):
            load_keys("deepseek")
        needed.update(CC)
        if not (ROOT / "data/raw/cc_opd/hir/HIR_trainv1.jsonl").is_file():
            raise FileNotFoundError("Missing HIR data")
    if "cmdpo" in args.lines:
        needed.update(CM)
        if args.rtmed_data:
            paths = [args.rtmed_data]
            if args.paired_editors:
                paths.append(args.rtmed_data / "rewrite")
            for path in paths:
                run([args.training_python, "cmd-dpo/scripts/audit_data.py", "--data", str(path),
                     "--tokenizer", cfg.model_path("cmd_dpo.backbone")])
        if cfg.get("inference.vllm.enabled", default=False):
            run([cfg.get("inference.vllm.python"), "-c", "import vllm; from vllm.lora.request import LoRARequest"])
    if needed:
        imports = "import torch,transformers,peft" if args.backend == "hf" else "import vllm; from vllm.lora.request import LoRARequest"
        run([args.inference_python, "-c", imports])
        folder = ROOT / "data/processed/benchmarks/official_eval_v6"
        run([args.training_python, "scripts/prepare_benchmarks.py", "--out", str(folder)])
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        for name, n in needed.items():
            if manifest["benchmarks"][name]["n"] != n:
                raise ValueError(f"Unexpected {name} count")
        models = dict.fromkeys(cfg.model_path(key) for line,key in
                               (("cmdpo","cmd_dpo.backbone"),("ccopd","cc_opd.student"),("ccopd","cc_opd.teacher"))
                               if line in args.lines)
        for idx, model in enumerate(models):
            run([args.training_python, "scripts/audit_benchmarks.py", "--data", str(folder),
                 "--tokenizer", model, "--out", f"runs/preflight/matrix_scorers_{idx}.json"])
    if "ccopd" in args.lines:
        run([args.training_python, "scripts/audit_hir.py", "--tokenizer", cfg.model_path("cc_opd.student"),
             *(["--full-hir"] if args.full_hir else [])])
    for line in args.lines:
        key = {"cmdpo": "cmd_dpo.backbone", "ccopd": "cc_opd.student", "cipt": "cipt.planner"}[line]
        model = Path(cfg.model_path(key))
        if not (model / "config.json").is_file() or not list(model.glob("model*.safetensors")):
            raise FileNotFoundError(f"Missing local model files: {model}")
        if (model / "adapter_config.json").exists():
            raise RuntimeError("Base model directory contains an adapter")
        index = model / "model.safetensors.index.json"
        if index.exists():
            for shard in set(json.loads(index.read_text())["weight_map"].values()):
                if not (model / shard).is_file():
                    raise FileNotFoundError(shard)
