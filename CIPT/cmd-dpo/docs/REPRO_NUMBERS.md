# CM-DPO 数值对齐表（cmd-dpo/docs/REPRO_NUMBERS.md）

> 论文数值为唯一对照依据（抄录自 Table 3，p.8，greedy T=0）。"我们的结果"在 A800 正式评测后回填，**未回填前保持"待回填"，不得填入未实测的数字**。
> 容忍度：绝对差 ≤5 个百分点视为"方向一致"；LoRA / 单卡 / 数据替代带来的偏差需在备注列解释。

## 1. TravelPlanner（论文：验证集 180 题）

| 方法 | 论文 PR↑ | 论文 DR↑ | 论文 S̄↑ | 我们 PR | 我们 DR | 我们 S̄ | 差值(PR) | 结论 | 备注 |
|---|---|---|---|---|---|---|---|---|---|
| Zero-Shot（论文 Llama-3-8B / 我们 Qwen3-4B） | 1.3 | 35.4 | — | 待回填 | 待回填 | 待回填 | — | — | 官方 180 题评测适配器尚未实现（deviation A13）；backbone 与论文不同（deviation A20），绝对数值只做方向性比较 |
| L3-SFT（Stage 1） | 35.6 | 76.2 | 0.48 | 待回填 | 待回填 | 待回填 | — | — | LoRA 替代全参 |
| Full Rewrite + DPO | 64.1 | 88.5 | 0.53 | 待回填 | 待回填 | 待回填 | — | — | vanilla DPO 对照（`--no-margin --no-soft`） |
| RT-MED + DPO | 78.3 | 92.1 | 0.57 | 不单独复现 | — | — | — | — | 与 CM-DPO 共用最小编辑配对 |
| SynPlan-8B（RT-MED + CM-DPO） | 89.2 | 95.4 | 0.64 | 待回填 | 待回填 | 待回填 | — | — | 本实现的主结果 |

## 2. held-out DCCG 画像（论文未报告此项，仅作内部对照）

同一指标口径（PR / DR / S̄，greedy T=0），用于验证机制方向：

| arm | n | PR | DR | S̄ | 备注 |
|---|---|---|---|---|---|
| base | 待回填 | 待回填 | 待回填 | 待回填 | `runs/cmdpo/<run>/eval_base.json` |
| SFT | 待回填 | 待回填 | 待回填 | 待回填 | `eval_sft.json` |
| DPO（无 margin、无 soft） | 待回填 | 待回填 | 待回填 | 待回填 | `eval_dpo_plain.json` |
| CM-DPO | 待回填 | 待回填 | 待回填 | 待回填 | `eval_cm_dpo.json` |

预期：CM-DPO 的 PR 高于 DPO 与 SFT；若不成立，先检查 severity margin 的尺度（`severity_mode`）与 LoRA 学习率（`lr_scale`）。

## 3. 消融对照（论文 Table 11，p.16，TravelPlanner-val）

| margin 来源 | 论文 PR | 我们 PR | 备注 |
|---|---|---|---|
| Random U[0,1] | 65.6 | 待回填 | 需要 `delta_v` 替换开关（待实现） |
| Length-difference | 67.8 | 待回填 | 同上 |
| Reward-model gap | 73.3 | 待回填 | 需要 RM，本阶段不实现 |
| Raw severity（未归一化） | 84.4 | 待回填 | `severity_mode=raw` |
| Verifier-derived normalized | 89.4 | 待回填 | `severity_mode=normalized` |

## 4. 敏感性（论文 Table 6，p.9，TravelPlanner PR）

| λ \ γ | 0.5 | 1.5 | 3.0 |
|---|---|---|---|
| 0.005 | 81.4 | 84.7 | 83.1 |
| 0.01 | 84.9 | 89.2 | 87.8 |
| 0.02 | 83.6 | 87.1 | 82.3 |

我们的对应网格：待 GPU 阶段回填（`run_cm_dpo.py` 需增加 `--lam/--gamma` 参数，列入下一步）。

## 5. 不达标时的处理

任一对比不满足"绝对差 ≤5 个百分点"时：在备注列写明已排查项（severity 尺度、LoRA 学习率、batch、数据接受率与类型分布），并在 `docs/deviation_log.md` 追加条目；禁止静默放过。
