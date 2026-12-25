"""OpenAI-compatible judge clients for benchmark / HIR scorers.

Model mapping is fixed by source paper:
- GPT slots (CM-DPO generation/editing and ComplexBench/FollowBench/CFBench)
  use Alibaba Tongyi ``qwen-max`` (key only from DASHSCOPE_API_KEY).
- DeepSeek slots (CC-OPD llm_checker free-text judge) use DeepSeek
  ``deepseek-v4-pro`` (key only from DEEPSEEK_API_KEY).

Keys are read only from environment variables and are never written to run
identity, request logs, checkpoints, or error messages. Models are substitutes
and scores must not be labelled as the original closed models' scores.
"""
from __future__ import annotations

import json
import hashlib
import os
import sqlite3
import time
from pathlib import Path
import urllib.error
import urllib.request
from typing import Callable


DEFAULT_BASE_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1"
DEFAULT_MODEL = "qwen-max"


class JudgeParseError(ValueError):
    """The judge failed all three answer format checks (CC-OPD App.A.6)."""


class JudgeContextLimit(RuntimeError):
    """Local benchmark judge cannot fit this request. Never truncate the rubric."""


class CompletionUnavailable(RuntimeError):
    """Paid response with no usable final text, never replayed as a transport failure."""


class TongyiJudge:
    ENV_KEY = "DASHSCOPE_API_KEY"
    DEFAULT_MODEL = DEFAULT_MODEL
    DEFAULT_BASE_URL = DEFAULT_BASE_URL
    LABEL = "Tongyi"

    def __init__(self, model: str | None = None, *, api_key: str | None = None,
                 base_url: str | None = None, timeout: float = 120.0,
                 retries: int = 5, sleep: Callable[[float], None] = time.sleep,
                 opener=urllib.request.urlopen):
        self.model = model or self.DEFAULT_MODEL
        self.api_key = api_key if api_key is not None else os.environ.get(self.ENV_KEY)
        if not self.api_key:
            raise RuntimeError(f"{self.ENV_KEY} is required for {self.LABEL} benchmark judging")
        self.base_url = (base_url or self.DEFAULT_BASE_URL).rstrip("/")
        self.timeout = timeout
        self.retries = retries
        self.sleep = sleep
        self.opener = opener
        self.usage = {"requests": 0, "responses": 0, "cached": 0, "prompt_tokens": 0,
                      "completion_tokens": 0, "missing_usage": 0}

    def complete(self, prompt: str, *, temperature: float = 0.0, max_tokens: int = 2048, system: str | None = None, history=(), response_format=None) -> str:
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("Judge prompt must be nonempty text")
        if len(history) % 2 or any(m.get("role") != ("user", "assistant")[i % 2]
                                   or not isinstance(m.get("content"), str)
                                   for i, m in enumerate(history)):
            raise ValueError("Only complete user/assistant turns may precede a judge question")
        fields = {
            "model": self.model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": [*history, {"role": "user", "content": prompt}],
        }
        if response_format and "guided_regex" in response_format:
            fields["guided_regex"] = response_format["guided_regex"]
        elif response_format:
            fields["response_format"] = response_format
        if system:
            fields["messages"].insert(0, {"role": "system", "content": system})
        if self.LABEL == "DeepSeek":
            fields["thinking"] = {"type": "enabled" if self.thinking else "disabled"}
            if self.thinking:
                fields.pop("temperature", None)
        payload = json.dumps(fields, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions", data=payload,
            headers={"Authorization": f"Bearer {self.api_key}",
                     "Content-Type": "application/json"}, method="POST")
        last_error = None
        for attempt in range(self.retries):
            try:
                self.usage["requests"] += 1
                with self.opener(request, timeout=self.timeout) as response:
                    body = json.loads(response.read().decode("utf-8"))
                self.usage["responses"] += 1
                usage = body.get("usage") or {}
                if not all(type(usage.get(k)) is int for k in ("prompt_tokens", "completion_tokens")):
                    self.usage["missing_usage"] += 1
                else:
                    for key in ("prompt_tokens", "completion_tokens"):
                        self.usage[key] += usage[key]
                choice = body["choices"][0]
                text = choice["message"].get("content")
                if choice.get("finish_reason") in ("length","content_filter","insufficient_system_resource"):
                    raise CompletionUnavailable(choice["finish_reason"])
                if not isinstance(text, str) or not text.strip():
                    raise CompletionUnavailable("empty_final_answer")
                return text
            except (urllib.error.URLError, TimeoutError, KeyError, IndexError,
                    ValueError, json.JSONDecodeError) as exc:
                if isinstance(exc, urllib.error.HTTPError) and exc.code in (400, 401, 402, 403, 404):
                    if (exc.code == 400 and os.getenv("CC_BENCH_LOCAL") == "1"
                            and self.base_url == os.getenv("CC_QWEN_BASE_URL", "").rstrip("/")):
                        detail = exc.read(8192).decode(errors="replace").lower()
                        if any(msg in detail for msg in ("maximum context length", "maximum model length",
                                                         "max_model_len", "context_length_exceeded",
                                                         "maximum input length")):
                            raise JudgeContextLimit("Local judge context exceeded") from None
                    raise RuntimeError(f"{self.LABEL} HTTP {exc.code}; check model, access and quota") from None
                last_error = exc
                if attempt + 1 < self.retries:
                    self.sleep(min(2 ** attempt, 20))
        # Avoid including request headers or exception repr: some URL errors
        # include sensitive request context on some Python/platform versions.
        raise RuntimeError(f"{self.LABEL} judge failed after {self.retries} attempts ({type(last_error).__name__})")


def benchmark_model():
    return os.environ.get("CC_QWEN_MODEL", "qwen2.5-14b-awq") if os.getenv("CC_BENCH_LOCAL") == "1" else DEFAULT_MODEL


def benchmark_judge():
    if os.getenv("CC_BENCH_LOCAL") == "1":
        endpoint = os.environ["CC_QWEN_BASE_URL"]
        if not endpoint.strip():
            raise ValueError("Empty local judge endpoint")
        return TongyiJudge(model=benchmark_model(), base_url=endpoint,
                           api_key=os.getenv("CC_QWEN_API_KEY", "local"))
    return TongyiJudge()


class DeepSeekJudge(TongyiJudge):
    """Official DeepSeek API client (OpenAI-compatible endpoint, no /v1 suffix)."""
    ENV_KEY = "DEEPSEEK_API_KEY"
    DEFAULT_MODEL = "deepseek-v4-pro"
    DEFAULT_BASE_URL = "https://api.deepseek.com"
    LABEL = "DeepSeek"

    def __init__(self, *args, thinking=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.thinking = thinking


def cached_complete(judge: TongyiJudge, prompt: str, *, cache_path: str | os.PathLike | None = None,
                    max_tokens: int = 2048, system: str | None = None, history=(), response_format=None) -> str:
    """Persistent, content-addressed judge cache; the API key is never part of its key."""
    target = cache_path or os.environ.get("TONGYI_JUDGE_CACHE", "data/processed/ccopd/tongyi_judge_cache.sqlite3")
    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(["chat-v2", system, prompt], ensure_ascii=False) if system else prompt
    if history:
        payload = json.dumps(["history-v1", system, history, prompt], ensure_ascii=False, sort_keys=True)
    if response_format:
        payload = json.dumps(["schema-v1", response_format, payload], sort_keys=True)
    prompt_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    if history:
        prompt_hash = "history-v1:" + prompt_hash
    if getattr(judge, "thinking", False):
        prompt_hash = "thinking:" + prompt_hash
    if system:
        prompt_hash = "chat-v2:" + prompt_hash
    key = hashlib.sha256(f"{judge.model}\0{prompt_hash}\0{max_tokens}\0{judge.base_url}".encode()).hexdigest()
    db = sqlite3.connect(path, timeout=30)
    try:
        db.execute("CREATE TABLE IF NOT EXISTS judge_cache (cache_key TEXT PRIMARY KEY, response TEXT NOT NULL)")
        row = db.execute("SELECT response FROM judge_cache WHERE cache_key=?", (key,)).fetchone()
        if row:
            if hasattr(judge, "usage"):
                judge.usage["cached"] += 1
            return row[0]
        response = judge.complete(prompt, max_tokens=max_tokens, **({"response_format": response_format} if response_format else {}), **({"system": system} if system else {}),
                                  **({"history": list(history)} if history else {}))
        db.execute("INSERT OR REPLACE INTO judge_cache(cache_key,response) VALUES (?,?)", (key, response))
        db.commit()
        return response
    finally:
        db.close()


def parse_binary_criteria(text: str, expected: int) -> list[int]:
    """Parse a strict JSON list of 0/1 criterion decisions."""
    value = json.loads(text)
    if not isinstance(value, list) or len(value) != expected or any(type(x) is not int or x not in (0, 1) for x in value):
        raise ValueError(f"Judge must return a JSON list of exactly {expected} integer 0/1 values")
    return value

def load_keys(*providers):
    """Load only the expected local key variables. Never execute env file contents."""
    import shlex
    root = Path(__file__).resolve().parents[1]
    for name in providers:
        key, filename = {"tongyi": ("DASHSCOPE_API_KEY", "judge.env"),
                         "deepseek": ("DEEPSEEK_API_KEY", "deepseek.env")}[name]
        file = root / "env" / filename
        if not os.environ.get(key) and file.is_file():
            for line in file.read_text(encoding="utf-8-sig").splitlines():
                if line.strip().removeprefix("export ").startswith(key + "="):
                    value = shlex.split(line.split("=", 1)[1], comments=True)
                    if len(value) == 1:
                        os.environ[key] = value[0]
        if not os.environ.get(key):
            raise RuntimeError(f"Missing {key} for {name}")


def judged_bits(client, prompt, expected, max_tokens=512):
    if os.getenv("CC_STRUCTURED_BITS") == "1" and os.getenv("CC_QWEN_BASE_URL") and (
            client.base_url == os.environ["CC_QWEN_BASE_URL"].rstrip("/")):
        schema = {"type": "array", "items": {"enum": [0, 1]}, "minItems": expected, "maxItems": expected}
        fmt = {"type": "json_schema", "json_schema": {"name": "bits", "schema": schema}}
        # Older vLLM can emit unbounded whitespace under JSON schema.
        # Preserve the same binary rubric and reject any incomplete decision.
        tight = {"guided_regex": r"\[[01]" + (f"(,[01]){{{expected-1}}}" if expected > 1 else "") + r"\]"}
        for spec in (fmt, tight):
            try:
                raw = cached_complete(client, prompt, max_tokens=max_tokens, response_format=spec)
                return parse_binary_criteria(raw, expected)
            except (CompletionUnavailable, ValueError):
                continue
        raise JudgeParseError("Invalid structured binary decisions")
    # A malformed raw completion stays auditable in the cache. Retry using
    # a distinct request so a single formatting error cannot poison every restart.
    for attempt in range(3):
        suffix = "" if not attempt else f"\nFormat reminder {attempt}: only a JSON array of {expected} binary integers."
        try:
            raw = cached_complete(client, prompt + suffix, max_tokens=max_tokens)
            return parse_binary_criteria(raw.strip().removeprefix("```json").removesuffix("```").strip(), expected)
        except (ValueError, CompletionUnavailable):
            if attempt == 2:
                raise JudgeParseError("Judge repeatedly violated the binary rubric contract") from None
