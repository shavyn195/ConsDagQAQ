"""Run the frozen hierarchical audit against a verified local download."""
import argparse
from pathlib import Path

import audit_compiler_reward_hierarchical_early128_v1 as audit


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    audit.OUT = args.out.resolve()
    source_sha = audit.sha
    initialization = audit.OUT.parent.parent.parent / "outputs/compiler_reward_separation_20261129_early128_v1_server/initialization_metadata.json"

    def sha_with_local_initialization(path):
        if Path(path) == audit.ROOT / "initialization_metadata.json":
            return source_sha(initialization)
        return source_sha(path)

    audit.sha = sha_with_local_initialization
    audit.main()


if __name__ == "__main__":
    main()
