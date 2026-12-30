"""CC-OPD Appendix A.6, three rule benchmarks. Run from the CIPT root."""
import argparse
import json
import os
from pathlib import Path
import sys
import unicodedata

sys.path[:0] = [str(Path.cwd()), str(Path.cwd() / "scripts")]
from common.provenance import bind_run, file_sha256

DATA = Path("data/processed/benchmarks/cc_rules_5090_v1")
RUN = Path("runs/rtx5090_v1/main/ccopd")
OUT = Path("runs/cc_rules_5090_v1")
CFG = "hardware/rtx5090/device.yaml"
SUITES = dict(ifeval=541, ifbench=294, muldimif=1200)
ARMS = {"teacher": ("teacher", "ccopd_teacher"), "cc_opd": ("distill_cc_opd", "ccopd_distill"),
        "opd": ("distill_opd", "ccopd_opd_vanilla")}
MAX_LEN = 16384


def digest(f):
    with f.open("rb") as stream:
        return file_sha256(stream).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def save(f, obj):
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".part")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf8")
    tmp.replace(f)


def normalized(s):
    return " ".join(unicodedata.normalize("NFKC", s).casefold().split())


def check():
    import evaluate_benchmarks as bench
    from common.device_config import load_device_config
    from common.modeling import load_tokenizer
    from common.runtime import set_seed
    from common.official_benchmarks import score_samples
    set_seed(0)
    cfg = load_device_config(CFG)
    tok = load_tokenizer(cfg.model_path("cc_opd.student"))
    manifest = read(DATA/"manifest.json")
    if manifest["protocol"] != "official_eval_v6":
        raise ValueError("Unknown benchmark release")
    train = bench.read_rows("data/processed/rtx5090_v1/ccopd/train.jsonl")
    blocked = {normalized(p) for r in train for p in [r["prompt"], r["prompt"].split("\n\nConstraints:")[0]]}
    report = {}
    for suite, count in SUITES.items():
        spec = manifest["benchmarks"][suite]
        file = DATA / f"{suite}.jsonl"
        rows = bench.read_rows(file)
        if (digest(file) != spec["selection_sha256"] or digest(Path(spec["source"])) != spec["source_sha256"]
                or [r["id"] for r in rows] != spec["ids"] or len(set(spec["ids"])) != count
                or len(rows) != count or any(r["benchmark"] != suite for r in rows)):
            raise ValueError(f"Source or selection mismatch: {suite}")
        if suite == "muldimif" and len({r["source"]["difficulty"] for r in rows}) != 4:
            raise ValueError("Need all four difficulty levels")
        overlap = [r["id"] for r in rows if normalized(r["prompt"]) in blocked]
        longest = max(len(tok.encode(bench.chat_prompt(tok, r), add_special_tokens=False)) for r in rows)
        if overlap or longest + 4096 > MAX_LEN:
            raise ValueError((suite, overlap, longest))
        # Exercise every official checker. Synthetic responses are never retained.
        smoke = score_samples(rows, [{"id":r["id"], "sample":0, "response":"Example."} for r in rows], 1)
        if smoke["n_missing"] or smoke["accuracy"] is None:
            raise ValueError("Scorer coverage failure")
        report[suite] = dict(prompts=count, max_prompt_tokens=longest, train_overlap=len(overlap),
                             sha256=digest(file), checker_coverage=len(smoke["rows"]))
        print(suite, report[suite], flush=True)
    save(OUT/"preflight.json", report)


def adapter(arm, seed):
    if arm == "base":
        if seed != 0:
            raise ValueError("The frozen base is evaluated once with the common decoding seed")
        return None
    root = RUN / f"seed{seed}"
    folder, marker = ARMS[arm]
    outputs = read(root / f"{marker}.done")["outputs"]
    path = root / folder / "adapter"
    for name in ("adapter_model.safetensors", "adapter_config.json"):
        f = path / name
        if outputs.get(str(f.resolve())) != digest(f):
            raise ValueError(f"Adapter differs from training evidence: {f}")
    return path


def args_for(suite, arm, seed, path):
    return ["--data", str(DATA/f"{suite}.jsonl"), "--out", str(OUT/f"seed{seed}"/arm/suite),
            "--device-config", CFG, "--backend", "vllm", "--samples", "3", "--temperature", "0.6",
            "--top-p", "1", "--seed", "0", "--max-tokens", "4096", "--max-model-len", str(MAX_LEN)] + (
            ["--adapter", str(path)] if path else [])


def generate(arm, seed, smoke=False):
    # The previous probe timed out while compiling the optional FlashInfer sampler.
    os.environ.update(VLLM_USE_FLASHINFER_SAMPLER="0", VLLM_WORKER_MULTIPROC_METHOD="spawn",
                      VLLM_NO_USAGE_STATS="1", HF_HUB_OFFLINE="1", TOKENIZERS_PARALLELISM="false")
    import evaluate_benchmarks as bench
    from common.device_config import load_device_config
    from vllm import LLM, SamplingParams, __version__
    from vllm.lora.request import LoRARequest
    path = adapter(arm, seed)
    preflight = read(OUT/"preflight.json")
    for name in SUITES:
        if digest(DATA/f"{name}.jsonl") != preflight[name]["sha256"]:
            raise ValueError(f"Changed data: {name}")
    settings = dict(model=str(load_device_config(CFG).model_path("cc_opd.student")), seed=0,
                    generation_config="vllm", max_model_len=MAX_LEN, enable_lora=bool(path),
                    max_lora_rank=16, gpu_memory_utilization=0.86, max_num_seqs=64,
                    enforce_eager=True)
    if not smoke:
        bind_run(OUT/f"seed{seed}"/arm, dict(engine=settings, vllm=__version__, runner=digest(Path(__file__)),
                                          benchmark_code=digest(Path(bench.__file__)), preflight=preflight))
    engine = LLM(**settings)
    if smoke:
        req = LoRARequest("eval", 1, str(path)) if path else None
        result = engine.generate(["Answer briefly. What is 2+2?"], SamplingParams(
            n=3, temperature=0.6, top_p=1, max_tokens=32, seed=1), lora_request=req)
        if len(result) != 1 or len(result[0].outputs) != 3 or not all(r.token_ids for r in result[0].outputs):
            raise RuntimeError("Sampler probe failed")
        print("LoRA sampling probe OK")
        return
    # One engine per adapter so an adapter ID can never resolve to another arm.
    for name in SUITES:
        bench.main(args_for(name, arm, seed, path) + ["--stage", "generate"], engine)


def score(arm, seed):
    import evaluate_benchmarks as bench
    path = adapter(arm, seed)
    for name in SUITES:
        bench.main(args_for(name, arm, seed, path) + ["--stage", "score"])
    save(OUT/f"seed{seed}"/arm/"scores.json", verify(arm, seed))


def verify(arm, seed):
    from common.provenance import fingerprint_files
    path = adapter(arm, seed)
    results = {}
    for suite, count in SUITES.items():
        folder = OUT / f"seed{seed}" / arm / suite
        metrics = read(folder/"metrics.json")
        identity = read(folder/"experiment.identity.json")
        if (metrics["generation_identity"] != identity or metrics["n_missing"] or metrics["accuracy"] is None
                or identity["seed"] != 0 or identity["decoding"] != dict(backend="vllm", samples=3, temperature=0.6,
                    top_p=1.0, max_tokens=4096, max_model_len=MAX_LEN)
                or identity["adapter"] != (fingerprint_files(sorted(path.glob("*"))) if path else None)
                or metrics["data"] != fingerprint_files([DATA/f"{suite}.jsonl", folder/"responses.jsonl"])
                or metrics["n_prompts"] != count or metrics["n_samples"] != 3 or len(metrics["rows"]) != 3*count):
            raise ValueError(f"Unverified {suite} outputs")
        results[suite] = metrics["accuracy"]
    return results


def summary():
    from statistics import mean, stdev
    results = {"base": verify("base", 0)}
    for arm in ARMS:
        results[arm] = [verify(arm, seed) for seed in range(3)]
    deltas = {}
    for name in SUITES:
        diffs = [100*(cc[name]-opd[name]) for cc, opd in zip(results["cc_opd"], results["opd"])]
        deltas[name] = dict(seed_pp=diffs, mean_pp=mean(diffs), sd_pp=stdev(diffs))
    save(OUT/"summary.json", dict(scope="CC-OPD three rule suites, not the seven-suite average",
                                 accuracy=results, cc_minus_opd=deltas))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["check", "smoke", "generate", "score", "verify", "summary"])
    parser.add_argument("--seed", choices=range(3), type=int, default=0)
    parser.add_argument("--arm", choices=["base", *ARMS], default="cc_opd")
    args = parser.parse_args()
    if args.action in ("check", "summary"):
        (check if args.action == "check" else summary)()
    elif args.action in ("score", "verify"):
        print((score if args.action == "score" else verify)(args.arm, args.seed))
    else:
        generate(args.arm, args.seed, args.action == "smoke")
