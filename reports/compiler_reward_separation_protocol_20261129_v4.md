# ②解析器 GRPO：服务器同协议完整 v4

2026-11-29。研究对象仍为功能/约束奖励分离能否改善小模型约束解析，继承已有三项贡献，不改变研究方向。

本机 v3 与服务器已对齐 Python 3.10.19、PyTorch 2.5.1/CUDA12.4 和主要依赖，真实模型采样与更新检查通过。本机 v3 于2026-11-29 16:40:15 CST自行触发原定1800秒评估预算断言退出，未由代理终止进程。完成77/216条SFT基线、正式训练更新0次；生成耗时1801.16秒，相同77条旧记录为461.86秒，慢3.8998倍，77条输出原文逐条相同。全部部分记录及local_budget_stop.json、local_budget_comparison.json保留。该运行未完成属于本机执行预算不足，不据此宣称方法失败，也不事后放宽冻结预算。

v4 改在服务器统一环境下从头执行全部 SFT 基线与四臂；不复用本机半截基线。模型仍为同源 Qwen3-0.6B v5 seed42 三轮 SFT，adapter 与 metrics SHA 在配置固定。对相同原始 v5 数据，按原种子重新计算选择，逐条等于上传的 v3 面板后复制其原始字节，避免 Windows/Linux 换行改变 SHA；四个面板 SHA 必须与 v3 注册完全一致，不选择新样本。基座及 tokenizer 实体另登记哈希，与本机 v3 的同名文件对照由部署审计确认。GPU/OS差异单列，不承诺随机轨迹跨硬件位级一致。

训练源直接复用冻结的 compiler_reward_train_v3.py。最终 generate 显式 temperature=1、top_p=1、top_k=0、use_model_defaults=False；每臂保存并审计有效配置。policy/reference 均从相同 SFT 精确载入，真实 GPU smoke 要求初始相等、更新后仅 policy 改变。

F=输出结构合法、预测约束可解释且固定符号规划器完成任务，不读 gold；C=预测与 gold 的 type+params 多重集 F1，合法空对空为1，非法为0，C不按F门控。四臂为 z((F+C)/2) 与 (z(F)+z(C))/2，分别有/无 batch whitening。继承 GRPO/GDPO，不宣称基础公式原创。

所有科学参数及预算不变：seed42；32任务 E/I/N 共96训练请求；dev/模板/工具各24任务72行，合计216贪心评估；G4、每批8请求、每批2更新、24更新/384rollout；lr1e-5、beta.04、clip.2、weight_decay.01、dropout0；max_new_tokens384、max_seq_len2048，无输入截断。SFT+四臂共1080评估。每臂训练3600秒、评估1800秒、run总活动18000秒。外层沿用服务器 run_v6_relay.GpuLock 核设备和空闲，锁跨 prepare/smoke/run，并由真实继承文件描述符及外层日志留证；runner 不创建第二套锁。

原扩种子门槛不变：两个whitening设置核心F1差均非负，至少一个达到+.02且功能损失≤2/216、N误报增加≤1/72、每切分下降≤.02；任务组 bootstrap10000，seed20261129。固定最终24更新，不择 checkpoint。已曝光划分仅作探索。只有完整1080输出和四臂384rollout逐条奖励、优势重算，冻结来源、原面板哈希及有效采样审计均通过后才能作为完整结果发布。runner 成功后自动执行两项审计；任一失败保留产物并记 failed，不混入 v1/v2/v3 的部分结果。
