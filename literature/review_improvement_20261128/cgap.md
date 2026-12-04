# CGAP：请求语义并未缺席，实体绑定的时点值得检验

文献：Shikha Shrestha、William Yeoh、Ning Zhang、Yevgeniy Vorobeychik，*Capability-Grounded Agentic Planning*，arXiv:2610.41040v1，2026-10-29。

本轮完整读取 25 页、2930 行可检索原文，包括全部附录；官方模型实验未复现。

## 真实架构

§2.2：以工具字段级能力建立确定性 PDDL 抽象，但 domain predicates 由应用人工给定，自动从自然语言推导领域政策在范围外。

§2.3：请求编译明确包含 requested operations、entity/time/scope/evidence、global constraints、user facts、cancellations。必须撤回“CGAP 只编工具目录，不处理请求约束”的简化。

§2.4：符号搜索生成抽象计划，LLM 做实体特定 refinement，参数受来源和类型检查约束。抽象的合法性与用户所指实体正确性分开；并非完全依赖 LLM 自检。

§2.4 p.5 对 intended entity 的语义检查在工具返回后进行。若调用有不可逆副作用，事后发现误实体不能撤销已经产生的副作用；这是根据干预时点作出的推断，不是我们的实际攻击结果。

## 附录与对照

A3：跨轮维护一对一 operation identity；相同工具需重复得到结果时，应建立新 operation。不能说它完全忽视重复操作身份。

搜索区分 NOPLAN 和 LIMIT；保证限定于编译后的抽象及其假设，不是自然语言恢复的无条件保证。预算 B=2048 expansions、N=32 decisions、L=4 refinements，对 LLM 调用给出 3+2N 的上界。

四个基准规模为 120 / 250 / 200 / 114。三次推理后 majority 不是三次独立训练 seed。不能把它的波动直接类比 ConsDAG LoRA seed 方差。

作者包含 same-information、compute-matched plain、graph planner / LLM planner 等控制；搜索收益明显涉及 delete effects，GPT-5-mini 相对 LLM planner 的区间只有 TS 不跨零。不能弱化成只与无工具信息的简单提示比较。

E3 披露各基线适配；LLMCompiler 在此串行运行，不代表其原本并行速度收益被公平评测。来源合法与字段类型不蕴含来源文本语义正确。

## 作者局限及我们可检验的条件

pp.8–9 明确请求误读、误实体、误 verifier、无必要 refinement 的贡献尚未分别量化。未量化不是无法解决。

对可信数据空间，应先确认真实任务是否要求在发布/共享前绑定数据主体、用途、接收者和有效授权。若成立，研究对象是执行前的请求—实体—义务绑定以及错误拒绝代价；这些是待验证的场景假设，不声称当前 CCTU 已覆盖真实业务。

可继承 CGAP 的 request compiler、operation identity、provenance 和搜索，加入相同权限信息下的执行前语义校验；与把其既有 verifier 前移、普通逐项审查等强适配比较。单纯前移检查本身不是预先成立的方法贡献。

当前判断：CGAP 覆盖大量共同组件，值得用作强基础；没有证据据此认定所有逐请求治理约束改进都已完成，也没有证据先宣布 ConsDAG 优越。
