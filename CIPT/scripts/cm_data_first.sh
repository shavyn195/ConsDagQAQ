#!/usr/bin/env bash
# Run from CIPT root. Do not release the training hold from this worker.
set -eu
umask 077
D=logs/rtx5090_v1/cm_data_first_v1
L=logs/rtx5090_v1/rtmed_s8_1600
R=runs/rtx5090_v1/main/rtmed_s8_1600/seed0
V=/root/autodl-tmp/envs/vllm/bin
export PATH="$V:$PATH" HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false OMP_NUM_THREADS=2
export VLLM_WORKER_MULTIPROC_METHOD=spawn VLLM_NO_USAGE_STATS=1
export PYTHONPATH="$PWD:$PWD/cmd-dpo:$PWD/cc-opd:$PWD/cipt"
exec 7>>"$D/data.lock"
flock -n 7
trap 'echo "$?" > "$D/worker.rc"' EXIT
date -Is
echo "Waiting for CM checkpoint"
until test -s "$L/run.rc"; do
 test "$SECONDS" -lt 1000
 test ! -e "$D/STOP"
 sleep 3
done
test "$(cat "$L/run.rc")" = 1
grep -q 'ValueError: Stopped' "$L/run.log"
test -e "$R/cmdpo_dpo.done"
test ! -e "$R/cmdpo_eval.done"
exec 9>>runs/rtx5090_v1/gpu.lock
flock -w 90 9
sha256sum --quiet -c "$D/source.sha256"
sha256sum --quiet -c "$L/s8.sha256"
test "$L/STOP" -ef "$D/hold"
test "$(df -B1 --output=avail .|tail -1)" -gt 7000000000
for phase in screen wording; do
 date -Is
 echo "$phase"
 test ! -e "$D/STOP"
 rc=0
 timeout -k 40s 45m "$V/python" -u "$D/cm_data_first.py" "$phase" >"$D/$phase.log" 2>&1 || rc=$?
 echo "$rc" > "$D/$phase.rc"
 test "$rc" = 0 || exit "$rc"
done
date -Is
echo "Ready for review"
