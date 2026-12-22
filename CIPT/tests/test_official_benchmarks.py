import pytest

from common.official_benchmarks import instruction_score, score_samples, table_score


def test_official_rules_and_independent_sample_mean():
    source = {"key": 1, "prompt": "Say banana", "instruction_id_list": ["keywords:existence"],
              "kwargs": [{"keywords": ["banana"]}]}
    assert instruction_score(source, "banana", "ifeval")["pass_all"] == 1
    assert instruction_score(source, "apple", "ifeval")["pass_all"] == 0
    rows = [{"id": "one", "benchmark": "ifeval", "source": source}]
    result = score_samples(rows, [{"id": "one", "sample": 0, "response": "banana"}])
    assert result["accuracy"] == 1 / 3 and result["n_missing"] == 2
    # Passing one sample is not pass@3 / best-of-three reporting.
    assert result["sample_accuracy"] == [1, 0, 0]
    with pytest.raises(ValueError):
        score_samples(rows, [{"id": "wrong", "sample": 0, "response": "banana"}])
    with pytest.raises(ValueError):
        score_samples(rows * 2, [])


def test_missing_naturalplan_response_never_matches_zero_gold():
    row = {"id": "zero", "benchmark": "naturalplan", "source": {"golden_plan": []}}
    assert score_samples([row], [], 1)["accuracy"] == 0


def test_released_table_constraints_are_used_for_teacher():
    from ccopd.verifier import check_response
    gt = {"constraints": [["Length", "Words", "The response must contain no more than 3 words."]],
          "constraint_pattern": "Listing"}
    assert table_score(gt, "Hello world")["pass_all"] == 1
    assert table_score(gt, "one two three four")["pass_all"] == 0
    assert check_response("Hello world", gt, "constraint_table")["pass_all"] == 1
    with pytest.raises(ValueError):
        table_score({"constraints": [["bad", "bad", "anything"]]}, "")
