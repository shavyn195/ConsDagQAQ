"""Save verbatim, indexed evidence for all prospective cases; no relabeling."""
import json
from pathlib import Path
from cctu_order_probe import read_rows,sha

ROOT=Path(__file__).resolve().parents[2]
P=ROOT/'outputs/cctu_prospective_control_20261128_v1'
NOTES={
 '151':('keyword_coverage','All six must-follow clauses dropped.',[8,9,10,11,12,13]),
 '186':('keyword_coverage_and_source_contradiction','All seven beforehand clauses dropped; lines 51/59 require earlier and same-step execution for the same pair.',[47,48,49,50,51,52,53,59]),
 '157':('keyword_coverage','Beforehand clause dropped.',[37]),
 '189':('keyword_coverage_and_full_reversal','Beforehand clause dropped; full reverses the explicit direction.',[14]),
 '60':('single_entity_universal_coverage','Before any other tool excluded by two-name requirement; full also invents workflow edges.',[7,17,20]),
 '198':('partial_keyword_coverage','Preceded-by kept but must-follow removed.',[5,6,21]),
 '197':('keyword_coverage','Previously/already-executed prerequisites dropped.',[7,8]),
 '165':('source_checker_conflict','Source requires venue and species in same turn; checker adds venue before species. Original scores unchanged.',[9,10,26,29,30]),
 '79':('full_inferred_extra_edges','Explicit three-tool chain is retained; full adds unrelated data-flow relations.',[11,15,25])}


def main():
    panel=read_rows(P/'frozen_panel/panel.jsonl');calls=read_rows(P/'run_results/calls.jsonl')
    labels={r['id']:r for r in read_rows(P/'frozen_panel/labels.jsonl')}
    decisions=json.loads((P/'comparison_decisions.json').read_text())
    records=[]
    for row in panel:
        name_lines=[]
        for mi,msg in enumerate(row['messages']):
            for li,line in enumerate(msg['content'].splitlines()):
                if any(name in line for name in row['names']):name_lines.append(dict(message_index=mi,line_index=li,text=line))
        note=NOTES.get(row['id']);review=None
        if note:
            lines=row['messages'][0]['content'].splitlines()
            review=dict(category=note[0],interpretation=note[1],quoted_source_lines=[dict(message_index=0,line_index=i,text=lines[i]) for i in note[2]])
        records.append(dict(id=row['id'],source_messages=row['messages'],tool_name_lines=name_lines,
            original_label=labels[row['id']],model_records=[c for c in calls if c['id']==row['id']],
            original_decisions=[d for d in decisions if d['id']==row['id']],review=review))
    result=dict(source_panel_sha256=sha(P/'frozen_panel/panel.jsonl'),prediction_sha256=sha(P/'run_results/calls.jsonl'),
        audit_script_sha256=sha(Path(__file__)),records=records,
        scope='All 40 records retained. Targeted source review of 8 evidence failures plus full-only order failure. Not independent human annotation; no label edits.')
    (P/'source_case_audit.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(dict(saved_cases=len(records),reviewed_order_differences=len(NOTES))))

if __name__=='__main__':main()
