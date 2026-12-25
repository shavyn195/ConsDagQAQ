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


def test_local_judge_schema_cache_isolation(monkeypatch, tmp_path):
    from common.tongyi_judge import benchmark_judge, judged_bits
    monkeypatch.setenv("CC_BENCH_LOCAL", "1")
    monkeypatch.setenv("CC_STRUCTURED_BITS", "1")
    monkeypatch.setenv("CC_QWEN_BASE_URL", "http://localhost:18164/v1")
    monkeypatch.setenv("CC_QWEN_MODEL", "test-model")
    monkeypatch.setenv("TONGYI_JUDGE_CACHE", str(tmp_path / "test.sqlite"))
    judge = benchmark_judge()
    assert judge.model == "test-model" and judge.base_url.endswith("18164/v1")
    calls = []

    def complete(prompt, **kwargs):
        fmt = kwargs.get("response_format")
        calls.append(fmt)
        if not fmt:
            return "bad"
        schema = fmt["json_schema"]["schema"]
        assert schema["minItems"] == schema["maxItems"] == 2
        return "[0, 1]"

    monkeypatch.setattr(judge, "complete", complete)
    assert cached_complete(judge, "same", max_tokens=512) == "bad"
    for _ in range(2):
        assert judged_bits(judge, "same", 2) == [0, 1]
    assert len(calls) == 2


def test_context_overflow_stays_in_denominator(monkeypatch):
    from common.official_benchmarks import score_samples
    from common.tongyi_judge import JudgeContextLimit

    def overflow(*args):
        raise JudgeContextLimit()

    monkeypatch.setattr("common.official_benchmarks.cfbench_score", overflow)
    result = score_samples([{"benchmark": "cfbench", "id": "long", "source": {}}],
                           [{"id": "long", "sample": 0, "response": "test"}], 1)
    assert result["judge_context_failures"] == 1
    assert result["judge_parse_failures"] == 0
    assert result["full_denominator_accuracy"] == 0


def test_structured_judge_length_retry(monkeypatch):
    from common import tongyi_judge as tj
    monkeypatch.setenv("CC_STRUCTURED_BITS", "1")
    monkeypatch.setenv("CC_QWEN_BASE_URL", "http://localhost/v1")
    client = tj.TongyiJudge(api_key="local", base_url="http://localhost/v1")

    def answer(client, prompt, *, response_format, **kwargs):
        if "json_schema" in response_format:
            raise tj.CompletionUnavailable("length")
        import re
        assert re.fullmatch(response_format["guided_regex"], "[0,1,0]")
        assert not re.fullmatch(response_format["guided_regex"], "[0,1]")
        return "[0,1,0]"

    monkeypatch.setattr(tj, "cached_complete", answer)
    assert tj.judged_bits(client, "rubric", 3) == [0, 1, 0]
