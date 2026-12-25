"""Resume the paper-budget CM-DPO collection through a local Qwen endpoint."""
import argparse
from pathlib import Path

from prepare_rtmed import TongyiJudge, run


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", default="http://127.0.0.1:18164/v1")
    parser.add_argument("--model", default="qwen2.5-14b-awq")
    parser.add_argument("--out", type=Path, default=Path("data/processed/cmdpo/rtmed_primary_v15"))
    args = parser.parse_args()
    client = TongyiJudge(model=args.model, base_url=args.endpoint, api_key="local")
    run(args.out, (32000, 30000), client, mode="minimal", seed=21500000,
        paper_drafts=True, editor_client=client)
