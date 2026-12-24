#!/usr/bin/env python
"""在隔离 vLLM venv 中执行 greedy 批量生成（供 cmdpo.evaluate 在 vLLM 不可直接 import 时以子进程调用）。

输入 JSON: {"records": [{"system_prompt": ..., "query": ...}], "chat_template_kwargs": {...}}
输出 JSON: {"outputs": [str, ...]}
"""
import argparse
import json
import os
import sys
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--adapter", default=None, help="PEFT LoRA adapter 目录（base 模型不传）")
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--max-new-tokens", type=int, required=True)
    ap.add_argument("--gpu-memory-utilization", type=float, default=0.35)
    ap.add_argument("--max-model-len", type=int, default=4096)
    a = ap.parse_args()

    # 确保 vLLM venv 的 bin（ninja 等 JIT 依赖）在 PATH 中
    os.environ["PATH"] = os.pathsep.join([str(Path(sys.executable).parent), os.environ.get("PATH", "")])
    from vllm import LLM, SamplingParams

    data = json.loads(Path(a.input).read_text(encoding="utf-8"))
    records = data["records"]
    chat_kwargs = data.get("chat_template_kwargs") or {}

    llm_kwargs = dict(model=a.model, gpu_memory_utilization=a.gpu_memory_utilization,
                      max_model_len=a.max_model_len)
    lora_cls = None
    if a.adapter:
        try:
            from vllm.lora.request import LoRARequest
        except ImportError:
            from vllm import LoRARequest
        lora_cls = LoRARequest
        adapter_cfg = json.loads((Path(a.adapter) / "adapter_config.json").read_text(encoding="utf-8"))
        rank = max(16, int(adapter_cfg.get("r", 16)))
        llm_kwargs.update(enable_lora=True, max_lora_rank=rank, max_loras=1, max_cpu_loras=1)

    llm = LLM(**llm_kwargs)
    tok = llm.get_tokenizer()
    prompts = [tok.apply_chat_template(
        [{"role": "system", "content": r["system_prompt"]}, {"role": "user", "content": r["query"]}],
        tokenize=False, add_generation_prompt=True, **chat_kwargs) for r in records]

    # 内部评测为每个模型保留相同的生成预算，禁止按样本缩短。
    sp_list = []
    for p in prompts:
        plen = len(tok(p, add_special_tokens=False)["input_ids"])
        if plen + a.max_new_tokens > a.max_model_len:
            raise ValueError("Insufficient context for the requested generation budget")
        sp_list.append(SamplingParams(temperature=0.0, max_tokens=a.max_new_tokens))

    lora_request = lora_cls("adapter", 1, a.adapter) if lora_cls else None
    outputs = llm.generate(prompts, sp_list, lora_request=lora_request)
    texts = [o.outputs[0].text for o in outputs]
    Path(a.output).write_text(json.dumps({"outputs": texts}, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
