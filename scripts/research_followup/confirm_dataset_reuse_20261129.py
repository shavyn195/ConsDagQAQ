"""Summarize fresh frozen-data checks and the user's human-review confirmation."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
from itertools import combinations
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'outputs/dataset_reconfirmation_20261129_v1'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding='utf8'))


def verify_version(version):
    data = ROOT / 'data' / ('processed_' + version)
    generation = read(data / 'generation_report.json')
    splits = list(generation['sha256'])
    hashes = {split: sha(data / (split + '.jsonl')) for split in splits}
    assert hashes == generation['sha256']
    grouped = defaultdict(dict)
    values = {key: {} for key in ['sample_id', 'group_id', 'query', 'task_goal']}
    counts = {}
    for split in splits:
        rows = [json.loads(line) for line in (data / (split + '.jsonl')).read_text(encoding='utf8').splitlines()]
        assert all(r['subset'] == split and r['spec_version'] == version for r in rows)
        assert len(rows) == generation['records'][split]
        assert len({r['group_id'] for r in rows}) == generation['groups'][split]
        assert len({r['sample_id'] for r in rows}) == len(rows)
        counts[split] = {'rows': len(rows), 'groups': len({r['group_id'] for r in rows}),
                         'variants': dict(Counter(r['variant'] for r in rows))}
        for key in values:
            values[key][split] = {r[key] for r in rows}
        for row in rows:
            assert row['variant'] not in grouped[row['group_id']]
            grouped[row['group_id']][row['variant']] = row
    for group, triplet in grouped.items():
        assert set(triplet) == {'explicit', 'implicit', 'none'}, group
        e, i, n = (triplet[k] for k in ['explicit', 'implicit', 'none'])
        assert all(r['task'] == e['task'] and r['task_goal'] == e['task_goal'] and r['subset'] == e['subset'] for r in [i, n])
        def semantics(row):
            return [{k: c[k] for k in ['type', 'severity', 'scope', 'params']} for c in row['gold']['constraints']]
        assert semantics(e) == semantics(i), group
        assert n['gold']['constraints'] == [] and n['gold']['query_state'] == 'none'
        assert e['gold']['query_state'] == 'explicit' and i['gold']['query_state'] == 'implicit'
    overlaps = {f'{key}:{a}:{b}': len(sets[a] & sets[b])
                for key, sets in values.items() for a, b in combinations(splits, 2)}
    assert not any(overlaps.values())
    original = read(OUT / (version + '_original_verifier.json'))
    assert original['verdict'] == 'PASS' and not original['failures']
    return dict(data_sha256=hashes, generation_report_sha256=sha(data/'generation_report.json'),
                counts=counts, groups=len(grouped), rows=sum(x['rows'] for x in counts.values()),
                triplet_label_alignment='PASS', cross_split_exact_overlaps=overlaps,
                original_verifier='PASS', original_verifier_sha256=sha(OUT/(version+'_original_verifier.json')))


def main():
    versions = {version: verify_version(version) for version in ['v5', 'v6']}
    extended = read(OUT/'extended_dataset_audit.json')
    old = read(ROOT/'outputs/contribution3_dataset_validation_20261126/extended_dataset_audit.json')
    assert extended['execution']['discrepancies'] == 0
    comparisons = {key: extended[key] == old[key] for key in extended}
    assert all(comparisons.values())
    # User attestation is accepted as human semantic review; do not invent
    # the old protocol's reviewer counts, packet answers or agreement rates.
    human = dict(status='passed_user_confirmed', confirmed_date='2026-11-29',
                 source='User message in current Codex conversation',
                 verbatim='先检查下，让本机与服务器环境一致。然后数据集确认没问题。人工语义通过了，我觉得ok。你继续研究吧，三个创新点',
                 user_confirmed_semantics=True, study_sample_size=None, reviewer_count=None,
                 inter_annotator_agreement=None,
                 scope='User confirms semantic review passed for the current dataset research; no numeric human-study claims inferred',
                 historical_packet='data/review_v6_seed20261125_n5',
                 historical_packet_status=read(ROOT/'data/review_v6_seed20261125_n5/selection_manifest.json')['status'],
                 historical_status_scope='Preserved export metadata; current human status follows this user confirmation',
                 action='Continue all three fixed contributions; no repeated approval request')
    (OUT/'human_semantic_confirmation.json').write_text(json.dumps(human, ensure_ascii=False, indent=2), encoding='utf8')
    model_data = {'compiler_v5_seed42': 'outputs/compiler_reward_separation_20261129_v1/initial_metrics.json'}
    model_data.update({f'compiler_v6_seed{seed}': f'outputs/v6_4b_recovery_20261126/seed{seed}/metrics.json' for seed in [42,43,44]})
    matched_models = {}
    for label, filename in model_data.items():
        meta=read(ROOT/filename)
        version='v5' if label=='compiler_v5_seed42' else 'v6'
        assert meta['data_sha256'] == versions[version]['data_sha256']
        matched_models[label]=dict(metadata=filename, metadata_sha256=sha(ROOT/filename), data_version=version, hashes_match=True)
    source_files=['src/verify_dataset_v4.py','src/verify_dataset_v5.py','src/verify_dataset_v6.py',
                  'src/trust_env.py','scripts/research_followup/contribution3_dataset_audit.py',
                  'scripts/research_followup/confirm_dataset_reuse_20261129.py']
    result=dict(status='PASS', recorded_utc=datetime.now(timezone.utc).isoformat(), python=sys.version,
                versions=versions, independent_execution=extended['execution'],
                extended_audit_matches_20261126=comparisons,
                source_sha256={name:sha(ROOT/name) for name in source_files},
                human_semantic_review=human,
                saved_training_data_matches=matched_models,
                frozen_data_and_reports_modified=False,
                scope='CPU-only dataset revalidation; no training, GPU, remote access or synthetic replacement of human annotations')
    (OUT/'confirmation.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf8')
    print(json.dumps(dict(status='PASS',versions={k:dict(rows=v['rows'],groups=v['groups']) for k,v in versions.items()},
                         independent_execution=extended['execution']['counts'],discrepancies=0,
                         extended_audit_all_fields_identical=all(comparisons.values()),human_semantic_review=human['status']),indent=2))


if __name__ == '__main__':
    main()
