#!/usr/bin/env bash
set -euo pipefail
umask 077
T="$(cd "$(dirname "$0")" && pwd)"
B=data/processed/cmdpo/rtmed5090_s7
D=logs/rtx5090_v1/rtmed_s6_1050
[[ -f "$D/STOP" && "$(cat "$D/run2.rc")" == 143 && ! -e "$B/complete.json" ]]
exec 9>runs/rtx5090_v1/gpu.lock
flock -n 9
[[ -z "$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)" ]]
nvidia-smi --query-gpu=name --format=csv,noheader | grep -q 'RTX 5090'
(cd "$T" && for file in supplement travel s4 s5 s6 s7; do sha256sum --quiet -c "$file.sha256" || exit 1; done)
export HF_HUB_OFFLINE=1 VLLM_USE_FLASHINFER_SAMPLER=0 VLLM_WORKER_MULTIPROC_METHOD=spawn
export VLLM_NO_USAGE_STATS=1 TOKENIZERS_PARALLELISM=false OMP_NUM_THREADS=1
export PATH="$(dirname "$PWD")/venv/bin:$PATH"
trap 'rc=$?; echo "$rc" > "$B/run.rc"; echo "$(date -Is) exit=$rc"' EXIT
"$(dirname "$PWD")/envs/vllm/bin/python" -u "$T/rtmed_s7.py"
