#!/usr/bin/env bash
# Wait without reserving the GPU. Do not change any previously deployed scripts.
set -euo pipefail
umask 077
T="$(cd "$(dirname "$0")" && pwd)"
P=data/processed/cmdpo/rtmed5090_s5
B=data/processed/cmdpo/rtmed5090_s6
D=logs/rtx5090_v1/launch
FAST="$(dirname "$PWD")/envs/vllm/bin/python"
export HF_HUB_OFFLINE=1 VLLM_USE_FLASHINFER_SAMPLER=0 VLLM_WORKER_MULTIPROC_METHOD=spawn
export VLLM_NO_USAGE_STATS=1 TOKENIZERS_PARALLELISM=false OMP_NUM_THREADS=1
export PATH="$(dirname "$PWD")/venv/bin:$PATH"
exec 8>"$B/handoff.lock"
flock -n 8
[[ ! -e "$B/complete.json" && ! -e "$B/skipped.json" && ! -e "$B/run.rc" ]]
trap 'rc=$?; echo "$rc" > "$B/run.rc"; echo "$(date -Is) exit=$rc"' EXIT
pid="$(cat "$P/run.pid")"
[[ "$pid" =~ ^[1-9][0-9]*$ ]]
guard() {
    for flag in data/processed/cmdpo/rtmed5090_{v1,s1,s2,s3,s4,s5,s6}/PAUSE "$D/STOP_AFTER_PHASE" "$D/dual.cancel"; do
        if [[ -e "$flag" ]]; then exit 94; fi
    done
    [[ "$(cat "$P/run.pid")" == "$pid" ]]
}
echo "$(date -Is) waiting for S5 pid=$pid"
while [[ ! -f "$P/run.rc" ]]; do
    guard
    if ! kill -0 "$pid" 2>/dev/null && [[ ! -f "$P/run.rc" ]]; then exit 95; fi
    sleep 10
done
guard
[[ "$(cat "$P/run.rc")" == 0 && -s "$P/complete.json" ]]
exec 9>runs/rtx5090_v1/gpu.lock
flock -w 90 9
guard
nvidia-smi --query-gpu=name --format=csv,noheader | grep -q 'RTX 5090'
active="$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)"
[[ -z "$active" ]]
(cd "$T" && sha256sum --quiet -c supplement.sha256 && sha256sum --quiet -c travel.sha256 && sha256sum --quiet -c s4.sha256 && sha256sum --quiet -c s5.sha256 && sha256sum --quiet -c s6.sha256)
echo "$(date -Is) recheck provenance and both domain gaps"
"$FAST" -u "$T/rtmed_s6.py"
