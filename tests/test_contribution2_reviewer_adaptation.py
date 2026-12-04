"""Behavioral checks on the frozen real panel; no synthetic success outcomes."""
import json
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts/research_followup'))
sys.path.insert(0,str(ROOT/'src'))
from common import read_rows
from contribution2_binding_review import tasks_for, review_messages, consume
from contribution2_reviewer_adaptation import adapted_tasks, decisions_for
from run_e1 import strict_parse


class AdaptationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.panel=read_rows(ROOT/'outputs/contribution2_binding_review_20261127_v1/panel.jsonl')

    def test_exact_inherited_prompts_and_all_seeds(self):
        # Source: archived predecessor protocol, 150 blind + 229 whole prompts.
        tasks,assignments=adapted_tasks(self.panel)
        old,_=tasks_for(self.panel)
        self.assertEqual(tasks,[t for t in old if t['arm'] in ('whole_review','blind_compile')])
        self.assertEqual(len(tasks),379)
        self.assertEqual(len(assignments),450)
        self.assertEqual({a['compiler_seed'] for a in assignments},{42,43,44})

    def test_no_gold_in_both_prompt_modes(self):
        for item in self.panel:
            row=item['row'];mutated=dict(row,gold={'secret':'sentinel'},variant='sentinel',group_id='sentinel',witness_plan=['sentinel'])
            for arm in ('whole_review','blind_compile'):
                self.assertEqual(review_messages(row,item['compiler_raw'],arm),review_messages(mutated,item['compiler_raw'],arm))

    def test_blind_is_independent_of_draft(self):
        for item in self.panel:
            self.assertEqual(review_messages(item['row'],item['compiler_raw'],'blind_compile'),review_messages(item['row'],'unrelated damaged draft','blind_compile'))

    def test_trigger_passthrough_and_original_replay(self):
        tasks,assignments=adapted_tasks(self.panel)
        # Empty outputs deliberately represent malformed reviewer responses.
        # For untriggered policies, the mathematical expected outcome is exact
        # original-contract consumption, regardless of reviewer response.
        calls=[dict(t,raw='') for t in tasks]
        records=decisions_for(self.panel,assignments,calls,42)
        by_id={(x['row']['sample_id'],x['compiler_seed']):x for x in self.panel}
        for r in records:
            item=by_id[(r['sample_id'],r['compiler_seed'])]
            if r['policy']=='unreviewed' or (not r['triggered'] and r['policy'].endswith('_triggered')):
                parsed=strict_parse(item['compiler_raw']);plan,outcome=consume(item['row'],parsed)
                self.assertIsNone(r['call_key']);self.assertEqual(r['applied_contract'],parsed)
                self.assertEqual(r['plan'],plan);self.assertEqual(r['outcome'],outcome)
            else:
                self.assertIsNone(r['applied_contract']);self.assertFalse(r['outcome']['planned'])


if __name__=='__main__':unittest.main()
