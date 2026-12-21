#!/usr/bin/env bash
# 租卡后在服务器上执行一次：安装缺失依赖并把 HF_HOME / pip cache 全部指到数据盘。
set -euo pipefail
export PATH=/root/miniconda3/bin:$PATH
export HF_HOME=/root/autodl-tmp/hf_home
export PIP_CACHE_DIR=/root/autodl-tmp/pip_cache
export HF_ENDPOINT=https://hf-mirror.com
mkdir -p "$HF_HOME" "$PIP_CACHE_DIR" /root/autodl-tmp/models
python -m pip install -r env/requirements.lock.txt --no-deps 2>&1 | tail -5 || true
python -m pip install -r env/requirements.lock.txt
python -c "import nltk; nltk.download('punkt_tab'); nltk.download('punkt')" 2>/dev/null || true
pip cache purge >/dev/null 2>&1 || true
echo "安装完成："; python -c "import torch, transformers, peft; print('torch', torch.__version__, 'transformers', transformers.__version__, 'peft', peft.__version__)"
