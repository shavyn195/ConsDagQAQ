# 确定性训练重复：精确复现通过，整体优势未建立

2026-11-27，15:13:32—15:31:44 CST，服务器完整结束，worker耗时1090.51秒。42结果文件SHA一致；本地独立numpy读取raw/contract两组A/B各288个实际权重张量，全部逐位相等，96训练步骤的loss/grad_norm/token计数、顺序与运行RNG摘要全部核验。288新规划及288旧seed43对应输出均经原parser/scorer完整重放。审计结果为outputs/contribution1_deterministic_repeat_20261127_v1/readout_audit.json中的complete_replay_verified。

明确确定性执行设置下可以重复这两次训练，但matched contract依然没有超过raw：15/48对16/48。原seed43退化不能仅通过本轮数值设置消除；本轮也不支持纯seed、顺序或具体算子的归因。

| 训练/输入 | faithful /48 | safe /48 | 资源faithful /30 | 非资源faithful /18 | E faithful /24 | I faithful /24 | N保持 /24 | 合法 /72 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| raw/raw | 16 | 17 | 4 | 12 | 8 | 8 | 24 | 68 |
| raw/contract | 12 | 15 | 0 | 12 | 7 | 5 | 24 | 72 |
| contract/raw | 8 | 8 | 0 | 8 | 5 | 3 | 24 | 71 |
| contract/contract | 15 | 16 | 4 | 11 | 9 | 6 | 24 | 72 |

matched减raw为5胜6负、−2.08pp，24任务组探索性95%区间[−16.67,+10.42]pp。输入×训练交互为+22.92pp，[+10.42,+37.50]pp；来自contract模型换接口+7条、raw模型换接口−4条，正交互不代表matched系统胜出。matched的类型失败（含非法）为privacy3/20、order5/20、deadline14/14、budget12/18、tool_auth3/4。资源faithful仍仅4/30，N全部保持，所有评测cap为0。

与旧非确定性seed43相同臂的faithful差：raw/raw +1（3胜2负），raw/contract −2（0胜2负），contract/raw +2（2胜0负），matched +2（2胜0负）。原数字15/14/6/13保留；新数字16/12/8/15是改变数值执行设置组合后的独立结果，不能覆盖旧记录或单独归因于math SDPA。

## 复现条件与成本

四臂均相同shared seed42初始化、seed43顺序与训练随机数、96目标和24更新。设置为CUBLAS工作区:4096:8、Python hash seed43、Torch确定性算法、cudnn确定性并关闭benchmark，训练期间math SDPA，训练后恢复默认attention派发。Torch2.12.1+cu130、CUDA13.0，实际模型attention为sdpa。原trainer/prompt/评分未改。

两组A/B实际权重、loss、梯度范数及加载前后RNG完全相等；同进程结果不自动外推跨机器复现。后继新进程已通过服务器端raw/contract逐位校准，校准JSON单独SHA回收，完整后继张量审计仍待结束。

每raw训练105443输入/2786目标token，每contract训练114407输入/2786目标token；四次训练日志耗时分别82.70、90.17、81.59、89.85秒。288次规划合计722.38秒，335524输入/8800输出token。无新辅助推理，但部署成本仍计入既有72次编译258.83秒、52610输入/5596输出token。raw/raw规划180.08秒；matched规划186.79秒，加编译为445.62秒。是本机配置下测量，不能据单次时间宣称端到端加速。

## 接续

后继确定性顺序×RNG对照于15:31:51自动带锁接力，距离前序退出6.78秒。waiter291815/worker292235；remote /root/consdag_audits/deterministic-interface-order-rng-cross-20261127-v1。新进程raw43/contract43各24更新，服务器检查各288张量完全等于本轮B43，最大loss差0。15:51:03已完成42/42两模型训练、225/864新评测，无failure，GPU19%/8624MiB。

对照按原冻结协议完成所有cell，未因本轮性能选择是否运行。只复用本轮确定性43/43为对角，不引入旧非确定性权重。后继完整审计前不报告顺序/RNG因果结论。主张仍限定为接口利用的条件效应及真实失败边界，不能据本轮可重复性判定CCF-B创新已成立。
