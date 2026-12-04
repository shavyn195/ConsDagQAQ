# 样本顺序与训练随机数的交叉诊断

2026-11-27，启动前冻结。开发与模板留出均显示seed43的matched-contract下降；现有一个seed同时改变样本洗牌和Torch随机数，不能从整体seed比较判断原因。本实验只拆开这两个因素，不扫学习率、不增加训练数据、不挑最佳seed，不将诊断本身包装成创新算法。

## 矩阵与假设

原raw与contract规划器均从共同shared-planner seed42开始，96相同目标、24更新、LR2e-4、LoRA及其余超参数不变。两个训练模式分别完成如下2×2：

| 样本顺序seed | Torch RNG seed | 处理 |
|---:|---:|---|
| 42 | 42 | 复用已审计历史权重及dev结果 |
| 43 | 43 | 复用已审计dev结果；启动时分别重训raw/contract检验可重复性，不重复推理 |
| 42 | 43 | 新训raw与contract，各24更新/96目标；各做raw与contract输入评测 |
| 43 | 42 | 新训raw与contract，各24更新/96目标；各做raw与contract输入评测 |

共六次训练（两次校准、四次新交叉），144优化器更新、576新规划调用、新辅助推理0。冻结原trainer，`cfg.seed`只进入其Python本地Random.shuffle；Torch seed在模型加载前设置，包含加载/初始化/Dropout所耗随机流，不能将其效果专称Dropout作用。记录两个实际样本顺序及每步样本、loss、grad_norm、tokens和checkpoint。

两次seed43校准必须先完成，比较全部LoRA张量与历史对应张量逐位相等。若不相等，保存差异、原始产物与失败并停止交叉训练，转为可重复性排障；不能以有偏校准继续解释因果。不改变CUDA确定性设置，避免改变原运行配方。

假设A：若固定Torch随机数时更换顺序产生一致明显变化，而固定顺序时换Torch影响较小，则支持本配方的顺序敏感性。假设B反之支持训练随机流敏感性。若方向依赖另一因素或raw/contract相反，则报告交互/混合原因；两水平诊断不能外推所有顺序、不能证明某个尾批是原因。

## 分析与停止判据

仅在既有72条开发面板做新评测，完整E/I/N全部保留。主要分别对raw/raw和contract/contract报告：固定RNG换顺序的两组faithful差、固定顺序换RNG的两组差，以及交互。原input交叉同时保留，用于辨别匹配接口效应，不把它与order×RNG交互混写。另报safe、N、E/I、资源/非资源、各类失败含非法与输出cap。复用相同24任务组的配对区间，不把重复任务或两个seed值当独立总体。

若两个固定RNG下顺序效应同方向，且平均绝对差大于RNG效应，可称“在这两个预设水平上顺序作用较大”；反之对应RNG，二者差不明显则不判主因。此描述不作为显著性门槛或选择模型规则。所有cell完整保留，不按首个结果删后续cell。只允许这一轮交叉诊断，不接着堆seed或扫参挑正结果。模板留出已完成，本轮不在其上调训练或挑checkpoint。

## 实现、成本与接续

训练表示直接复用先前SHA锁定的training_inputs.jsonl；服务器重新核原public prompt、token IDs、原gold witness/default目标与答案标签。原`shared_planner_sft.train`、prompt和评分helper哈希须与已审计源一致，且起始权重、base模型、数据、原辅助缓存均核验。训练时gold只用于答案监督，推理不接收gold。

新脚本独立，不修改历史trainer。启动前原四项输入测试、真实小Qwen/LoRA更新及adapter加载smoke、全部192输入表示预检通过后，服务器带共享GPU锁运行。日志与completion/failure保存；每一步与每条输出可回放。

预计20—30分钟、约0.5 GPU小时，主动上限5400秒（1.5小时），六个小adapter约300MB。无外部API调用。模型与辅助缓存沿用，辅助成本不作为部署零成本。若校准失败，预计只用约1分钟GPU并保留失败，不重启同配方。

完成后回收全部文件SHA，核六臂24步骤、四新cell的576条原parser/评分、所有样本顺序、token/目标一致、两次校准精确张量对齐证据，输出2×2差与配对区间。完整结果审计前不声明定位原因成功。

配置：configs/contribution1_order_rng_20261127.json；远端：/root/consdag_audits/interface-order-versus-training-rng-20261127-v1；本地：outputs/contribution1_order_rng_20261127_v1；管理器：scripts/research_followup/contribution1_manage_order_rng.py。
