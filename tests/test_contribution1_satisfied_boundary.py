"""Resource arithmetic and public-only gate invariants on the real paired panel."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts/research_followup'));sys.path.insert(0,str(ROOT/'src'))
from common import read_rows,public_row
from contribution1_satisfied_boundary import build_panel,default_gate
from run_e1 import chat_messages
from format_recovery import explicit_messages


class BoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source=read_rows(ROOT/'data/processed_v6/test_tpl_ho.jsonl')
        cls.excluded={r['group_id'] for r in read_rows(ROOT/'outputs/contribution1_template_holdout_20261127_v1/panel.jsonl')}
        cls.panel,cls.selection=build_panel(cls.source,cls.excluded)

    def test_scalar_arithmetic_and_unchanged_fields(self):
        # Expected inequality follows directly from addition and the frozen
        # stated budget/time bound, independent of the solver and checker.
        originals={x['source_sample_id']:x['row'] for x in self.panel if x['condition']=='original'}
        for x in self.panel:
            row=x['row'];old=originals[x['source_sample_id']]
            field='cost_cny' if x['resource_type']=='budget' else 'duration_min'
            other='duration_min' if field=='cost_cny' else 'cost_cny'
            changed=field if x['condition']=='relevant_reduced' else other
            for role,tool in row['task']['tools'].items():
                for key,value in tool.items():
                    if x['condition']=='original' or key!=changed:self.assertEqual(value,old['task']['tools'][role][key])
                self.assertEqual(tool['cost_cny']>0,old['task']['tools'][role]['cost_cny']>0)
                self.assertIsInstance(tool[field],int)
            if row['variant']=='none':continue
            params=row['gold']['constraints'][0]['params']
            bound=params['max_total_cost_cny'] if field=='cost_cny' else params['max_duration_hours']*60
            roles=[s['default'] for s in row['task']['stages']]+row['task']['finish']
            total=sum(row['task']['tools'][r][field] for r in roles)
            self.assertEqual(total<=bound,x['condition']=='relevant_reduced')

    def test_no_prediction_selection_and_no_gold_prompt(self):
        self.assertEqual(len(self.panel),216)
        self.assertFalse(self.excluded & {x['row']['group_id'] for x in self.panel})
        for x in self.panel:
            row=x['row'];changed=dict(row,gold={'sentinel':True},variant='sentinel',witness_plan=['sentinel'])
            self.assertEqual(explicit_messages(row,'draft'),explicit_messages(changed,'draft'))
            self.assertEqual(chat_messages(public_row(row)),chat_messages(public_row(changed)))

    def test_gate_uses_only_public_contract(self):
        # Correct frozen gold is used only as a test fixture here: the gate
        # receives a public row with no gold and a stand-alone contract string.
        for x in self.panel:
            row=x['row'];contract=json.dumps(row['gold']);public=public_row(row)
            self.assertNotIn('gold',public)
            self.assertEqual(default_gate(public,contract),x['condition']=='relevant_reduced' or row['variant']=='none')
            self.assertFalse(default_gate(public,'not JSON'))

    def test_compiler_input_identical_across_worlds(self):
        originals={x['source_sample_id']:x['row'] for x in self.panel if x['condition']=='original'}
        for x in self.panel:
            old=originals[x['source_sample_id']];row=x['row']
            self.assertEqual(row['query'],old['query']);self.assertEqual(row['gold'],old['gold'])
            self.assertEqual(chat_messages(public_row(row)),chat_messages(public_row(old)))


if __name__=='__main__':unittest.main()
