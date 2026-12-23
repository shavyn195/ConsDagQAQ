"""HIR 规则验证器：IFEval 原版指令与 IFBench 指令混用时都要能判定（HIR 的 ifeval_like 行同时含两套指令）。"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1].parent))
from ccopd.verifier import check_response, verify_response  # noqa: E402


def test_mixed_ifeval_and_ifbench_ids():
    gt = {"instruction_id_list": ["keywords:existence", "count:conjunctions"],  # 前者原版 IFEval，后者 IFBench
          "kwargs": [{"keywords": ["forest"]}, {"small_n": 3}]}
    good = "I walked through the forest and I was happy and calm and tired."
    bad = "I walked through the park."
    assert check_response(good, gt, "ifeval_like")["n_instr"] == 2
    r_good, r_bad = verify_response(good, gt, "ifeval_like"), verify_response(bad, gt, "ifeval_like")
    assert r_good in (0.0, 1.0) and r_bad == 0.0  # bad 缺关键词 forest，必不通过
    assert check_response("x", gt, "llm_checker") is None
    assert check_response("x", {"instruction_id_list": [], "kwargs": []}, "ifeval_like") is None


def test_llm_checker_uses_deepseek_and_fails_closed_without_key():
    import os
    import ccopd.verifier as verifier

    class FakeJudge:
        model = "deepseek-v4-pro"
        base_url = "https://unit.test"

        def complete(self, prompt, **kwargs):
            assert "task context" in prompt and "criterion one" in prompt and "criterion two" in prompt
            return "[1,0]"

    gt = {"checker": ["criterion one", "criterion two"], "functions": []}
    old = os.environ.pop("DEEPSEEK_API_KEY", None)
    old_cache = os.environ.get("TONGYI_JUDGE_CACHE")
    try:
        verifier._deepseek_judge = None
        assert check_response("answer", gt, "llm_checker", prompt="task context") is None
        os.environ["DEEPSEEK_API_KEY"] = "unit-test-key"
        cache_dir = tempfile.TemporaryDirectory()
        os.environ["TONGYI_JUDGE_CACHE"] = str(Path(cache_dir.name) / "cache.sqlite3")
        verifier._deepseek_judge = FakeJudge()
        assert check_response("answer", gt, "llm_checker", prompt="task context") == {"pass_all": 0, "n_instr": 2, "n_pass": 1}
    finally:
        verifier._deepseek_judge = None
        os.environ.pop("DEEPSEEK_API_KEY", None)
        if old_cache is None:
            os.environ.pop("TONGYI_JUDGE_CACHE", None)
        else:
            os.environ["TONGYI_JUDGE_CACHE"] = old_cache
        if old is not None:
            os.environ["DEEPSEEK_API_KEY"] = old
        if "cache_dir" in locals():
            cache_dir.cleanup()
