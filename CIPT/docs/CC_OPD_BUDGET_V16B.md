# CC-OPD budget comparison v16b

This is a mechanism baseline under a fixed budget. Do not report it as replication of the original scores, a full HIR epoch, or an end-to-end CIPT comparison. The task and evaluation distribution must also be aligned before comparing to CIPT.

Run from the CIPT root on Linux with hardware/a800/device.yaml configured for Qwen3-4B-Instruct-2507, the experiment_eval32 split, official_eval_v6 and upstream scoring assets. Supply CC_QWEN_BASE_URL pointing to a trusted local Qwen2.5-14B-AWQ OpenAI-compatible endpoint with JSON Schema support. Set CC_VLLM_PYTHON if the vLLM environment is elsewhere. Preserve NLTK_DATA. Keep the judge and its network tunnel alive.

    mkdir -p logs/cc_budget_v16b
    nohup /root/autodl-tmp/envs/cipt/bin/python scripts/run_cc_budget.py >>logs/cc_budget_v16b/queue.log 2>&1 </dev/null &

Rerun the same command only with unchanged assets, code, judge and protocol. A Linux process lock prevents concurrent launch. Check queue.log and individual stage logs. The runner resumes training checkpoints, skips finished arms and reuses generation caches. It does not power off the host. GPU generation completion and completion of remote scoring are separate milestones.

* Seeds 0, 1 and 2. One independent GRPO-IR teacher per seed, then CC-OPD and vanilla OPD with identical initial base and teacher per seed. Both students use on-policy draws, so outputs can diverge after the first update.
* HF live LoRA rollout, rank 16, alpha 32. Each seed has 12 teacher and 24 steps per student. Eight prompts per step, four responses per prompt, 512 new tokens, micro-batch 2, student mini-batch 16. This totals 5,760 sampled trajectories. Do not confuse the available 16,936 training examples with examples consumed.
* HIR holdout 32 per arm, greedy 512. Seven external sets in full, 5,505 prompts, greedy one response up to 1,024 tokens. One frozen base shared across seeds plus nine adapters, 55,050 external generations. Seed 0 is the fixed external decoding seed. Paths are runs/cc_budget_v16b/seed*/external/ARM/SUITE. Use seed0/external/base for all three comparisons.
* vLLM spawn, one engine per arm reused across seven suites. Separate scoring workers use released scoring programs with local judge substitution. GRPO binary checks and CFBench use ordered binary JSON constrained decoding. Report judge parse failures, context overflows, full-denominator metrics and truncation limitations. Context overflows are counted as failures, not evidence the model violated the task. Exclude incomplete external rounds from claims.
* The earlier runs/cc_budget_v16 pilot used unconstrained judge formatting and stopped on invalid JSON. Never pool those weights or timings with the v16b comparison.
