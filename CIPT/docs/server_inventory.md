# 服务器资源盘点与磁盘预算（2026-12-21，无卡模式）

> 盘点脚本：`python scripts/remote.py bash scripts/server_inventory.sh`（只读）。以下数据为当日实测。

## 1. 当前状态

| 项 | 实测值 |
|---|---|
| 主机 | `autodl-container-8ade479c6d-aad15d62`，无卡模式（`nvidia-smi` Permission denied，`torch.cuda.is_available()=False`） |
| CPU / 内存 | 112 vCPU（容器可见）/ 1007 GB（宿主机视图，容器限额以租卡时为准） |
| 系统盘 `/` | 30 GB，已用 0.5 GB（2%） |
| 数据盘 `/root/autodl-tmp` | 50 GB，已用 16 GB（31%），可用 35 GB；**尚未扩容**（上限 76 GB） |
| Python 环境 | `/root/miniconda3` base：Python 3.12.3，torch 2.12.1+cu130（CUDA 13.0），transformers 4.57.6，peft 0.18.1，accelerate 1.12.0，tensorboard 2.20.0，triton 3.7.1 |
| 缺失包 | vllm、verl、flash-attn、trl、datasets、deepspeed、ray 均未安装 |
| 缓存 | pip cache 43 MB；`/root/miniconda3/pkgs` 696 MB；无 HF cache |
| 运行中进程 | jupyter、tensorboard(6007)、autopanel；无训练任务 |

注意：非登录 shell 的 PATH 不含 `/root/miniconda3/bin`，脚本中需 `export PATH=/root/miniconda3/bin:$PATH`（`run_all.sh` 已处理）。

## 2. 数据盘占用明细

| 路径 | 大小 | 说明 |
|---|---|---|
| `/root/autodl-tmp/CIPT_A800/Models/Qwen2.5-7B-Instruct` | 15 GB | 旧方案（Qwen2.5-7B）权重，新方案不再使用 |
| `/root/autodl-tmp/CIPT/Models/Qwen--Qwen2.5-0.5B-Instruct` | 541 MB | 旧上传 |
| `/root/autodl-tmp/CIPT_A800/runs/{cm_dpo_7b_fresh, cm_dpo_7b_fullcontext_v1, fullcontext_longest_smoke_v1}` | 331 MB | 旧 LoRA adapter（对应 base 0/180、SFT 4/180 的失败结果） |
| `/root/autodl-tmp/CIPT/{Artifacts,Base,Data,Logs}` | ~335 MB | 旧目录上传，本地 `archive/` 均有副本 |
| `/root/autodl-tmp/CIPT_A800/{Base,Work,*.log}` | ~19 MB | 旧工作脚本与日志，本地 `archive/legacy/A800_Fresh` 有副本 |

## 3. 清理清单（**待确认后才执行，当前未删除任何文件**）

| # | 路径 | 大小 | 理由 | 建议 |
|---|---|---|---|---|
| 1 | `/root/autodl-tmp/CIPT_A800/Models/Qwen2.5-7B-Instruct` | 15 GB | 新方案 CM-DPO 用 Llama-3-8B、CC-OPD 用 Qwen3-4B，不再需要 Qwen2.5-7B；可重新下载 | 删除（释放 15 GB） |
| 2 | `/root/autodl-tmp/CIPT_A800/runs/` | 331 MB | 失败结果的 LoRA adapter，无复用价值 | 先打包下载到本地 `archive/` 再删除 |
| 3 | `/root/autodl-tmp/CIPT/`（旧目录） | 877 MB | 已被新目录结构取代，本地有全部副本 | 删除后由 `scripts/sync_to_server` 重新同步新结构 |
| 4 | `/root/autodl-tmp/CIPT_A800/`（旧工作区） | ~19 MB（不含 Models/runs） | 脚本与日志本地有副本 | 删除 |
| 5 | `/root/.cache/pip`、`/root/miniconda3/pkgs` | 739 MB | 占用小 | 保留 |

全删后数据盘占用约 0 GB，可用 50 GB。

## 4. 磁盘预算表（上限 76 GB，需留 ≥15% 余量即 ≤64.6 GB）

| 项 | 预估 | 说明 |
|---|---|---|
| Llama-3-8B-Instruct（BF16） | 16 GB | CM-DPO backbone；可改用 4-bit 量化降至 ~5 GB（需登记偏差） |
| Qwen3-4B-Instruct-2507（BF16） | 8 GB | CC-OPD student 与 self-distillation teacher 共用一份权重 |
| GRPO-IR teacher LoRA adapter | 0.1 GB | 仅存 adapter |
| 数据集 | 1 GB | HIR-16K 0.24 GB、TravelPlanner 0.5 GB、IFEval/MulDimIF <0.2 GB、合成数据 <0.1 GB |
| checkpoint（只存 LoRA adapter + optimizer state） | 6 GB | 约 3 条线 × 若干 run，每个 0.1–0.4 GB |
| 日志 / TensorBoard | 2 GB | `logs/` |
| HF_HOME、pip cache | 2 GB | 落数据盘 |
| 合计 | ≈35 GB | 占 76 GB 上限的 46%，余量充足；初期 50 GB 数据盘即可容纳，无需立即扩容 |

若后续需要新增 backbone 或保存更多 checkpoint，再按需扩容（最多 +26 GB）。

## 5. 兼容性核查结论（PyTorch 2.12.1 + CUDA 13.0）

| 组件 | 结论 | 决策 |
|---|---|---|
| transformers 4.57.6 / peft 0.18.1 / accelerate 1.12.0 | 已安装，与 torch 2.12 兼容 | 直接使用 |
| verl + vLLM（CC-OPD 官方栈） | 官方代码依赖 vLLM 0.8.5 / torch 2.6+cu124 / FlashAttention2，与 CUDA 13.0 镜像不兼容，且单卡 Ray 编排成本高 | **自写单卡 sampled-token PPO 循环**（核心机制不变），见 `docs/deviation_log.md` |
| flash-attn | 无卡模式无法编译验证；Ampere sm_80 下可用但需针对 torch 2.12/CUDA 13 编译 | 默认用 PyTorch SDPA，flash_attention_2 作为可选开关 |
| 数据加载 | 不依赖 datasets 库 | 直接读 JSONL/CSV |
