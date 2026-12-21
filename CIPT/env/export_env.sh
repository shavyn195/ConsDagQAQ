#!/usr/bin/env bash
# 固化环境：在目标机器上执行，生成 env/requirements.lock.txt（关键包）与完整 pip freeze 快照。
set -euo pipefail
cd "$(dirname "$0")/.."
python -m pip list --format=freeze 2>/dev/null | grep -iE "^(torch|transformers|peft|accelerate|tensorboard|safetensors|huggingface[_-]hub|pyyaml|langdetect|nltk|immutabledict|numpy)==" > /tmp/_lock.txt
{ echo "# CIPT 环境锁定文件（$(date +%F）由 env/export_env.sh 生成，目标：$(python -c 'import torch,platform;print("torch",torch.__version__,"python",platform.python_version()))'）"; cat /tmp/_lock.txt; } > env/requirements.lock.txt
python -m pip freeze > env/pip_freeze_$(hostname)_$(date +%Y%m%d).txt
conda env export -n base > env/conda_env_$(date +%Y%m%d).yml 2>/dev/null || true
echo "已生成：env/requirements.lock.txt 与 pip freeze / conda env 快照"
