#!/usr/bin/env python
"""Generate and score released benchmarks; CC-OPD decoding defaults to App.A.6.

--backend vllm is the paper path; HF is an explicit single-card fallback.
No training gold/reference field is passed to either model backend.
"""
from __future__ import annotations

import argparse
import os
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from common.official_benchmarks import score_samples
from common.provenance import bind_run, fingerprint_files
from common.runtime import set_seed


def read_rows(path):
    # JSON permits U+2028 and U+0085 *inside* a response. Only split at physical lines.
    with Path(path).open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def row_seed(seed, item_id, sample=0):
    key = json.dumps([seed, item_id, sample], ensure_ascii=False).encode()
    return int.from_bytes(hashlib.sha256(key).digest()[:4], "big")


def resume_cache(path, expected):
    """Accept only complete JSON records. Quarantine a torn final write, never skip interior corruption."""
    if not path.exists():
        return set()
    done = set()
    with path.open("rb+") as handle:
        while True:
            start = handle.tell()
            line = handle.readline()
            if not line:
                break
            try:
                row = json.loads(line)
            except (UnicodeDecodeError, json.JSONDecodeError):
                if line.endswith(b"\n"):
                    raise ValueError("Corrupt complete generation record") from None
                path.with_suffix(".partial").write_bytes(line)
                handle.truncate(start)
                break
            key = row["id"], row["sample"]
            if key in done or key not in expected or not isinstance(row["response"], str):
                raise ValueError("Unexpected or repeated generation record")
            done.add(key)
            if not line.endswith(b"\n"):
                handle.write(b"\n")
                break
    return done


def chat_prompt(tokenizer, row):
    return tokenizer.apply_chat_template([{"role": "user", "content": row["prompt"]}],
                                         tokenize=False, add_generation_prompt=True, enable_thinking=False)


def generate(args, rows, cfg, engine=None):
    from common.modeling import load_tokenizer, _resolve_adapter
    tokenizer = load_tokenizer(cfg.model_path(args.model_key))
    prompts = [chat_prompt(tokenizer, row) for row in rows]
    for row, prompt in zip(rows, prompts):
        if len(tokenizer(prompt, add_special_tokens=False)["input_ids"]) + args.max_tokens > args.max_model_len:
            raise ValueError(f"Prompt {row['id']} exceeds context budget; refusing truncation")
    adapter = None
    if args.adapter:
        adapter = _resolve_adapter(args.adapter)
        if adapter is None:
            raise FileNotFoundError(f"Invalid adapter: {args.adapter}")
    if args.backend == "vllm":
        os.environ.setdefault("VLLM_WORKER_MULTIPROC_METHOD", "spawn")
        from vllm import LLM, SamplingParams
        from vllm.lora.request import LoRARequest
        kwargs = {"model": cfg.model_path(args.model_key), "max_model_len": args.max_model_len,
                  "seed": args.seed, "enable_lora": adapter is not None}
        if adapter:
            kwargs["max_lora_rank"] = max(8, int(json.loads((adapter / "adapter_config.json").read_text())["r"]))
        llm = engine if engine is not None else LLM(**kwargs)
        request = LoRARequest("eval", 1, str(adapter)) if adapter else None
        batch = 256 if engine is not None else 32
        for start in range(0, len(rows), batch):
            chunk = rows[start:start+batch]
            params = [SamplingParams(n=args.samples, temperature=args.temperature, top_p=args.top_p,
                                     max_tokens=args.max_tokens, seed=row_seed(args.seed, r["id"])) for r in chunk]
            outputs = llm.generate(prompts[start:start+batch], params, lora_request=request)
            if len(outputs) != len(chunk):
                raise RuntimeError("vLLM output cardinality mismatch")
            for row, output in zip(chunk, outputs):
                if len(output.outputs) != args.samples:
                    raise RuntimeError("vLLM sample cardinality mismatch")
                for i, item in enumerate(output.outputs):
                    yield {"id": row["id"], "sample": i, "response": item.text}
    else:
        import torch
        from common.modeling import load_causal_lm, load_peft
        model, tokenizer = (load_peft(cfg, args.model_key, args.adapter, trainable=False) if adapter else
                            load_causal_lm(cfg, args.model_key))
        device = cfg.resolve_device()
        model.to(device).eval()
        for row, prompt in zip(rows, prompts):
            batch = tokenizer(prompt, return_tensors="pt", add_special_tokens=False).to(device)
            if batch.input_ids.shape[1] + args.max_tokens > args.max_model_len:
                raise ValueError(f"Prompt {row['id']} exceeds context budget; refusing truncation")
            for sample in range(args.samples):
                kwargs = {"do_sample": args.temperature > 0, "max_new_tokens": args.max_tokens,
                          "pad_token_id": tokenizer.pad_token_id}
                if args.temperature > 0:
                    kwargs.update(temperature=args.temperature, top_p=args.top_p, top_k=0)
                torch.manual_seed(row_seed(args.seed, row["id"], sample))
                with torch.inference_mode():
                    output = model.generate(**batch, **kwargs)
                text = tokenizer.decode(output[0, batch.input_ids.shape[1]:], skip_special_tokens=True)
                yield {"id": row["id"], "sample": sample, "response": text}


def main(argv=None, engine=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True, help="Unique directory per benchmark/model/seed")
    ap.add_argument("--stage", choices=["generate", "score", "all"], default="all")
    ap.add_argument("--device-config")
    ap.add_argument("--model-key", default="cc_opd.student")
    ap.add_argument("--adapter")
    ap.add_argument("--backend", choices=["vllm", "hf"], default="vllm")
    ap.add_argument("--samples", type=int, default=3)
    ap.add_argument("--temperature", type=float, default=0.6)
    ap.add_argument("--top-p", type=float, default=1.0)
    ap.add_argument("--max-tokens", type=int, default=4096)
    ap.add_argument("--max-model-len", type=int, default=32768)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args(argv)
    if args.samples < 1 or args.temperature < 0 or not 0 < args.top_p <= 1:
        ap.error("Invalid sampling parameters")
    if args.backend == "vllm" and args.temperature == 0 and args.samples != 1:
        ap.error("greedy vLLM requires --samples 1")
    rows = read_rows(args.data)
    if not rows:
        raise ValueError("Empty benchmark")
    args.out.mkdir(parents=True, exist_ok=True)
    responses_path = args.out / "responses.jsonl"
    if args.stage in ("generate", "all"):
        if not args.device_config:
            ap.error("--device-config is required for generation")
        from common.device_config import load_device_config
        from common.modeling import _resolve_adapter
        cfg = load_device_config(args.device_config)
        adapter = _resolve_adapter(args.adapter)
        if args.adapter and adapter is None:
            raise FileNotFoundError(args.adapter)
        if responses_path.exists() and not (args.out / "experiment.identity.json").exists():
            raise ValueError("Response cache missing generation identity")
        bind_run(args.out, {"protocol": "official_eval_v11_seed_by_id", "data": fingerprint_files([args.data]),
                 "config": cfg.raw, "model_key": args.model_key, "seed": args.seed,
                 "adapter": fingerprint_files(sorted(adapter.glob("*"))) if adapter else None,
                 "decoding": {k: getattr(args, k) for k in ("backend", "samples", "temperature", "top_p", "max_tokens", "max_model_len")}})
        expected = {(r["id"], k) for r in rows for k in range(args.samples)}
        if len(expected) != len(rows)*args.samples:
            raise ValueError("Duplicate benchmark IDs")
        done = resume_cache(responses_path, expected)
        pending = [r for r in rows if any((r["id"], k) not in done for k in range(args.samples))]
        set_seed(args.seed)
        # Incremental writes preserve evidence on interruption. Scoring keeps a full denominator.
        with responses_path.open("a", encoding="utf-8") as handle:
            for record in (generate(args, pending, cfg, engine) if pending else ()):
                if (record["id"], record["sample"]) in done:
                    continue
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                handle.flush()
                done.add((record["id"], record["sample"]))
        if done != expected:
            raise RuntimeError("Incomplete generation, rerun with unchanged settings")
    if args.stage in ("score", "all"):
        identity_file = args.out / "experiment.identity.json"
        identity = json.loads(identity_file.read_text(encoding="utf-8")) if identity_file.exists() else None
        if identity is None:
            raise ValueError("Cannot verify generation identity")
        if identity and (identity["data"] != fingerprint_files([args.data]) or
                         identity["decoding"]["samples"] != args.samples):
            raise ValueError("Scoring data/sample count differs from generation identity")
        responses = read_rows(responses_path)
        expected = {(r["id"], k) for r in rows for k in range(args.samples)}
        if len(responses) != len(rows)*args.samples or {(r["id"], r["sample"]) for r in responses} != expected:
            raise ValueError("Incomplete or mismatched cache. No judge requests sent.")
        if rows[0]["benchmark"] in ("followbench", "infobench", "complexbench", "cfbench"):
            from common.tongyi_judge import load_keys
            if os.getenv("CC_BENCH_LOCAL") != "1":
                load_keys("tongyi")
        set_seed(args.seed)
        metrics = score_samples(rows, responses, args.samples)
        if metrics["n_missing"]:
            raise RuntimeError("Incomplete generation cache. Resume the generation stage before scoring.")
        if rows[0]["benchmark"] == "travelplanner":
            queries = {row["id"]: row["source"]["query"] for row in rows}
            for sample in range(args.samples):
                with (args.out / f"validation_{sample}.jsonl").open("w", encoding="utf-8") as f:
                    for row in metrics["rows"]:
                        if row["sample"] == sample:
                            f.write(json.dumps({"idx": int(row["id"]), "query": queries[row["id"]],
                                                "plan": row.get("plan", [])}, ensure_ascii=False) + "\n")

        metrics["generation_identity"] = identity
        metrics["data"] = fingerprint_files([args.data, responses_path])
        destination = "metrics.json" if metrics.get("accuracy") is not None else "invalid_judge_round.json"
        tmp = args.out / (destination + ".pending")
        tmp.write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(args.out / destination)
        if metrics.get("accuracy") is None:
            prior = args.out / "metrics.json"
            if prior.exists():
                prior.replace(args.out / "prior_metrics.json")
            raise RuntimeError("No valid judge decisions in a sample round. See invalid_judge_round.json")
        print(json.dumps({k: v for k, v in metrics.items() if k not in ("rows", "data")}))


if __name__ == "__main__":
    main()
