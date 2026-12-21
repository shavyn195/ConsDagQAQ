#!/usr/bin/env bash
# 服务器资源盘点（只读，不删除任何东西）。用法：python scripts/remote.py bash scripts/server_inventory.sh
set -u
export PATH=/root/miniconda3/bin:$PATH
echo "=== host ==="; hostname; date; nproc; free -g | head -2
echo "=== gpu ==="; nvidia-smi 2>&1 | head -8
echo "=== df ==="; df -h | grep -vE "tmpfs|^Filesystem"
echo "=== disk for autodl-tmp ==="; df -h /root/autodl-tmp 2>&1 | tail -1
for d in /root/autodl-tmp/CIPT /root/autodl-tmp/CIPT_A800; do
  echo "=== $d ==="; [ -d "$d" ] && du -sh "$d"/* "$d"/.[!.]* 2>/dev/null | sort -h | tail -40
done
echo "=== home cache ==="; du -sh /root/.cache/* 2>/dev/null; du -sh /root/.cache/huggingface/* 2>/dev/null
echo "=== conda ==="; conda --version; conda env list; python --version
python -c 'import torch;print("torch",torch.__version__,"cuda",torch.version.cuda,"avail",torch.cuda.is_available())'
echo "=== key packages ==="; pip list 2>/dev/null | grep -iE "^(torch|transformers|peft|trl|accelerate|vllm|verl|flash|datasets|deepspeed|ray|tensorboard|xformers|triton) " 
echo "=== pip cache ==="; pip cache info 2>/dev/null | tail -6
echo "=== conda sizes ==="; du -sh /root/miniconda3/pkgs /root/miniconda3/envs/* 2>/dev/null
echo "=== home ==="; ls -la /root | head -30
echo "=== processes ==="; ps aux --sort=-%mem | head -8
