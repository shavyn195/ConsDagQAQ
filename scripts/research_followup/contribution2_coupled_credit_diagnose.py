"""Run the prespecified one-step support diagnostic on the completed GRPO rollouts."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

from contribution2_coupled_credit import diagnose_rollouts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--rollouts', type=Path, default=Path(
        'outputs/contribution2_memory_grpo_20261126/results/fraction/rollouts.jsonl'))
    parser.add_argument('--train', type=Path, default=Path('data/processed_v6/train.jsonl'))
    parser.add_argument('--out', type=Path, default=Path(
        'outputs/contribution2_coupled_credit_20261127/diagnostic.json'))
    args = parser.parse_args()
    result = diagnose_rollouts(args.rollouts, args.train)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
