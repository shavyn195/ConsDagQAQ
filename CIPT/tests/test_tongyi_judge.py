import json
import tempfile
from pathlib import Path

import pytest

from common.tongyi_judge import DeepSeekJudge, TongyiJudge, cached_complete, parse_binary_criteria


class _Response:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.body).encode("utf-8")


def test_tongyi_client_uses_env_contract_and_parses_response_without_logging_key():
    seen = {}

    def opener(request, timeout):
        seen["auth"] = request.get_header("Authorization")
        seen["body"] = json.loads(request.data)
        seen["timeout"] = timeout
        return _Response({"choices": [{"message": {"content": "[1,0]"}}]})

    client = TongyiJudge(api_key="secret-test-token", opener=opener, sleep=lambda _: None)
    result = client.complete("judge this", max_tokens=100)
    assert result == "[1,0]"
    assert seen["auth"] == "Bearer secret-test-token"
    assert seen["body"]["model"] == "qwen-max"
    assert "secret-test-token" not in repr(client)
    assert parse_binary_criteria(result, 2) == [1, 0]


def test_tongyi_judge_contract_fails_closed():
    with pytest.raises(RuntimeError, match="DASHSCOPE_API_KEY"):
        TongyiJudge(api_key="", opener=lambda *_args, **_kwargs: None)
    for text in ("[1]", "[1,2]", "true", "[1, 0, 0]"):
        with pytest.raises((ValueError, json.JSONDecodeError)):
            parse_binary_criteria(text, 2)


def test_deepseek_judge_uses_dedicated_env_and_default_model():
    client = DeepSeekJudge(api_key="unit-test-key", opener=lambda *_args, **_kwargs: None)
    assert client.model == "deepseek-v4-pro"
    assert client.base_url == "https://api.deepseek.com"
    old = __import__("os").environ.pop("DEEPSEEK_API_KEY", None)
    try:
        with pytest.raises(RuntimeError, match="DEEPSEEK_API_KEY"):
            DeepSeekJudge(api_key="", opener=lambda *_args, **_kwargs: None)
    finally:
        if old is not None:
            __import__("os").environ["DEEPSEEK_API_KEY"] = old


def test_tongyi_judge_cache_keys_model_and_prompt():
    calls = []

    def opener(request, timeout):
        calls.append(request.data)
        return _Response({"choices": [{"message": {"content": "[1]"}}]})

    client = TongyiJudge(api_key="secret-test-token", opener=opener, sleep=lambda _: None)
    with tempfile.TemporaryDirectory() as directory:
        cache = Path(directory) / "judge.sqlite3"
        assert cached_complete(client, "one", cache_path=cache) == "[1]"
        assert cached_complete(client, "one", cache_path=cache) == "[1]"
        assert cached_complete(client, "two", cache_path=cache) == "[1]"
    assert len(calls) == 2
