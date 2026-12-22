import pytest

from common.official_benchmarks import (cfbench_score, complexbench_score, followbench_score,
                                        instruction_score, score_samples, table_score)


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


def test_cfbench_official_metric_contract_with_replacement_judge():
    class FakeJudge:
        model = "qwen-max-test"

        def complete(self, prompt, **kwargs):
            assert "[用户指令]" in prompt and "[参考答案]" in prompt and "[模型答案]" in prompt
            return "primary criterion\t1\n\nsecondary criterion\t0"

    row = {"prompt": "do task", "gold": "gold", "criteria": [["primary criterion", "主需"],
                                                                     ["secondary criterion", "次需"]]}
    result = cfbench_score(row, "answer", judge=FakeJudge())
    assert result["CSR"] == .5 and result["ISR"] == 0 and result["PSR"] == 0
    with pytest.raises(ValueError):
        cfbench_score(row, "answer", judge=type("BadJudge", (), {"model": "bad", "complete": lambda *_a, **_k: "yes"})())


def test_complexbench_and_followbench_judge_contracts():
    class FakeJudge:
        model = "qwen-max-test"
        def complete(self, prompt, **kwargs):
            assert "[Task and constraints]" in prompt and "[Response]" in prompt
            return "[1, 0]" if "Use a title" in prompt else "[1]"

    complex_row = {"instruction_en": "Write a report", "scoring_questions": [
        {"question_en": "Use English"}, {"question_en": "Use a title", "dep": [0]}]}
    complex_score = complexbench_score(complex_row, "A report", FakeJudge())
    assert complex_score["criterion_scores"] == [1, 0]
    assert complex_score["dependent_scores"] == [1, 0]
    follow_row = {"level": 1, "evolve_instructions": ["Summarize.", "Summarize in one sentence."],
                  "instruction": "Summarize in one sentence."}
    follow_score = followbench_score(follow_row, "A short summary.", FakeJudge())
    assert follow_score["pass_all"] == 1 and follow_score["level"] == 1
