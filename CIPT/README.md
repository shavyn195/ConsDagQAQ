> 单卡 RTX 5090 请使用 [三线预算配置与执行步骤](docs/RTX5090.md) 和 `python scripts/run_5090.py`。默认仅生成计划。

> 当前入口为 [V13 真实编辑与独立世界对照](docs/REPRODUCTION_V13.md)。另见 [V12 环境与基准](docs/REPRODUCTION_V12.md)。
> 历史记录见 [V11 本机验收、失败样本与正式命令](docs/REPRODUCTION_V11.md)。更新了损失归一化、断点检查和评测恢复逻辑。正式 RT-MED 清单尚缺，未做 A800 验证。
> [V10 论文核对和数据审计](docs/REPRODUCTION_V10.md) · [V9 教师与训练对照](docs/CM_CC_REPRODUCTION_V9.md) · [V7 公式对照](docs/PAPER_ALIGNMENT_V7.md)。下方为历史记录。

# CIPT：约束编译器 + 干预偏好训练（实验代码库）

以 Qwen + LoRA 条件适配复现 CM-DPO、CC-OPD，并实现 CIPT 的 canonical-only 有界编辑版本（pair DPO + flip margin；按提案 §2.3 省略自动成立的 invariance）。执行命令和范围以 [v7 复现审计](docs/PAPER_ALIGNMENT_V7.md) 为准。

## 目录结构

```
CIPT/
├── papers/                 三篇论文 PDF + 文本（CM-DPO / CC-OPD / CIPT proposal）
├── third_party/            CC-OPD 官方仓库快照、IFEval、IFBench（HIR 指令检查器）、TravelPlanner（只读参考）
├── data/
│   ├── raw/                HIR-16K、TravelPlanner 原始数据（git-ignored）
│   ├── processed/          各线合成后的训练数据
│   ├── DATACARD.md         数据卡（实测统计 + sha256）
│   └── verify_data.sh      数据完整性校验
├── models/                 本地模型（git-ignored；tiny 模型 Qwen3-0.6B）
├── common/                 设备无关的通用件：device_config / modeling / training / logging / preflight / runtime
├── hardware/
│   ├── rtx4060/device.yaml 本机 8GB demo 配置
│   ├── a800/device.yaml    正式实验配置（A800-80GB，三条线统一 Qwen3-4B）
│   └── README.md           换卡方法
├── env/                    requirements.lock.txt、服务器安装/导出脚本、server.json（git-ignored）
├── cmd-dpo/                CM-DPO 复现：cmdpo/{schema,verifier,dccg,synthesis,objective,data,train,evaluate}
│   └── docs/               CODE_AUDIT.md、REPRO_NUMBERS.md
├── cc-opd/                 CC-OPD 复现：ccopd/{hir,reward,verifier,ppo,grpo}
│   └── docs/               CODE_AUDIT.md、REPRO_NUMBERS.md
├── cipt/                   CIPT：ciptlib/{world,pairs,objective,compiler,train}
│   └── docs/CODE_AUDIT.md
├── scripts/                remote.py（服务器执行）、sync_to_server.{sh,py}、run_tests.py、run_stage.py
├── tests/                  硬件中立性、checkpoint 往返
├── docs/                   paper_notes.md、BASELINE_DECISION.md、deviation_log.md、server_inventory.md
├── logs/  runs/            训练日志（TensorBoard）与 checkpoint（git-ignored）
├── run_all.sh              统一入口
├── EXPERIMENT_PLAN.md      运行顺序、预算、公平比较、机制对照、风险回滚
└── STATUS.md               进度日志（最新在顶部）
```

## 环境重建

```bash
# 开发机（Windows）：直接使用现有 conda 环境 myenv（Python 3.12，torch 2.6+cu126），版本与 lock 不同只会告警
# 服务器（A800）：在数据盘建 venv，复用镜像 torch，其余依赖按 lock 强制装入 venv
bash env/install_server.sh          # 环境：/root/autodl-tmp/envs/cipt
python scripts/run_tests.py all      # 单元测试（含硬件中立性、checkpoint 往返、token log-prob 对齐、混合指令验证器）
bash data/verify_data.sh             # 数据完整性
```

## 运行

```bash
bash run_all.sh --stage {demo|smoke|cmdpo|ccopd|cipt|eval|all} --device {rtx4060|a800} [--force] [--with-teacher] [--seed N]
```

- 每条线也可单独运行：`python cmd-dpo/scripts/run_cm_dpo.py --device-config hardware/rtx4060/device.yaml --stage {sft|dpo|eval|all}`；`cc-opd/scripts/run_cc_opd.py --stage {prepare|teacher|distill|all}`；`cipt/scripts/run_cipt.py --stage {prepare|compiler|sft|cipt|eval|all}`。
- 换卡只需新增 `hardware/<设备>/device.yaml`（见 [hardware/README.md](hardware/README.md)）；核心代码不含任何硬件常量（`tests/test_hardware_neutrality.py`）。
- 代码同步到服务器：`python scripts/sync_to_server.py`（Windows，paramiko）或 `bash scripts/sync_to_server.sh`（rsync）。首次部署/数据校验加 `--include-data`（Python 脚本）以同时上传 `data/raw` 与 TravelPlanner 快照。
- TensorBoard：6006 端口（`run_all.sh` 自动启动；单独运行时 `tensorboard --logdir logs --port 6006`）。

## 4060 最小 demo（2026-12-21，tiny 模型 Qwen3-0.6B）

| 步骤 | 配置（Qwen3-0.6B，30 步，lr 同论文） | 结果 |
|---|---|---|
| CM-DPO prepare | 64 实例 → sft 51 / pairs 50 / eval 13 | 配对接受率 61% |
| CM-DPO SFT | batch 4，lr 2e-5，目标不带 trace | loss 0.41 → 0.21，~19 s/步 |
| CM-DPO DPO | batch 4，lr 5e-7 | loss 0.77 → 0.73（30 步、lr 5e-7 下无可辨识趋势），~22 s/步 |
| CM-DPO eval（13 题） | base / SFT / CM-DPO | PR 0 / 0.15 / 0.15；DR 0 / 0.38 / 0.38；SFT 与 CM-DPO 输出相同 |
| CC-OPD prepare | HIR 16,968 行 | ifeval_like 6,998 / constraint_table 3,608 / llm_checker 6,362；2026-12-22 起物化 train/eval 切分（train.jsonl 16,936 / eval.jsonl 32 / eval_ids.json，单一事实来源在 `hir.py`） |
| CC-OPD distill（self-distillation） | 每步 4 指令 × 2 响应 | 30 步，~12 s/步，reward_mean 首步 0.93、末步 0.64、均值 0.90（self-distillation 下 KL=0，只剩 δ 塑形项）；vanilla OPD 对照 loss 恒为 0（teacher=student 时为空操作）。2026-12-22 修复 EOS 截断与 mini-batch 分组后重跑 |
| CC-OPD eval（held-out 32 题，IFEval + IFBench 规则检查器） | base / CC-OPD | **该行数字已作废**：2026-12-22 发现训练/评测泄漏（训练侧按位置 `rows[:-32]` 截断、评测侧按 kind 取末 32 条，评测集 32/32 全在训练前缀内，见 deviation B11），修复前所有 CC-OPD 评测数字不可用，修复后待重测 |
| CIPT prepare | 64 配对（must_use 21 / ordering 24 / forbid 19），丢弃率 0 | 2026-12-22 起 a/b 由候选池（no-op + 单编辑）按 Eq.3 排序产生；训练/评测侧 demo 数字为旧构造数据所测，待重跑 |
| CIPT compiler | 30 步 | loss 1.54 → 0.69；精确率 0.28 / 召回率 0.30（gold 谓词级） |
| CIPT planner SFT | 30 步 | loss 0.41 → 0.0003（目标是模板化工作流 JSON，极易拟合） |
| CIPT 训练 | 30 步，β=µ=λ_f=λ_i=1 | l_pair 1.39 → 1.07，l_flip 1.38 → 0.44，flip_rate 0.25 → 0.75–1.0，~10 s/步 |
| CIPT eval（held-out 12 配对，gold 约束） | planner SFT / CIPT | 翻转准确率 both 0.83 / 1.00（`n_fallback=0`；该口径只证明候选计划偏好翻转链路，compiler→planner 全链路须看 `--constraints predicted --strict`，见 deviation C9） |

说明：这些数字只证明三条线的训练、保存、评测链路在本机可运行，**不代表任何方法效果**（tiny 模型、30 步、个位数评测集）。4060 demo 关闭了 Qwen3 的 thinking 且 SFT 不带 trace，否则 0.6B 的输出被 `<think>` 占满、无法解码（`docs/deviation_log.md` A18/A19）。

## 验收清单状态

| 项 | 状态 |
|---|---|
| 三篇论文精读笔记 | 完成（`docs/paper_notes.md`） |
| 硬件中立 + `hardware/` 配置注入 | 完成（单元测试守护） |
| 服务器盘点与清理清单 | 完成，旧 A800 工作区及历史遗留目录已清理（`docs/server_inventory.md` 第 3 节） |
| 磁盘预算表（≤76GB，余量 ≥15%） | 完成 |
| CM-DPO：loss 单测 <1e-5、verifier 正反例、SFT→DPO 衔接 | 完成（`cmd-dpo/tests/test_cmdpo.py`） |
| CM-DPO：评测脚本先行、REPRO_NUMBERS、CODE_AUDIT | 完成（评测数值待 A800 回填） |
| CC-OPD：rollout、LOO teacher scoring、token-level shaping、PPO、LoRA 仅 student | 完成（`cc-opd/tests/test_ccopd.py`） |
| CC-OPD：CODE_AUDIT、REPRO_NUMBERS、held-out 规则评测 | 完成（评测数值待 A800 回填；IFBench 检查器已接入；train/eval 隔离有回归测试 `test_heldout_isolation`） |
| CIPT：paired intervention DPO、flip margin、invariance、三项可独立消融、丢弃率统计 | 完成（`cipt/tests/test_cipt.py`） |
| CIPT：CODE_AUDIT | 完成 |
| 数据卡 + verify_data.sh | 完成，校验通过 |
| EXPERIMENT_PLAN.md | 完成 |
| 4060 demo | `run_stage.py --stage demo` 14 步全部通过（结果见上表与 STATUS.md） |
| 服务器同步/安装脚本 | 已在无卡实例完成依赖/数据/NLTK/spaCy 安装、代码/数据同步、vLLM 隔离 venv（0.32.0 + torch 2.13.0+cu130）、49 项 CPU 单测、数据 sha256 校验与 no-GPU preflight；已进入 A800 GPU 冒烟与正式实验阶段 |
| 待 A800 阶段 | TravelPlanner 180 题适配器、LLM 裁判评测、正式数值回填 |
