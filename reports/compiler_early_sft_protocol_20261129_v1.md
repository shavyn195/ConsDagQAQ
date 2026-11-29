# ②固定128步SFT初始化与功能/约束训练信号诊断

2026-11-29，完整SFT的4B在固定96条训练请求、384次T1采样中F/C均饱和；0.6B已有一臂96组中F变化0、C变化2。预先固定新0.6B初始化的训练步数为128，再做相同训练面板的零更新信号诊断，研究奖励分离适用的学习阶段。只使用v5训练数据，不按开发/测试成绩选择初始化或抽困难样本，不改三个创新点。

新建128步SFT，不称作历史训练的早期checkpoint。基座/tokenizer使用与完整对照相同SHA，数据为原12000行v5 train，seed42，继承run_e1.train_lora原函数：LoRA r16/alpha32/dropout.05、q/k/v/o投影、lr2e-4、AdamW原默认、accumulation4、bf16、最大1280。只执行第一epoch前128次optimizer更新（512例）；单epoch参数与原三epoch第一epoch算法完全一致。全12000条先检查长度，任何超长导致失败，禁止静默drop；Python Random42首轮次序前512条ID+LF SHA固定。与96条probe精确输入重合数量记录，这不是独立测试集。

使用PyTorch公开optimizer post-step hook只统计真实更新，不改梯度或优化器。完成必须实际计数128、训练参数有限且LoRA B非零，记录逐步耗时和原训练loss日志；保存新adapter及其SHA。模型文件不得写回原资产。训练阶段总时限1200秒含读取、全量长度检查、tokenize与保存；超时或任何数值断言失败保留partial并不进入probe。预计SFT约3–10分钟；这是运行估计，不放宽冻结时限。

之后自动使用该唯一checkpoint进行96×4零更新probe：与v4同面板原始字节，seed42、T1/top_p1/top_k0、384新token、2048总长、bf16/SDPA。复用原F和C、优势计算和重放审计。新probe唯一变化为初始化来源检查、源码和协议归档路径；不改奖励/采样/判别。先核真实采样scores等于raw logits，结束核policy未变。adapter/model metadata SHA由SFT结束后确定，填入probe运行配置并在任何probe采样前冻结；这只是确定生成资产的哈希，不根据结果选checkpoint。

预注册工程门槛保持F变化请求≥8、C变化≥8、合并/分离优势非共线请求≥4（原标量拟合残差容差1e-6+1e-4×max|A_separate|）。达到只支持下一次同预算GRPO实验，不证明效果；未达保留诊断，不调整阈值追阳性。probe最多5400秒。全部仅训练信号诊断，不用高奖励替代泛化、效果或创新性结论。

服务器用共同环境与现有run_v6_relay.GpuLock，等待v4结束释放锁后接续；等待最多5小时，锁内SFT与probe分阶段限时。设置HF_HUB_OFFLINE和TRANSFORMERS_OFFLINE避免本地权重保存时无意义网络重试；不改变训练算法或权重。每阶段失败记录明确，进程退出释放锁。准备时冻结所有源码、配置、面板、模型/数据SHA，CPU验证数据顺序、配置和probe算法继承；新SFT本身是有界实验而非用最终结果假充预检。
