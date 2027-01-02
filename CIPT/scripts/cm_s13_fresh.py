"""Frozen fresh-world evaluation for the five existing S13 seed-zero adapters and base."""

from collections import Counter
from hashlib import sha256
import gzip
import json
from pathlib import Path
import sys
import time

import cm_s13_follow as job
from cm_s13 import SRC, OLD, CFG, MODEL, PIN, digest, read, save, require

ROOT = job.LOG / "fresh"
SIGNALS = job.LOG / "signals"
SIZE = 1600
BLOCKS = 4
QUOTAS = {"travel": 896, "retail": 704}
START = {"travel": 73100000, "retail": 73200000}
ARMS = ("dpo_plain", "cm_dpo", "sft", "cm_dpo_raw", "cm_dpo_nosoft", "base")
VARIANTS = ("primary", "reworded")


def encode(x):
    return json.dumps(
        x, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode()


def signatures(domain, inst):
    return {
        (domain, "seed", inst["seed"]),
        (domain, "kb", sha256(encode(inst["kb"])).hexdigest()),
        (domain, "system", sha256(inst["system_prompt"].encode()).hexdigest()),
    }


def query_key(text):
    return " ".join(text.casefold().split())


def make_queries(domain, inst):
    from s8_queries import query

    seed = inst["seed"]

    def gen(index):
        return query(domain, index, inst["profile"], inst["prefs"])

    first = gen(seed)
    # Only the template selector changes. The world and every profile value are identical.
    for j in range(1, 101):
        second = gen(seed + 10000000 + j)
        if first.split("?")[0].split(".")[0] != second.split("?")[0].split(".")[0]:
            return first, second
    raise ValueError("no distinct wording")


def build(dest):
    from cmdpo import retail, synthesis
    from cmdpo.evaluate import score_outputs
    from cmdpo.data import prompt_ids
    from transformers import AutoTokenizer

    require(digest(SRC / "manifest.json") == PIN, "parent release")
    parent = read(SRC / "manifest.json")
    dest.mkdir(parents=True)
    tok = AutoTokenizer.from_pretrained(MODEL, local_files_only=True)
    factory = {"travel": synthesis.build_instance, "retail": retail.build_instance}
    blocked, training_queries, dev_queries = set(), set(), set()
    for file, queries in [
        ("pairs.jsonl", training_queries),
        ("eval.jsonl", dev_queries),
    ]:
        require(digest(SRC / file) == parent["sha256"][file], "source drift")
        for row in map(json.loads, (SRC / file).read_bytes().splitlines()):
            d = row["domain"]
            world = factory[d](row["seed"])
            require(world["system_prompt"] == row["system_prompt"], "parent world")
            blocked.update(signatures(d, world))
            queries.add(query_key(row["query"]))
    cursor = dict(START)
    counts = Counter()
    sums = {}
    max_len = 0
    for b in range(BLOCKS):
        batch = []
        for domain, n in QUOTAS.items():
            accepted = 0
            while accepted < n:
                seed = cursor[domain]
                cursor[domain] += 1
                require(seed < START[domain] + 90000, "generation limit")
                inst = factory[domain](seed)
                if inst is None:
                    counts["unavailable"] += 1
                    continue
                keys = signatures(domain, inst)
                require(not blocked.intersection(keys), "world overlap")
                a, q = make_queries(domain, inst)
                if any(query_key(t) in training_queries for t in (a, q)):
                    counts["train_text_overlap_excluded"] += 1
                    continue
                blocked.update(keys)
                counts["dev_text_reuse"] += sum(
                    query_key(t) in dev_queries for t in (a, q)
                )
                row = {
                    k: inst[k]
                    for k in ("seed", "profile", "prefs", "kb", "system_prompt")
                }
                row.update(
                    id=f"s13fresh_{domain}_{seed}", domain=domain, query=a, reworded=q
                )
                # Gold is used only in the construction audit and never serialized.
                oracle = score_outputs([row], [inst["gold"].render()])
                require(
                    oracle["pr"] == oracle["robust_pr"] == oracle["dr"] == 1,
                    "invalid oracle " + row["id"],
                )
                for text in (a, q):
                    max_len = max(
                        max_len, len(prompt_ids(tok, row["system_prompt"], text))
                    )
                require(max_len + 2048 <= 8192, "prompt overflow")
                batch.append(row)
                accepted += 1
                counts[domain] += 1
        require(len(batch) == SIZE, "block")
        payload = b"".join(encode(x) + b"\n" for x in batch)
        sums[str(b)] = sha256(payload).hexdigest()
        with gzip.open(dest / f"worlds{b}.jsonl.gz", "xb", compresslevel=3) as out:
            out.write(payload)
        print("audited", b, dict(counts), max_len, flush=True)
    result = dict(
        protocol="s13_fresh_profiles_v1",
        source=PIN,
        seed=0,
        arms=ARMS,
        variants=VARIANTS,
        counts=counts,
        max_prompt=max_len,
        sha256=sums,
        starts=START,
        ends_exclusive=cursor,
        budget=2048,
        primary_comparison="cm_dpo vs dpo_plain on primary feasible",
        unit="world; do not pool the two wordings",
    )
    save(dest / "manifest.json", result)
    print("manifest", digest(dest / "manifest.json"), flush=True)


def get_block(dest, b, variant):
    require(variant in VARIANTS, "query variant")
    raw = gzip.decompress((dest / f"worlds{b}.jsonl.gz").read_bytes())
    require(
        sha256(raw).hexdigest() == read(dest / "manifest.json")["sha256"][str(b)],
        "block drift",
    )
    rows = list(map(json.loads, raw.splitlines()))
    require(len(rows) == SIZE and len({r["id"] for r in rows}) == SIZE, "identity")
    for row in rows:
        alternative = row.pop("reworded")
        if variant == "reworded":
            row["query"] = alternative
    return rows


def active():
    for p in (ROOT, SIGNALS, job.LOG, job.src.LOG):
        require(not (p / "STOP").exists(), "paused " + str(p))
    require(not (SRC / "PAUSE").exists(), "data paused")


def adapter(arm):
    if arm == "base":
        return None, None
    orig = arm in job.ARMS
    path = (job.src.RUN if orig else job.OUTPUT / "seed0") / arm
    log = job.src.LOG if orig else job.LOG / "seed0"
    h = digest(path / "adapter/adapter_model.safetensors")
    require(h == read(log / (arm + ".trained.json"))["adapter"], "adapter drift")
    require(read(path / "experiment.identity.json")["seed"] == 0, "seed")
    return str(path), h


def measure(rows):
    return dict(
        n=len(rows),
        decoded=sum(x["decoded"] for x in rows),
        feasible=sum(x["feasible"] for x in rows),
        strict=sum(x.get("robust_feasible", x["feasible"]) for x in rows),
        violations=Counter(
            k for x in rows for k, v in x.get("hard", {}).items() if not v
        ),
        tool=sum(
            x.get("tool_tag", "tool_call>" in x.get("response", "")) for x in rows
        ),
    )


def compare(a, b):
    counts = job.compare(a, b)
    for k, p in counts.items():
        n = len(a)
        w, l = p["wins"], p["losses"]
        p["delta_pp"] = 100 * (w - l) / n
        # Paired normal interval over independent worlds, not training seeds.
        if w + l >= 30:
            half = 196 * ((w + l - (w - l) ** 2 / n) / (n * (n - 1))) ** 0.5
            p["approx_ci95_pp"] = [p["delta_pp"] - half, p["delta_pp"] + half]
    return counts


EXPECTED = "f680e349289dce2f4a8dc5dd13514d48139d3a233da4d6bdd95315df21abf486"


def check_setup():
    active()
    job.check(job.ZERO)
    require(digest(ROOT / "data/manifest.json") == EXPECTED, "unverified dataset")
    require(
        digest(Path(__file__)) == read(ROOT / "policy.json")["code"], "runner drift"
    )


def execute_block(cfg, variant, b, arm, dev):
    import os
    from cmdpo.evaluate import generate, score_outputs

    check_setup()
    folder = ROOT / variant / arm
    folder.mkdir(parents=True, exist_ok=True)
    output = folder / f"{b}.json.gz"
    receipt = folder / f"{b}.done"
    path, weight_hash = adapter(arm)
    binding = dict(
        variant=variant,
        arm=arm,
        block=b,
        adapter=weight_hash,
        manifest=EXPECTED,
        config=digest(CFG),
        code=digest(Path(__file__)),
    )
    if not receipt.exists():
        require(not output.exists(), "unverified result on disk")
        print(time.strftime("%F %T"), "start", variant, b, arm, flush=True)
        texts = generate(cfg, None, None, dev, adapter=path)
        require(
            len(texts) == len(dev) and all(isinstance(t, str) for t in texts),
            "generation count",
        )
        rows = score_outputs(dev, texts)["rows"]
        require(adapter(arm)[1] == weight_hash, "adapter changed")
        payload = encode(rows)
        tmp = output.with_suffix(".partial")
        with gzip.open(tmp, "xb", compresslevel=3) as out:
            out.write(payload)
        os.replace(tmp, output)
        save(
            receipt, dict(binding=binding, output=digest(output), metrics=measure(rows))
        )
    record = read(receipt)
    require(
        record["binding"] == binding and record["output"] == digest(output),
        "result drift",
    )
    rows = json.loads(gzip.decompress(output.read_bytes()))
    again = score_outputs(dev, [r["response"] for r in rows])["rows"]
    require(rows == again and record["metrics"] == measure(rows), "replay failed")
    print(
        time.strftime("%F %T"), "done", variant, b, arm, record["metrics"], flush=True
    )
    return [
        {k: v for k, v in r.items() if k != "response"}
        | {"tool_tag": "tool_call>" in r["response"]}
        for r in rows
    ]


def results(data):
    out = {}
    for domain in ("all", "travel", "retail"):
        subset = {
            arm: [r for r in rows if domain == "all" or r["domain"] == domain]
            for arm, rows in data.items()
        }
        out[domain] = {
            "metrics": {arm: measure(rows) for arm, rows in subset.items()},
            "paired": {
                a + "_vs_" + b: compare(subset[a], subset[b])
                for a, b in [
                    ("cm_dpo", "dpo_plain"),
                    ("cm_dpo", "sft"),
                    ("dpo_plain", "sft"),
                    ("cm_dpo_raw", "cm_dpo"),
                    ("cm_dpo_nosoft", "cm_dpo"),
                ]
            },
        }
    return out


def run(resume):
    import fcntl
    import subprocess
    from common.device_config import load_device_config
    from cmdpo.data import set_chat_kwargs
    from cmdpo.evaluate import _vllm_python

    active()
    require(not (ROOT / "summary.json").exists(), "already finished")
    owner = (ROOT / "queue.lock").open("a")
    fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if not resume:
        save(
            ROOT / "policy.json",
            dict(
                code=digest(Path(__file__)),
                expected=EXPECTED,
                variants=VARIANTS,
                blocks=BLOCKS,
                arms=ARMS,
                seed=0,
                primary="primary feasible, cm_dpo minus dpo_plain",
            ),
        )
        build(ROOT / "data")
    check_setup()
    cfg = load_device_config(str(CFG))
    require(
        cfg.get("inference.engine") == "vllm"
        and cfg.get("inference.vllm.enabled")
        and _vllm_python(cfg)
        and cfg.get("inference.decode.max_new_tokens") == 2048
        and cfg.get("inference.vllm.max_model_len") == 8192,
        "inference budget",
    )
    set_chat_kwargs(cfg)
    print("Verified. Waiting for existing diagnostics.", flush=True)
    deadline = time.monotonic() + 5 * 3600
    for area in (job.src.LOG, job.LOG, SIGNALS):
        while not (area / "run.rc").exists():
            active()
            require(time.monotonic() < deadline, "preceding work timed out")
            time.sleep(12)
        require((area / "run.rc").read_text().strip() == "0", "failed " + str(area))
    require(
        read(job.LOG / "decision.json")["expand"] is False
        and set(read(job.LOG / "summary.json")["seed0"]) == set(ARMS) - {"base"}
        and read(SIGNALS / "report.json")["all"]["n"] == 1600,
        "incomplete diagnostics",
    )
    lock = Path("runs/rtx5090_v1/gpu.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    require(
        "5090"
        in subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"], text=True
        ),
        "GPU",
    )
    require(
        not subprocess.check_output(
            ["nvidia-smi", "--query-compute-apps=pid", "--format=csv,noheader"]
        ).strip(),
        "busy GPU",
    )
    for arm in ARMS:
        adapter(arm)
    all_rows = {}
    final = {}
    for variant in VARIANTS:
        data = {arm: [] for arm in ARMS}
        for b in range(BLOCKS):
            dev = get_block(ROOT / "data", b, variant)
            for arm in ARMS:
                data[arm].extend(execute_block(cfg, variant, b, arm, dev))
        all_rows[variant] = data
        final[variant] = results(data)
        path = ROOT / (variant + ".json")
        if path.exists():
            require(read(path) == final[variant], "summary drift")
        else:
            save(path, final[variant])
    final["wording_changes"] = {
        a: compare(all_rows["reworded"][a], all_rows["primary"][a]) for a in ARMS
    }
    save(ROOT / "summary.json", final)
    print("Completed both paired wordings", flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "build":
        build(Path(sys.argv[2]))
    elif sys.argv[1] in ("run", "resume"):
        run(sys.argv[1] == "resume")
    else:
        raise SystemExit("build DIRECTORY | run | resume")
