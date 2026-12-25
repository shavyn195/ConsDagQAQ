"""Independent development shards. No training manifests or automatic top-up."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import argparse
from prepare_rtmed import run, TongyiJudge, DeepSeekJudge, load_keys


def collect(i):
    folder = ROOT / f"batch_{i:02d}"
    result = run(folder, (10, 10), TongyiJudge(model="qwen-max"),
                 seed=16350000 + i * 10, editor_client=DeepSeekJudge(retries=3))
    print(i, [v["retained"] for v in result["domains"].values()], flush=True)


ROOT = Path("data/processed/cmdpo/pilot_minimal_v14")
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collect", action="store_true", required=True)
    parser.parse_args()
    load_keys("tongyi", "deepseek")
    with ThreadPoolExecutor(max_workers=10) as pool:
        list(pool.map(collect, range(10)))
