# CARL全文核查（2026-11-29）

原文：arXiv:2607.04854v1，25页；本地PDF与SHA见pdf_inventory.json。本轮完整读取1–25页抽取正文，包括参考文献、A–H附录、两份案例；图线未逐像素数字化。以下作者结果不是本项目复现。

## 问题、假设与方法

- §3把目标与约束区分，问题是规划器忽略约束，不是仅输出合法格式。
- §4.1式4明确R=R_task+αR_CA。不能把“功能/约束两个概念”作为本文独有。
- 式6用有约束与移除约束输入下的输出分布差异提供约束敏感信号；式7与参考策略KL惩罚共同优化。
- 其C是分布差异信号，不是我们直接执行检查得到的满足比例，也不是解析器金标谓词F1。
- p6：T-Eval确实用GPT-4o轻量提示抽取隐式约束。更精确地说，附录A.1（p12）提示输出“移除细节后的简化query”，不要求一个typed约束对象集合。
- p12–13附录A用完整prompt抽取作为pseudo-ground-truth，随机部分mask25/50/75/100%；这不是人工约束提取准确率测量。
- 因此更正旧粗略说法：“CARL不从用户语言抽约束”不成立。可保留待测区别：我们训练独立小解析器输出可执行typed contract，并测提取本身；不能以接口差异单独宣告创新。

## 实验和实现条件

- p6：BlocksWorld 100训练/500测试；TravelPlanner45/180；T-Eval553中128训练、其余测试。后者是作者重划分。
- p6与p14附录C：Qwen3-8B，8×A100、batch64、G8、lr1e-6、α=β=.001，8,192训练响应；BlocksWorld/T-Eval150步，TravelPlanner300步。
- p14：rollout temperature .6/top_p1；推理temperature .6、上限30,000。训练task reward使用各benchmark评测脚本；因此不能假定其任务reward已排除了全部约束。
- p6表1：Qwen3-8B，RFT→CARL：BlocksWorld73.8→77.2；TravelPlanner最终45.0→56.1；T-Eval F1 87.3→88.1。均为作者报告。
- p13表5：BlocksWorld G8 RFT406.2秒/step，CARL445.7；G16 RFT674.2。它通过额外前向取得差异概率，不为无约束输入额外rollout。
- p7、18：CA-DPO使用约束输入正确输出作为chosen、无约束输入随机输出作为rejected；与同总pair、同训练设置的naive-DPO比较。
- p8表3：mask constraints77.2、mask goals70.4、mask both71.2、none73.8。p8表4及p19：MSE差异奖励0.2并崩溃，dif76.6/abs76.0/low-var KL77.2。
- p18–19：α在.001–.005优于RFT，.01显著退化；不能写成任意权重都稳健。
- p17表9：ALFWorld base21.9、RFT18.8、CARL21.1，CARL未超base；WebShop成功.8/.8/1.6。p17表10 TripCraft最终0/.2/1.1，迁移仍很弱。
- p17–18另有低差异过滤和任务reward翻转噪声实验；不能把噪声稳健性写成完全未涉及。
- p15–16表8把不同模型和sole-planning/two-stage设置并列，作者也说明不可作公平端到端排序。我们不得借其表直接宣称击败SMT或其成本结论可移植。
- p19–25附录H：FeatureAblation归因；TravelPlanner180样本、BlocksWorld抽200；展示两份计划案例。归因关联本身不证明因果。

## 对固定三点的处理

保留三点，继承CARL的goal/constraint拆分和约束关注问题。②的当轮实验比较可验证F/C与归一化方式，不是CARL完整复现；还没有同模型、同数据、同预算的CARL对照，不能宣称优于CARL。①需要以实际解析指标和错误传播界定收益，③需要补人工语义可恢复性。共享出发概念不否定这些具体问题；结果也不能只凭场景名作为创新。
