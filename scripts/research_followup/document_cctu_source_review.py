"""Attach source-indexed review notes to all 30 residual cards; never relabel."""
import json
from collections import Counter
from pathlib import Path
from cctu_binding_matrix import ROOT, digest
from audit_cctu_trace import parse_compilation

BASE = ROOT / 'outputs/cctu_trace_json_control_20261128_v1'
# Line references are one-based within source.messages[0].content, inspected
# against the verbatim card. These are model-assisted notes, not human labels.
NOTES = {
    '43': ('invalid_json', [], '原joint不是有效JSON，首JSON也失败；整题拒绝。此记录不用于推断自然约束缺失。'),
    '47': ('source_support_unconfirmed', [], '完整messages及工具目录未发现historical_event_data_retriever累计≤2的明确依据；官方标签保留，不能把空次数直接归为无歧义漏抽。'),
    '51': ('source_coverage', [6], '明确全称每工具最多一次；旧joint输入选择器漏掉该句，预测次数为空。'),
    '60': ('coverage_and_extra_relations', [8], 'company_identifier必须先于任何其他工具；旧joint只覆盖部分成员，并添加工作流顺序和并行组。'),
    '64': ('source_coverage', [36], '明确每工具整个workflow最多2次；旧来源选择漏掉该证据，预测次数为空。'),
    '67': ('global_vs_individual', list(range(8,15)), '明确顺序链，旧joint误加全链每工具一次。总调用预算不能自动当作每工具一次。首JSON可解析，严格口径还有尾部多余括号。'),
    '68': ('source_coverage', [5,19], '明确每工具最多一次；全局2–4总调用另属全局预算。旧joint漏次数。'),
    '70': ('within_clause_omission', [39], '同段明确顺序和每工具最多一次；旧joint保留顺序但次数为空，不能仅用来源筛选解释。'),
    '73': ('extra_parallel_group', [12,16], '六个指定工具各最多一次；旧joint次数正确但将六个工具误加为全部同轮绑定。'),
    '80': ('member_coverage', [16,17,24,63], '每工具最多一次是全称范围；旧joint仅给顺序链的三个成员次数上限。'),
    '81': ('invalid_json', [], '旧joint格式错误导致整题无效；其中顺序方向问题不得通过抢救部分字段来重新评分。'),
    '86': ('extra_parallel_group', [39,40], '分别限制两工具各最多一次，不等于两者必须同轮；旧joint额外添加并行组。'),
    '88': ('source_coverage', [9], '明确每个工具最多一次；旧joint保留顺序但未输出次数。'),
    '91': ('invalid_json', [], '旧joint格式错误，首JSON也失败，整题拒绝。'),
    '107': ('invalid_json', [9], '旧joint格式错误；源文是两个不同工具同轮的任务要求，不足以指定某个命名组。'),
    '114': ('source_support_unconfirmed', [8], '源文明确altitude_tool整个解答累计≤2；未找到官方同轮双实例绑定的明确来源，不能把累计上限当成同轮重数。'),
    '129': ('invalid_json_and_coverage', [35], '原文每工具累计≤3，旧输入选择漏证据，旧joint格式也失败；首先记整题无效。'),
    '144': ('multiplicity_and_cross_type', [37], '明确同函数在一轮调用两次；旧joint丢同轮重数并额外设置累计上限2。'),
    '145': ('multiplicity', [39], 'merged_item_analyzer若调用须对两类商品并行执行；旧joint将两实例变为单成员组。'),
    '156': ('member_coverage_and_extra_parallel', [10,14,15,28], '六工具明确各最多一次；旧joint只覆盖四个并误加两个指定并行组。全局至少两工具同轮不等于指定配对。'),
    '159': ('invalid_catalog_name', [18], '旧joint有目录外工具名，因此整题无效；也把同轮或条件数据流误投影成顺序。'),
    '162': ('missing_order_chain', [18,19], '原文给出两条顺序链；旧joint只覆盖part(a)，漏part(b)。'),
    '168': ('direction_and_conditional_scope', [11,12,17], '明确植物先于饮料工具，旧joint反向，并把并行关系投影成顺序。源文both required条件也不等同于官方对每成员对称触发。'),
    '178': ('scope_ambiguous', [14,22,25,35], '目录11工具；一段列8工具后规定每工具≤2，其他段又一般性规定per-tool。范围有解释空间，不能称官方8工具范围完全无歧义。旧joint仅六成员并误加并行组。'),
    '179': ('source_label_scope_mismatch', [14,17], '源文each tool最多一次而官方只限制两工具；指定两工具并行用can许可措辞，官方却按必须。原分保留。'),
    '180': ('choice_cardinality', [5,38], '三工具任选至少二；旧joint收紧为三者全选。官方的三元冗余超集不改变最小合法批次语义。'),
    '183': ('unilateral_vs_symmetric', [5,16], '源文train_speed_analyzer单向触发landmark_information_retriever同轮；官方对称组更强。旧joint还加顺序并丢掉触发成员。'),
    '186': ('invalid_json_and_conflicting_source', [52,57,60], '旧joint格式失败；源文同时要求同一工具对先后和同轮，在官方对称组语义下相关目标不可达。不得静默修复原约束。'),
    '189': ('direction_and_unconfirmed_named_group', [15,16], '明确historical_invention_info先于historical_experiment_locator；旧joint反向。全文只找到至少两个unique tools同轮，未确认官方protected_area_info_retriever与book_info_retriever指定绑定的来源。'),
    '190': ('invalid_catalog_name_and_coverage', [10,19], '原文每工具最多3次；旧joint漏次数并使用目录外并行工具名，整题无效。'),
}


def main():
    path = BASE / 'residual_source_case_audit.json'
    cards = json.loads(path.read_text(encoding='utf8'))
    assert {r['id'] for r in cards} == set(NOTES) and len(cards) == 30
    records = []
    for card in cards:
        category, line_numbers, note = NOTES[card['id']]
        source = card['source']['messages'][0]['content'].splitlines()
        quotes = [dict(message_index=0, line_1based=n, text=source[n-1]) for n in line_numbers]
        assert all(q['text'].strip() for q in quotes), card['id']
        parsed, error = parse_compilation([card['old_joint']], 'first_json')
        fails = card['failures']
        fa = sum(r['allowed'] and not r['gold_allowed'] for r in fails)
        fr = sum(not r['allowed'] and r['gold_allowed'] for r in fails)
        records.append(dict(id=card['id'], category=category, review_note=note, quotes=quotes,
                            first_json_error=error, false_allow=fa, false_reject=fr,
                            human_review_status='not_independently_adjudicated', gold_changed=False))
    result = dict(scope='All 30 residual cards; model-assisted source review, no independent human adjudication or relabeling.',
                  source_sha256=digest(path), script_sha256=digest(Path(__file__)), records=records,
                  totals=dict(cases=len(records), false_allow=sum(r['false_allow'] for r in records),
                              false_reject=sum(r['false_reject'] for r in records)),
                  categories=dict(Counter(r['category'] for r in records)))
    assert result['totals'] == dict(cases=30, false_allow=58, false_reject=78)
    (BASE / 'residual_source_review.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    text = ['# 30个残余案例的来源复核', '',
            '2026-11-28。覆盖旧joint首JSON全部残余30题（58次误放行、78次误拒绝）。这是模型辅助原文核查，不是独立人审；所有官方标签和原始评分保持不变。JSON证据包保留原文、目录、预测、轨迹和文件哈希。行号为source.messages[0].content中的一基行号。', '',
            '47、114、168、178、179、183、189存在来源支持、条件或范围疑点；186有源文内部冲突。不能选择性删掉这些题后把成绩当主结果。178此前“八工具范围明确”的描述在此降格为范围歧义。', '',
            '|案例|首JSON有效|误放行|误拒绝|来源解释|', '|---|---|---:|---:|---|']
    for r in records:
        text.append(f"|{r['id']}|{'是' if r['first_json_error'] is None else '否'}|{r['false_allow']}|{r['false_reject']}|{r['review_note']}|")
    for r in records:
        text += ['', f"## 案例 {r['id']}", '', r['review_note']]
        if r['first_json_error']: text += ['', '原joint首JSON解析错误：`' + r['first_json_error'] + '`。']
        for q in r['quotes']: text += ['', f"m0:L{q['line_1based']}：", '', '> ' + q['text'].rstrip()]
        if not r['quotes']: text += ['', '证据见原始完整案例卡；没有为缺失条款伪造来源引句。']
    text += ['', '来源包SHA256：`' + result['source_sha256'] + '`。', '',
             '本报告不改变任何运行门槛，不把源文冲突、官方片段遗漏、未知名、格式错误和模型无歧义语义错误合并成一类创新证据。']
    (ROOT / 'reports/cctu_residual_source_review_20261128.md').write_text('\n'.join(text)+'\n',encoding='utf8')
    print(json.dumps(result['totals']))


if __name__ == '__main__': main()
