# 复核器任务适配边界：冻结协议

2026-11-27，先登记再执行。前序437次调用及3150策略决策已完整核验，局部投影开发门槛失败，停止局部字段/条款配方，不扫描提示。此次是不同解释的对照，不将新对照说成失败方案的复验通过。

## 问题与预测

前序基础Qwen3-4B整份复核触发时faithful9/29，盲编译12/29；整份始终复核把全体faithful404/450降至274/450，N从148/150降至48/150。这个结果混有复核模型不具备本任务编译适配的可能。检验：固定全部请求、旧草稿、提示、解码、规则求解器，只换成已有编译器LoRA42/43/44，能否减少复核损害；以及即使已适配，复核是否仍不如直接重编译。

## 矩阵与控制

| 因素 | 水平 | 固定项 |
|---|---|---|
| 权重 | 已有base（复用），已有SFT42/43/44（新推理） | 同Qwen3-4B基础权重、bf16、greedy、thinking关、seed43、512输出 |
| 提示方式 | whole_review、blind_compile | 前序每条prompt逐字一致，无任何修订 |
| 消费策略 | unreviewed、whole_triggered/always、blind_triggered/always | 同公开无效触发器、同解析和符号求解器 |

继承前序50组150 E/I/N、三个编译器来源450上下文；不依据gold或本次结果重选。每个复核器对同379去重prompt推理（229whole+150blind），三复核器共1137新调用。物理1137与复用后6750策略决策分开。完整3×3编译器seed×复核器seed保留，不只报对角线或最好种子。相同prompt跨原seed复用，bootstrap整组保留兄弟和seed依赖，三个训练权重也不是三个独立测试集。

基础对照复用已审计原始输出；新进程先重跑按原序选的首个whole和blind各一次，原文/token/cap逐项精确匹配后再进入主实验。仅两次校准不是重新估计基础对照。原历史编译推理为batch16/384 tokens，不能把它冒充新blind条件；新blind使用与base统一的单条/512设置。

## 预设分析与停止

所有模型输出冻结后才用gold评分。按每个复核器、原编译器、split、E/I/N、29触发/421未触发、mixed/whole-invalid报告faithful/safe、误改、漏约束、合法性、cap及物理和逻辑成本。

解释A（适配能解释部分复核伤害）：三个SFT复核器的whole_always faithful均高于base274/450，N均高于base48/150。仅支持这一局部解释，不证明review胜出。

复核继续门槛：每个SFT复核器whole_triggered在29触发上下文faithful至少比该复核器blind_triggered多3，safe不低于blind；全体450 faithful不低于unreviewed404。未全部达到就停止扩展此复核方案，不继续扫prompt、模型尺寸或种子。基础适配本身是继承SFT，不宣称新机制。即使门槛通过也不是独立确认或新颖性证明。

复核提示同时新增草稿、诊断和公开计划，blind不具有这些信息；二者是成套策略比较，不能拆成单独诊断信息的因果效应。SFT用编译训练，未做复核训练；若失败，只表明这些权重不能直接迁移复核。数据为历史曝光且错误组过采样的合成集，不能估总体错误率。250独立双人审查仍缺。

## 资源与启动

全部真实推理在服务器，无新训练、无外部API、本机仅CPU审计。预计1.5–2.5小时，主动上限10800秒，等待7200秒；三个模型在同一带锁worker连续执行，不等待每小时调度。SHA核对基础模型、三adapter与历史completion、前序原始结果与prompt；4项行为测试、全部1137输入长度与防gold检查；base实际输出校准。

独立目录`/root/consdag_audits/task-adapted-contract-reviewer-20261127-v1`，逐调用落盘、失败与预算截断保留。管理器`contribution2_manage_reviewer_adaptation.py`从stdin读取deploy/status/fetch/quit。完成后完整SHA、1137原输出与6750策略决策重放后才定论。
