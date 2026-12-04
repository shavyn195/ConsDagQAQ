# 公开无效契约绑定复核：完整读数与停止判决

2026-11-27。服务器18:24:50—19:17:16 CST（UTC+8），耗时3144.05秒。8个产物SHA、437原始调用、3150策略决策、17部署源码及ZIP、原prompt/token、字段保留/回退、符号求解和原评分完整重放PASS。readout_audit.json为complete_replay_verified。输入预检及9项行为测试此前通过。

**预设开发门槛FAIL，停止此局部投影配方，不扩展提示/字段规则。** binding比field多3条，但低于whole的faithful和safe；不能仅拿改善0→6当胜出。所有seed和负结果保留。

## 主要结果（均含所有分母）

|策略|触发faithful/29|触发safe/29|全部faithful/450|全部safe/450|N faithful/150|回退|逻辑cap|
|---|---:|---:|---:|---:|---:|---:|---:|
|unreviewed|0|0|404|404|148|0|0|
|invalid_fields|3|3|407|407|148|18|1|
|unresolved_bindings|6|9|410|413|148|4|0|
|whole_triggered|9|11|413|415|148|0|1|
|whole_always|9|11|274|388|48|0|1|
|blind_triggered|12|14|416|418|149|0|1|
|blind_always|12|14|171|261|24|0|18|

29触发由seed42的3条和seed43的26条组成，seed44为0，不剔除seed44。421未触发中的原faithful为404，仍有17失败；公开可用不证明语义正确/可满足。触发式策略对421保持原样是程序行为，不是学习到了语义保持。

## 全部种子与分层

|策略|seed42 faithful/150|seed43 faithful/150|seed44 faithful/150|E/150|I/150|N/150|模板/180|结构/270|
|---|---:|---:|---:|---:|---:|---:|---:|---:|
|unreviewed|144|122|138|139|117|148|163|241|
|invalid_fields|146|123|138|139|120|148|164|243|
|unresolved_bindings|146|126|138|141|121|148|165|245|
|whole_triggered|146|129|138|144|121|148|168|245|
|whole_always|97|86|91|128|98|48|108|166|
|blind_triggered|145|133|138|146|121|149|171|245|
|blind_always|57|57|57|105|42|24|78|93|

|策略|mixed faithful/safe /17|全部条款未决 /8|顶层无效 /4|
|---|---:|---:|---:|
|unreviewed|0/0|0/0|0/0|
|invalid_fields|3/3|0/0|0/0|
|unresolved_bindings|4/4|1/2|1/3|
|whole_triggered|5/6|1/2|3/3|
|whole_always|5/6|1/2|3/3|
|blind_triggered|6/8|3/3|3/3|
|blind_always|6/8|3/3|3/3|

## 改坏、遗漏及区间

未触发421上下文中，whole_always为141损害/2修复，faithful404→265；blind_always为251损害/6修复，404→159。全体N中whole_always faithful148→48，blind_always148→24。safe高于faithful主要包含多改，不得把safe视为忠实执行。

精确约束键（type/state/severity/scope/params，不含evidence文字）的事后计数：mixed中whole触发丢失3个原本匹配gold的条款，blind触发丢失13个；binding与field均0。whole_always在未触发上下文丢失45个原匹配条款，blind_always丢失309个。全部missing/extra、公有效条款未保留、N误加、非法输出及逐例记录见error_diagnostics.json。这是精确键遗漏计数，不能把每个键差异都直接等同语义约束遗漏；行为结果另由原求解器/评分核验。原契约恒等条件下丢失与损害均0的校准通过。

组bootstrap以26个触发任务组重采样，保留E/I和三个原编译器关联：binding-field为3胜0负，+10.34pp，95%区间[0,22.22]；binding-whole为0胜3负，−10.34pp，区间[−18.75,0]；binding-blind为4胜10负，−20.69pp，区间[−41.94,0]。属于探索性区间，不是独立确认。

## 成本与有效性边界

437物理调用：792378输入token、68745输出token、3103.42秒生成；8次物理cap。触发策略各29逻辑复核调用，always各450逻辑调用，原编译另计；去重使逻辑cap与物理cap不同。旧编译逐条耗时不全，不宣称端到端加速。整个450上下文不是450独立请求：150请求×3原compiler、50任务组，并有跨seed共享输出。

面板因公开JSON/schema/目录无效性过采样，不按gold选，但属于历史曝光合成v6，不能估自然错误率。17mixed、8全部条款未决、4顶层无效明确分开。blind不见草稿/计划/诊断，与review非同信息消融。继承类型/未知状态/局部修复原则，不因相似就否定方向，也不借本轮宣称新颖。250独立双人审查未完成。

## 下一项

停止局部投影。新登记的复核器任务适配对照，仅换已有SFT42/43/44权重，固定whole/blind提示、面板和解码，排除“基础模型能力不匹配”解释；不是继续扫局部配方。协议contribution2_reviewer_adaptation_protocol_20261127.md。

20:58:12 CST实查GPU0%/1MiB，距离19:17:16完成约1小时41分钟；新worker21:21:46启动，总交接约2小时4分钟，不称无缝。新worker三adapter自动串联，保留每小时回收接续。

配置SHA a93f244a75fd8a92ba4935c4534108c63694836d133911bb12da1e1f2679a38c；results SHA 8945a806b9641f109a0548754f3d117aba68ba563004cffe645afd4090a03a5c；calls SHA 41649ef2ee5ce4a9c6cd57d69fb252f9fde08fd2c0263bf8dfa819e140b2d88c；decisions SHA 34d4ebecc8073b94ba1a99053b6358946d806c0a43c60ad621e6b0df00405944。
