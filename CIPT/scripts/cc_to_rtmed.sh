#!/usr/bin/env bash
# Start from the frozen CIPT root. Keep this file in ../setup/dual_v1.
set -euo pipefail
umask 077
T=$(dirname "$(realpath "$0")")
D=logs/rtx5090_v1/launch
R=runs/rtx5090_v1
E=runs/cc_rules_5090_v1
B=data/processed/cmdpo/rtmed5090_v1
STOP="$D/STOP_AFTER_PHASE"
RULE="$T/../cc_rules_5090.py"
FAST="$(dirname "$PWD")/envs/vllm/bin/python"
export PATH="$(dirname "$PWD")/venv/bin:$PATH" HF_HUB_OFFLINE=1 VLLM_USE_FLASHINFER_SAMPLER=0
export VLLM_WORKER_MULTIPROC_METHOD=spawn VLLM_NO_USAGE_STATS=1 TOKENIZERS_PARALLELISM=false
export OMP_NUM_THREADS=1 NLTK_DATA="$PWD/third_party/nltk_data"
unset PYTHONPATH CC_QWEN_API_KEY DASHSCOPE_API_KEY DEEPSEEK_API_KEY
stamp(){ echo "$(date -Is) $*" | tee -a "$D/events.log"; }
check_stop(){ if [[ -e "$STOP" || -e "$D/dual.cancel" || -e "$B/PAUSE" ]]; then exit 94; fi; }
test -s "$RULE" && test -s "$T/cc_closeout.py" && test -x "$FAST" || exit 91
exec 6>"$D/dual.lock"
flock -n 6 || exit 90
echo $$ >"$D/dual.pid"
exec 8>>"$D/queue.lock"
if [[ "$1" == handoff ]]; then
    check_stop
    old=$(cat "$D/queue.pid")
    [[ "$old" == "$2" && ! -e "$D/queue.rc" ]]
    grep -aq 'cc_first_5090.sh' "/proc/$old/cmdline"
    grep -q 'BEGIN rules-s2-' "$D/events.log"
    [[ $(tail -1 "$D/events.log") == *"BEGIN rules-s2-"* ]]
    token="DUAL_FROM_${old}_TO_$$"
    (set -C; echo "$token" >"$STOP")
    stamp "DUAL waiting for active rule arm, old pid=$old"
    flock 8
    [[ $(cat "$D/queue.pid") == "$old" && $(cat "$D/queue.rc") == 94 &&
       $(cat "$STOP") == "$token" && ! -e "$D/dual.cancel" ]]
    mv "$STOP" "$D/dual.consumed.$old"
elif [[ "$1" == resume ]]; then
    flock -n 8 || exit 90
else
    exit 2
fi
check_stop
if [[ -e "$D/queue.rc" ]]; then mv "$D/queue.rc" "$D/queue.$(date +%s).rc.bak"; fi
if [[ -e "$D/cc_rules.rc" ]]; then mv "$D/cc_rules.rc" "$D/cc_rules.$(date +%s).rc.bak"; fi
echo $$ >"$D/queue.pid"
end(){ rc=$?; trap - EXIT; echo "$rc" >"$D/queue.rc"; stamp "DUAL QUEUE EXIT $rc"; }
trap end EXIT
stamp "DUAL verify 21 stages and finish external rules"
python "$T/cc_closeout.py" --runner-dir "$T/.." --check-main
for seed in 0 1 2; do
    for arm in base cc_opd opd teacher; do
        if [[ "$arm" == base && "$seed" != 0 ]]; then continue; fi
        check_stop
        n=rules-s$seed-$arm
        if python "$RULE" verify --seed "$seed" --arm "$arm" >"$E/$n-dual.verify" 2>&1; then continue; fi
        # A previous validated arm should never silently regenerate on evidence corruption.
        [[ ! -f "$E/seed$seed/$arm/scores.json" ]] || exit 95
        stamp "BEGIN $n"
        flock -w 120 "$R/gpu.lock" timeout -k 60s 6h "$FAST" -u "$RULE" generate --seed "$seed" --arm "$arm" >"$E/$n-$$.log" 2>&1
        CUDA_VISIBLE_DEVICES="" python -u "$RULE" score --seed "$seed" --arm "$arm" >"$E/$n-score-$$.log" 2>&1
        stamp "END $n rc=0"
    done
done
check_stop
rc=0
python "$T/cc_closeout.py" --runner-dir "$T/.." || rc=$?
if [[ "$rc" != 0 && "$rc" != 23 ]]; then echo "$rc" >"$D/cc_rules.rc"; exit "$rc"; fi
echo 0 >"$D/cc_rules.rc"
stamp "END CC rules rc=0, decision=$rc"
[[ "$rc" == 0 ]] || exit "$rc"
check_stop
(cd "$T" && sha256sum -c READY.sha256)
[[ $(df -PB1 . | tail -1 | awk '{print $4}') -gt 6442450944 ]]
mkdir -p "$B"
stamp "BEGIN CM-DPO disjoint 5090 world generation"
flock -w 120 "$R/gpu.lock" "$FAST" -u "$T/rtmed5090.py" generate >"$B/generate-$$.log" 2>&1
stamp "END 5090 generation. Audit both sources before training."
