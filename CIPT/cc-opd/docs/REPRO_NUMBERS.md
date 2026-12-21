# CC-OPD 数值对齐表（cc-opd/docs/REPRO_NUMBERS.md）

> 论文数值抄录自 Table 1（p.6），评测设置 App. A.6（p.14）：vLLM，T=0.6，top-p=1.0，max_tokens=4096，n=3 取均值；指标为 instruction-level accuracy（%）。
> "我们的结果"在 A800 正式评测后回填，未回填前保持"待回填"。容忍度：绝对差 ≤5 个百分点视为方向一致。

## 1. Qwen3 对（论文：student Qwen3-4B-Instruct-2507，teacher Qwen3-4B + GRPO-IR）

| 方法 | IFEval | IFBench | MulDimIF | ComplexBench | InfoBench | FollowBench | CFBench | Avg |
|---|---|---|---|---|---|---|---|---|
| student（未训练）论文 | 83.8 | 29.9 | 56.9 | 70.6 | 55.3 | 57.8 | 61.2 | 59.4 |
| 我们（同一 student） | 待回填 | 待回填 | 待回填 | 不评测 | 不评测 | 不评测 | 不评测 | 待回填 |
| Teacher（GRPO-IR）论文 | 83.4 | 32.5 | 74.3 | 71.2 | 57.7 | 58.1 | 62.7 | 62.8 |
| 我们（self-distillation 时无独立 teacher；自训 teacher 时回填） | 待回填 | 待回填 | 待回填 | — | — | — | — | 待回填 |
| OPD 论文 | 84.8 | 29.8 | 74.0 | 69.3 | 55.8 | 57.4 | 62.0 | 61.9 |
| 我们 vanilla OPD（`--no-shaping`） | 待回填 | 待回填 | 待回填 | — | — | — | — | 待回填 |
| CC-OPD 论文 | 86.1 | 37.6 | 76.2 | 71.0 | 57.4 | 58.4 | 63.4 | 64.3 |
| 我们 CC-OPD | 待回填 | 待回填 | 待回填 | — | — | — | — | 待回填 |
| self-CC-OPD 论文（teacher = student 初始权重） | — | — | — | — | — | — | — | 61.9 |

说明：

- ComplexBench / InfoBench / FollowBench / CFBench 需要 LLM 裁判（论文用 gpt-5.4-mini-0317 / gpt-4o-0513）；本阶段没有 API key，不评测，Avg 只在三个规则可验证的 benchmark 上计算，与论文的七项 Avg 不可直接比较。
- 评测集与验证器：当前实现的是 HIR held-out 32 条 ifeval_like 行（混用原版 IFEval 25 条指令与 IFBench 指令，检查器来自 `third_party/IFEval` 与 `third_party/IFBench`）。论文的 IFEval / IFBench / MulDimIF 三个 benchmark 需要各自的官方评测集，A800 阶段再接入；接入前不与论文 Table 1 数字对比。
- 探针（缩减规模）结果先于正式结果回填，并注明缩减倍数（见 `docs/deviation_log.md` B5）。

## 2. Qwen2.5 对（论文：student Qwen2.5-1.5B-Instruct，teacher Qwen2.5-7B + GRPO-IR）

本实现默认不跑 Qwen2.5 对（用户优先 Qwen3-4B）；如需补跑，在 `hardware/a800/device.yaml` 增加模型条目即可。

| 方法 | IFEval | IFBench | MulDimIF | ComplexBench | InfoBench | FollowBench | CFBench | Avg |
|---|---|---|---|---|---|---|---|---|
| student 论文 | 43.6 | 15.3 | 23.6 | 48.2 | 37.0 | 34.2 | 24.1 | 32.3 |
| Teacher 论文 | 80.5 | 32.1 | 70.1 | 66.7 | 52.1 | 51.9 | 51.2 | 57.8 |
| OPD 论文 | 70.7 | 22.8 | 69.5 | 54.4 | 43.0 | 38.7 | 34.4 | 47.6 |
| CC-OPD 论文 | 76.0 | 28.2 | 72.9 | 54.8 | 46.4 | 43.8 | 37.8 | 51.4 |

## 3. 超参数敏感性（论文 App. E，Table 9，p.27）

论文结论：14 格 (λ, c) 网格全部高于 OPD 基线（70.7 / 22.8 / 69.5）。我们的复现网格（λ ∈ {1, 2, 3}，c ∈ {3, 5, 10}）：待回填。

## 4. 不达标时的处理

与论文差 >5 个百分点时：先核对解码参数（T=0.6、n=3）、评测数据版本、teacher 设置（self-distillation 与 GRPO-IR teacher 的差异，Table 1 自蒸馏对照显示 self-CC-OPD 比 CC-OPD 低约 2.4 个百分点）与训练规模（缩减倍数），把原因写入本文件与 `docs/deviation_log.md`。
