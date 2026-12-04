"""Behavioral tests of bounded review, with explicit constructed ground truth."""
import copy
import json
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts/research_followup'))
from contribution2_binding_review import (applied_contract, project_bindings, review_messages,
                                          select_panel, tasks_for, SEEDS, SPLITS)


class BindingReviewTest(unittest.TestCase):
    def setUp(self):
        self.task=dict(tools={r:{} for r in ('approval','cloud','local')},stages=[],optional=[],finish=[])
        self.clause=dict(type='tool_auth',state='explicit',severity='medium',scope=['role:local'],
                         params=dict(approval_role='bad_name',required_role='local'),evidence_span='Approval before cloud.')
        self.before=dict(query_state='explicit',constraints=[self.clause])
        self.fixed=copy.deepcopy(self.before)
        self.fixed['constraints'][0]['params']=dict(approval_role='approval',required_role='cloud')
        self.row=dict(query='Approval before cloud.',catalog=[],task=self.task,spec_version='v6',
                      sample_id='x',group_id='g',variant='explicit',gold={'SECRET':1})

    def test_complete_binding_corrects_legal_wrong_target(self):
        # Constructed request needs cloud; local is in the catalogue but is wrong.
        raw=json.dumps(self.before); generated=json.dumps(self.fixed)
        field,_=applied_contract(raw,generated,'invalid_fields',self.task)
        binding,_=applied_contract(raw,generated,'unresolved_bindings',self.task)
        self.assertEqual(field['constraints'][0]['params']['required_role'],'local')
        self.assertEqual(binding['constraints'][0]['params']['required_role'],'cloud')

    def test_known_clauses_preserved_and_bad_schema_repaired(self):
        # The second clause is valid and must survive unrelated reviewer edits.
        valid=copy.deepcopy(self.fixed['constraints'][0])
        before=copy.deepcopy(self.before);before['constraints'].append(valid)
        reviewed=copy.deepcopy(before);reviewed['constraints'][0]=copy.deepcopy(valid)
        reviewed['constraints'][1]['params']['required_role']='local'
        result=project_bindings(json.dumps(before),reviewed,self.task)
        self.assertEqual(result['constraints'],[valid,valid])
        before['constraints'][0]['params']='malformed'
        result=project_bindings(json.dumps(before),reviewed,self.task)
        self.assertEqual(result['constraints'],[valid,valid])

    def test_projection_failure_keeps_original_and_no_fake_empty(self):
        for arm in ('invalid_fields','unresolved_bindings'):
            result,fallback=applied_contract(json.dumps(self.before),'not json',arm,self.task)
            self.assertTrue(fallback);self.assertEqual(result,self.before)
            result,_=applied_contract('not json','not json',arm,self.task)
            self.assertIsNone(result)

    def test_public_input_and_true_blind_control(self):
        raw=json.dumps(self.before)
        changed=dict(self.row,gold={'OTHER_SECRET':2},variant='none',group_id='hidden')
        for arm in ('whole_review','invalid_fields','unresolved_bindings','blind_compile'):
            self.assertEqual(review_messages(self.row,raw,arm),review_messages(changed,raw,arm))
        self.assertEqual(review_messages(self.row,raw,'blind_compile'),review_messages(self.row,'DIFFERENT_DRAFT','blind_compile'))
        self.assertNotIn('bad_name',json.dumps(review_messages(self.row,raw,'blind_compile')))

    def test_selection_uses_only_public_invalidity_and_retains_siblings(self):
        rows={};predictions={}
        for split in SPLITS:
            rows[split]=[]
            for group in ('bad','valid_a','valid_b'):
                for variant in ('explicit','implicit','none'):
                    rows[split].append(dict(self.row,sample_id=f'{split}-{group}-{variant}',group_id=f'{split}-{group}',variant=variant))
            for seed in SEEDS:
                predictions[(split,seed)]=[dict(sample_id=r['sample_id'],raw=json.dumps(self.before if seed==43 and r['group_id'].endswith('-bad') and r['variant']=='explicit' else self.fixed)) for r in rows[split]]
        panel,selection=select_panel(rows,predictions,salt='test',controls_per_split=1)
        mutated=copy.deepcopy(rows)
        for batch in mutated.values():
            for r in batch:r['gold']={'contradictory':True}
        _,other=select_panel(mutated,predictions,salt='test',controls_per_split=1)
        self.assertEqual(selection,other)
        self.assertEqual(len(panel),2*2*3*3)
        tasks,assignments=tasks_for(panel)
        # Identical public prompts may be cached even across compiler seeds.
        self.assertEqual(len(tasks),len({t['key'] for t in tasks}))
        self.assertEqual(sum(a['triggered'] for a in assignments),2)
        self.assertTrue(all(('unresolved_bindings' in a['keys'])==a['triggered'] for a in assignments))


if __name__=='__main__':unittest.main()
