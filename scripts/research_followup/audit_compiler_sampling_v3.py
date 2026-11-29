"""Supplement frozen v3 replay with its effective sampling-law audit."""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXPECTED = dict(do_sample=True, temperature=1.0, top_p=1.0, top_k=0,
                repetition_penalty=1.0, num_beams=1, no_repeat_ngram_size=0,
                renormalize_logits=False, bad_words_ids=None, force_words_ids=None,
                suppress_tokens=None, begin_suppress_tokens=None,
                forced_bos_token_id=None, forced_eos_token_id=None, watermarking_config=None)


def validate_effective(effective, *, max_new_tokens, samples_per_prompt):
    expected = dict(EXPECTED, max_new_tokens=max_new_tokens,
                    num_return_sequences=samples_per_prompt)
    for name, value in expected.items():
        assert name in effective, 'Missing effective sampling field: ' + name
        assert effective[name] == value, (name, effective[name], value)
    for name in ('pad_token_id', 'eos_token_id'):
        assert effective.get(name) is not None, name
    return expected


def audit_sampling(out, require_complete=True):
    from common import sha
    reg = json.loads((out/'registration.json').read_text(encoding='utf8'))
    cfg = reg['config']
    paths = [out/'smoke_generation.json']
    paths += [out/'results'/arm/'effective_generation.json' for arm in cfg['arms']]
    if not require_complete:
        paths = [path for path in paths if path.exists()]
        assert paths, 'No effective sampling records exist'
    receipt = {}
    for path in paths:
        effective = json.loads(path.read_text(encoding='utf8'))
        validate_effective(effective, max_new_tokens=cfg['max_new_tokens'],
                           samples_per_prompt=cfg['samples_per_prompt'])
        receipt[str(path.relative_to(out))] = sha(path)
    return dict(status='PASS', all_arms_present=len(paths) == 1+len(cfg['arms']),
                scope='effective configuration; actual scores independently tested by common GPU smoke',
                records_sha256=receipt, registration_sha256=sha(out/'registration.json'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path, default=ROOT/'outputs/compiler_reward_separation_20261129_v3')
    parser.add_argument('--allow-partial', action='store_true')
    parser.add_argument('--receipt', type=Path)
    args = parser.parse_args()
    result = audit_sampling(args.out, require_complete=not args.allow_partial)
    if args.receipt:
        with args.receipt.open('x', encoding='utf8') as handle:
            json.dump(result, handle, indent=2)
    print(json.dumps(result, indent=2))
