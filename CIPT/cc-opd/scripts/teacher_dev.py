"""CPU-only diagnostic for the frozen 5090 GRPO teacher. Run from CIPT root."""
import argparse
import gc
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT = Path.cwd()
sys.path[:0] = [str(ROOT / item) for item in (".", "cc-opd", "cmd-dpo")]
from common.provenance import bind_run, fingerprint_files


def pick(pool, excluded, n, eligible):
    """Exclude template variants of the same underlying user question too."""
    def key(r):
        return " ".join(r["prompt"].split("\n\nConstraints:")[0].casefold().split())

    seen = {key(r) for r in excluded}
    ids = {r["id"] for r in excluded}
    result = []
    order = sorted(pool, key=lambda r: hashlib.sha256(("dev5090-v1/" + r["id"]).encode()).digest())
    for r in order:
        if r["kind"] != "ifeval_like" or r["id"] in ids or key(r) in seen or not eligible(r):
            continue
        ids.add(r["id"])
        seen.add(key(r))
        result.append(r)
        if len(result) == n:
            return result
    raise ValueError("Insufficient unused development questions")


def summarize(scores):
    ref = [r["pass"]["pass_all"] for r in scores["base"]]
    result = {}
    for arm, rows in scores.items():
        if [r["id"] for r in rows] != [r["id"] for r in scores["base"]]:
            raise ValueError("Unpaired outputs")
        passed = [r["pass"]["pass_all"] for r in rows]
        result[arm] = dict(n=len(rows), strict=sum(passed), wins=sum(x > y for x, y in zip(passed, ref)),
                           losses=sum(x < y for x, y in zip(passed, ref)),
                           instructions=sum(r["pass"]["n_instr"] for r in rows),
                           correct=sum(r["pass"]["n_pass"] for r in rows),
                           truncated=sum(r["truncated"] for r in rows))
    return result


def save(path, obj):
    tmp = path.with_suffix(".part")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf8")
    tmp.replace(path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=64)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--threads", type=int, default=8)
    ap.add_argument("--out", type=Path, default=Path("runs/teacher_dev_v1"))
    ap.add_argument("--prepare-only", action="store_true")
    a = ap.parse_args()
    if min(a.n, a.threads) < 1:
        ap.error("Need positive n and threads")
    import torch
    torch.set_num_threads(a.threads)
    from common.device_config import load_device_config
    from common.modeling import load_tokenizer, load_causal_lm, load_peft
    from ccopd.hir import load_hir, split_rows
    from ccopd.evaluate import evaluate_ifeval
    from ccopd.ppo import encode_prompt
    from cmdpo.data import read_jsonl, set_chat_kwargs
    cfg = load_device_config("hardware/rtx5090/device.yaml")
    cfg.raw["hardware"].update(device="cpu", require_gpu=False)
    set_chat_kwargs(cfg)
    data = Path("data/processed/rtx5090_v1/ccopd")
    raw = Path("data/raw/cc_opd/hir/HIR_trainv1.jsonl")
    tok = load_tokenizer(cfg.model_path("cc_opd.teacher"))
    pool, old = split_rows(load_hir(raw))
    blocked = read_jsonl(data / "train.jsonl") + read_jsonl(data / "eval.jsonl") + old
    rows = pick(pool, blocked, a.n, lambda r: len(encode_prompt(tok, r["prompt"])) <= cfg.get("train.cc_opd.max_prompt_len"))
    teacher = Path(f"runs/rtx5090_v1/main/ccopd/seed{a.seed}/teacher")
    arms = {"base": None, **{str(k): teacher / f"milestone_{k}" / "adapter" for k in (25, 50, 75)},
            "100": teacher / "adapter"}
    files = [raw, data / "train.jsonl", data / "eval.jsonl", Path(__file__),
             Path("cc-opd/ccopd/evaluate.py"), Path("cc-opd/ccopd/verifier.py")]
    if not a.prepare_only:
        for folder in list(arms.values())[1:]:
            files += [folder / name for name in ("adapter_config.json", "adapter_model.safetensors")]
    if not all(f.is_file() for f in files):
        raise FileNotFoundError([str(f) for f in files if not f.is_file()])
    out = a.out / f"seed{a.seed}"
    if a.prepare_only:
        print("dev", len(rows), "excluded", len(blocked))
        return
    bind_run(out, dict(mode="cpu_bf16_dev", config=cfg.raw, ids=[r["id"] for r in rows],
                       files=fingerprint_files(files), threads=a.threads, torch=str(torch.__version__)))
    save(out / "development.json", rows)
    bs = cfg.get("inference.decode.eval_batch")
    scores = {}
    for name, adapter in arms.items():
        dest = out / f"{name}.json"
        done = json.loads(dest.read_text(encoding="utf8")) if dest.exists() else []
        if [r["id"] for r in done] != [r["id"] for r in rows[:len(done)]]:
            raise ValueError("Development order changed")
        if len(done) < len(rows):
            model, tok = (load_peft(cfg, "cc_opd.teacher", str(adapter), trainable=False) if adapter
                          else load_causal_lm(cfg, "cc_opd.teacher"))
            for i in range(len(done), len(rows), bs):
                start = time.monotonic()
                chunk = rows[i:i + bs]
                result = evaluate_ifeval(cfg, model, tok, chunk, max_tokens=cfg.get("budget.eval_tokens"))
                if result["unsupported"] or result["n"] != len(chunk):
                    raise ValueError("Unsupported or dropped development rows")
                done.extend(dict(r, id=q["id"]) for r, q in zip(result["rows"], chunk))
                save(dest, done)
                print(name, len(done), "/", len(rows), round(time.monotonic()-start, 2), "seconds", flush=True)
            del model
            gc.collect()
        scores[name] = done
        save(out / "summary.json", summarize(scores))


if __name__ == "__main__":
    main()
