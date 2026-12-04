# SpecHarness：来源覆盖已有，但覆盖不等于语义完整恢复

文献：Haiqing Li、Xin Ma、Yinhao Wu、Wenliang Zhong、Feng Jiang、Thao M. Dang、Xiao Hu、Hehuan Ma、Yuzhi Guo、Junzhou Huang，*Who Holds the Pen? Let Specifications, Not Agents, Sign Off*，arXiv:2609.29921v1，2026-09-24。

本轮完整读取 16 页可检索文字（2529 行），包括全部附录。PDF 有 AAAI 2027 版权字样，但未独立验证录用，仍按 arXiv 引用。官方实验未复现。

## 问题、输入、干预点

作者明确继承 reference monitor、runtime verification 与 transaction commit，将其用于代理的最终提交边界。因此贡献可以来自成熟机制针对具体代理失败的改进，不以基础原理全部首创为前提。

正文 pp.3–5：将任务可见上下文分成 source units，编译逐任务规格，区分 hard / advisory / abstain / residual。使用合格 validator、证据、版本化 ledger 与 completeness gate 控制提交；还有可复用策略模板。

不确定或不可验证的要求保持 advisory 等状态。其保证是对有依据的 mandatory 条款及合格验证器而言，并未声称完整理解所有自然语言。

## 附录揭示的覆盖单位

A1 / pp.9–10：七个编译器获得相同来源/schema/settings；开发集 14 tasks、65 source units、81 annotated directions。匹配既看 source 也看应保留行为；GPT-5.6 恢复 77/81 directions。

UnitMap 统计一个来源单元至少映射一个 direction 或有显式 disposition；所以 UnitMap 高不意味着该单元的所有方向都被恢复。不能把“来源覆盖表”本身作为 ConsDAG 新机制，也不能把这个覆盖指标误读为全语义保证。

A2：完整 87 tasks、509 directions；较宽测试映射 573/585，细粒度 406/585。作者明确不宣称完全语义恢复。不同统计单位分开引用，不将 509 和 585 混成同一分母。

B1–B3：250 个 qualified hard validators，110 mediated / 140 isolated validation；1628 bypass stress cases，11 个排除；freshness 涉及 595 entries / 248 mutations。部署边界与审计都比一个简单 checker 更强。

## 强对照、成本和限制

C2 / Table 15：各臂共享 validator 做 read-only 测量，但只有 SpecHarness 在线消费验证输出。因此“同测量器”不等于“同在线反馈”或完全匹配计算预算；原主比较不能单独隔离反馈价值。

作者报告 SkillsBench 官方 pass 85.1 对 71.3。去掉 blocking qualification 可能改善 false accept，却使 raw-pass-preservation 由 96.8 降到 90.3；全部拒绝并不算成功。

执行成本约 1.53× tokens、1.24× time，但不含全部预处理，不能写成总端到端成本。附录 E 的轨迹是 audited protocol replays，并非未经改写的自然完整日志。

## 对 ConsDAG 的改进意义

继承逐任务来源编译、义务状态、合格 checker 与提交控制。可检验边界是：同一个源单元已经有正确记录，但另一条义务、另一个成员或另一个调用实例遗漏；只有结构和单元覆盖时仍可能漏过。

进一步改进应提供新可观察信息，例如能区分两个候选解释的执行见证，再定位复核并保留无关正确义务。反例与保守修复本身也须继承 DRAGO / ORSMT；不能把组合名称当贡献。

强对照须有逐来源 direction 审查、完整从头编译、相同在线反馈和总预算。作者未报告这一特定面板不能推出适配版会失败；当前只支持研究问题仍可检验。
