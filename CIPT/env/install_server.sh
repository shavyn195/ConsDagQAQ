#!/usr/bin/env bash
# 租卡后在服务器项目根目录执行一次：在数据盘建独立 venv（复用镜像 torch），安装锁定依赖。
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH=/root/miniconda3/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
DATA_ROOT=/root/autodl-tmp
VENV="$DATA_ROOT/envs/cipt"
export HF_HOME="$DATA_ROOT/hf_home"
export PIP_CACHE_DIR="$DATA_ROOT/pip_cache"
export NLTK_DATA="$DATA_ROOT/nltk_data"
export HF_ENDPOINT=https://hf-mirror.com
export PIP_INDEX_URL=https://pypi.org/simple
mkdir -p "$HF_HOME" "$PIP_CACHE_DIR" "$NLTK_DATA" "$DATA_ROOT/models"
if [ ! -x "$VENV/bin/python" ]; then
  python -m venv --system-site-packages "$VENV"
fi
PY="$VENV/bin/python"
# 复用镜像自带 torch，避免重复安装数 GB CUDA wheel；先补齐依赖，再强制锁定顶层包版本。
grep -vE '^(torch|torchvision|torchaudio|triton)==' env/requirements.lock.txt > "$DATA_ROOT/requirements.server.txt"
"$PY" -m pip install -r "$DATA_ROOT/requirements.server.txt"
"$PY" -m pip install --no-deps --ignore-installed -r "$DATA_ROOT/requirements.server.txt"
"$PY" -m pip install -r env/requirements.scorers.txt
if [[ ! -f "$NLTK_DATA/tokenizers/punkt_tab.zip" || ! -f "$NLTK_DATA/tokenizers/punkt.zip" ]]; then
  timeout 120 "$PY" -c "import nltk; nltk.download('punkt_tab', download_dir='$NLTK_DATA'); nltk.download('punkt', download_dir='$NLTK_DATA')" \
    || echo "警告：NLTK 数据下载失败；请从可信环境手动补齐到 $NLTK_DATA/tokenizers/"
fi
if [[ "${CIPT_SKIP_SPACY:-0}" != "1" ]]; then
  timeout 180 "$PY" -m spacy download en_core_web_sm \
    || echo "警告：spaCy 英文模型下载失败（GitHub 数据源不稳定）；核心测试不依赖该模型"
fi
"$PY" - <<'PY'
import torch, transformers, peft, accelerate, tensorboard
print("python environment ready")
print("torch", torch.__version__, "cuda", torch.version.cuda, "gpu_available", torch.cuda.is_available())
print("transformers", transformers.__version__, "peft", peft.__version__, "accelerate", accelerate.__version__, "tensorboard", tensorboard.__version__)
PY
echo "venv: $VENV"
