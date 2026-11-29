"""Numerical/contract checks for signal census, never loads a model or CUDA."""
import argparse
import copy
import json
from pathlib import Path
import random
import tempfile
import unittest

import compiler_signal_probe as probe
from audit_compiler_sampling_v3 import EXPECTED, validate_effective

ROOT = Path(__file__).resolve().parents[2]


class SignalProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg = json.loads((ROOT/'configs/compiler_4b_signal_probe_20261129_v1.json').read_text())
        cls.panel_path = ROOT/'outputs/compiler_reward_separation_20261129_v2/panel/train.jsonl'
        cls.panel = probe.read_rows(cls.panel_path)

    def test_sampling_contract_rejects_drift_and_missing_fields(self):
        good = dict(EXPECTED, max_new_tokens=384, num_return_sequences=4, pad_token_id=0, eos_token_id=1)
        validate_effective(good, max_new_tokens=384, samples_per_prompt=4)
        for field, value in [('temperature', .6), ('top_p', .95), ('top_k', 20),
                             ('max_new_tokens', 16), ('num_return_sequences', 2), ('do_sample', False)]:
            with self.subTest(field=field), self.assertRaises(AssertionError):
                validate_effective(dict(good, **{field: value}), max_new_tokens=384, samples_per_prompt=4)
        missing = dict(good); del missing['bad_words_ids']
        with self.assertRaises(AssertionError):
            validate_effective(missing, max_new_tokens=384, samples_per_prompt=4)

    def test_frozen_panel_is_exact_training_subset(self):
        self.assertEqual(probe.sha(self.panel_path), self.cfg['panel_sha256'])
        probe.validate_panel(self.panel, probe.read_rows(ROOT/'data/processed_v5/train.jsonl'), self.cfg)
        changed = copy.deepcopy(self.panel); changed[0]['query'] += ' changed'
        with self.assertRaises(AssertionError): probe.validate_panel(changed, self.panel, self.cfg)
        with self.assertRaises(AssertionError): probe.validate_panel(self.panel[:-1], self.panel, self.cfg)

    def synthetic_group(self, fs, cs):
        return [dict(sample_id='x', group_id='g', variant='implicit', completion=[1], raw=str(i),
                     plan={}, cap_hit=False, signal=dict(functional=f, semantic=c)) for i, (f, c) in enumerate(zip(fs, cs))]

    def test_constant_signals_have_zero_advantage(self):
        group = probe.group_record(self.synthetic_group([1]*4, [1]*4), self.cfg)
        self.assertEqual(group['merged_advantage'], [0]*4)
        self.assertEqual(group['separate_advantage'], [0]*4)
        self.assertFalse(group['noncollinear'])

    def test_one_component_only_is_scale_change(self):
        group = probe.group_record(self.synthetic_group([1]*4, [1, 0, 0, 0]), self.cfg)
        self.assertFalse(group['noncollinear'])
        self.assertAlmostEqual(group['best_scale'], .5, places=3)
        self.assertLess(group['max_residual'], 1e-12)

    def test_distinct_component_directions_are_detected(self):
        group = probe.group_record(self.synthetic_group([0, 0, 1, 1], [0, 1, 0, 0]), self.cfg)
        self.assertTrue(group['noncollinear'])
        self.assertTrue(group['functional_variable'] and group['constraint_variable'])

    def test_full_replay_rejects_reward_corruption(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            (out/'panel.jsonl').write_bytes(self.panel_path.read_bytes())
            (out/'registered_sources.zip').write_bytes(b'fixture only')
            probe.write_new(out/'registration.json', dict(config=self.cfg,
                archive_sha256=probe.sha(out/'registered_sources.zip'), eos_token_id=1))
            ordered = list(self.panel); random.Random(self.cfg['seed']).shuffle(ordered)
            rollouts = []; groups = []
            for index, row in enumerate(ordered):
                raw = json.dumps(row['gold']); parsed = probe.parse_plan(raw)
                self.assertIsNotNone(parsed)
                signal = probe.outcome_vector(row, parsed)
                self.assertEqual(signal, dict(functional=1., semantic=1.))
                items = [dict(sample_id=row['sample_id'], group_id=row['group_id'], variant=row['variant'],
                         draw=draw, seed=self.cfg['seed']+index, raw=raw, plan=parsed, signal=dict(signal),
                         prefix=[2], completion=[3, 1], cap_hit=False) for draw in range(4)]
                rollouts += items; groups.append(probe.group_record(items, self.cfg))
            for name, records in [('rollouts', rollouts), ('groups', groups)]:
                with (out/(name+'.jsonl')).open('w', encoding='utf8') as handle:
                    for record in records: print(json.dumps(record), file=handle)
            result = probe.replay(out)
            self.assertEqual(result['all']['rollouts'], 384)
            self.assertEqual(result['all']['functional_mean'], 1.)
            self.assertFalse(result['suggest_full_factorial_grpo'])
            rollouts[0]['signal']['semantic'] = .5
            with (out/'rollouts.jsonl').open('w', encoding='utf8') as handle:
                for record in rollouts: print(json.dumps(record), file=handle)
            with self.assertRaises(AssertionError): probe.replay(out)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(); parser.add_argument('--output', type=Path); args = parser.parse_args()
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(SignalProbeTests))
    if args.output:
        probe.write_new(args.output, dict(status='PASS' if result.wasSuccessful() else 'FAIL',
            tests=result.testsRun, failures=len(result.failures), errors=len(result.errors),
            scope='CPU mathematical/replay/contracts only; no GPU/model run'))
    raise SystemExit(0 if result.wasSuccessful() else 1)
