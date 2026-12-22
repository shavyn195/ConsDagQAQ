"""Tongyi-compatible judge client for benchmark scorers.

The API key is read only from DASHSCOPE_API_KEY. It is never written to run
identity, request logs, checkpoints, or error messages. This module deliberately
does not claim equivalence with the closed-source judges used in the papers.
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


class TongyiJudge:
    def __init__(self, model: str = DEFAULT_MODEL, *, api_key: str | None = None,
                 base_url: str = DEFAULT_BASE_URL, timeout: float = 120.0,
                 retries: int = 5, sleep: Callable[[float], None] = time.sleep,
                 opener=urllib.request.urlopen):
        self.model = model
        self.api_key = api_key if api_key is not None else os.environ.get("DASHSCOPE_API_KEY")
        if not self.api_key:
            raise RuntimeError("DASHSCOPE_API_KEY is required for Tongyi benchmark judging")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.retries = retries
        self.sleep = sleep
        self.opener = opener

    def complete(self, prompt: str, *, temperature: float = 0.0, max_tokens: int = 2048) -> str:
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("Judge prompt must be nonempty text")
        payload = json.dumps({
            "model": self.model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}],
        }, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions", data=payload,
            headers={"Authorization": f"Bearer {self.api_key}",
                     "Content-Type": "application/json"}, method="POST")
        last_error = None
        for attempt in range(self.retries):
            try:
                with self.opener(request, timeout=self.timeout) as response:
                    body = json.loads(response.read().decode("utf-8"))
                text = body["choices"][0]["message"]["content"]
                if not isinstance(text, str) or not text.strip():
                    raise ValueError("Tongyi returned an empty judge response")
                return text
            except (urllib.error.URLError, TimeoutError, KeyError, IndexError,
                    ValueError, json.JSONDecodeError) as exc:
                last_error = exc
                if attempt + 1 < self.retries:
                    self.sleep(min(2 ** attempt, 20))
        # Avoid including request headers or exception repr: some URL errors
        # include sensitive request context on some Python/platform versions.
        raise RuntimeError(f"Tongyi judge failed after {self.retries} attempts ({type(last_error).__name__})")


def cached_complete(judge: TongyiJudge, prompt: str, *, cache_path: str | os.PathLike | None = None,
                    max_tokens: int = 2048) -> str:
    """Persistent, content-addressed judge cache; the API key is never part of its key."""
    target = cache_path or os.environ.get("TONGYI_JUDGE_CACHE", "data/processed/ccopd/tongyi_judge_cache.sqlite3")
    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    prompt_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    key = hashlib.sha256(f"{judge.model}\0{prompt_hash}\0{max_tokens}\0{judge.base_url}".encode()).hexdigest()
    db = sqlite3.connect(path, timeout=30)
    try:
        db.execute("CREATE TABLE IF NOT EXISTS judge_cache (cache_key TEXT PRIMARY KEY, response TEXT NOT NULL)")
        row = db.execute("SELECT response FROM judge_cache WHERE cache_key=?", (key,)).fetchone()
        if row:
            return row[0]
        response = judge.complete(prompt, max_tokens=max_tokens)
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
