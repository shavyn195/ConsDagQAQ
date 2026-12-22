#!/usr/bin/env bash
# CIPT 一键入口。用法：
#   bash run_all.sh --stage {demo|smoke|cmdpo|ccopd|cipt|eval|all} --device {rtx4060|a800} [--force] [--with-teacher] [--no-tensorboard]
#   PYTHON=/path/to/python bash run_all.sh ...   # 指定解释器（默认 python）
# 每个 stage 启动前自动预检（环境 lock、GPU、磁盘、代码 hash），预检不过不启动训练（fail-fast）；
# 已完成且代码未变的步骤自动跳过；日志落 logs/<stage>/<timestamp>/，并自动启动 TensorBoard(6006)。
set -euo pipefail
cd "$(dirname "$0")"
if [[ -z "${PYTHON:-}" && -x /root/autodl-tmp/envs/cipt/bin/python ]]; then
  PYTHON=/root/autodl-tmp/envs/cipt/bin/python
else
  PYTHON="${PYTHON:-python}"
fi
export PATH="/root/miniconda3/bin:$PATH"          # 服务器非登录 shell 的 conda 路径
export HF_HOME="${HF_HOME:-/root/autodl-tmp/hf_home}"
export PIP_CACHE_DIR="${PIP_CACHE_DIR:-/root/autodl-tmp/pip_cache}"
export NLTK_DATA="${NLTK_DATA:-/root/autodl-tmp/nltk_data}"
export HF_ENDPOINT="${HF_ENDPOINT:-https://hf-mirror.com}"
STAGE="demo"; DEVICE="rtx4060"; FORCE=""; EXTRA=""; TB="yes"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --stage) STAGE="$2"; shift 2;;
    --device) DEVICE="$2"; shift 2;;
    --force) FORCE="--force"; shift;;
    --with-teacher) EXTRA="$EXTRA --with-teacher"; shift;;
    --seed) EXTRA="$EXTRA --seed $2"; shift 2;;
    --no-tensorboard) TB="no"; shift;;
    *) echo "未知参数 $1"; exit 2;;
  esac
done
CFG="hardware/${DEVICE}/device.yaml"
[[ -f "$CFG" ]] || { echo "找不到设备配置 $CFG（换卡请在 hardware/<新设备>/ 新增 device.yaml）"; exit 2; }

echo "== 代码 hash 校验（同步脚本写入 .cipt_code_hash）=="
if [[ -f .cipt_code_hash ]]; then
  LOCAL_HASH=$("$PYTHON" -c "import sys; sys.path.insert(0,'.'); from common.preflight import code_hash; print(code_hash())")
  [[ "$LOCAL_HASH" == "$(cat .cipt_code_hash)" ]] || { echo "代码与 .cipt_code_hash 不一致：请重新执行 scripts/sync_to_server.sh"; exit 3; }
fi

echo "== 预检 =="
"$PYTHON" -m common.preflight --device-config "$CFG" --stage "$STAGE"

if [[ "$TB" == "yes" ]]; then
  if ! curl -s -o /dev/null http://127.0.0.1:6006/ 2>/dev/null; then
    mkdir -p logs
    nohup "$PYTHON" -m tensorboard.main --logdir logs --port 6006 --bind_all > logs/tensorboard.log 2>&1 &
  else
    echo "TensorBoard 已在 6006 端口运行"
  fi
fi

echo "== 运行 stage=$STAGE device=$DEVICE =="
exec "$PYTHON" scripts/run_stage.py --stage "$STAGE" --device "$DEVICE" $FORCE $EXTRA
