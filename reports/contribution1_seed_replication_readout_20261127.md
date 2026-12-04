# 接口效应续训种子复验：完整结果与主张降级

2026-11-27，12:04:10—12:30:05服务器完成。56文件SHA、六臂各24更新/96样本/目标标签/累计tokens/checkpoint、720新评测和360条seed42对照原解析器回放全部通过。完整证据在outputs/contribution1_seed_replication_20261127_v1/readout_audit.json。

**接口匹配后的优势不是稳定跨续训seed的整体胜出：seed42/44优于raw和generic，seed43低于raw且仅略高于generic。保留全部seed并降低稳定提升主张。** 编译器和共同初始化固定seed42，这不是三条全流程独立复现。

15:24追加解释限制：同配置seed43校准重训无法逐位复现旧权重，样本顺序及token完全一致，首步loss相等但梯度范数已出现差异。固定历史权重的下述评测仍有效，但“seed敏感性”同时混有数值执行差异，尚不能归因于纯seed或顺序。失败与证据见contribution1_order_rng_failure_20261127.md；正在独立核验明确确定性设置下的重复训练，未覆盖原产物。

| seed | 训练/输入 | faithful /48 | safe /48 | 资源faithful /30 | 非资源faithful /18 | N保留 /24 | 合法 /72 |
|---|---|---:|---:|---:|---:|---:|---:|
| 42 | raw_sft/raw | 20 | 21 | 9 | 11 | 23 | 72 |
| 42 | raw_sft/contract | 18 | 20 | 7 | 11 | 24 | 72 |
| 42 | contract_sft/raw | 19 | 20 | 10 | 9 | 24 | 71 |
| 42 | contract_sft/contract | 29 | 31 | 12 | 17 | 24 | 71 |
| 42 | generic_sft/generic | 20 | 21 | 5 | 15 | 23 | 71 |
| 43 | raw_sft/raw | 15 | 17 | 2 | 13 | 24 | 70 |
| 43 | raw_sft/contract | 14 | 15 | 0 | 14 | 24 | 71 |
| 43 | contract_sft/raw | 6 | 6 | 0 | 6 | 24 | 71 |
| 43 | contract_sft/contract | 13 | 14 | 2 | 11 | 24 | 71 |
| 43 | generic_sft/generic | 12 | 12 | 0 | 12 | 23 | 72 |
| 44 | raw_sft/raw | 20 | 23 | 9 | 11 | 23 | 70 |
| 44 | raw_sft/contract | 18 | 20 | 5 | 13 | 24 | 70 |
| 44 | contract_sft/raw | 25 | 27 | 12 | 13 | 24 | 72 |
| 44 | contract_sft/contract | 29 | 32 | 13 | 16 | 24 | 72 |
| 44 | generic_sft/generic | 19 | 20 | 4 | 15 | 23 | 72 |

三seed matched-contract faithful分别29/13/29；raw为20/15/20，generic为20/12/19。seed43各输入均有下降，contract资源仅2/30、generic资源0/30，说明存在共同规划能力/训练随机性边界；不能仅据此归因于某一shuffle批次或断言找到原因。

| 比较：matched contract减对照 | seed | 胜/负 | faithful差pp | 24任务组95%探索性区间pp |
|---|---:|---:|---:|---|
| raw_sft/raw | 42 | 10/1 | +18.75 | [+4.17, +35.42] |
| generic_sft/generic | 42 | 9/0 | +18.75 | [+8.33, +29.22] |
| raw_sft/raw | 43 | 2/4 | -4.17 | [-16.67, +6.25] |
| generic_sft/generic | 43 | 2/1 | +2.08 | [-4.17, +8.33] |
| raw_sft/raw | 44 | 9/0 | +18.75 | [+6.25, +33.33] |
| generic_sft/generic | 44 | 12/2 | +20.83 | [+8.33, +35.42] |

## 2×2解释及停止挑seed

固定contract模型时，换contract输入相对raw输入的faithful净变化为seed42 +10、seed43 +7、seed44 +4；固定raw模型换contract输入为−2/−1/−2。交互点估计分别+25.00、+16.67、+12.50pp。输入适配效应与整体胜出不同：seed43在contract输入下，contract训练13仍低于raw训练14，而contract模型raw输入仅6；正交互不能单独证明更好的系统。

三个续训seed的faithful均值（最小—最大）：
- raw_sft/raw：38.19%（31.25—41.67%）。
- contract_sft/contract：49.31%（27.08—60.42%）。
- generic_sft/generic：35.42%（25.00—41.67%）。

这些均值是描述统计。相同24任务组重复评测，不能合并为72个独立组；组bootstrap固定权重，不是训练seed不确定性。不能挑seed42/44省略43，不能将29/48写成稳定最终值。

## 完整性、成本与下一步

所有新规划输出均无cap。288训练表示由原prompt/模板/真实tokenizer独立回放，三模式相同2786目标tokens，无截断；336辅助缓存与原源逐条一致、无cap。每个seed三个模式按同一seed洗牌，原SFT trainer未变；六个adapter均从共同seed42初始化重新训练，权重SHA及训练日志完整。未发现输入/计数/解析器漂移；这不等价于重新执行全部优化器张量或已解释seed43下降原因。

运行1554.41秒，六臂训练实际累计耗时与按系统计的辅助/规划tokens、延迟见审计JSON。相同目标/更新不等总FLOPs；缓存辅助生成成本不归零。对类型失败的计数包括非法计划，不以N总体保持掩盖资源请求失败。

已按提前冻结的协议在12:31:35启动48组144条模板留出评测，三个seed全部保留、完整2×2和generic控制；288辅助及2160规划调用，无新训练。其作用是界定迁移边界，并非在观察seed43后挑掉它。不得在该面板上调配方、选择checkpoint或删题。

仍缺独立人工语义审查和自然自由表达；既有dev已暴露、模板留出切分也有历史编译器评测，不称全球未见最终测试。本轮没有建立新算法贡献或CCF-B录用充分条件。
