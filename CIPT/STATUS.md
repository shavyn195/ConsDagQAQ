> 当前入口为 [V13 真实编辑与独立世界对照](docs/REPRODUCTION_V13.md)。另见 [V12 环境与基准](docs/REPRODUCTION_V12.md)。
> 历史记录见 [V11 本机验收、失败样本与正式命令](docs/REPRODUCTION_V11.md)。更新了损失归一化、断点检查和评测恢复逻辑。正式 RT-MED 清单尚缺，未做 A800 验证。
> [V10 论文核对和数据审计](docs/REPRODUCTION_V10.md) · [V9 教师与训练对照](docs/CM_CC_REPRODUCTION_V9.md) · [V7 公式对照](docs/PAPER_ALIGNMENT_V7.md)。下方为历史记录。

# 历史记录 · 双域 v4 / CIPT v6（2026-12-23）

retail 已实现并物化：CM-DPO 8,400 travel + 6,600 retail verified pairs，15,000 SFT winners，3,000 disjoint held-out；全量审计 0 错误。CC-OPD 已接 3,608 table 行，teacher 可用监督增至 10,347（长度过滤前）。新增四套官方数据/评分入口：IFEval 541、IFBench 294、MulDimIF 1,200、NaturalPlan 本地固定选集 200。

CIPT 新增 deadline/data-policy necessity、d≤2、compiler xN；正式 15,000 对六类等配额，使用新数据/训练根。三 seed 与消融/外部评测的 204 步计划已生成，**不代表训练完成**。

retail 已用真实 Qwen3-0.6B+LoRA 完成 1 步 SFT + 1 步 DPO + 三臂生成评分功能冒烟。服务器已归档旧 CM-DPO v3 目录，并完成 v4 CM/CIPT CPU prepare 与 Qwen3-4B tokenizer 审计（0 超长、0 结构错误）；GPU 访问仍被拒绝，没有启动正式训练。**不能封笔，也不能声称两篇论文绝对分数或 CIPT 主比较已完成。**

完整证据、范围、剩余问题和命令见 [v4 验收页](docs/PAPER_ALIGNMENT_V4.md)。下面均是历史快照，与本节冲突时以本节为准。

---

# 当前生效状态：paper_alignment_v2（2026-12-22）

已修复剩余 gold 回退、隐式预测漏认证、necessity 预算公式与过滤、全量指标分母；补齐 G0/稳定节点/单编辑脚本及生成执行验证闭环。CM-DPO 默认回到论文 verifier 范围，增强检查可选；severity 默认 normalized。Qwen + LoRA 保留。

62 项本地回归通过；预训练 Qwen3-0.6B + LoRA 的 compiler/SFT/CIPT 各一步及 batch=2 双 compiler view 梯度更新通过，真实生成的无效输出被正确拒绝。这不是正式复现效果。本轮未连接服务器、未启动远程训练。

新数据/训练必须使用隔离目录，旧结果不与新口径混报。完整修改、运行命令和剩余同任务基线/外部 benchmark/提案范围见 [当前验收记录](docs/PAPER_ALIGNMENT_V2.md)。下面内容为历史快照，其中 raw 默认、强制返程、gold 回退、无编辑闭环等描述已被本节替代。

---

# CIPT 当前状态（2026-12-22 23:35，容器重置；v2 归档；v3 口径修复已同步，GPU 暂未挂载）

- **容器重置（~23:25）**：所有训练进程（CM-DPO v2 SFT 到 step 269 / driver）被中断，非代码报错；v2 运行与数据已归档到 `legacy_20261222_v2/`（runs / logs / data_processed / README），旧的 `legacy_20261222/` 保留；`runs/ logs/ data/processed/` 已清空重建，模型目录未修改、无 adapter。
- **v3 修复已提交并同步**：本地提交 `840aee5` / `b9f4e5a`（已推送 GitHub）；协议 `paper_alignment_v3`（CM-DPO 正式 prepare 使用 `--target-pairs 15000 --target-eval 3000`，不足 fail-fast；CIPT 步数按 strict/necessity 较大池覆盖，新 checkpoint 根 `compiled_sft_v5`；新增 `hardware/local4080`；修正 target-pairs 生成时 eval 超目标数）。本地与服务器 **71 项测试全部通过**；服务器 code_hash=`eff2037a5043`，`.cipt_code_hash` 一致。
- **v3 CM-DPO 数据已落盘（2026-12-22 23:49 服务器 CPU prepare）**：`data/processed/cmdpo/paper_alignment_v3/a800/experiment/`：instances=18,899，**pairs=15,000、eval=3,000、sft=15,119**，acceptance=70.64%，`target_reached=true`，共 342 MB；A800 数据盘 50GB（76GB 是 `data_disk_budget_gb` 预算上限，不是最低可用空间），preflight 通过。
- **GPU 当前不可用**：容器内无 `/dev/nvidia*`，`/usr/bin/nvidia-smi` 为 0 字节且 Permission denied，`torch.cuda.is_available()=False`；因此 **v3 实验尚未启动**，需在 AutoDL 侧确认实例以 GPU 模式运行后，再执行 CM-DPO → 正式 CC-OPD（`--with-teacher`）→ CIPT 自动接力。
- **历史近似结果（只作玩耍记录，不可作正式数字）**：CM-DPO v1 SFT 跑到 step 300/1125（loss≈0.038），v2 SFT 跑到 step 269/1125（loss≈0.038），均未进入 DPO/eval；CC-OPD 仅旧版 1-step 探针（time 82s, loss -1.5617, reward 1.5617）；CIPT 只有旧 demo/烟测，无有效主结果。

# CIPT 当前状态（2026-12-22 20:55，GPT6 对齐轮完成：旧实验归档，新协议复现实验已重启）

- **旧实验归档（2026-12-22 20:51）**：停止旧版进程（run_stage 7388 / SFT 7539 / ccopd driver 7728 / eval_plain driver 11560）；旧数据只移动不删除，归档到 `legacy_20261222/`（`runs/`、`logs/`、`data_processed/`、`README.txt`，旧 code_hash=32204cfb9634）。
- **环境/模型检查**：基础模型 `/root/autodl-tmp/models/Qwen3-4B-Instruct-2507` 完整（3 shards 共 ~8GB，tokenizer vocab 151669，模型目录无 adapter）；GPU 已释放；preflight ok；本地与服务器 69 项测试全部通过（需 `NLTK_DATA`）。
- **GPT6 修复轮**：提交 `f81fa6c` / `f392528` / `68c3fff` / `cddc69a`；服务器 code_hash=`b6b85b5f2ecd` 与 `.cipt_code_hash` 一致。新增 `docs/PAPER_ALIGNMENT_V2.md`；CIPT 增加 bounded edit 执行/生成闭环、canonical-only planner 输入、predicted 默认不回退 gold；CM-DPO 默认验证模式 `paper`、severity 默认 `normalized`（`--severity-mode raw` 保留）；CC-OPD 最大 prompt 长度过滤与固定采样。
- **新协议复现实验已启动（20:53）**：
  - CM-DPO 全流程：`run_all.sh --stage cmdpo --device a800 --seed 0`（`run_all.sh` 预检通过，run_stage PID 14580）；数据 `data/processed/cmdpo/paper_alignment_v2/a800/experiment`（15000 instances → sft 12000 / pairs 11903 / eval 3000，接受率 70.53%）；run-root `runs/cmdpo/paper_alignment_v2/a800/experiment/seed0`；SFT 已进入 step 3（loss≈0.68，~34s/step，GPU 43GB/100%）。
  - CC-OPD 正式 + CIPT 自动接力 driver PID 17242（2026-12-22 21:50 替换原缩减探针 driver 14581）：等 CM-DPO 全部 marker（含 eval_plain）完成后，依次执行
    1) `run_all.sh --stage ccopd --device a800 --seed 0 --with-teacher`（含独立 teacher 训练、CC-OPD、vanilla OPD 对照及 base/teacher/CC-OPD/OPD 四臂评测；新路径 `runs/ccopd/shuffled_epochs_v3/a800/experiment/seed0`、`data/processed/ccopd/paper_alignment_v2/a800/experiment`）；
    2) `run_all.sh --stage cipt --device a800 --seed 0`（predicted 主臂 + no-flip/no-pair 消融 + 生成评测；`runs/cipt/compiled_sft_v4/a800/experiment/seed0`、`data/processed/cipt/bounded_edits_v3/a800/experiment`）。
    任一步失败则 fail-fast 停止并在 `logs/chain_ccopd_cipt_driver.log` 记录。

# CIPT 当前状态（2026-12-22 深夜，第四轮 GPT6 审计：逐条斟酌后修真实缺陷）

- **GPT6 14 条建议逐条处置（代码+文档，本地 52 项单测全过）**：
  - **已修代码**：①CM-DPO verifier 误放行（日期窗 / 非 hotel 缺时间判失败 / 必须返程，审计"第 999 天单活动判可行"反例已封堵，deviation A23）；②负例 `total_stated_cost` 标签捷径（编辑后重算，A24——A800 运行中数据未重生成，解读时注意）；③CIPT predicted 模式去掉隐式 gold 回退（缺失回退显式预测）+ retained 校验显式与隐式预测都须含干预约束（此前隐式全错也能保留）；④`evaluate_planner` 报 `both_all`（全量分母，编译失败计失败）/`compile_coverage`/条件 `both` 三口径（此前 strict 跳过后 both=1.0 虚高）；⑥`feasible` 始终合并 `world.policy` 检查、`parse_constraints` 按类型校验必填字段/数值/枚举（`{"type":"budget"}` 不再通过）；⑦离线训练改真 epoch 遍历（`common.training.epoch_window`，旧"每步重洗+滑窗"一轮仅覆盖 ~63% 样本；CM-DPO SFT/DPO、CIPT 三处全部切换，deviation C15）；⑧run_stage 补 `cmdpo_eval_plain`（普通 DPO 此前训练后无评测）与 with_teacher 时的 `ccopd_eval_opd`；⑪CIPT necessity 语义修正（= feasible(b, C_0)，不再恒 True）并新增 `budget_tighten` 必要性反转干预（C3）；⑫CC-OPD rollout 强制 `max_prompt_len` 过滤（超长行整体跳过）。
  - **登记不改（论文级缺口或会打断运行中实验）**：⑤CIPT 生成/编辑/执行闭环（G0、编辑脚本格式，C16）；⑨独立 benchmark（TravelPlanner 180 题 / IFEval 全量 / MulDimIF，A13/B7 已登记）；⑩三线同任务移植与机制对照数据组（C17）；⑫GRPO teacher 训练与 `T=0.6,n=3` 评测协议（B2/B4/B10）；⑬checkpoint 整组原子+指纹（marker 机制已含 code_hash，进一步加固登记）；⑭severity 双臂已支持 `--severity-mode`（A7）、`λs=0` 已登记（C7）、偏好阶段 LoRA dropout 噪声记为实验注意事项（不改已定配置）。
  - **对运行中 A800 实验的影响**：CM-DPO SFT 进程（旧 epoch 采样，3 epoch 覆盖 ~95%）继续跑完；DPO 子进程将用新采样器与 `severity_mode=raw`；eval 将用新 verifier（口径变严，PR 只会更真实）；**19:33 已在服务器重生成 `data/processed/cmdpo/pairs.jsonl`（A24 修复，sft/eval sha256 与旧完全一致；旧 pairs 备份 `pairs.jsonl.bak_pre_a24`）**，DPO 将读修复后的 pairs，无需重启 SFT。当前这轮 run_stage（旧步骤列表，止于 dpo_plain 无 eval_plain）结束后，已排队第三棒 driver 自动补跑 `cmdpo_eval_plain`。
  - GPT6 报告的"47 过 2 挂（缺 spaCy）"是其环境；本地与服务器（带 `NLTK_DATA`）均 52 项全过。

# CIPT 当前状态（2026-12-22 晚，第三轮外部审计修复：只修真实不一致，不盲目改）

- **审计对照两篇论文后的修复（代码+文档，单测 49 项全过）**：
  - **common P0**：`load_peft` 显式传 adapter 但找不到时改为 `FileNotFoundError`（不再静默退回全参 base）；`load_checkpoint` 在 `trainer_state.pt` 存在但 adapter 权重缺失时拒绝恢复 step；`save_checkpoint` 去掉多余 replace（真正原子写）。
  - **CM-DPO P0/P1**：`collate_pairs` 空批显式报错，`run_dpo` 按实际 `n_mb` 归一化梯度并按 micro-batch 聚合日志；`--severity-mode normalized` 真正接到 `delta_v_norm`（此前 delta_field 未用）；`make_pair`/`score_outputs` 传入 `profile["active"]`、去掉硬编码 `/3.0`；`score_outputs` 增加 `parse_failure`；vLLM 直连路径按 adapter_config 的 r 设 `max_lora_rank` 并逐样本按 `max_model_len` 截断预算。
  - **CC-OPD P1/P2**：`rho<1` 改为 `ceil(ρn)` + `n/ceil(ρn)` 缩放（论文 App.F）；CLI 未 `--skip-teacher` 但 teacher adapter 缺失时报错；GRPO 过滤后保留原 group_ids（修错组）；teacher rollout 用 Table 5 的 2048/2048（学生仍 Table 4 的 1024）；seed 控制 shuffle 顺序；`clipfrac` 按非对称 clip 区间；eval `truncated` 按实际是否出现 EOS；LOO 重复约束按列表顺序定位；A800 `decode.max_new_tokens` 4096（对齐 App.A.6）。
  - **CIPT P0/P1**：`planner_context` 不再泄漏 `Option 1/2` 候选；compiler 训练/推理 system prompt 统一；planner SFT 均衡覆盖 `(z0,a)/(z1,b)×explicit/implicit`；`pair_specs` 扩到 8 项（含 z1 implicit、invariance JS z0/z1 平均）；CIPT 步数公式补乘 `per_device_batch`；`compiler_metrics` 只用 held-out；显式请求改自然语言模板；隐式模板重写（可用 catalog 属性与 `world.policy` 恢复，不含数字/工具实例 id）；`retained_pairs` 增加 Eq.4 四条件执行器复验；`run_cipt` seed 控制 shuffle；`math.log(2)`。
  - **与论文核对后纠正审计的两条误判**：① CC-OPD Table 4 学生 max response 是 **1024**（2048 是 Table 5 GRPO teacher，审计把两者混了，已按表分别设置）；② CC-OPD 没有 vLLM 子进程，B8 已按代码事实改写（vLLM 仅 CM-DPO 评测子进程使用）。
  - **登记但不改（会打断 A800 运行中实验或属论文级缺口）**：CM-DPO 数据规模/域（A21：15,000 实例→12k sft/11,903 pairs/3k eval，travel-only，无 retail/NaturalPlan/PlanBench/SR）、系统 prompt 省略 home 与真实日期（A22）、near-miss tier 未强制（A3）、CIPT 未生成 xN 与 run_stage 无 predicted 自动臂（C13）、CC-OPD teacher LoRA/基座与 max_prompt_len 未强制（B4/B13）。
  - 详见 `docs/deviation_log.md` 的 A3/A7/A8/A18/A21/A22、B3/B4/B5/B8/B10/B13/B14、C4/C12/C13/C14。
- **A800 运行中同步说明（2026-12-22 18:50）**：修复代码在 CM-DPO SFT 运行期间同步到服务器（`code_hash=28ae6f52bb68`），**未重启实验**。正在跑的 SFT 进程加载的是同步前代码，但 SFT 路径唯一改动是 shuffle 种子 `step → step + seed*1_000_003`，seed=0 下完全等价；其余改动（`load_peft` 严格校验、DPO 梯度归一化/severity 开关、eval 4096 等）只作用于后续由 run_stage 新起的 DPO/eval/dpo_plain 子进程。同步时 `runs/cmdpo/seed0/` 仅有 `cmdpo_prepare.done`，无旧 SFT/DPO checkpoint，不存在错误续训；DPO 目录尚未创建，将从 step 1 使用新代码。服务器 49 项单测（带 `NLTK_DATA`）通过。

# CIPT 当前状态（2026-12-22，A800 实验启动：先做 CM-DPO / CC-OPD 论文复现）

- **A800 已启动**（NVIDIA A800 80GB PCIe，torch cuda 可用，数据盘已用约 22G/50G，可用约 28G）。按用户要求**先做两篇 baseline 论文复现实验**，CIPT 主实验暂缓：
  - **CM-DPO（seed 0，完整 stage `cmdpo`）** 已于服务器后台启动（PID 7388，`logs/cmdpo_launcher.log`）：`prepare → SFT(3 epochs, 1125 steps) → DPO(1 epoch, 372 steps) → eval(3000 题, vLLM) → dpo_plain 对照`。实测 A800 上 SFT 约 34.7s/step、DPO 约 59.5s/step，全部跑完预计约 20h 量级。
  - **CC-OPD 缩减探针（seed 0）** 已排队在 CM-DPO 干净结束后自动启动（`logs/ccopd_probe_driver.sh`，PID 7728）：按 EXPERIMENT_PLAN 缩减规模 `rollout_batch=32 × 8 = 256 轨迹/step × 150 步`，self-distillation（`--skip-teacher`，deviation B2）；随后自动 `eval` base + cc_opd（held-out 32 条）。
- **A800 冒烟发现并修复的问题**：
  - `hardware/a800/device.yaml` 的 `train.cmd_dpo_sft.max_len` / `train.cmd_dpo.max_len` 原为 2048，但 Qwen3-4B tokenizer 下实测 prompt 约 1.6–1.9k tokens、SFT total 最大 3056、pairs total 最大 2973 → 2048 会把全部样本丢弃（SFT 静默零训练、DPO 空 batch 崩溃）。已改为 4096，并在 `collate_pairs` / `run_sft` 增加空 batch 显式报错（提交 `d678fc4`）。
  - vLLM 子进程缺少 vLLM venv 的 `bin` 在 PATH 中导致 FlashInfer JIT 找不到 `ninja`；已在 `evaluate.py` / `vllm_generate.py` 注入 venv bin PATH。修复后在 A800 实测：vLLM base 与 LoRA adapter（`LoRARequest`）均可生成；CM-DPO eval 20 条子集三臂（base/sft/dpo）端到端通过，耗时 255s（含 3 次 vLLM 启动约 170s）。
  - `run_cc_opd.py` 新增 `--rollout-batch` 覆盖项（CC-OPD 缩减探针用 32×8=256 轨迹/step），CC-OPD 1-step GPU 冒烟通过（rollout_batch=4，82s/step，loss -1.562、grad_norm 2.167、reward 1.562，提交 `00c6ded`）。
  - vLLM `max_model_len` 从 4096 调到 6144（prompt ~1.7k + decode 预算 3072）。

# CIPT 当前状态（2026-12-22，A800 前复现性修复 + vLLM 隔离环境）

- 4080 完整 demo 复跑通过后暴露的问题已全部修复（单测 **45 项**全过，新增 `tests/test_seed_and_stage.py`）：
  - **随机种子**：`common/runtime.py::set_seed` 固定 Python/NumPy/Torch/CUDA；`run_cm_dpo.py` / `run_cc_opd.py` / `prepare_data.py` 新增或调用 `--seed`，`run_cipt.py` 在入口调用；各训练函数把 seed 写入 RunLogger config。`run_stage.py` 全部训练步骤传 `--seed`，训练输出改到 `runs/<line>/seed<N>/`，完成标记改到 `runs/<stage>/seed<N>/<step>.done`，日志目录带 seed；数据划分（prepare）固定 `seed=0`，避免多 seed 互相覆盖 `data/processed`。
  - **vanilla OPD**：去掉 `ccopd_opd_vanilla` 硬编码 `--skip-teacher`，与 CC-OPD 共用同一独立 teacher；self-distillation 下跳过并告警；CLI 对 `--no-shaping --skip-teacher` 报错（deviation B12）。
  - **rho<1 子采样**：`_keep_constraint` 改用 sha256 稳定哈希（不再受 `PYTHONHASHSEED` 影响）。
  - **CIPT 流程**：`eval` 去重 gold 评测、结果落盘 `runs/<run>/eval/<arm>_<constraints>.json`；`cipt` 阶段缓存 compiler 预测到 `preds.json` 供 `eval` 复用；`run_stage.py` 为三个消融增加自动评测步骤，并支持 `--device local4080`。
- **vLLM**：服务器隔离 venv `/root/autodl-tmp/envs/vllm` 安装成功：vLLM 0.32.0 + torch 2.13.0+cu130 + transformers 5.19.0（8.5G）；项目 venv `cipt` 保持 torch 2.12.1+cu130 / transformers 4.57.6 未动（当前无卡，仅完成 import 与版本验证，GPU 推理待租卡后）。
  - CM-DPO 评测在 `inference.engine=vllm` 时通过子进程调用该 venv（`cmd-dpo/scripts/vllm_generate.py`），并修复旧 `_generate_vllm` 忽略 LoRA adapter 的问题（改用 `LoRARequest` 加载 adapter，支持 run_dir/adapter 解析）；vLLM 不可用时自动回退 HF generate（deviation B8）。
- 服务器磁盘：清理后 9.2G，安装 vLLM 后约 22G / 50G（含 `pip_cache` 4.3G，可清），**剩余约 29G**；无溢出风险。

# CIPT 当前状态（2026-12-22，A800 实验前环境就绪）

- Git：`codex/v6-three-seed-readout` 已推送至 `2f0f415`（含 CC-OPD 泄漏修复、Qwen3-4B 统一 backbone、vLLM 不可用自动回退 HF generate），本地工作区干净，远端一致。
- 服务器环境：`/root/autodl-tmp/envs/cipt` 依赖与 lock 完全一致（`lock_diff=[]`）；`en_core_web_sm` 3.8.0 已离线安装并验证；`punkt`/`punkt_tab` 可加载；`Qwen3-4B-Instruct-2507` 已下载并验证（7.6 GB，398 张量 + tokenizer 正常）。当前仍为无卡模式（`gpu_available=False`）。
- 服务器数据（用服务器最新代码 + `hardware/a800/device.yaml` 在 CPU 上重跑 prepare，覆盖旧产物）：
  - CM-DPO：15,000 实例 → sft 12,000 / pairs 11,903 / eval 3,000（接受率 70.5%）
  - CC-OPD：HIR 16,968 行 → `train.jsonl` 16,936 / `eval.jsonl` 32 / `eval_ids.json` 32；实测 train∩eval=∅、eval 全为 ifeval_like（方案 A 固化切分）
  - CIPT：1,500 配对（must_use 518 / ordering 496 / forbid 486），丢弃率 0
- 服务器校验：42 项 CPU 单测全过、数据 sha256 通过、A800 `--no-gpu` preflight 通过、代码 hash `549aeb9dc9e2` 一致；无 `runs/`/`logs/` 残留（避免旧 checkpoint 静默续训）。
- 磁盘：数据盘 50 GB，清理旧 A800 工作区后已用 9.2 GB（19%）、可用 41 GB（含 Qwen3-4B 7.6 GB、CIPT 1.1 GB、venv 388 MB）；旧 `CIPT_A800` 及 CIPT 内历史大写目录已按用户确认删除。
- 结论：代码、依赖、模型、训练/评测数据均已就绪，租到 A800 后可直接跑实验；仍存在已登记缺口的论文级评测适配器（A13 TravelPlanner 180 题、B7 LLM 裁判、B10 评测协议），当前实验结论只按现有 held-out 规则评测口径解读。

# CIPT 当前状态（2026-12-22，CC-OPD train/eval 隔离修复）

- 第三轮复查确认三条线隔离状态：CM-DPO ✅ 无泄漏（实例级 1:4 分桶，构造上不可能重叠）；CIPT ✅ 无泄漏（互补切片）；CC-OPD ❌ 两处泄漏，本轮已修复。
- **泄漏证据**：训练侧 `ppo.py` 用 `rows[:-32]` 按位置截断，评测侧按 kind 过滤取末 32 条 `ifeval_like`——两套口径不一致，且 hir.jsonl 末 32 行全是 `llm_checker`，因此评测集 32/32 全部落在训练前缀内；`grpo.py` teacher 训练用全部 `ifeval_like` 行、无任何 held-out 排除（`--with-teacher` 路径同罪）。
- **修复（方案 A，prepare 物化切分）**：`hir.py` 成为单一事实来源（`HELDOUT`/`split_rows`/`write_split`/`train_rows`/`eval_rows`）；prepare 阶段物化 `train.jsonl`（16,936）/ `eval.jsonl`（32）/ `eval_ids.json`（32 个 id 固化，不受文件行序影响）；ppo/grpo/evaluate 一律读固化切分，物化文件缺失时回退按 id 过滤。新增回归测试 `test_heldout_isolation`（32 条全 ifeval_like、train∩eval=∅ 覆盖 ppo 与 grpo 路径、16968−32 防回归、eval_ids 与 eval.jsonl 一致），全套 42 项单测通过。
- **修复前所有 CC-OPD 评测数字作废**（deviation B11），含 2026-12-22 上午的 eval_base（strict instr 18/186≈9.7%）与 eval_cc_opd（20/186≈10.8%）；修复后 demo 重测按用户指示暂缓（不跑 4060），下次 A800 前用 `run_stage --stage ccopd` 重测。
- 过程风险（已登记，未改代码）：`run_stage --force` 只绕过 `.done` 标记，`load_checkpoint` 仍会从 `runs/` 旧 checkpoint 静默续训——旧 checkpoint 已达步数上限时训练被整体跳过、评测的仍是旧模型。本轮首次重跑中招（distill 11 秒即"完成"），已删除旧 run 目录解决；A800 阶段重跑任何 stage 前须先检查/清理 `runs/<line>/` 残留 checkpoint。
- 服务器模型：`Qwen/Qwen3-4B-Instruct-2507` 已开始在数据盘下载（hf-mirror，无卡模式后台任务）；CM-DPO backbone 经用户决策由论文的 Llama-3-8B-Instruct 改为同一 Qwen3-4B（三条线统一，免 gated 下载，登记 deviation A20），无需再下载 Llama。

# CIPT 当前状态（2026-12-22，第二轮审计修复：PPO 归一化 / Eq.3 候选排序 / GRPO Table 5 对齐）

## 2026-12-22 服务器后勤部署

- 已在 `/root/autodl-tmp/envs/cipt` 建好数据盘 venv，复用镜像 torch 2.12.1+cu130；HF/pip/NLTK 缓存均落数据盘。非 torch 依赖已按 lock 强制装入 venv，预检无版本差异。未删除任何服务器旧文件。
- 代码、HIR-16K、TravelPlanner 原始数据与快照已同步到 `/root/autodl-tmp/CIPT`。服务器实测 41 项 CPU 单测全部通过，数据 sha256 校验通过，NLTK `punkt`/`punkt_tab` 可加载，A800 配置 `--no-gpu` preflight 通过。
- 修复同步脚本把完整文件路径当目录创建、根目录文件未上传、重复上传根文件的问题；新增 `--include-data` 并跳过 `data/processed`。
- 修复跨平台代码 hash 不一致：Windows/Linux 对 `README.md` 与 `a800/` 的大小写排序不同。现按 POSIX 相对路径排序，新增回归测试；本地与服务器 hash 均为 `1939dc2611ea`。
- 修复 `system-site-packages` 下重复 distribution 元数据导致 lock 误报：预检采用 `sys.path` 顺序中的第一个版本，新增回归测试。
- 当前实例无 GPU（`torch.cuda.is_available()=False`），因此未执行 A800 冒烟或正式实验；spaCy `en_core_web_sm` 仍未安装，租卡后补装。

- 第二轮独立审计（GLM-5.3）结论：核心算法符号级忠实、单测数值正确；本轮修复其发现的问题，**只改代码与文档，未跑 GPU**（用户指示）。单元测试 39 项全部通过。
- **必修项 1——CC-OPD PPO loss 归一化**：分母原为全 rollout 批的 `len(samples)`（A800=1024），与 verl 的 mini-batch masked_mean 语义不符，每个 mini-batch 的有效梯度被稀释 8 倍。已改为 mini-batch 内响应 token 加权（`ppo.py`、`grpo.py` 同步），梯度尺度与 verl 一致。
- **必修项 2——CIPT Eq.3 候选排序**：`build_pair` 重写为候选池（no-op d=0 + 单编辑变体 d=1，功能失败候选不进池）在 C_0/C_1 下按 K_C=(可行,−d) 各取最优 → (a,b)。forbid/must_use 干预下 b 恒为 no-op；ordering_swap 在 common 中加 must_use audit（ordering 约束在缺项时通过，否则 no-op 恒最优、配对全丢）。回归测试 `test_candidate_pool_and_eq3_rank`；CPU 验证 64 对丢弃率 0、kind 分布 21/24/19。
- **GRPO teacher 对齐 Table 5**（此前为未登记偏离）：wd 0.01→0、rollout batch 128→64、新增 ppo-batch 256 切分、对称 clip→非对称 0.2/0.27 且关 dual-clip、top-k 0→100。回归测试 `test_asymmetric_clip_matches_hand_computation`。
- **轻微项**：`retained_pairs` 门槛从全列表相等放宽为只查干预约束（§2.2 的字面标准）；β/µ/λ_f/λ_i 经 CLI 透传至 `cipt_loss`（λ 敏感性实验可用）；新增登记 C10（约束 schema 缺 scope/evidence spans）、C11（§2.4 无在线复验/自由 edit policy）；C2 收窄（d∈{0,1} 进入排序）、C3 改写（necessity 恒 True 为数学事实，§2.3 分池加权未生效）。
- **审计中不成立的两条**：HIR"残留空 bullet"——16,968 行实测 0 行空 criteria（`build_cf_instruction` 保留空 "-" 为官方 inline_remove 语义，已登记）；"C3 表述与代码事实相反"——原表述方向正确但已按上述改写得更精确。
- **维持登记未改**（A800/有 API 阶段处理）：CM-DPO 程序化合成替代 π_base/RT-MED（A3/A4）、三大 benchmark 适配器（A13/B7）、CC-OPD 评测协议 greedy vs 论文 T=0.6/n=3（B10）、非必要反转与必要性分池（C3）。
- 注意：CIPT 数据构造已变更，**训练/评测侧的 demo 数字仍为旧构造数据所测**，下一轮 GPU 验证时须重跑 `cipt prepare → sft → cipt → eval`。

# CIPT 当前状态（2026-12-22，外部复查修复 + demo 复跑）

- 外部复查（独立于开发者的代码审阅）发现 4 个问题，当日全部修复并补回归测试，单元测试 37 项全部通过：
  1. **CIPT reference 配对索引错**：`run_cipt` 对展平的 6×batch spec 列表截前 `4×batch` 项作 reference，batch>1 时跨样本错配（batch=1 时恰好无害）。已改为 `batch_specs()` 按样本取前 4 项，回归测试 `test_batch_specs_reference_alignment`。
  2. **CC-OPD 把 EOS 后 padding 算进训练**：rollout 保留整段批量生成结果且 mask 全一。已在 rollout 处 `_cut_at_eos` 截断（回归测试 `test_rollout_cuts_at_eos`）；同时 `mini_batch` 真正用于分组更新：A800 下 1024 轨迹 / 128 = 8 次 optimizer step（对齐 verl 语义，此前整批只更新一次）。
  3. **`run_stage.py` 跨设备误跳过**：`.done` 标记只比对 code_hash。已加入 cmd_hash（涵盖 device-config、seed、全部参数），任一变化即重跑。
  4. **CIPT 评测口径**：gold 约束 + 预测缺失回退 gold，1.00 只证明"候选计划偏好翻转链路"。`evaluate_planner` 现在统计 `n_fallback`，新增 `--strict`（predicted 模式下不回退、跳过未预测样本）。全链路结论必须看 `--constraints predicted --strict` 且 `n_fallback` 低（deviation C9）。
- CM-DPO 的两处适配差异维持既有记录：程序构造正确计划再反向破坏，替代论文"学生生成 + RT-MED"（deviation A3/A4）；severity 默认原始量（A7，`normalized` 保留为开关）。
- 受改动影响的两条 demo 已在 4060 重跑（CIPT train/eval、CC-OPD distill/eval、vanilla OPD 对照），CM-DPO 线未受改动影响、未重跑。重跑结果：CIPT 曲线与修复前一致（batch=1 下新旧 ref 索引等价，both 1.00、n_fallback=0）；CC-OPD reward_mean 均值 0.90、vanilla loss 仍恒为 0；held-out 单条指令 strict 通过率 base 9.7% / CC-OPD 10.8%（EOS 截断改变了训练响应集合，数字较修复前 9.7%/11.8% 有小幅变化）。
- **三条线仍未达到正式 baseline 复现标准**：demo 只证明链路可运行；正式结论等 A800 阶段（论文规模训练 + 官方 benchmark 评测）。

# CIPT 当前状态（2026-12-21，代码库重构 + 4060 demo 跑通）

- 目录已规整（papers / third_party / data / models / common / hardware / env / cmd-dpo / cc-opd / cipt / scripts / tests / docs / archive），旧的 GPT 代码与历史产物移入 `archive/`。入口与运行手册见 `README.md`，实验计划见 `EXPERIMENT_PLAN.md`。
- 底座决策：选 CM-DPO 线为 CIPT 代码底座（`docs/BASELINE_DECISION.md`）。三篇论文精读笔记在 `docs/paper_notes.md`。
- 4060 最小 demo 通过 `python scripts/run_stage.py --stage demo --device rtx4060` 跑完 14 步（退出码 0，约 76 分钟，Qwen3-0.6B、各 30 步）。单元测试 35 项全部通过（`python scripts/run_tests.py all`）。
- demo 结果只验证链路，不代表方法效果：
  - CM-DPO：SFT loss 0.41→0.21；DPO loss 0.77→0.73（lr 5e-7、30 步无趋势）；13 题 held-out 上 base / SFT / CM-DPO 的 PR = 0 / 0.15 / 0.15，DR = 0 / 0.38 / 0.38。
  - CC-OPD（self-distillation）：30 步 reward_mean 均值 0.77；vanilla OPD 对照 loss 恒为 0；held-out 32 题单条指令 strict 通过率 base 9.7%、CC-OPD 11.8%，整题通过均为 0。
  - CIPT：l_pair 1.39→1.07，l_flip 1.38→0.44，flip_rate 0.25→0.75–1.0；held-out 12 配对上翻转准确率 both：planner SFT 0.83、CIPT 1.00。compiler 精确率 0.28 / 召回率 0.30。
- demo 过程中修掉的缺陷：checkpoint 恢复只认 `.bin`（peft 存 safetensors，续训会静默丢权重）；`_token_logps` 响应区间错位一位（有 padding 与无 padding 时长度不同）；`teacher_signal` 设备不一致与逐条前向；PPO 同一 micro-batch 多次 backward；CIPT / CC-OPD 入口缺 `cfg` 参数；CC-OPD 验证器不认 IFBench 指令（已接入 `third_party/IFBench`）。这些都补了单元测试（checkpoint 往返、token log-prob 对齐、混合指令验证器）。
- 已知限制（详见 `docs/deviation_log.md`）：评测解码预算需覆盖 reasoning 轨迹（A18）；4060 demo 关闭 thinking 且 SFT 不带 trace（A19，仅 demo）；HIR 的 ifeval_like 行评测用 held-out 32 题、greedy 解码，不能与论文数字直接比较（B10）；TravelPlanner 官方 180 题适配器与 LLM 裁判 benchmark 未实现（A13、B7）；CC-OPD teacher 未公开，默认 self-distillation（B2）。
- 服务器：盘点完成，**清理清单（`docs/server_inventory.md` 第 3 节）等用户确认后才执行**，未删除任何服务器文件。`sync_to_server.py`、`install_server.sh` 需租卡后首次使用时验证。

## 历史记录（以顶部最新状态为准）

# CIPT 当前状态（2026-12-20）

- 完整官方 IFEval 541题三臂评测已全部完成，进程20985退出，GPU空闲。仅为0.5B/1.5B替代模型20步适配验证，不是CC-OPD论文级训练复现；CIPT主方法尚未训练。
- 严格整题通过数：base 139/541（25.69%），OPD-20 133/541（24.58%），LOO-20 141/541（26.06%）；严格指令通过数298/834、293/834、309/834。
- 宽松整题通过数154、143、156；宽松指令通过数318、311、328。相对base，OPD严格13改善/19退化，LOO严格18改善/16退化。没有稳定优越性结论。
- 核验三臂全部541条、顺序/prompt/response与评分一致、834条指令；2048 token触顶143/135/137条，仍为局限。manifest记录训练prompt精确重叠0（不代表排除所有语义重叠）。
- 本次原始响应/评分/manifest/脚本/日志及两个评测adapter已本地归档并核对SHA256：434c822887e51954fbd00c10af344fc132597a478728fd969afb731d567379d8。路径Artifacts/ifeval_full541_v1_complete.tar.gz；审计Logs/ifeval_full541_v1_audit.json。
- 尚缺官方RL teacher/对齐HIR等资产，FlashAttention/Ray/vLLM官方训练预检尚未完成，CM-DPO作者资产未定位；当前没有已就绪的必要GPU实验，不追加占卡训练。
- 全量备份完成：Artifacts/pre_shutdown_all_runs_20261220.tar.gz，SHA256 a0c54093086a5c0acf9259c613bf07f25ff9aba9cbcb7c1e9eb870f8073d3081，与远端一致，13个checkpoint均可读并已逐项哈希。
- 关机：北京时间约03:54，确认无GPU任务且sync后，执行平台预装/usr/bin/shutdown（确认Trash不存在，未删除数据），SSH连接随即中断。云控制台电脑操作被工具拒绝（无法核验当前URL），因此尚不能确认平台停止计费，需要用户在实例控制台确认已关机。停止自动重复检查；无新实验启动。

## 历史记录（以顶部最新状态为准）

# 当前资源与复现状态（2026-12-19）

## 最新检查（此前各段是历史记录）

- 最新实时检查：北京时间2026-12-19 23:37，完整541题base已评分完成（strict prompt 139/541=25.69%，instruction 298/834=35.73%；loose 154/541=28.47%，318/834=38.13%），OPD-20已生成19/541；进程20985健康，GPU利用率23%、显存1482 MiB。未重启或改变解码配置。base分数已下载到Logs/ifeval_full541_v1_base_summary.json；等待两个训练臂后再比较。
- 补充官方单卡路径源码审计 `Base/CC-OPD/single_gpu_route_audit.md`：官方FSDP worker要求FlashAttention2，当前尚缺；仅设GPUS_PER_NODE=1不能证明可运行。现有评测期间不改依赖，完成后再做分阶段预检。

- 服务器已恢复登录；隔离环境依赖检查再次通过。认证信息未写入项目文件。
- CC-OPD：官方源码审计、OPD/LOO 两臂各20步单卡适配、checkpoint重载均通过。原始RL教师与teacher-aligned HIR仍缺，不能标记论文主表复现成功。
- IFEval：v1与v3均已完成官方评分；v2因重复惩罚与输出上限同时变化，不能作单变量截断消融。v3仅把输出上限由1024改到2048：32题strict通过数 base 5→6、OPD 5→6、LOO 7→8；每臂只多1题，仍有12/13/15条触顶，不能证明训练收益或解决截断。
- CM-DPO：新增fp32审计短训 `cm_dpo_audited_smoke_v3`，DPO / hard-margin / full CM-DPO各20步，逐臂初始化哈希相同、参考模型不变、非零梯度/权重更新、同样本首步下降、checkpoint重载全部实际通过。第一对样本训练前后loss分别为0.693147→0.333498、0.697846→0.336164、0.905790→0.436215。不同目标loss不可横向比较；四个手写玩具预算样本重复训练，不代表规划效果或论文结果。
- 审计短训产物已同步本地，归档SHA256 `07dc242ec4a94a34d8a36676018daff09453f87eac5f169491b3c8fa66fd23e3`。见 `Logs/cm_dpo_audited_smoke_summary.json` 和 `Artifacts/cm_dpo_audited_smoke_v3_evidence/`。
- CM-DPO官网论文页重查无项目资产入口；作者账户181个公开仓库的名称/描述未定位到匹配实现，Hugging Face搜索未定位原始数据。这只是检索范围内未找到，不是证明没有公开代码。
- 尚未选定正式CIPT底座，也尚未开始CIPT主方法训练。按复现计划先补齐可比较基线；当前两项目都属于小规模实现验证，论文级复现状态仍为unresolved。
- v3归档SHA256 `3d842a53f6da6a5850631be2d2f5f6ba846bcd3cce300b9baa6d2014b5c0f588`，位于 `Artifacts/ifeval_pilot32_v3_evidence/`。128题评测初次运行中，base的128条回复及官方评分已完成（strict 33/128 prompt、68/191 instruction；loose 37/128 prompt、72/191 instruction），但随后因样本数断言和adapter路径两个脚本错误中断；失败产物完整保留。现由进程17258运行v3续跑脚本，复用同批base输出与官方评分，只生成/评分OPD-20和LOO-20；完成后再判断小模型短训信号。

- GPU: RTX 4090D, 24564 MiB；仅一张远端卡。
- 服务器: 旧 4090 实例（地址与端口不入库）。认证不写入仓库。
- 所有 CIPT 文件统一放本目录；复现放 Base。
- CC-OPD: 官方 commit f23636a5c4a0827fd6bfefb487864030208b11a1，154 个官方源文件逐项 Git blob SHA 核对全部一致，见 Base/CC-OPD-source-audit.json。
- Python3.10 / torch2.6.0+cu124 / vLLM0.8.5 隔离环境已安装；pip check、两项官方 CPU smoke、CUDA bf16 backward 均实际通过。完整 Ray/vLLM 训练尚未验证；Flash-Attention/视频分支不在当前通过范围。
- 官方训练需要 teacher-aligned HIR JSONL 和 RL teacher checkpoint；仓库 README 明确未捆绑这两项。目前不能承诺原表数值复现。
- CM-DPO: 已复制并阅读 17 页原论文关键实验与损失部分；PDF 未提供代码链接，公开仓库检索尚未定位到作者实现。检索超时不是无代码的证明。
- 单卡优先做官方 CPU 检查、CUDA backward、真实小模型短训。替换 teacher、数据格式、LoRA 或缩短步数均须明确标为适配验证。

- 两个小模型和 HIR16968条数据已下载并按固定 revision 的来源哈希验证。
- CM-DPO七项损失/梯度检查在CUDA上通过；仅为方程重建，不是训练后的规划效果。
- 真实模型首轮预检发现 bf16 左填充评分差异0.1693，已停止该次短训，保留失败目录并进行 fp32 对照诊断；不降低阈值冒称通过。

- 已完成 OPD 与 LOO 两臂各1步、各20步真实预训练模型短训，LoRA 权重实际更新，checkpoint重载通过；峰值已分配显存约4254MiB。
- bf16左填充诊断：原始评分差异0.1243，而fp32差异仅4.20e-5。顺序评分适配器去除共同左填充后，同输入评分差异为0；官方源码未改。
- bf16短训的固定rollout单步损失并非每次下降（OPD8/20，LOO11/20），所以仅标记执行通过，不宣称收敛或性能提升。
- 独立fp32单步验证实际通过：OPD0.288168→0.287216；LOO0.308432→0.307216。两臂梯度非零、权重更新、重载通过。
- 官方IFEval代码/数据固定commit并逐文件Git blob核验，541题验证器预检通过；现已启动固定32题的base/OPD20/LOO20评测试点，GPU进程6657。它不是论文主表复现。

## 2026-12-19 IFEval pilot v1 complete

- Fixed 32-key official IFEval subset, same prompts and greedy decoding for base / OPD-20 / LOO-20; exact train-prompt overlap is 0. Official strict/loose scorer completed for all arms.
- Strict prompt/instruction accuracy: base 15.6% / 32.0%; OPD-20 15.6% / 28.0%; LOO-20 21.9% / 40.0% (50 instructions). Loose: base 18.8% / 34.0%; OPD-20 21.9% / 34.0%; LOO-20 28.1% / 44.0%.
- Paired strict prompt outcomes vs base: OPD-20 0 improved / 0 regressed; LOO-20 3 improved / 1 regressed. This is descriptive only (n=32; no significance claim).
- Truncation is a major limitation at 1024 tokens: base 12/32, OPD-20 13/32, LOO-20 15/32 reached the generation cap. Therefore the v1 accuracy differences cannot be interpreted as a clean policy-quality effect.
- Raw responses, official scores, manifest and generation log are archived at `Artifacts/ifeval_pilot32_evidence/`; source tar SHA256 `82ccea1b962b5aaa499e624c9f5ec8438e879591169bf390cd34ea053e80cf8f9`.
- A second otherwise-matched pilot on the same fixed subset is running with a 2048-token cap to measure truncation sensitivity. It remains a 32-example pipeline check, not a paper-scale reproduction.
- The matched 2048-token sensitivity run has completed. Strict prompt/instruction accuracy: base 31.3% / 38.0%; OPD-20 31.3% / 36.0%; LOO-20 34.4% / 40.0%. Loose: base 37.5% / 44.0%; OPD-20 34.4% / 42.0%; LOO-20 40.6% / 46.0%.
- CORRECTION: v2 is NOT a matched token-cap ablation. Its generate call inherited model repetition_penalty=1.1, whereas v1 passed an explicit GenerationConfig with repetition_penalty=1.0. Both output cap and repetition penalty changed. Thus v2 scores cannot establish a truncation effect or be combined with v1 as one-variable evidence. Cap hits were 0/32, 1/32, 2/32; these are descriptive only. A v3 rerun must explicitly freeze all generation settings and serialize them.
- v2 raw outputs and official scores are archived at `Artifacts/ifeval_pilot32_v2_evidence/`; archive SHA256 `48e237fd855bd76996ac79d4e303687d6b0ef17bfcc2842f0aeea3528e03478c`.
- CM-DPO tiny adapter training is now running on the RTX 4090D with a separately authored four-pair toy train set and two held-out pairs, comparing standard DPO and the reconstructed CM-DPO objective. This is implementation smoke only; no paper data or performance claim.


## 128题IFEval续跑记录

- v1完成base的128条回复；官方scorer也写出128题结果，旧断言仍写32，故被错误中止。
- v2复用base并通过128题官方评分，OPD加载因路径少了`adapter/`层而失败。两次错误均已定位，失败run和原始响应保留。
- v3复用v2的base回复及strict/loose官方结果，确认base为strict 33/128、68/191 instructions，loose 37/128、72/191 instructions；用修正adapter路径启动OPD-20/LOO-20生成。当前远端PID 17258；解码显式冻结为贪心、2048 token上限、repetition penalty 1.0。完成前不报告训练臂比较结论。
- 每小时远端检查（北京时间2026-12-19 20:27）：v3仍健康运行，LOO-20 已生成62/128条；RTX 4090D 显存占用1482 MiB、利用率21%；无退出或报错，继续监控同一进程，不重复启动。
- 128题三臂评测完成并已归档，strict：base 33/128 prompt（68/191 instruction），OPD-20 28/128（63/191），LOO-20 33/128（71/191）；loose：37/128（72/191）、33/128（70/191）、41/128（80/191）。Token cap 2048 命中分别32、35、34条；三臂训练prompt exact overlap均为0。配对strict：OPD相对base 4题改善、9题回退；LOO 7题改善、7题回退。小模型20步适配中LOO指标持平到小幅上升，OPD总体下降；尚不足以支持泛化或显著优越性主张。
- 归档SHA256 `28dd0760e14a579bef491b037c24ec47c1313d0ef012287a65e9d6c3f3d24d18`，文件在 `Artifacts/ifeval_pilot128_v3_evidence/`。
- GPU空闲后已启动全部541道官方IFEval题的base/OPD-20/LOO-20同协议评测，远端PID 20985；固定2048 max tokens、greedy、repetition penalty 1.0，并使用同一32题实验的adapter。该实验扩展的是评测样本量，训练仍是20步替代模型机制适配，不是CC-OPD论文复现。
- 每小时检查（北京时间2026-12-19 22:32）：PID 20985 正常运行，无报错；base生成235/541；RTX 4090D显存1482 MiB、利用率24%。健康任务不重启，继续跑剩余base及两个adapter臂。


实时检查（服务器北京时间2026-12-20 00:24）：完整541题评测PID20985健康；base已完成541题官方评分，OPD-20生成259/541，LOO-20尚未开始。GPU利用率22%、显存1482 MiB，无异常。当前共完成800/1623次计划生成；训练仍为此前固定20步adapter，没有新CIPT主方法训练或完整三臂比较结论。


## 用户新增资源指令

- 当前541题评测继续跑（服务器北京时间2026-12-20 00:31，OPD-20约290/541，LOO-20待运行，PID20985正常）。
- 用户明确授权：有需要跑的实验就继续，没有就关闭服务器。覆盖此前“始终保持GPU运行”的倾向。
- 当前完成后先同步响应、评分、配置、日志、adapter及未备份的新代码，核对本地归档。只有已明确协议、必要资产可得、通过预检的下一项实验才继续；不能以尚需CPU调研、缺数据或未验证环境为由空置付费GPU。无就绪实验则关机并暂停每小时任务。
- 关机必须核验实际执行结果/云实例停止状态；SSH断开不能单独证明实例停止或停止计费。无法执行关机时说明具体原因，不冒称已关。


Hourly remote check, server 2026-12-20 00:42 +08:00: PID20985 healthy; base541 scored, OPD-20 generation343/541, LOO pending; RTX4090D20% utilization,1482MiB. Continue existing job without restart. Conditional shutdown instruction remains active: archive and verify results locally, then stop the server if no necessary ready experiment remains.


Hourly check 2026-12-20 01:37 +08:00: full-541 PID20985 healthy; base and OPD-20 have complete official scores, LOO-20 generating 9/541. GPU21%,1482MiB. OPD summary saved at Logs/ifeval_full541_v1_opd20_summary.json. No final comparative claim until LOO completes. Existing shutdown-on-no-ready-work authorization remains active.

- 2026-12-20 02:44:59 +08:00 heartbeat: remote PID 20985 healthy; full541 LOO-20 at 333/541, base+OPD scored; GPU 22%, 1482 MiB. Continue same run; no restart or environment changes. After completion, archive/verify all outputs and decide whether any necessary ready experiment remains; otherwise back up and shut down instance.

## 实时核查 2026-12-20 23:54 +08:00（新服务器29165；覆盖顶部旧服务器状态）
- 复用现有SSH会话核查：RTX4090D利用率17%、显存1482MiB，IFEval评测PID5143健康；未重启任务。
- 新一轮OPD与LOO两臂各500步LoRA训练已完成，日志最后为PRETRAINED_MECHANISM_SMOKE_PASSED。仍是0.5B学生/替代教师条件适配。
- 全541题评测：base与OPD500已评分；strict prompt均139/541=25.69%，strict instruction分别298/834=35.73%、302/834=36.21%。LOO500生成46/541，尚无最终评分，不能判断CC-OPD增益。
- CM-DPO接续脚本PID7947仍等待同一IFEval任务结束；脚本安排SFT→DPO/CM硬margin→180题验证四臂。尚无CM-DPO任务级新结果。其soft分数全零，仅测试hard-margin组件。
- 本轮没有启动重复任务；旧20步结果不可冒充此次500步结果。
`n每小时实时核查：2026-12-21 01:18:45 +08:00，新服务器29165，IFEval PID5143健康，LOO500已405/541；GPU18%、1482MiB，接续脚本PID7947继续等待。未重启或追加重复实验；本轮无最终新评分。

每小时检查更新：2026-12-21 02:18 +08:00，新服务器29165。IFEval完整三臂完成：strict整题base 139/541 (25.69%)、OPD500 139/541 (25.69%)、LOO500 136/541 (25.14%)；strict instruction 298/834、302/834、298/834；LOO loose整题148/541 (27.36%)，base loose154、OPD152。没有整题增益证据。CM-DPO接续于02:02首次因SFT反传OOM失败（15k token样本尝试再分配5.22GiB），失败产物保留。为继续任务级比较，训练脚本已明确改为最大序列6144，保留完整target、对过长prompt保留首尾并共同用于SFT和偏好样本；已py_compile并启动新训练PID17950。02:18 GPU78%、显存18.6GiB，启动正常。下轮检查v2训练进度/首错；不重启健康任务。结果仅为0.5B TravelPlanner条件适配且CM软项禁用。

每小时核查更新：2026-12-21 05:24 +08:00。旧TravelPlanner生成已完成base并进入sft，但确认所有parse_fail是协议错误：模型输出Markdown自然语言，当前parse_plan只接受官方Python list；旧批次不能评分，已保留并复制脚本为generate_travelplanner_validation_v1_invalid_protocol.py。已停止旧PID19480，给生成提示追加只输出Python list、禁止Markdown/解释/代码围栏，并重新启动v2 PID22559。启动约30秒时GPU10%、1648MiB，进程健康。下轮检查首条v2输出与parse率；若协议有效继续四臂，若仍无效立即停止并修正，不把空计划当结果。

每小时实时核查：2026-12-21 06:26 +08:00，TravelPlanner v2 PID22559健康，base130/180，解析成功49、失败81、触顶70；GPU22%、3562MiB。追加输出协议后解析不再全失败，但仍存在大量截断/格式失败，完整评测应如实计入交付失败，不能将失败排除或冒充checker错误；本轮不重启健康任务。脚本仅每臂结束写盘，base目录暂空，下一轮需抽查落盘原文并做格式/截断分解。更正上一轮记录：执行过rm -rf validation_outputs后重建，旧v1输出未见备份核验，不可声称旧原始回复已保留；旧日志与备份脚本仍在，待核对其他归档是否有旧响应。本次不再删除任何失败产物。

每小时核查更新：2026-12-21 08:27 +08:00，无法连接远端服务器29165。两次Paramiko连接均报NoValidConnectionsError，DNS仍解析58.144.141.28，TCP29165探测失败；这不是SSH认证失败，也不能证明关机。最后已知远端v2生成PID22559仍在推进，base180/180、SFT约40/180。下一轮优先重试网络/SSH并查实例控制台状态；连通后检查进程与日志，若任务还在则评估继续或安全停止；若任务已结束则取回数据并评分。未核实实例停止前不报告关机成功。

手动继续检查：2026-12-21 09:xx +08:00。SSH重试仍NoValidConnectionsError，TCP端口29165不可达；本地validation_outputs无任何同步文件，无法判断远端生成进度或取结果。未启动新任务、未声称远端已关机。后续需要实例平台恢复网络/地址或控制台核验；连接恢复再续查，当前无法推进远端实验。

手动恢复检查：2026-12-21 09:13 +08:00。用户提供新端口47433后连接成功，实例新容器hostname autodl-container-bdf4448313-5293aa0a，RTX4090D可用。旧端口在08:51左右实例容器重启，旧生成PID消失；新端口下torch CUDA检查正常。已从旧远端共享盘下载base全180条raw/predictions/summary及训练manifest、SFT/DPO/CM适配完成文件、旧日志到Artifacts/cm_dpo_validation_v2_interrupted_20261221并计算SHA256。已将本地增量式逐条落盘/恢复脚本上传远端，启动恢复生成PID1827：base现有180条会复用，SFT从空/已落盘记录续跑，再DPO、CM-DPO；采样核查10秒后SFT raw已有1条，GPU24%、1729MiB，运行健康。之前v3首次启动误用torch.cuda unavailable仅是容器切换时旧连接/可见设备瞬时问题，现新端口CUDA检查True。注意此任务尚未完成，需继续核查。

每小时检查：2026-12-21 09:26 +08:00，新端口47433。生成PID1827健康，GPU23%、1881MiB；SFT已逐条写入20/180，解析4、触顶16。已备份当前20条raw到Artifacts/cm_dpo_validation_progress_20261221_0926/sft_raw_generations.jsonl，SHA256 e7bd13461cdce266baf6d2e3cf9b36a16a3462b6f2218bbc3be43a4d2097264f（本地快照哈希）。继续同一任务，不重启。

验收复查：2026-12-21 10:34 +08:00，47433可连；生成PID1827运行。base臂已有180题summary（前报parse 68/180，cap98/180）。SFT目前100/180，parse失败92/180、cap87/180；validation_scores不存在，DPO/CM臂尚未生成。故当前不能确认达到CIPT baseline复现水平。虽然关键训练代码运行，但任务级比较未完成且输出可交付性较差。继续生成到可判定完整结果；避免把跑通训练认作baseline。

每小时检查：2026-12-21 10:36 +08:00。47433远端PID1827正常，GPU28%、3585MiB；SFT仍100/180（parse失败92、cap87），相比09:26本地快照20条有所推进。无评分文件，DPO/CM待后续。健康任务不重启，本轮只监控。


每小时实查 2026-12-21 11:37 +08:00：47433 PID1827健康，GPU24%、1879MiB。SFT已完成180/180，但仅14条可解析、166条解析失败、158条触顶；base可解析68/180、触顶98。DPO已进入生成6/180（1条可解析），CM待运行。已同步三臂当前raw/predictions及完整两臂summary到Artifacts/cm_dpo_validation_progress_20261221_heartbeat，SHA256清单同目录。已并行启动已完成base与SFT的官方checker评分（CPU PID5626/5691），不干扰现有GPU生成。当前仍未达到可用baseline验收：训练执行通过不能证明目标任务机制复现；0.5B、LoRA、CM软项未启用等偏离必须保留。

11:39补充：base/SFT官方checker均因生成日程缺失current_city字段而KeyError退出。可解析Python list不等于符合官方schema；尚无最终任务分数。下一步须在独立评分输入上校验schema，无效整题空计划计失败，保留原始产物、官方checker源码不变，不能填造字段或剔除题目。自动化已动态加入此优先阻塞。

12:39：确认DPO已83/180（parse9、cap72）。checker报current_city缺失；已修正本地评分脚本只做schema判定，所有缺字段/空计划样本转空计划、仍在全180分母中，绝不补造字段；官方checker源码未变。上传远端并启动base schema-safe评分PID7286。待验证与checker汇总一致后，再对SFT/DPO/CM复用。实验仍未达到baseline，格式可交付问题突出。


每小时实查 2026-12-21 12:48 +08:00：远端PID1827生成任务健康但DPO仅100/180（parse9、cap86），随后因可用性严重不足主动TERM停止，GPU已空闲0%、1MiB；不再让GPU继续跑已明显失败配置。修正评分脚本后，base全180题被schema门判为无效，官方checker（源码不变）完整评分Final Pass Rate=0.0；SFT评分也完成，Final Pass Rate=0.0（schema-safe结果）。意味着当前0.5B生成协议/日程schema根本未形成有效交付，不能作为TravelPlanner有效baseline/codebase；SFT/DPO/CM的剩余生成在本配置下不值得继续耗时。base评分JSON哈希328ea5b99eba3716687165bae9ddfb2be010843aa4c0d0b42f24142aa85498fa；最新DPO100条快照已同步，raw哈希41ea962b5065439ee516262ef4d2a0f23ebd66b6ad772773c3153f29a5d18453，predictions哈希6df45483b53dc12b1bc50006c4f6d8383b3da749b5e86b00b667e5372979a1eb。完整快照在Artifacts/cm_dpo_validation_progress_20261221_latest/sha256_manifest.json。GPU训练/生成现已停止；仍需云平台侧核验并关停服务器实例，本地工具当前无可见SeetaCloud实例管理接口，SSH断开不代表关机。后续若无法平台关机，报告需要用户在控制台关停实例。

## A800 fresh reproduction restart 2026-12-21 14:40 +08:00
User requested no old experiment outputs transferred and no A800 shutdown. Old 4090 host currently reports no NVIDIA device; new host connect.nma1.seetacloud.com:26863 is verified NVIDIA A800 80GB, CUDA available. Legacy logs/runs/adapters are excluded from the new isolated workspace /root/autodl-tmp/CIPT_A800. Transferred code/benchmark only (fresh project archive stream 4,164,018 bytes; no run/model dirs in staging). Training source is the official 45-row TravelPlanner std_travelplanner.jsonl; validation uses its full 180-row split paired with ref info; new preference pairs are generated deterministically from official gold plans by removing a current_city field, explicitly labeled synthetic and not author CM-DPO data. New model Qwen2.5-7B-Instruct is downloaded directly from ModelScope; at 14:51 +08:00 shard1 and shard2 complete, shard3 in progress; fresh package install (transformers 4.57.6, peft 0.18.1, accelerate 1.12.0, safetensors) running from PyPI. A800 still idle until model/package setup completes. No training claim yet. Planned matched base/SFT/DPO/CM-DPO fresh LoRA comparison on full validation, all 180 samples in denominator, official checker; if target performance/schema remains unusable, iterate prompt/training or select next model and preserve each run. Do not stop/turn off A800; continue hourly monitoring until valid reproducible baseline/codebase result.

A800 fresh run 2026-12-21 15:20 +08:00：用户澄清只迁项目、不迁旧实验/模型；已停止此前全CIPT传输尝试，旧机未改动。新工作区 /root/autodl-tmp/CIPT_A800 含独立项目代码与数据，不含历史run/adapter；ModelScope新下Qwen2.5-7B-Instruct 15.2GB全部分片SHA256逐文件匹配ModelScope元数据；A800 Python3.12/PyTorch2.12+cu130/CUDA可用，transformers4.57.6/peft0.18.1/accelerate1.12装好。用官方45条TravelPlanner训练target准备45条SFT和schema corruption pair；四类验证输入完整180条新建。官方空计划评分器初次启动缺pandas，已经另补pandas安装。LoRA小批真实反向梯度烟测PASS，loss 0.6672，梯度norm0.893，峰值显存48,858MiB，约5秒。真实7B SFT训练PID4591启动；base生成PID4592曾并发到20/180且0 parse/cap failures，但与训练峰值合计显存达77.2GB，已主动停止base生成进程并保留逐条raw以免OOM，训练保持运行，GPU约55.6GB/80GB。base将在SFT完成后恢复余下160条。实际生成prompt格式约束已写入新工作脚本；需下一轮审查训练日志、prompt token长度和checker依赖状态。

15:52核查：SFT/DPO/CM-DPO均已训练完成，SFT 135步3epoch mean loss 0.5525；DPO45步mean 0.6635；CM-DPO45步mean0.7207；真实目标训练已PASS。base生成85/180，85解析、0触顶；SFT生成27/180，26解析、1触顶。两臂并行显存约45.6GB/80GB，稳定。180条prompt token长度 min5044/mean11432/max20371，无超过28k上下文。官方checker空计划180/180 smoke通过，Final Pass Rate 0.0。代码审计发现且已修复generate_validation最终manifest hash指向不存在文件的问题（应为data_manifest.json）；活动生成进程载入旧版会在臂结束时报manifest错误，需安全停下并用增量恢复方式重启以纳入修复。还检查到JSON parser应json.loads优先，schema gate应检查天数/类型，均已更新新脚本。等审计结论完整后重启生成。

16:00左右复核：base 106/180全可解析、0触顶；SFT45/180，43可解析、1触顶。训练三臂已全部完成，mean loss如上。为响应逐行审计并确保核心机制，另构建 verifier-grounded preference pairs 脚本：chosen必须由官方 hard_eval 判为可行；rejected从另一条官方gold计划候选中筛选，需同query下经官方hard_eval至少有一个硬约束失败；severity=官方硬约束失败flag比例；soft score=官方commonsense pass flag比例。该实现只用于后续核心机制核验，原来schema corruption结果仍保留为对照，不覆盖。首次构建被官方utils需要gradio拦截，脚本加gradio.Error stub后重跑。当前base/SFT full validation仍推进中。
