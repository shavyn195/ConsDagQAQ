# 条件KL保持试点独立审查

审查日期：2026-11-27。范围为委派清单中的5个新脚本、配置、2个测试及协议，并对照原`contribution2_train_component.py`、共享PPO/输入/锁实现。未改动训练脚本，未启动或停止任何服务器任务。

**结论：当前审阅版本未发现新增的阻断性科学或执行缺陷，可作为有边界的探索性对照运行；不能据此声称条件正则化具有独立方法新颖性。**

## 核验结果

- 忽略换行符后的训练循环差分只有：导入公开契约条件函数；在生成前解析同一份冻结compiler JSON；逐rollout记录条件/beta；将原固定beta替换为该记录beta。奖励、组件标准化、信用分配、采样种子、旧策略缓存、PPO clip、优化步数和冻结参考检查均沿用原component循环。
- `preservation_record`只接受公开契约JSON，不读取row或gold；有budget/deadline时conditional用.04，否则.20；global全部.20。未知类型、空集与query_state矛盾等直接失败。未见新增gold向模型输入或条件选择泄漏。gold用于训练奖励/责任归因是原协议继承，不能对外表述为完全无需标注的在线训练。
- 两新臂从同一强contract-SFT和同seed出发；输入和配置对旧baseline校验。审阅过程中主任务已把“整个protocol必须相等”修为“输入字段相等＋共有源码SHA相等”，避免新增脚本导致不可运行；以下结论针对修正后的版本。
- 共享GPU锁按物理UUID获得，进程启动前再次检查空闲，锁fd传给子进程；主动时间上限只终止本次启动的进程组，未见抢占其他GPU任务的路径。独立远端目录、排他写入和partial状态保留符合协议。
- 测试覆盖公开条件、全局对照、相等beta空干预、格式失败；torch smoke对非零KL的函数值和梯度使用解析解，确实能够识别beta没传入的错误。未以本机运行实验；服务器CPU预检由主任务执行，本审查不冒称已独立跑过这些测试。

## 结果解释前应完成的两项检查

1. **首批一致性目前写在协议中，代码没有自动执行此断言。** `contribution2_preservation_grpo.py`核对配置与输入，`train_preservation`只核对当前策略与缓存old概率；它们没有读取旧counterfactual首批rollout逐项比较。应在首批生成后核对sample IDs、messages/prefix、completion、reward与原seed42 counterfactual一致；若不一致先定位环境/源码/起点差异，再比较结果。此项可通过本次产物回放完成，无需改动健康训练。
2. **global与conditional改变了平均KL强度，也改变了条件位置。** 这轮能回答“这一条件配方是否取得更好的资源/非资源折中”，不能单独证明收益来自语义条件的特异性。若有正信号且要升级方法主张，应补相同平均beta或等数量错位/随机条件对照；当前诊断协议已明确不声称新贡献，因此这不是本轮启动阻断项。若无信号，按协议停止，不据此开展无限beta搜索。

## 限制与应保留口径

- 单seed、24个基础任务组的已暴露开发面板；按组配对区间仍是探索性，不替代训练重复/独立测试。
- KL不创造组内同分奖励信号，也不保证非资源行为不变；不能把正则化成功写成反事实信用定位已经有效。
- 需同时报告faithful、安全、无资源多余修改、N保留及非法/未完成；仅安全提升不构成主指标胜出。
- 保留同SFT新评测作为输入一致性锚；旧baseline复用的训练/评测完整性及源文件一致性仍应由回收审计确认。

审阅快照SHA256（防止把后续修改混为本次审查）：

| 文件 | SHA256 |
|---|---|
| `contribution2_preservation_grpo.py` | `2275a9b9fff8db9865e9a5e9e65c7c7858db945d1c9a0ac08607c2f0da190836` |
| `contribution2_train_preservation.py` | `983baaf39c207688d21cbba83c3f1dc4e0b0bc8dfc2e3fae0c253568e5352558` |
| `contribution2_preservation_20261127.json` | `ab582b8930a379e86dd95d51e958fa3f272f46213471d93a5fb376f5678b7022` |
