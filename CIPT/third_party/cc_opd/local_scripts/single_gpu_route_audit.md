# Official single-GPU route: source audit, not executed training

Checked against the pinned official source on 2026-12-19. Current full-541 IFEval inference stays running; do not install/change GPU dependencies during that run.

- `training/README.md` requires flash-attn 2.7.0.post2 and vLLM 0.8.5, and starts from a prepared RL teacher. It explicitly says public HIR bullet prompts do not reproduce the inline teacher-aligned LOO counterfactuals. Official teacher-aligned JSONL remains missing.
- `code/verl/workers/fsdp_workers.py:204` selects `flash_attention_2`; the separate environment currently lacks flash-attn. Passing CPU smoke and sequential HF short training does not validate this worker.
- `training/scripts/train.sh` exposes GPUS_PER_NODE, offloading and small batches, so a one-card diagnostic is configurable. It still fixes remove-padding=True, rollout backend vLLM, GPU-memory utilization=0.7, eager=False and free-cache=False. Setting GPUS_PER_NODE=1 alone does not establish memory compatibility.
- A future one-step diagnostic must separately validate flash-attn import/CUDA backward, vLLM generation, Ray worker initialization and actual actor optimization. Pin a compatible wheel/source version, hash the asset, and retain install/launch logs. Do not silently alter the upstream files or replace attention while calling the run official.
- Keep original model/data substitutions explicit. A small non-RL 1.5B teacher and 0.5B actor can test the released distributed training path but cannot recover the original teacher or reproduce the paper's reported outcome.
- Before launch freeze actor/teacher/context/batch/rollout/validation/checkpoint settings, preflight data and paths, inspect generated configuration, and measure memory. Stop on dependency/worker error or OOM; preserve the run and use the first traceback for diagnosis. No speculative multi-hour run until this gate passes.

This is an implementation feasibility audit only. No claim that official Ray/vLLM training has passed follows from it.
