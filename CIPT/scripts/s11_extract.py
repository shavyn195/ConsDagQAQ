"""Blind product feature inventory. The model does not see selected items or profiles."""

import json
from pathlib import Path
from hashlib import sha256
import s7_dataset_screen as screen
from s7_dataset_screen import digest, check

PIN = "c990611efcf909a69de2f96e4c3aa73cbc1d23d41559e8d80efa62ae5211d16a"
ROOT = Path("data/processed/rtx5090_v1/rtmed_s11_1600")
VOCAB = {
    "high-yield": "high yield supplies",
    "recyclable": "recyclable products",
    "colour": "colour printing",
    "duplex": "two-sided or duplex printing",
    "wireless": "wireless access, audio or connectivity",
    "microphone": "a mic or microphone",
    "noise-cancelling": "noise cancellation",
    "offline-play": "offline gaming",
    "streaming": "streaming",
    "portable": "portability or portable gaming",
}
SYSTEM = """Classify the quoted shopping request. Does the customer ask for the specified capability?
A means yes, B means no. A feature can be anywhere in a bundle, including built into another item.
Distinguish capability from category: a headset alone does not imply noise cancellation or wireless.
Do not infer unstated needs. Ignore prices, brands and shops. Respond with one letter."""


def questions(rows):
    return [
        (
            p["id"],
            feat,
            json.dumps(dict(request=p["query"], capability=desc), ensure_ascii=False),
        )
        for p in rows
        for feat, desc in VOCAB.items()
    ]


def run():
    from vllm import LLM, SamplingParams, __version__

    screen.ROOT, screen.MANIFEST = ROOT, PIN
    rows = [p for p in screen.records() if p["domain"] == "retail" and "chosen" in p]
    qs = questions(rows)
    check(len(qs) == 7040 and not Path("extract.json").exists(), "scope")
    llm = LLM(
        model=str(screen.MODEL.resolve()),
        dtype="bfloat16",
        gpu_memory_utilization=0.65,
        max_model_len=1024,
        enforce_eager=True,
        enable_prefix_caching=True,
        seed=0,
    )
    tok = llm.get_tokenizer()
    ids = [tok.encode(k, add_special_tokens=False) for k in "AB"]
    check(all(len(x) == 1 for x in ids), "tokens")
    params = SamplingParams(
        temperature=0, seed=0, max_tokens=1, allowed_token_ids=[x[0] for x in ids]
    )
    labels = {p["id"]: {} for p in rows}
    maximum = 0
    for i in range(0, len(qs), 256):
        check(not Path("STOP").exists(), "paused")
        batch = qs[i : i + 256]
        inputs = [
            tok.apply_chat_template(
                [dict(role="system", content=SYSTEM), dict(role="user", content=q)],
                tokenize=False,
                add_generation_prompt=True,
                enable_thinking=False,
            )
            for _, _, q in batch
        ]
        maximum = max(maximum, max(len(tok.encode(x)) for x in inputs))
        check(maximum < 1024, "length")
        out = llm.generate(inputs, params, use_tqdm=False)
        for (k, f, _), y in zip(batch, out, strict=True):
            val = y.outputs[0].text
            check(val in ("A", "B"), "bad response")
            labels[k][f] = val
        print("questions", i + len(batch), flush=True)
    with Path("extract.json").open("x", encoding="utf8") as stream:
        json.dump(
            dict(
                manifest=PIN,
                script=digest(Path(__file__)),
                maximum=maximum,
                vllm=__version__,
                model=str(screen.MODEL),
                config=digest(screen.MODEL / "config.json"),
                dtype="bfloat16",
                questions=sha256(json.dumps(qs).encode()).hexdigest(),
                labels=labels,
            ),
            stream,
            sort_keys=True,
        )


if __name__ == "__main__":
    run()
