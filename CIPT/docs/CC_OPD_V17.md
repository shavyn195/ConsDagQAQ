# CC-OPD V17 comparison

This supersedes the 12/24-step pilot for the mechanism baseline. Keep V16b separate.

* Qwen3-4B-Instruct-2507, LoRA rank 16, alpha 32, no dropout, seven projection modules. HIR split 16,936 training and 32 held out. Seeds 0, 1, 2. Each seed starts fresh.
* 100 GRPO-IR steps per teacher. Both students start from the same base and use that seed's independent teacher. 200 CC-OPD steps and 200 vanilla OPD steps. Each step samples 16 prompts with four responses each. 64 trajectories, mini-batch 32, two updates, micro-batch 2. Total 96,000 trajectories. The 512-token response cap, prompt coverage and rollout group size differ from the paper.
* Teacher LR 1e-6, 10 warmup updates with the current scheduler, temperature 0.99, top-p 0.99, top-k 100, asymmetric clip 0.2/0.27. Student LR 2e-6, no warmup, temperature and top-p 1. CC shaping lambda 2, c 5, rho 1. Vanilla disables shaping. Retain quarter, half and three-quarter adapters for learning curves. Use the final checkpoint for the prespecified comparison. Do not select on test results.
* Same HIR and external evaluation settings as V16b. Seven full suites, 55,050 generated answers, greedy, fixed base shared across seeds. Report missing scores and context overflows. This does not establish convergence or a matched comparison on CIPT tasks.

## Split deployment

The Linux launcher uses CC_PROTOCOL=v17 and CC_QWEN_BASE_URL pointing to a direct SSH forward on loopback port 18175. Start scripts/run_cc_budget.py from the project root with output appended to logs/cc_v17/queue.log. Use the training interpreter and the separate CC_VLLM_PYTHON for external inference.

scripts/cc_handoff.py gpu checks the queue lock every 90 seconds, retries interrupted stages and copies outputs to the dedicated 3090 incoming directory over restricted SSH. This instance uses a pinned host key and a temporary transfer identity outside the repo. The receiving host runs scripts/cc_handoff.py judge from incoming, with a local model on port 8000. Its forced SSH command accepts write-only rsync to incoming and returns the contents of ../ready for status. Both hosts require identical benchmark assets and scoring code. Each host keeps its own lock.

Auto-off requires CC_AUTO_OFF=1 and CC_GPU_HOST equal to the sending host name. The sender waits for the GPU completion marker, 70 response sets, 12 HIR reports, nine final adapters, matching SHA-256 manifests, a reachable judge and at least one scored set on the receiver. Only the A800 invokes the provider shutdown command. Scoring may continue on the 3090. The training host retains optimizer state and intermediate adapters. Keep its persistent disk. Revoke the temporary transfer key when done.
