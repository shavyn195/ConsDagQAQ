#!/usr/bin/env bash
# Run from CIPT. Keep control scripts outside the frozen training tree.
set -euo pipefail
umask 077
export PATH="$(dirname "$PWD")/venv/bin:$PATH"
L=logs/rtx5090_v1/launch
R=runs/rtx5090_v1
E=runs/cc_rules_5090_v1
SELF=$(dirname "$(realpath "$0")")
RULE="$SELF/cc_rules_5090.py"
FAST="$(dirname "$PWD")/envs/vllm/bin/python"
LOCK="$L/STOP_AFTER_PHASE"
test -f scripts/launch_5090.sh && test -s "$RULE" && test -s "$E/preflight.json"
test "$(cat "$L/probe.rc")" = 0
test "$(find "$R/probe" -type f -name '*.done' |wc -l)" -eq 7
stamp(){ echo "$(date -Is) $*" | tee -a "$L/events.log"; }
check_stop(){ if [[ -e "$LOCK" ]]; then stamp "STOP requested"; exit 94; fi; }
exec 7>"$L/cc_first.lock"
flock -n 7 || exit 90
echo $$ >"$L/cc_first.pid"
exec 8>>"$L/queue.lock"
if [[ "$1" == handoff ]]; then
    old=$(cat "$L/queue.pid")
    [[ "$old" == "$2" && ! -e "$LOCK" && ! -e "$L/queue.rc" ]]
    kill -0 "$old"
    grep -aq 'priority5090.sh' "/proc/$old/cmdline"
    grep -q 'BEGIN s1-ccopd-train ' "$L/events.log"
    [[ ! -e "$L/s1-ccopd-train.rc" ]]
    token="CC_FIRST_FROM_${old}_TO_$$"
    (set -C; echo "$token" >"$LOCK")
    echo "$token" >"$L/cc_first.pending"
    echo "Waiting for the active CC seed 1 training process to finish"
    flock 8
    [[ $(cat "$L/queue.pid") == "$old" && $(cat "$L/queue.rc") == 94 &&
       $(cat "$L/s1-ccopd-train.rc") == 0 && $(cat "$LOCK") == "$token" &&
       $(cat "$L/cc_first.pending") == "$token" && ! -e "$L/cc_first.cancel" ]]
    mv "$LOCK" "$L/cc_first.consumed.$old"
    mv "$L/cc_first.pending" "$L/cc_first.confirmed.$old"
elif [[ "$1" == resume ]]; then
    flock -n 8 || exit 90
    check_stop
else
    exit 2
fi
if [[ -f "$L/queue.rc" ]]; then mv "$L/queue.rc" "$L/queue.$(date +%s).rc.bak"; fi
echo $$ >"$L/queue.pid"
end(){ rc=$?; trap - EXIT; echo "$rc" >"$L/queue.rc"; stamp "CC-FIRST QUEUE EXIT $rc"; }
trap end EXIT
stamp "CC-FIRST ready"
phase(){
    local line="$1" seed="$2" task="$3" n="s$2-$1-$3" log rc
    for attempt in 1 2; do
        check_stop
        log="$L/$n-ccfirst-$$-$attempt.log"
        stamp "BEGIN $n attempt=$attempt disk_free=$(df -h .|tail -1|awk '{print $4}')"
        rc=0
        flock -w 120 "$R/gpu.lock" true || exit 96
        bash scripts/launch_5090.sh "$task" --lines "$line" --seeds "$seed" >"$log" 2>&1 || rc=$?
        echo "$rc" >"$L/$n.rc"
        stamp "END $n rc=$rc"
        if [[ "$rc" == 0 ]]; then return 0; fi
        if [[ "$attempt" == 1 ]] && grep -Eqi 'connection (reset|error|aborted)|timeout|timed out|429|rate.limit|502|503|504|judge format probe failed|temporarily unavailable' "$log"; then
            sleep 30
        else
            return "$rc"
        fi
    done
}
rules(){
    local seed arm name
    export HF_HUB_OFFLINE=1 VLLM_USE_FLASHINFER_SAMPLER=0 VLLM_WORKER_MULTIPROC_METHOD=spawn
    export VLLM_NO_USAGE_STATS=1 TOKENIZERS_PARALLELISM=false OMP_NUM_THREADS=1 NLTK_DATA="$PWD/third_party/nltk_data"
    unset PYTHONPATH CC_QWEN_API_KEY DASHSCOPE_API_KEY DEEPSEEK_API_KEY
    check_stop
    stamp "BEGIN CC rules vLLM probe"
    flock -w 120 "$R/gpu.lock" timeout -k 30s 720s "$FAST" -u "$RULE" smoke >"$E/probe-$$.log" 2>&1 || return $?
    for seed in 0 1 2; do
        for arm in base cc_opd opd teacher; do
            if [[ "$arm" == base && "$seed" != 0 ]]; then continue; fi
            check_stop
            name="rules-s$seed-$arm"
            if python "$RULE" verify --seed "$seed" --arm "$arm" >"$E/$name.verify" 2>&1; then continue; fi
            stamp "BEGIN $name"
            flock -w 120 "$R/gpu.lock" timeout -k 60s 6h "$FAST" -u "$RULE" generate --seed "$seed" --arm "$arm" >"$E/$name-$$.log" 2>&1 || return $?
            CUDA_VISIBLE_DEVICES="" python -u "$RULE" score --seed "$seed" --arm "$arm" >"$E/$name-score-$$.log" 2>&1 || return $?
            stamp "END $name rc=0"
        done
    done
    python "$RULE" summary || return $?
}
# Reruns use run_stage's checks of code, dependencies and output hashes.
if [[ "$1" == handoff ]]; then
    phase ccopd 1 eval
    phase ccopd 2 train
    phase ccopd 2 eval
else
    for s in 0 1 2; do phase ccopd "$s" train; phase ccopd "$s" eval; done
fi
test "$(find "$R/main/ccopd" -name '*.done' | wc -l)" = 21
stamp "CC main 21/21; starting independent rule evaluation"
# Any optional inference failure must not idle a GPU or contaminate a baseline.
rules_rc=0
( rules ) || rules_rc=$?
echo "$rules_rc" >"$L/cc_rules.rc"
stamp "END CC rules rc=$rules_rc"
if [[ "$rules_rc" == 94 ]]; then exit 94; fi
for s in 0 1 2; do
    if [[ "$1" == handoff && "$s" == 0 ]]; then continue; fi
    phase cmdpo "$s" train
    phase cmdpo "$s" eval
done
test "$(find "$R/main/ccopd" "$R/main/cmdpo" -name '*.done' |wc -l)" = 48
stamp "BASELINES complete 48/48; resume CIPT"
for s in 0 1 2; do phase cipt "$s" train; phase cipt "$s" eval; done
test "$(find "$R/main" -name '*.done'|wc -l)" = 102
stamp "MAIN markers 102/102; CC rules rc=$rules_rc"
exit "$rules_rc"
