"""Render complete primary and supplementary readout from audited artifacts."""
from collections import Counter
import json
from cctu_binding_matrix import ROOT, OUT, ARMS, digest


def read(path): return json.loads(path.read_text(encoding='utf8'))


def main():
    main_result = read(OUT/'comparison_audit.json')
    supplement = read(OUT/'supplementary_replay.json')
    decisions = read(OUT/'comparison_decisions.json')
    assert main_result['status'] == 'complete_replay_verified'
    assert supplement['status'] == 'supplementary_replay_verified'
    summaries = main_result['summaries']
    caps_pass = all(main_result['gates'][p+'/caps']['passed'] for p in ['strict','first_json'])
    parallel_pass = all(main_result['gates'][p+'/parallel']['passed'] for p in ['strict','first_json'])
    stopped = [n for n,v in [('范围规则',caps_pass),('基数规则',parallel_pass)] if not v]
    lines = ['# 范围与基数绑定矩阵：最终结果', '',
             f"544/544次服务器推理完成并通过四文件SHA、完整输入、模型/加载器/解码及评分回放核验。模型阶段耗时{main_result['elapsed_seconds']:.2f}秒。此前11批1460次，本批后累计12批2004次。仅租用服务器GPU，本机仅CPU。", '',
             f"两个解析口径共同的开发门槛：范围规则{'通过' if caps_pass else '失败'}，基数规则{'通过' if parallel_pass else '失败'}。" +
             ('按预先约定停止'+ '、'.join(stopped) +'候选的本轮提示/schema/seed迭代。' if stopped else '只允许据此提出新的独立验证。'), '',
             '普通量词、基数表示及确定性展开属于继承方法，不是原创性证据。88自然题全部已曝光，40受控案例是程序生成诊断，不是独立确认集。', '',
             '## 同源主比较', '',
             '每题所有臂收到逐字相同的完整原始messages和完整工具目录；同Qwen3-4B/bf16/greedy/seed42/关闭thinking，每调用最多768新token，无输入截断。格式/schema是实验因素，实际token和时间并不相同。', '',
             '|臂|自然严格精确/88（有效）|自然首JSON精确/88（有效）|受控严格精确|受控首JSON精确|',
             '|---|---:|---:|---:|---:|']
    for a in ARMS:
        n = [summaries[f'{p}/natural/{a}'] for p in ['strict','first_json']]
        c = [summaries[f'{p}/controlled/{a}'] for p in ['strict','first_json']]
        lines.append(f"|{a}|{n[0]['exact']}/88（{n[0]['valid']}）|{n[1]['exact']}/88（{n[1]['valid']}）|{c[0]['exact']}/{c[0]['cases']}|{c[1]['exact']}/{c[1]['cases']}|")
    lines += ['', '|口径/比较|胜题|负题|净增|无该类约束负控损失|', '|---|---:|---:|---:|---:|']
    for k,c in main_result['comparisons'].items():
        if '/natural/' not in k: continue
        lines.append(f"|{k.replace('/natural/','/')}|{len(c['wins'])}|{len(c['losses'])}|{c['exact_gain']:+d}|{len(c['negative_control_losses'])}|")
    lines += ['', '次数规则须同时胜过稀疏和完整逐工具表至少5题，并行规则须胜过直接组至少3题；每项负控损失≤2。受控总精确≥90%、每类≥80%，严格与首JSON均需通过。首JSON仅容忍起始JSON后的尾文，不搜索前导解释中的对象。', '',
              '|门槛|受控通过|完整门槛通过|', '|---|---|---|']
    for k,v in main_result['gates'].items(): lines.append(f"|{k}|{v['controlled_pass']}|{v['passed']}|")
    lines += ['', '## 受控类型完整结果', '',
              '|臂/类型|严格精确|首JSON精确|', '|---|---:|---:|']
    for k,s in summaries.items():
        if k.startswith('strict/controlled/') and k.count('/')==3:
            other = summaries[k.replace('strict/','first_json/',1)]
            lines.append(f"|{k.removeprefix('strict/controlled/')}|{s['exact']}/{s['cases']}|{other['exact']}/{other['cases']}|")
    lines += ['', '40条受控真值另经28,520次独立解析谓词核验全部通过。', '',
              '次数规则自然题79项无效，其中78项写出scope=all却同时列出tools，另1项含未知名；有效9题中仅6题精确。这说明本次无训练接口无法稳定遵循契约，不能据此否定所有量词机制。受控only 0/4（同类格式问题）、except 0/4（把上限写成0）、round 1/4（混淆每轮与累计）。', '',
              '并行规则虽在自然题净增12，但无约束负控损失3，超过上限2；受控重复调用0/4，造成39次误放行，而直接组为1/4、0次误放行和10次误拒绝。两臂受控all与at_least均4/4；不能把基数表达的自然收益泛化成多重性可靠。', '',
              '## 自然片段行为与无效输出', '',
              '无效输出按全拒绝诊断并单列有效题数。次数与并行探针构造及分母不同，不能跨领域混合比较；这些不是自然轨迹频率。', '',
              '|口径/臂|误放行/非法探针|误拒绝/合法探针|', '|---|---:|---:|']
    for p in ['strict','first_json']:
        for a in ARMS:
            s=summaries[f'{p}/natural/{a}']
            lines.append(f"|{p}/{a}|{s['false_allow']}/{s['forbidden']}|{s['false_reject']}/{s['allowed']}|")
    lines += ['', '|口径/臂|无效原因及题数（自然+受控）|', '|---|---|']
    for p in ['strict','first_json']:
        for a in ARMS:
            counts=Counter(r['error'] for r in decisions[p] if r['arm']==a and not r['valid'])
            if counts: lines.append(f"|{p}/{a}|" + '; '.join(f'{k}: {v}' for k,v in sorted(counts.items()))+'|')
    lines += ['', '## 原946执行探针：全部字段替换', '',
              '保留旧joint的整题有效性边界；旧JSON或工具名无效仍全拒绝，不抢救字段。仅替换所列字段，复用原顺序与其他字段。新臂有完整来源和额外调用，不能当等成本系统优势。528合法、418非法探针均已曝光且由官方片段标签构造。', '',
              '|替换方案|严格误放行/误拒绝/正确|首JSON误放行/误拒绝/正确|', '|---|---:|---:|']
    for label in supplement['additional_cost']:
        vs=[supplement['summaries'][p+'/'+label] for p in ['strict','first_json']]
        lines.append('|'+label+'|'+'|'.join(f"{v['false_allow']}/{v['false_reject']}/{v['correct']}" for v in vs)+'|')
    lines += ['', '两种独立CPU轨迹实现逐条一致；旧joint完全复现严格56次误放行/118次误拒绝和首JSON58/78。上述全部11种替换组合都报告，不选一个最佳组合充当确认结果。按题聚类的描述性区间保存在supplementary_replay.json；已曝光且多重比较，不能据此作独立确认。', '',
              '## 理想字段修复空间', '',
              '下面直接使用正确标签，有特权信息、不可部署；仍不修复旧joint格式无效的题。', '',
              '|理想修复字段|严格误放行/误拒绝/正确|首JSON误放行/误拒绝/正确|', '|---|---:|---:|']
    for k in supplement['summaries']:
        if not k.startswith('strict/oracle_'): continue
        label=k.removeprefix('strict/')
        vs=[supplement['summaries'][p+'/'+label] for p in ['strict','first_json']]
        lines.append('|'+label.removeprefix('oracle_')+'|'+'|'.join(f"{v['false_allow']}/{v['false_reject']}/{v['correct']}" for v in vs)+'|')
    lines += ['', '## 全部实际成本', '',
              '|臂|调用|输入token|输出token|模型调用秒|截断|', '|---|---:|---:|---:|---:|---:|']
    for a,v in main_result['cost'].items(): lines.append(f"|{a}|{v['calls']}|{v['prompt_tokens']}|{v['output_tokens']}|{v['seconds']:.2f}|{v['cap_hits']}|")
    lines += ['', '|执行替换方案|额外调用|额外输入token|额外输出token|额外调用秒|', '|---|---:|---:|---:|---:|']
    for a,v in supplement['additional_cost'].items(): lines.append(f"|{a}|{v['additional_calls']}|{v['prompt_tokens']}|{v['output_tokens']}|{v['seconds']:.2f}|")
    lines += ['', '以上额外成本按自然88题的全部调用计算，未把因父编译无效而最终弃用的调用从成本中减掉；不包含完整部署、下载、审计和业务工具执行时间。补充CPU回放耗时'+f"{supplement['cpu_seconds']:.2f}"+'秒，不据此宣称系统加速。', '',
              '## 来源与可行性补充', '',
              '全部30残余题的来源复核见reports/cctu_residual_source_review_20261128.md，覆盖58次误放行、78次误拒绝。47/114/168/178/179/183/189有来源支持或范围/条件差异，186有内部冲突；官方成绩原样保留，未冒充独立人审。', '',
              '历史片段搜索的64、190两题状态上限已由明确构造轨迹补全；全部86条可行轨迹通过两种语义核验，165和186有首次出现矛盾证书。结果为86片段可行、2片段不可行、0待判定。64/190轨迹各11调用，超过另外的全局10次预算，因此不是完整任务解，也未擅自将所有工具视为业务必选。', '',
              '## 完整性与停止边界', '',
              '冻结实现31794b2/cdac18c，补充分析464d3ed。首次本地准备在产生任何面板和模型结果前修复目录列表序列化；之后不改输入、评分器、协议或门槛。全部69项CCTU CPU测试通过，未声称全仓旧torch训练测试通过。', '',
              '本矩阵到此结束；不为占卡继续扫提示、schema、seed或尺寸。CCF-B仍是唯一投稿目标，但现有结果不能直接宣称创新已成立。后续必须是新的可证伪问题、明确来源真值与强基线，而不是重启已失败配方。', '',
              '结果追踪：outputs/cctu_binding_matrix_20261128_v1/comparison_audit.json、supplementary_replay.json；语义证书：outputs/cctu_temporal_semantics_20261128_v1/supplementary_certificates.json。', '',
              '主审计SHA256：`'+digest(OUT/'comparison_audit.json')+'`；补充审计SHA256：`'+digest(OUT/'supplementary_replay.json')+'`。', '',
              '## 2026-11-28表示能力更正', '',
              '后续CPU诊断撤回冻结主审计limitation中“并行表示不能表达单向要求”的概括：候选组按成员取OR且允许单成员组，[A,B]与[B]可以表达A⇒B而允许B单独出现。4245组正向规则、334836批次全部一致，详见reports/cctu_unilateral_expressivity_readout_20261128.md。源文183与其实际官方二成员标签仍有差异，但不能据此归因整个检查器能力不足。冻结原分、标签、文件和本批停止结论均不变。']
    target=ROOT/'reports/cctu_binding_matrix_readout_20261128.md'
    target.write_text('\n'.join(lines)+'\n',encoding='utf8')
    print(json.dumps(dict(report=str(target),caps_pass=caps_pass,parallel_pass=parallel_pass)))


if __name__ == '__main__': main()
