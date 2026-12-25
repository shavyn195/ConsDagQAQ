"""评测：greedy 解码（T=0）→ schema 解析 → 符号验证 → PR / DR / S̄（论文 §6.2）。

score_outputs 是纯函数，可用手工构造的 golden case 做单元测试。
"""
from __future__ import annotations

import os

from .data import prompt_ids
from .schema import parse_plan, strip_trace
from .verifier import CONSTRAINTS, soft_score, verify_travel


def score_outputs(records: list[dict], outputs: list[str]) -> dict:
    """每个输出严格按 schema 解析；解析失败计入 PR 分母，单列格式失败，不猜测无法检查的约束，不做 LLM 重解析。"""
    if len(records) != len(outputs):
        raise ValueError(f"expected {len(records)} outputs, got {len(outputs)}")
    n = len(records)
    parsed = feasible = 0
    softs, viol = [], {k: 0 for k in CONSTRAINTS}
    rows = []
    for rec, text in zip(records, outputs):
        domain = rec.get("domain", "travel")
        parser, verifier, scorer, constraints = parse_plan, verify_travel, soft_score, CONSTRAINTS
        if domain == "retail":
            from . import retail
            parser, verifier, scorer, constraints = retail.parse_plan, retail.verify_retail, retail.soft_score, retail.CONSTRAINTS
        elif domain != "travel":
            raise ValueError(f"unknown evaluation domain: {domain}")
        for k in constraints:
            viol.setdefault(k, 0)
        plan, err = parser(strip_trace(text))
        row = {"id": rec["id"], "response": text, "domain": domain, "decoded": plan is not None, "error": err}
        if plan is None:
            row.update(feasible=False, soft=None)
        else:
            v = verifier(plan, rec["profile"], rec["kb"], active=rec["profile"].get("active"))
            s = scorer(plan, rec["prefs"], rec["kb"])
            if domain == "travel":
                strict = verify_travel(plan, rec["profile"], rec["kb"], active=rec["profile"].get("active"),
                                       validation="robustness")
                row.update(robust_feasible=strict.feasible, robustness_reasons=strict.reasons)
            feasible += int(v.feasible)
            parsed += 1
            if v.feasible:
                softs.append(s)
            for k in constraints:
                viol[k] += int(not v.hard[k])
            row.update(feasible=v.feasible, soft=s, hard=v.hard, cost=v.true_cost)
        rows.append(row)
    by_domain = {}
    for domain in sorted({r["domain"] for r in rows}):
        group = [r for r in rows if r["domain"] == domain]
        passed_soft = [r["soft"] for r in group if r["feasible"]]
        by_domain[domain] = {"n": len(group), "pr": sum(r["feasible"] for r in group) / len(group),
                             "dr": sum(r["decoded"] for r in group) / len(group),
                             "soft_mean": sum(passed_soft) / len(passed_soft) if passed_soft else None}
        if domain == "travel":
            by_domain[domain]["robust_pr"] = sum(r.get("robust_feasible",False) for r in group) / len(group)
            by_domain[domain]["paper_only_passes"] = sum(r["feasible"] and not r["robust_feasible"] for r in group)
    return {"n": n, "pr": feasible / n if n else 0.0, "dr": parsed / n if n else 0.0, "by_domain": by_domain,
            "soft_mean": sum(softs) / len(softs) if softs else None, "violations": viol,
            "violations_checked": parsed, "parse_failure": n - parsed, "all_failures": n-feasible,
            "parsed_infeasible": parsed-feasible,
            "robust_pr": sum(r.get("robust_feasible", r["feasible"]) for r in rows)/n if n else 0.0, "rows": rows}


def generate(cfg, model, tok, records: list[dict], max_new_tokens: int | None = None,
             adapter: str | None = None) -> list[str]:
    """greedy 解码（论文：T=0）。按设备配置选择 vLLM 或 HF generate，禁止静默切换。"""
    import torch
    max_new = max_new_tokens or cfg.get("inference.decode.max_new_tokens")
    if cfg.get("inference.engine") == "vllm" and cfg.get("inference.vllm.enabled", default=False):
        if _vllm_python(cfg):
            return _generate_vllm_subprocess(cfg, records, max_new, adapter=adapter)
        return _generate_vllm(cfg, records, max_new, adapter=adapter)
    prompts = [prompt_ids(tok, r["system_prompt"], r["query"]) for r in records]
    tok.padding_side = "left"
    outs, bs = [], int(cfg.get("inference.decode.eval_batch", default=4))
    device = cfg.resolve_device()
    model.eval()
    for i in range(0, len(prompts), bs):
        enc = tok.pad({"input_ids": prompts[i:i + bs]}, padding=True, return_tensors="pt")
        enc = {k: v.to(device) for k, v in enc.items()}
        with torch.no_grad():
            out = model.generate(**enc, max_new_tokens=max_new, do_sample=False,
                                pad_token_id=tok.pad_token_id, eos_token_id=tok.eos_token_id)
        outs.extend(tok.batch_decode(out[:, enc["input_ids"].shape[1]:], skip_special_tokens=True))
    return outs


def _vllm_python(cfg) -> str | None:
    """独立 vLLM venv 的解释器（torch/transformers 版本与训练环境隔离）；不存在返回 None。"""
    exe = cfg.get("inference.vllm.python", default=None) or "/root/autodl-tmp/envs/vllm/bin/python"
    return exe if os.path.exists(exe) else None


def _resolve_adapter_dir(adapter) -> str | None:
    """接受 run_dir（权重在其 adapter/ 子目录）或直接 adapter 目录；找不到 adapter_config.json 返回 None。"""
    if not adapter:
        return None
    from pathlib import Path
    p = Path(adapter)
    if (p / "adapter_config.json").exists():
        return str(p)
    if (p / "adapter" / "adapter_config.json").exists():
        return str(p / "adapter")
    return None


def _generate_vllm_subprocess(cfg, records, max_new: int, adapter: str | None = None) -> list[str]:
    import json
    import subprocess
    import tempfile
    script = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "vllm_generate.py")
    with tempfile.TemporaryDirectory() as td:
        inp, outp = os.path.join(td, "in.json"), os.path.join(td, "out.json")
        with open(inp, "w", encoding="utf-8") as f:
            json.dump({"records": [{"system_prompt": r["system_prompt"], "query": r["query"]} for r in records],
                       "chat_template_kwargs": dict(cfg.get("inference.chat_template_kwargs", default={}) or {})},
                      f, ensure_ascii=False)
        cmd = [_vllm_python(cfg), script, "--model", cfg.model_path("cmd_dpo.backbone"),
               "--input", inp, "--output", outp, "--max-new-tokens", str(max_new),
               "--gpu-memory-utilization", str(cfg.get("inference.vllm.gpu_memory_utilization")),
               "--max-model-len", str(cfg.get("inference.vllm.max_model_len"))]
        if adapter:
            resolved = _resolve_adapter_dir(adapter)
            if resolved is None:
                raise FileNotFoundError(f"未找到 adapter_config.json: {adapter}")
            cmd += ["--adapter", resolved]
        # vLLM/FlashInfer JIT 需要 ninja 等可执行文件在 PATH 中（它们装在 vLLM venv 的 bin 下）
        env = {**os.environ, "PATH": os.pathsep.join([os.path.dirname(cmd[0]), os.environ.get("PATH", "")])}
        subprocess.run(cmd, check=True, env=env)
        with open(outp, encoding="utf-8") as f:
            return json.load(f)["outputs"]


def _generate_vllm(cfg, records, max_new: int, adapter: str | None = None) -> list[str]:
    resolved = _resolve_adapter_dir(adapter)
    if adapter and resolved is None:
        raise FileNotFoundError(f"未找到 adapter_config.json: {adapter}")
    from transformers import AutoTokenizer
    from vllm import LLM, SamplingParams
    source = cfg.model_path("cmd_dpo.backbone")
    tok = AutoTokenizer.from_pretrained(source)
    chat_kwargs = dict(cfg.get("inference.chat_template_kwargs", default={}) or {})
    prompts = [tok.apply_chat_template([{"role": "system", "content": r["system_prompt"]}, {"role": "user", "content": r["query"]}],
                                       tokenize=False, add_generation_prompt=True, **chat_kwargs) for r in records]
    llm_kwargs = dict(model=source, gpu_memory_utilization=float(cfg.get("inference.vllm.gpu_memory_utilization")),
                      max_model_len=int(cfg.get("inference.vllm.max_model_len")))
    lora = None
    if resolved:
        import json
        from pathlib import Path
        try:
            from vllm.lora.request import LoRARequest
        except ImportError:
            from vllm import LoRARequest
        r = 16
        cfg_path = Path(resolved) / "adapter_config.json"
        if cfg_path.exists():
            r = int(json.loads(cfg_path.read_text(encoding="utf-8")).get("r", 16))
        llm_kwargs.update(enable_lora=True, max_lora_rank=max(16, r), max_loras=1, max_cpu_loras=1)
        lora = LoRARequest("adapter", 1, resolved)
    llm = LLM(**llm_kwargs)
    limit = int(cfg.get("inference.vllm.max_model_len"))
    if any(len(tok.encode(p, add_special_tokens=False)) + max_new > limit for p in prompts):
        raise ValueError("Insufficient context for the requested generation budget")
    sps = [SamplingParams(temperature=0.0, max_tokens=max_new) for _ in prompts]
    return [o.outputs[0].text for o in llm.generate(prompts, sps, lora_request=lora)]


def evaluate(cfg, model, tok, records, adapter: str | None = None) -> dict:
    m = score_outputs(records, generate(cfg, model, tok, records, adapter=adapter))
    return m
