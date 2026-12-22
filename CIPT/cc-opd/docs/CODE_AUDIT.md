# CC-OPD 代码 ↔ 论文对照审计（cc-opd/docs/CODE_AUDIT.md）

> 论文：arXiv 2609.27421v1（`papers/CC-OPD.pdf`）；官方代码快照 `third_party/cc_opd_upstream`（commit f23636a）。
> 行号以当前代码为准；"偏差"均已登记到 `docs/deviation_log.md`。更新：2026-12-21。

| 论文出处（页码/公式号/伪代码行） | 代码位置（文件:行号/函数名） | 一致性结论 |
|---|---|---|
| §2.1：查询 q 与约束集 C={c_1..c_N} 内联成单条指令 inst(q,C) | `cc-opd/ccopd/hir.py:32` `render_instruction`（`prompt + "\n\nConstraints:\n- …"`，与官方 `prepare_hir16k.py` 一致） | 一致 |
| §5.1：HIR-16K 16,968 条，\|C\| 5–17，三类验证器 | `cc-opd/ccopd/hir.py:19` `classify_ground_truth`；`data/DATACARD.md` 实测 16,968 / 5–17 / 6998+3608+6362 | 一致 |
| §3.1 / Alg.1：student rollout，T=1.0、top-p=1.0 | `cc-opd/ccopd/ppo.py:69` `rollout`（`temperature=1.0, top_p=1.0`） | 一致 |
| Alg.1：rollout 以 EOS 终止（EOS 后的 padding 不是轨迹） | `cc-opd/ccopd/ppo.py:61-64` `_cut_at_eos`（截到首个 EOS 含 EOS；回归测试 `test_rollout_cuts_at_eos`） | 一致（官方 verl 由 `response_mask` 在 EOS 处截断，本实现因全一 mask 改在 rollout 处截断，语义等价） |
| Table 4：128 prompts × 8 rollouts = 1024 轨迹/step；prompt/response 2048/1024 | `hardware/a800/device.yaml` `train.cc_opd`（rollout_batch 128、rollouts_per_prompt 8、max_prompt_len 2048、max_response_len 1024） | 一致（A800）；4060 demo 为缩减配置（deviation B9） |
| §3.1：同一 roll-out 在全部 \|C\|+1 个 teacher 上下文间共享，只有 prompt 变化 | `cc-opd/ccopd/ppo.py:83-122` `teacher_signal`（`s["response_ids"]` 在 full 与各留一上下文中复用） | 一致 |
| Eq.3：ℓ(A;t) = log P_T(y_t \| q, A, y_<t) | `cc-opd/ccopd/ppo.py:86-95`（teacher 对 `prompt_ids + response_ids` 前向，取响应 token 的 log-prob） | 一致 |
| 官方 `cc_opd.py::inline_remove`：精确删除约束文本片段并归一化接缝 | `cc-opd/ccopd/hir.py:51` `build_cf_instruction` | 一致（逐行移植） |
| Eq.4：δ_i(t) = ℓ(C;t) − ℓ(C\{c_i};t) | `cc-opd/ccopd/reward.py:20` `loo_delta`；`cc-opd/ccopd/ppo.py:102-112`（逐约束累加 full − cf，按约束位置分批） | 一致 |
| Eq.5：δ(t) = Σ_i δ_i(t) | `cc-opd/ccopd/ppo.py:110-111`（`delta[k] += …`） | 一致 |
| Eq.6：δ̂(t) = clip(δ(t), −c, +c)，c=5 | `cc-opd/ccopd/reward.py:33`（`torch.clamp(delta_raw, -c, c)`）；`PAPER["c"]` | 一致 |
| Eq.7：r_t = −KL_hat(t) + λ·δ̂(t)，λ=2 | `cc-opd/ccopd/reward.py:30-34` `cc_opd_reward`；`PAPER["lam"]` | 一致 |
| Eq.2：KL_hat(t) = log π_θ(y_t\|h_t) − log P_T(y_t\|h_t) | `cc-opd/ccopd/reward.py:30`（`kl = (student_lp − teacher_full_lp)·mask`，student 项用 rollout 时的旧策略 log-prob，与官方 `compute_opd_advantage` 一致） | 一致 |
| §3.2：δ(t)=0 时严格退化为 vanilla OPD | `cc-opd/ccopd/reward.py` `cc_opd_reward(enabled=False)`；单元测试 `test_zero_delta_reduces_to_opd_and_bound` | 一致 |
| Alg.1：ratio-clipped PPO，ε=0.2，仅更新 student，teacher 冻结 | `cc-opd/ccopd/reward.py:38` `ppo_policy_loss`；`cc-opd/ccopd/ppo.py:139-194` `run_cc_opd`（teacher `no_grad`） | 一致 |
| 官方 `core_algos.compute_opd_advantage`：advantages = token_level_rewards · mask，不做白化 | `cc-opd/ccopd/reward.py:35`（`advantages = rewards·mask`） | 一致 |
| Table 4：无 critic、无 GAE | `cc-opd/ccopd/ppo.py:167-173`（直接以 token reward 为 advantage） | 一致 |
| Table 4：AdamW β=(0.9,0.999)，weight decay 0.01，constant LR，actor LR 2e-6 | `common/training.py` `make_optimizer`；`cc-opd/ccopd/ppo.py:154-155`；`PAPER["lr"]` | 一致（LoRA 下可乘 lr_scale，B4） |
| Table 4：PPO epochs 1 / mini-batch 128 | `cc-opd/ccopd/ppo.py:182-202`（每个 mini-batch 一次 optimizer step：A800 下 1024 轨迹 / mini_batch 128 = 8 次更新，后续批的 ratio 相对 old rollout 重新计算，与 verl 语义一致） | 一致（此前整批只更新一次，2026-12-22 复查后修复） |
| Table 4：constraint subsample ratio ρ=1.00 | `cc-opd/ccopd/ppo.py:100-122`（ρ<1 时按比例子采样并乘 1/ρ） | 一致（默认 ρ=1） |
| §6：32×96GB，Ray + verl，1500 verl-steps | `cc-opd/ccopd/ppo.py:139`（单卡循环）；`PAPER["verl_steps"]=1500` | 偏差：自写单卡循环，步数由探针决定（B1/B5） |
| Table 5 / §5.1：teacher = GRPO-IR 训练后的模型，checkpoint 未公开 | `cc-opd/ccopd/grpo.py:23` `PAPER_TEACHER`；`cc-opd/scripts/run_cc_opd.py --skip-teacher`（self-distillation） | 偏差：降级为 self-distillation 或自训 teacher（B2） |
| Table 5：reward=1 当且仅当全部约束满足；group size 8；组内 mean/std 归一化；PPO batch 256；clip 0.2/0.27（非对称，无 dual-clip）；weight decay 0；rollout batch 64、top-k 100；LR 1e-6；warmup 20；T=0.99/top-p 0.99；最多 500 步 | `cc-opd/ccopd/grpo.py:23` `PAPER_TEACHER`；`ppo.py:23` `rollout(top_k=...)`；`reward.py:38` `ppo_policy_loss(clip_low=0.2, clip_high=0.27, clip_ratio_c=0.0)` | 一致（2026-12-22 审计后对齐：此前 wd=0.01、rollout batch 128、对称 clip、top-k 关闭、无 ppo-batch 切分均为未登记偏离；回归测试 `test_asymmetric_clip_matches_hand_computation`） |
| Table 5：PPO 各 mini-batch 的梯度尺度 | verl masked_mean（每个 ppo-batch 内按响应 token 数平均） | `grpo.py`/`ppo.py` 更新循环：`o["loss"] * n_tokens / group_tokens` | 一致（2026-12-22 修复：此前分母为全 rollout 批的 len(samples)，A800 下每个 mini-batch 有效梯度被稀释 8 倍） |
| Table 5：自由文本约束由 DeepSeek-V3.1 判分 | `cc-opd/ccopd/verifier.py:26` `verify_response`（仅 ifeval_like 规则验证） | 偏差：无 LLM 裁判，只用规则可验证行（B3） |
| App. A.6：T=0.6、top-p=1.0、max_tokens=4096、n=3，七个 benchmark | `cc-opd/scripts/run_cc_opd.py`（训练入口）；评测脚本未在本阶段实现 LLM 裁判 benchmark | 偏差：本阶段只提供规则验证器（B7） |
| App. A.6：评测 T=0.6、n=3 | `cc-opd/ccopd/evaluate.py:17` `heldout_rows`（读 prepare 物化的 `eval.jsonl`，缺失时按 `eval_ids.json`/切分规则回退）；训练侧 `ppo.py`/`grpo.py` 经 `hir.train_rows` 排除同一批 id | 偏差：解码口径不同（deviation B10）；2026-12-22 修复 train/eval 泄漏并加回归测试 `test_heldout_isolation`（deviation B11） |
| Table 4 未说明旧策略 log-prob 的获取方式 | `cc-opd/ccopd/ppo.py:165`（rollout 后用同一 student 权重重算） | 论文未说明，采用重算（与 verl `compute_log_prob` 一致） |
| 官方 `data.apply_chat_template_kwargs`（如 Qwen3 的 `enable_thinking`） | `cmd-dpo/cmdpo/data.py:22` `CHAT_KWARGS`（`ccopd/ppo.py:28` `encode_prompt`、`ccopd/evaluate.py:29`）；`inference.chat_template_kwargs` | 一致（官方同名字段） |
| 官方 eval `--strip-thinking` | `cc-opd/ccopd/evaluate.py:40`（验证前去掉 `<think>`） | 一致 |
