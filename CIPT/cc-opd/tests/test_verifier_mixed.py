"""HIR 规则验证器：IFEval 原版指令与 IFBench 指令混用时都要能判定（HIR 的 ifeval_like 行同时含两套指令）。"""
import sys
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
