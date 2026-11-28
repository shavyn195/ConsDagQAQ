# 范围与基数绑定矩阵：最终结果

544/544次服务器推理完成并通过四文件SHA、完整输入、模型/加载器/解码及评分回放核验。模型阶段耗时1240.60秒。此前11批1460次，本批后累计12批2004次。仅租用服务器GPU，本机仅CPU。

两个解析口径共同的开发门槛：范围规则失败，基数规则失败。按预先约定停止范围规则、基数规则候选的本轮提示/schema/seed迭代。

普通量词、基数表示及确定性展开属于继承方法，不是原创性证据。88自然题全部已曝光，40受控案例是程序生成诊断，不是独立确认集。

## 同源主比较

每题所有臂收到逐字相同的完整原始messages和完整工具目录；同Qwen3-4B/bf16/greedy/seed42/关闭thinking，每调用最多768新token，无输入截断。格式/schema是实验因素，实际token和时间并不相同。

|臂|自然严格精确/88（有效）|自然首JSON精确/88（有效）|受控严格精确|受控首JSON精确|
|---|---:|---:|---:|---:|
|caps_sparse|27/88（85）|27/88（85）|8/24|8/24|
|caps_dense|15/88（67）|15/88（71）|14/24|14/24|
|caps_rules|6/88（9）|6/88（9）|11/24|11/24|
|parallel_flat|23/88（84）|23/88（84）|12/16|12/16|
|parallel_rules|35/88（76）|35/88（76）|12/16|12/16|

|口径/比较|胜题|负题|净增|无该类约束负控损失|
|---|---:|---:|---:|---:|
|strict/caps_dense_vs_caps_sparse|6|18|-12|0|
|strict/caps_rules_vs_caps_sparse|6|27|-21|0|
|strict/caps_rules_vs_caps_dense|6|15|-9|1|
|strict/parallel_rules_vs_parallel_flat|23|11|+12|3|
|first_json/caps_dense_vs_caps_sparse|6|18|-12|0|
|first_json/caps_rules_vs_caps_sparse|6|27|-21|0|
|first_json/caps_rules_vs_caps_dense|6|15|-9|1|
|first_json/parallel_rules_vs_parallel_flat|23|11|+12|3|

次数规则须同时胜过稀疏和完整逐工具表至少5题，并行规则须胜过直接组至少3题；每项负控损失≤2。受控总精确≥90%、每类≥80%，严格与首JSON均需通过。首JSON仅容忍起始JSON后的尾文，不搜索前导解释中的对象。

|门槛|受控通过|完整门槛通过|
|---|---|---|
|strict/caps|False|False|
|strict/parallel|False|False|
|first_json/caps|False|False|
|first_json/parallel|False|False|

## 受控类型完整结果

|臂/类型|严格精确|首JSON精确|
|---|---:|---:|
|caps_sparse/all|4/4|4/4|
|caps_sparse/except|0/4|0/4|
|caps_sparse/global|3/4|3/4|
|caps_sparse/none|0/4|0/4|
|caps_sparse/only|1/4|1/4|
|caps_sparse/round|0/4|0/4|
|caps_dense/all|4/4|4/4|
|caps_dense/except|0/4|0/4|
|caps_dense/global|4/4|4/4|
|caps_dense/none|4/4|4/4|
|caps_dense/only|2/4|2/4|
|caps_dense/round|0/4|0/4|
|caps_rules/all|4/4|4/4|
|caps_rules/except|0/4|0/4|
|caps_rules/global|2/4|2/4|
|caps_rules/none|4/4|4/4|
|caps_rules/only|0/4|0/4|
|caps_rules/round|1/4|1/4|
|parallel_flat/all|4/4|4/4|
|parallel_flat/at_least|4/4|4/4|
|parallel_flat/permitted|3/4|3/4|
|parallel_flat/repeated|1/4|1/4|
|parallel_rules/all|4/4|4/4|
|parallel_rules/at_least|4/4|4/4|
|parallel_rules/permitted|4/4|4/4|
|parallel_rules/repeated|0/4|0/4|

40条受控真值另经28,520次独立解析谓词核验全部通过。

次数规则自然题79项无效，其中78项写出scope=all却同时列出tools，另1项含未知名；有效9题中仅6题精确。这说明本次无训练接口无法稳定遵循契约，不能据此否定所有量词机制。受控only 0/4（同类格式问题）、except 0/4（把上限写成0）、round 1/4（混淆每轮与累计）。

并行规则虽在自然题净增12，但无约束负控损失3，超过上限2；受控重复调用0/4，造成39次误放行，而直接组为1/4、0次误放行和10次误拒绝。两臂受控all与at_least均4/4；不能把基数表达的自然收益泛化成多重性可靠。

## 自然片段行为与无效输出

无效输出按全拒绝诊断并单列有效题数。次数与并行探针构造及分母不同，不能跨领域混合比较；这些不是自然轨迹频率。

|口径/臂|误放行/非法探针|误拒绝/合法探针|
|---|---:|---:|
|strict/caps_sparse|102/283|420/2417|
|strict/caps_dense|44/283|1458/2417|
|strict/caps_rules|25/283|2178/2417|
|strict/parallel_flat|1090/43493|141626/207980|
|strict/parallel_rules|2963/43493|112624/207980|
|first_json/caps_sparse|102/283|420/2417|
|first_json/caps_dense|70/283|1426/2417|
|first_json/caps_rules|25/283|2178/2417|
|first_json/parallel_flat|1090/43493|141626/207980|
|first_json/parallel_rules|2963/43493|112624/207980|

|口径/臂|无效原因及题数（自然+受控）|
|---|---|
|strict/caps_sparse|expected max_calls: 17; unknown tool: 1|
|strict/caps_dense|Extra data: line 1 column 415 (char 414): 1; Extra data: line 1 column 420 (char 419): 1; Extra data: line 1 column 442 (char 441): 1; Extra data: line 1 column 471 (char 470): 1; duplicate JSON key: 2; expected max_calls: 6; missing dense member: 14; unknown tool: 1|
|strict/caps_rules|all must not list members: 82; unknown name: 1|
|strict/parallel_flat|unknown name: 4|
|strict/parallel_rules|generation cap hit: 1; invalid integer: 1; minimum too large: 7; unknown name: 3|
|first_json/caps_sparse|expected max_calls: 17; unknown tool: 1|
|first_json/caps_dense|duplicate JSON key: 2; expected max_calls: 6; missing dense member: 14; unknown tool: 1|
|first_json/caps_rules|all must not list members: 82; unknown name: 1|
|first_json/parallel_flat|unknown name: 4|
|first_json/parallel_rules|generation cap hit: 1; invalid integer: 1; minimum too large: 7; unknown name: 3|

## 原946执行探针：全部字段替换

保留旧joint的整题有效性边界；旧JSON或工具名无效仍全拒绝，不抢救字段。仅替换所列字段，复用原顺序与其他字段。新臂有完整来源和额外调用，不能当等成本系统优势。528合法、418非法探针均已曝光且由官方片段标签构造。

|替换方案|严格误放行/误拒绝/正确|首JSON误放行/误拒绝/正确|
|---|---:|---:|
|old_joint|56/118/772|58/78/810|
|caps_sparse|48/158/740|52/120/774|
|caps_dense|18/273/655|20/241/685|
|caps_rules|14/480/452|14/480/452|
|parallel_flat|22/271/653|22/244/680|
|parallel_rules|36/250/660|38/226/682|
|caps_sparse+parallel_flat|29/290/627|29/265/652|
|caps_sparse+parallel_rules|39/267/640|41/245/660|
|caps_dense+parallel_flat|10/365/571|10/343/593|
|caps_dense+parallel_rules|15/351/580|17/329/600|
|caps_rules+parallel_flat|6/501/439|6/501/439|
|caps_rules+parallel_rules|8/500/438|8/500/438|

两种独立CPU轨迹实现逐条一致；旧joint完全复现严格56次误放行/118次误拒绝和首JSON58/78。上述全部11种替换组合都报告，不选一个最佳组合充当确认结果。按题聚类的描述性区间保存在supplementary_replay.json；已曝光且多重比较，不能据此作独立确认。

## 理想字段修复空间

下面直接使用正确标签，有特权信息、不可部署；仍不修复旧joint格式无效的题。

|理想修复字段|严格误放行/误拒绝/正确|首JSON误放行/误拒绝/正确|
|---|---:|---:|
|edges|50/109/787|52/69/825|
|parallel_groups|46/104/796|46/64/836|
|max_calls|23/116/807|25/74/847|
|edges+parallel_groups|36/92/818|36/52/858|
|edges+max_calls|17/107/822|19/65/862|
|parallel_groups+max_calls|10/102/834|10/60/876|
|edges+parallel_groups+max_calls|0/90/856|0/48/898|

## 全部实际成本

|臂|调用|输入token|输出token|模型调用秒|截断|
|---|---:|---:|---:|---:|---:|
|caps_sparse|112|475199|4071|167.86|0|
|caps_dense|112|475535|9228|312.63|0|
|caps_rules|112|481359|6096|226.32|0|
|parallel_flat|104|479451|4526|181.68|0|
|parallel_rules|104|484339|10139|341.95|1|

|执行替换方案|额外调用|额外输入token|额外输出token|额外调用秒|
|---|---:|---:|---:|---:|
|old_joint|0|0|0|0.00|
|caps_sparse|88|469867|3205|143.47|
|caps_dense|88|470131|8048|279.54|
|caps_rules|88|474707|5477|208.67|
|parallel_flat|88|474883|3599|155.38|
|parallel_rules|88|479019|9456|322.39|
|caps_sparse+parallel_flat|176|944750|6804|298.85|
|caps_sparse+parallel_rules|176|948886|12661|465.85|
|caps_dense+parallel_flat|176|945014|11647|434.92|
|caps_dense+parallel_rules|176|949150|17504|601.92|
|caps_rules+parallel_flat|176|949590|9076|364.05|
|caps_rules+parallel_rules|176|953726|14933|531.06|

以上额外成本按自然88题的全部调用计算，未把因父编译无效而最终弃用的调用从成本中减掉；不包含完整部署、下载、审计和业务工具执行时间。补充CPU回放耗时5.85秒，不据此宣称系统加速。

## 来源与可行性补充

全部30残余题的来源复核见reports/cctu_residual_source_review_20261128.md，覆盖58次误放行、78次误拒绝。47/114/168/178/179/183/189有来源支持或范围/条件差异，186有内部冲突；官方成绩原样保留，未冒充独立人审。

历史片段搜索的64、190两题状态上限已由明确构造轨迹补全；全部86条可行轨迹通过两种语义核验，165和186有首次出现矛盾证书。结果为86片段可行、2片段不可行、0待判定。64/190轨迹各11调用，超过另外的全局10次预算，因此不是完整任务解，也未擅自将所有工具视为业务必选。

## 完整性与停止边界

冻结实现31794b2/cdac18c，补充分析464d3ed。首次本地准备在产生任何面板和模型结果前修复目录列表序列化；之后不改输入、评分器、协议或门槛。全部69项CCTU CPU测试通过，未声称全仓旧torch训练测试通过。

本矩阵到此结束；不为占卡继续扫提示、schema、seed或尺寸。CCF-B仍是唯一投稿目标，但现有结果不能直接宣称创新已成立。后续必须是新的可证伪问题、明确来源真值与强基线，而不是重启已失败配方。

结果追踪：outputs/cctu_binding_matrix_20261128_v1/comparison_audit.json、supplementary_replay.json；语义证书：outputs/cctu_temporal_semantics_20261128_v1/supplementary_certificates.json。

主审计SHA256：`0214d665207d7159adf60b2635632a0ae7c5e9d01876ce9329779d073658dd63`；补充审计SHA256：`7c2950fe565125d89062a8496c645ab26e25021c2175628047db9cff70427b96`。

## 2026-11-28表示能力更正

后续CPU诊断撤回冻结主审计limitation中“并行表示不能表达单向要求”的概括：候选组按成员取OR且允许单成员组，[A,B]与[B]可以表达A⇒B而允许B单独出现。4245组正向规则、334836批次全部一致，详见reports/cctu_unilateral_expressivity_readout_20261128.md。源文183与其实际官方二成员标签仍有差异，但不能据此归因整个检查器能力不足。冻结原分、标签、文件和本批停止结论均不变。
