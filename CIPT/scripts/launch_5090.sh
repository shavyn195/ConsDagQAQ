#!/usr/bin/env bash
# No automatic training on login or GPU attachment. Default action only prints a plan.
set -eu
cd "$(dirname "$0")/.."
root="$PWD"
base="$(dirname "$root")"
if [[ -f "$base/.cc5090/env.sh" ]]; then
    source "$base/.cc5090/env.sh"
    cd "$root"
fi
export NLTK_DATA="$root/third_party/nltk_data"
export PYTHONPATH="$root:$root/cmd-dpo:$root/cc-opd:$root/cipt"
export PYTHONUNBUFFERED=1 TOKENIZERS_PARALLELISM=false
action="${1:-plan}"
if (( $# )); then shift; fi
case "$action" in
    probe|train|all) ;;
    *) unset CC_QWEN_API_KEY CC_QWEN_BASE_URL CC_QWEN_MODEL ;;
esac
case "$action" in
    plan|check|prepare) ;;
    cpu) exec python scripts/verify_5090_cpu.py "$@" ;;
    tests) exec python scripts/run_tests.py "$@" ;;
    probe|train|eval|all)
        mkdir -p runs/rtx5090_v1
        exec 9>runs/rtx5090_v1/gpu.lock
        flock -n 9 || { echo 'Another GPU run is active.' >&2; exit 1; }
        python - <<'PY'
import torch
if not torch.cuda.is_available():
    raise SystemExit("No GPU attached. Use cpu, check or plan.")
free, total = torch.cuda.mem_get_info()
print(torch.cuda.get_device_name(), "free/total GiB", round(free/2**30, 1), round(total/2**30, 1))
if not torch.cuda.is_bf16_supported():
    raise SystemExit("BF16 unavailable")
x = torch.ones((128, 128), device="cuda", dtype=torch.bfloat16)
if (x @ x).sum().item() != 128**3:
    raise SystemExit("GPU kernel check failed")
PY
        ;;
    *) echo "Usage: bash scripts/launch_5090.sh [plan|cpu|tests|check|prepare|probe|train|eval|all] [options]" >&2; exit 2 ;;
esac
exec python scripts/run_5090.py --action "$action" "$@"
