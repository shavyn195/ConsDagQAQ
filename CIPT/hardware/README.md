# 硬件适配说明（hardware/）

核心代码（`cmd-dpo/`、`cc-opd/`、`cipt/` 下的模型、损失、数据管线、训练循环）**不包含任何硬件假设**：
不出现设备名、精度名、batch 大小、序列长度、LoRA 配置的硬编码（`tests/test_hardware_neutrality.py` 自动检查）。
所有硬件相关参数都通过设备配置注入：

```bash
python <某训练脚本> --device-config hardware/<设备>/device.yaml
bash run_all.sh --stage demo --device rtx4060     # --device 映射到 hardware/<device>/device.yaml
```

## 目录

| 目录 | 用途 |
|---|---|
| `rtx4060/` | 本机 RTX 4060 Laptop 8GB：tiny 模型（Qwen3-0.6B）最小 demo，只验证逻辑 |
| `a800/` | 服务器 A800-80GB 单卡：正式实验（PyTorch 2.12 / CUDA 13.0 镜像） |

## 配置项含义（每个 `device.yaml`）

| 键 | 含义 | 备注 |
|---|---|---|
| `hardware.device` | `auto` / `cuda` / `cpu` | auto：有 CUDA 用 CUDA，否则 CPU（无卡调试） |
| `hardware.gpu` / `gpu_count` | GPU 名称与数量 | 仅作记录；核心代码不做多卡假设 |
| `hardware.require_gpu` | 预检是否要求 GPU | rtx4060 为 false（允许 CPU 跑逻辑） |
| `hardware.precision` | `bf16` / `fp16` / `fp32` | 权重 dtype 与 autocast 精度 |
| `hardware.attn_implementation` | `sdpa` / `eager` / `flash_attention_2` | flash-attn 需在目标机器编译验证后再切换 |
| `hardware.gradient_checkpointing` | 是否开启梯度检查点 | 显存不足时开启 |
| `hardware.system_disk_warn_pct` | 系统盘使用率报警线 | 超过即预检失败（默认 80） |
| `hardware.data_disk_budget_gb` | 数据盘预算上限（GB），0 = 不检查 | A800 为 76；超过预算或余量 <15% 时预检失败 |
| `paths.*` | HF_HOME、模型目录、输出目录、日志目录 | 服务器上全部落数据盘 `/root/autodl-tmp` |
| `env.*` | 环境变量（`HF_ENDPOINT` 国内镜像） | |
| `models.<线>.<角色>` | 模型 repo id、本地目录、初始化方式 | `init: random` 时用 `tiny` 结构随机初始化（纯逻辑验证） |
| `train.<线>.per_device_batch` / `grad_accum` | 微批大小 / 梯度累积步数 | 两者乘积 = 有效 batch；A800 配置对齐论文值（CM-DPO 32） |
| `train.<线>.max_len` | 最大序列长度 | 超过则样本被丢弃并计数 |
| `train.<线>.lora` | LoRA rank / alpha / dropout / target_modules / `lr_scale` | `lr_scale` 是 LoRA 相对论文全参学习率的倍率（偏差需登记） |
| `train.cc_opd.*` | rollout 数、每条指令采样数、mini/micro batch、prompt/response 长度 | A800：128 × 8 = 1024 轨迹/step（论文 Table 4） |
| `inference.engine` / `inference.vllm` | `hf` 或 `vllm`，vLLM 显存占比与最大长度 | 当前仅 CM-DPO 评测读该键（隔离 venv 子进程）；CC-OPD/CIPT 仍 HF generate，不可用时退回 HF（deviation B8） |
| `inference.decode.*` | greedy 解码的最大新 token 数、评测批大小 | |
| `demo.*` | demo 专用：步数、样本数、小世界规模 | 正式配置不含这些键 |

**不属于设备配置的参数**：方法本身的超参数（CM-DPO 的 β_d、λ、γ、α，CC-OPD 的 λ、c、ε，论文的学习率与 epoch 数）
是论文常量，写在各方法代码的 `PAPER` 字典里，默认值等于论文值；改动必须登记到 `docs/deviation_log.md`。

## 换卡步骤（例如 A800 不够，换 RTX PRO 6000 / RTX 5090 / 多卡）

1. 新建目录 `hardware/<新设备>/`，复制 `hardware/a800/device.yaml` 为 `hardware/<新设备>/device.yaml`。
2. 修改 `name` 为目录名、`hardware.gpu`、按显存调整 `per_device_batch` / `max_len` / `gradient_checkpointing` /
   `inference.vllm.gpu_memory_utilization`；有效 batch（`per_device_batch × grad_accum`）保持与论文一致。
3. 直接运行 `bash run_all.sh --stage smoke --device <新设备>` 做冒烟；核心代码无需改动。
4. `run_stage.py --device` 的候选列表中加入新设备名（一行）。

## 精度与显存建议

- 8GB（rtx4060）：Qwen3-0.6B 级别模型、batch 1、梯度检查点开启、`max_len ≤ 2048`。
- 80GB（a800）：三条线统一 Qwen3-4B（BF16 ≈8GB）；CM-DPO 的 policy + frozen reference 共 16GB，剩余显存足够 2048 长度的 DPO 批次；
  CC-OPD 的 student + teacher 共 16GB；当前 rollout 为 HF generate（未接 vLLM，见 deviation B8），若后续接 vLLM 建议 `gpu_memory_utilization ≤ 0.35`。
- 显存不足时依次尝试：减小 `per_device_batch` 并等比例增大 `grad_accum`（有效 batch 不变）→ 开启梯度检查点 → 缩短 `max_len`。
