"""Offline HIR coverage, prompt lengths and exact prompt overlap. No model calls."""
import argparse
from collections import Counter
import hashlib
import unicodedata
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / part) for part in (".", "cc-opd", "cmd-dpo")]
os.environ.setdefault("NLTK_DATA", str(ROOT / "third_party/nltk_data"))

def normalized(text):
    return " ".join(unicodedata.normalize("NFKC", text).split()).casefold()

def audit(tokenizer, raw, benchmarks, full_hir=False):
    from transformers import AutoTokenizer
    from ccopd.hir import load_hir, split_rows, build_cf_instruction
    from ccopd.ppo import encode_prompt
    from ccopd.grpo import supported_teacher_rows
    tok = AutoTokenizer.from_pretrained(tokenizer, local_files_only=True)
    all_rows = load_hir(raw)
    train, held = (all_rows, []) if full_hir else split_rows(all_rows)
    if len(train) + len(held) != 16968 or len(held) != (0 if full_hir else 32):
        raise ValueError("Unexpected HIR split")
    if len({r["id"] for r in train + held}) != len(train) + len(held):
        raise ValueError("Duplicate HIR ID")
    titles = {normalized(r["prompt"]) for r in train}
    originals = {normalized(r["prompt"].rsplit("\n\nConstraints:\n", 1)[0]) for r in train}
    lengths, bad, n = [], [], 0
    eligible = []
    for row in train:
        length = len(encode_prompt(tok, row["prompt"]))
        lengths.append(length)
        if length <= 2048:
            eligible.append(row)
        for i in range(len(row["criteria"])):
            n += 1
            try:
                alt = build_cf_instruction(row["prompt"], row["criteria"], i)
                if alt == row["prompt"]:
                    bad.append((row["id"], i))
            except ValueError:
                bad.append((row["id"], i))
    # Exercise the exact production eligibility probe. Never call paid inference.
    with patch.dict(os.environ, DEEPSEEK_API_KEY="offline-format-probe"), \
         patch("common.tongyi_judge.DeepSeekJudge.complete", side_effect=AssertionError("offline")):
        supported, kinds = supported_teacher_rows(eligible)
    overlaps = {}
    for name in ("ifeval", "ifbench", "muldimif", "complexbench", "infobench", "followbench", "cfbench"):
        rows = [json.loads(line) for line in (benchmarks / (name + ".jsonl")).read_text(encoding="utf8").splitlines()]
        prompts = [normalized(r["prompt"]) for r in rows]
        overlaps[name] = {"n": len(prompts), "full": sum(p in titles for p in prompts),
                          "before_appending_criteria": sum(p in originals for p in prompts)}
    full_leak = sum(normalized(row["prompt"]) in titles for row in held)
    leak = sum(r["full"] + r["before_appending_criteria"] for r in overlaps.values())
    return {"normalization": "NFKC, casefold, whitespace", "external_exact_matches": leak, "purpose": "Offline schema eligibility only. No paid rating. Exact normalized text overlap only.",
            "sha256": hashlib.sha256(raw.read_bytes()).hexdigest(), "tokenizer": Path(tokenizer).name,
            "train": len(train), "held": len(held), "held_full_prompt_overlap": full_leak,
            "train_kinds": dict(Counter(r["kind"] for r in train)), "eligible": len(eligible),
            "max_tokens": max(lengths), "verifier_eligible": len(supported), "coverage": kinds,
            "loo_total": n, "loo_failed": len(bad), "first_failures": bad[:5], "external_overlap": overlaps,
            "ok": not bad and leak == 0 and full_leak == 0 and len(supported) == len(eligible)}

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--full-hir", action="store_true")
    ap.add_argument("--tokenizer", required=True)
    ap.add_argument("--out", type=Path, default=ROOT / "runs/preflight/hir.json")
    args = ap.parse_args()
    result = audit(args.tokenizer, ROOT / "data/raw/cc_opd/hir/HIR_trainv1.jsonl",
                   ROOT / "data/processed/benchmarks/official_eval_v6", args.full_hir)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf8")
    print(json.dumps(result))
    raise SystemExit(0 if result["ok"] else 1)
