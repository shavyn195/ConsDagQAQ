#!/usr/bin/env bash
# This process only waits for the exact S1 parent. It never starts a replacement S1.
set -euo pipefail
umask 077
T="$(cd "$(dirname "$0")" && pwd)"
A=data/processed/cmdpo/rtmed5090_s1
B=data/processed/cmdpo/rtmed5090_s2
D=logs/rtx5090_v1/launch
FAST="$(dirname "$PWD")/envs/vllm/bin/python"
export HF_HUB_OFFLINE=1 VLLM_USE_FLASHINFER_SAMPLER=0 VLLM_WORKER_MULTIPROC_METHOD=spawn
export VLLM_NO_USAGE_STATS=1 TOKENIZERS_PARALLELISM=false OMP_NUM_THREADS=1
export PATH="$(dirname "$PWD")/venv/bin:$PATH"
exec 8>"$B/handoff.lock"
flock -n 8
[[ ! -e "$B/complete.json" && ! -e "$B/skipped.json" && ! -e "$B/run.rc" ]]
trap 'rc=$?; echo "$rc" > "$B/run.rc"; echo "$(date -Is) exit=$rc"' EXIT
parent="$(cat "$A/run.pid")"
[[ "$parent" =~ ^[1-9][0-9]*$ ]]
guard() {
    for flag in "$A/PAUSE" "$B/PAUSE" data/processed/cmdpo/rtmed5090_v1/PAUSE "$D/STOP_AFTER_PHASE" "$D/dual.cancel"; do
        if [[ -e "$flag" ]]; then exit 94; fi
    done
    [[ "$(cat "$A/run.pid")" == "$parent" ]]
}
echo "$(date -Is) wait for S1 pid=$parent"
while [[ ! -f "$A/run.rc" ]]; do
    guard
    if ! kill -0 "$parent" 2>/dev/null && [[ ! -f "$A/run.rc" ]]; then exit 95; fi
    sleep 10
done
guard
[[ "$(cat "$A/run.rc")" == 0 && -s "$A/complete.json" ]]
exec 9>runs/rtx5090_v1/gpu.lock
flock -w 90 9
guard
[[ -z "$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)" ]]
(cd "$T" && sha256sum --quiet -c supplement.sha256)
echo "$(date -Is) verify parent and check retail gap"
"$FAST" -u "$T/rtmed_retail_s2.py"
