"""Second blind inventory, one complete list per request. No reference features in input."""

import json
import hashlib
from pathlib import Path
import s11_extract as base
from s11_extract import PIN, ROOT, VOCAB, screen, digest, check

SYSTEM = """You are extracting shopping requirements. The next message is a quoted user request.
List ALL explicitly mentioned capabilities anywhere in the request, including any parts of composite phrases.
Use only the exact labels below. Omit brands, stores, budget, compatibility and unstated properties.
high-yield = high yield
recyclable = recyclable, can be recycled
colour = colour or color printing
duplex = printing both sides or duplex
wireless = wireless access, wireless connectivity or wireless audio
microphone = microphone or mic, including one built into a headset
noise-cancelling = noise cancellation
offline-play = offline play, gaming offline or play without Internet
streaming = streaming or stream
portable = portable or portability
Examples:
'Looking for portable equipment to stream from, plus a colour duplex printer.' -> portable,streaming,colour,duplex
'A headset with mic and noise cancellation as well as wireless access.' -> microphone,noise-cancelling,wireless
'Something for offline gaming.' -> offline-play
Return only a comma-separated list of labels, no quotes, no explanation."""


def messages(rows):
    return [(p["id"], json.dumps(p["query"], ensure_ascii=False)) for p in rows]


def parse(text, finish):
    terms = [k.strip() for k in text.strip().split(",")]
    if (
        finish != "stop"
        or not set(terms) <= set(VOCAB)
        or len(terms) != len(set(terms))
    ):
        return None
    return sorted(terms)


def run():
    from vllm import LLM, SamplingParams, __version__

    screen.ROOT, screen.MANIFEST = ROOT, PIN
    rows = [p for p in screen.records() if p["domain"] == "retail" and "chosen" in p]
    qs = messages(rows)
    check(len(qs) == 704 and not Path("inventory.json").exists(), "scope")
    llm = LLM(
        model=str(screen.MODEL.resolve()),
        dtype="bfloat16",
        gpu_memory_utilization=0.60,
        max_model_len=1024,
        enforce_eager=True,
        enable_prefix_caching=True,
        seed=0,
    )
    tok = llm.get_tokenizer()
    params = SamplingParams(temperature=0, seed=0, max_tokens=64)
    labels = {}
    maximum = 0
    for i in range(0, len(qs), 128):
        check(not Path("STOP").exists(), "paused")
        batch = qs[i : i + 128]
        inputs = [
            tok.apply_chat_template(
                [dict(role="system", content=SYSTEM), dict(role="user", content=q)],
                tokenize=False,
                add_generation_prompt=True,
                enable_thinking=False,
            )
            for _, q in batch
        ]
        maximum = max(maximum, max(len(tok.encode(x)) for x in inputs))
        check(maximum + 64 <= 1024, "length")
        out = llm.generate(inputs, params, use_tqdm=False)
        for (k, _), y in zip(batch, out, strict=True):
            ans = y.outputs[0]
            labels[k] = dict(text=ans.text, finish=ans.finish_reason)
    with Path("inventory.json").open("x", encoding="utf8") as stream:
        json.dump(
            dict(
                manifest=PIN,
                script=digest(Path(__file__)),
                maximum=maximum,
                vllm=__version__,
                model=str(screen.MODEL),
                config=digest(screen.MODEL / "config.json"),
                dtype="bfloat16",
                questions=hashlib.sha256(json.dumps(qs).encode()).hexdigest(),
                labels=labels,
            ),
            stream,
            sort_keys=True,
        )


if __name__ == "__main__":
    run()
