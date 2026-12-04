# SafeOrchestrate：从可执行映射到义务保全的具体边界

文献：Muhammad Ashfaq 等，*SafeOrchestrate: Runtime-Checked Intent-Driven Orchestration for Cyber-Physical Systems*，arXiv:2611.09364v2，PDF 版本日期 2026-11-11。

阅读：本轮完整 17 页 PDF 可检索文本（964 行），另完整读取官方仓库 appendix.md。静态核查了部分代码，没有执行下载代码或复现八个场景。

外部材料：官方链接 https://github.com/ashfaq92/safeOrchestrate ，取得 commit `0dd6659f678344b469c5b197e850ccad5b700a93` 的 ZIP。下载 URL、SHA256、成员清单在 `source/safeorchestrate_source.json`。该仓库附录章节编号与论文 v2 有差异，不默认它就是论文实验运行时的相同提交。

## 真实问题与机制

§3：将 CPS 用户意图分解，经 nl2spec 生成公式，再做角色感知 grounding、数值补充和运行时 guard。底层设备通过 WoT/MCP 接入；意图驱动、形式化映射和执行前检查都应继承。

§3.5–3.8：G/F/X/U 被剥离后进行当前状态规则求值，不能把实现理解为完整轨迹 LTL 监控。每个 goal 读取一次状态，动作之间不重新取样。多 action consequent 不走第二阶段 SMT guard。

§4：未映射原子可能使 goal 被丢弃，没有映射 completeness 检查。格式与工具角色合法不能保证恢复了原意。这些是原文界定，不是我们用实验推测的弱点。

## 外部附录及代码的核对结果

附录 B3：OR consequent 在执行中逐项调用，表现为 AND；biconditional 两端都可能被分类为前提，无法得到可靠动作规则。

附录 B4：对混合有效/无效映射保留 valid pairs 并重建公式，拒绝项只记日志；若被删项是约束存活动作的 guard，安全约束可能被削弱。作者已明确讨论此问题，不能把它写成我们的新发现或普遍攻击成果。

静态代码证据 `source/safeorchestrate_safe_orchestrate.py`：L97–100 的 strip_temporal_tokens；L444–458 的 validate_grounded_pair；L465–498 的 apply_semantic_wellformedness_filter 在混合情况下以 `" & ".join(valid pairs)` 重建，全无效时返回原公式；L612–667 的 execute_actions_if_preconditions_v2 在多 action 时置 is_allowed=True，单 action 才调用 guard.verify。

附录 D：30 秒持续条件不支持；数值两条路由各有语法限制。附录 E：畸形参数可退回默认值，无完整 schema 校验、retry 或 postcondition 验证。附录 F：只加逐 pair 状态重采样仍不能解决外部交错。

## 实验及不能外推的部分

八个 CPS 场景，每个原子 goal 十次运行，使用 GPT-4.1 和 GPT-3.5 / nl2spec。主要部署实验安全约束集合 C 为空，跨规则 guard 主要用 worked example 展示。§5.4–5.5 未完成闭环恢复、动态依赖/交错、组件消融及延迟/规模量化。

这不证明框架不能添加这些功能，也不证明 ConsDAG 优于它。论文贡献在其具体 CPS 集成与检查路径，不是所有自然语言约束恢复问题已经被解决。

## 可继承的改进路线

保留其 grounding 与执行 guard；将未解析源义务保留为显式 unresolved，并依据受影响动作决定修复或阻断，而非静默删除。这个设计还必须继承 SpecHarness / ORSMT 已有的来源与 undecided 处理，不能只对 SafeOrchestrate 的较弱路径比较。

公平验证应包含独立任务继续执行的收益、危险动作误放行、合法任务误阻断、补救成本和跨动作状态变化。当前为代码支持的研究边界与适配方案，不是模型结果或新颖性终判。
