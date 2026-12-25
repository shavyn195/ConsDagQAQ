"""Thin adapters around released scorers; never substitute a local heuristic."""
from __future__ import annotations

import copy
import os
from common.tongyi_judge import benchmark_judge, benchmark_model
import re
from functools import lru_cache
import importlib.util
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
BENCHMARKS = ROOT / "data/raw/benchmarks"
RTT = BENCHMARKS / "rtt/Benchmark"


@lru_cache(maxsize=None)
def load_module(path: str, extra_paths: tuple[str, ...] = (), isolate: tuple[str, ...] = ()):
    source = Path(path).resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Official scorer unavailable: {source}; run prepare_benchmarks.py first")
    old_path = sys.path[:]
    affected = lambda name: any(name == p or name.startswith(p + ".") for p in isolate)
    saved = {k: v for k, v in list(sys.modules.items()) if affected(k)}
    for k in saved:
        del sys.modules[k]
    name = "_official_" + source.parent.name + "_" + source.stem
    spec = importlib.util.spec_from_file_location(name, source)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    try:
        sys.path[:0] = [str(source.parent), *extra_paths]
        spec.loader.exec_module(mod)
    finally:
        sys.path[:] = old_path
        for k in list(sys.modules):
            if affected(k):
                del sys.modules[k]
        sys.modules.update(saved)
    return mod


def instruction_score(example: dict, response: str, benchmark: str) -> dict:
    import nltk
    local_nltk = str(ROOT / "third_party/nltk_data")
    if local_nltk not in nltk.data.path:
        nltk.data.path.insert(0, local_nltk)
    if benchmark == "ifeval":
        base = ROOT / "third_party/IFEval/instruction_following_eval"
        if not (base / "evaluation_lib.py").is_file():
            base = RTT / "instruction_following_eval"
        # The upstream module imports `instruction_following_eval.*`; its parent
        # directory, rather than the package directory itself, must be importable.
        lib = load_module(str(base / "evaluation_lib.py"), (str(base.parent),))
    elif benchmark == "ifbench":
        lib = load_module(str(RTT / "IFBench/evaluation_lib.py"), (),
                          ("instructions", "instructions_util", "instructions_registry"))
    else:
        raise ValueError(benchmark)
    inp = lib.InputExample(key=example["key"], prompt=example["prompt"],
                           instruction_id_list=copy.deepcopy(example["instruction_id_list"]), kwargs=copy.deepcopy(example["kwargs"]))
    result = lib.test_instruction_following_strict(inp, {inp.prompt: response})
    return {"pass_all": int(result.follow_all_instructions), "n_instr": len(result.follow_instruction_list),
            "n_pass": sum(result.follow_instruction_list)}


def muldimif_module():
    base = ROOT / "third_party/cc_opd/benchmarks/MulDimIF/Code"
    if not (base / "evaluation/evaluation.py").is_file():
        base = RTT / "MulDimIF/Code"
    return load_module(str(base / "evaluation/evaluation.py"), (str(base),), ("scripts", "utils"))


def table_score(ground_truth: dict, response: str) -> dict:
    """Use the same official constraint classes as MulDimIF / HIR tables."""
    module = muldimif_module()
    if not ground_truth.get("constraints"):
        raise ValueError("No table constraints")
    # Instantiate/resolve even for an empty answer: unsupported labels must fail loudly.
    checkers = [(module.get_instance(f"{c[0]}_{c[1]}"), c[-1]) for c in ground_truth["constraints"]]
    results = [bool(response.strip()) and bool(checker.check(rule, response)) for checker, rule in checkers]
    return {"pass_all": int(all(results)), "n_instr": len(results), "n_pass": sum(results)}


def naturalplan_score(example: dict, response: str) -> dict:
    lib = load_module(str(ROOT / "data/raw/benchmarks/natural-plan/evaluate_meeting_planning.py"))
    start, time = example["constraints"][0]
    constraints = lib.process_constraints(example["constraints"][1:])
    # The released validator prints invalid-step diagnostics; retain these in logs.
    score = lib.validator_from_text(lib.parse_text_plan(response), constraints, start, time, example["dist_matrix"])
    gold = lib.validator_from_text(example["golden_plan"], constraints, start, time, example["dist_matrix"])
    return {"pass_all": int(score == gold), "valid_meetings": score, "optimal_meetings": gold}


# Legacy diagnostic helpers for old v5 reports only. The official_eval_v6
# scoring path dispatches to released_judges.complex_score / follow_score.
def _judge_binary_criteria(prompt: str, response: str, criteria: list[str], judge=None) -> list[int]:
    """Score a fixed ordered rubric with the configured Tongyi replacement judge."""
    if not criteria:
        raise ValueError("At least one scoring criterion is required")
    cache_api_judge = judge is None
    if judge is None:
        from common.tongyi_judge import cached_complete
        judge = benchmark_judge()
    rubric = "\n".join(f"{i + 1}. {criterion}" for i, criterion in enumerate(criteria))
    judge_prompt = (
        "You are evaluating whether a response satisfies a fixed rubric. Judge each criterion independently. "
        "Return only a JSON array of integers, one 0 or 1 for each criterion, in the same order. "
        "Use 1 only when the response satisfies the criterion.\n\n"
        f"[Task and constraints]\n{prompt}\n\n[Response]\n{response}\n\n"
        f"[Rubric]\n{rubric}\n\n[JSON decisions]"
    )
    if cache_api_judge:
        from common.tongyi_judge import parse_binary_criteria
        raw = cached_complete(judge, judge_prompt, max_tokens=max(128, 32 * len(criteria)))
        return parse_binary_criteria(raw, len(criteria))
    from common.tongyi_judge import parse_binary_criteria
    raw = judge.complete(judge_prompt, temperature=0.0, max_tokens=max(128, 32 * len(criteria)))
    return parse_binary_criteria(raw, len(criteria))


def complexbench_score(example: dict, response: str, judge=None) -> dict:
    questions = example.get("scoring_questions")
    if not isinstance(questions, list) or not questions:
        raise ValueError("ComplexBench row has no scoring questions")
    criteria = [str(item.get("question_en") or item["question"]) for item in questions]
    direct = _judge_binary_criteria(example.get("instruction_en", ""), response, criteria, judge)
    effective = list(direct)
    for index, question in enumerate(questions):
        if any(dep < 0 or dep >= len(direct) or not direct[dep] for dep in question.get("dep", [])):
            effective[index] = 0
    return {"pass_all": int(all(effective)), "n_instr": len(effective), "n_pass": sum(effective),
            "criterion_scores": direct, "dependent_scores": effective,
            "judge_model": getattr(judge, "model", benchmark_model()),
            "scorer_substitution": f"{benchmark_model()} for author closed judge; rule/extraction mix not reproduced"}


def followbench_score(example: dict, response: str, judge=None) -> dict:
    """Tongyi substitute for FollowBench's GPT-4 incremental constraint judge.

    The rubric follows the released evolution path: each level asks about the
    newly added constraint only. Aggregate values are explicitly named as
    judge-substitution metrics; the released rule-based HSR/SSR split is not
    claimed here.
    """
    evolution = example.get("evolve_instructions")
    level = int(example.get("level", 0))
    if not isinstance(evolution, list) or level < 1 or len(evolution) not in (level, level + 1):
        raise ValueError("FollowBench row has an invalid evolution path")
    if len(evolution) == level + 1:
        previous, current = evolution[level - 1], evolution[level]
    elif level == 1:
        previous, current = "(no baseline instruction supplied)", evolution[0]
    else:
        previous, current = evolution[level - 2], evolution[level - 1]
    criterion = f"Satisfy the constraint(s) added between these two instructions: {previous} -> {current}"
    decision = _judge_binary_criteria(
        f"Instruction before the new constraint:\n{previous}\n\n"
        f"Instruction after adding the new constraint:\n{current}\n\nResponse:\n{response}",
        response, [criterion], judge)[0]
    return {"pass_all": decision, "n_instr": 1, "n_pass": decision,
            "level": level, "judge_model": getattr(judge, "model", benchmark_model()),
            "scorer_substitution": f"{benchmark_model()} incremental judge; not official GPT-4 HSR/SSR"}


def cfbench_score(example: dict, response: str, judge=None) -> dict:
    """CFBench official per-criterion prompt/CSR/ISR/PSR, with a replaceable judge."""
    criteria = example.get("criteria")
    if not isinstance(criteria, list) or not criteria:
        raise ValueError("CFBench row has no criteria")
    cache_api_judge = judge is None
    if judge is None:
        from common.tongyi_judge import cached_complete
        judge = benchmark_judge()
    rubric = "\n\n".join(str(item[0]) for item in criteria)
    prompt = f'''我想让你扮演一个质量评估器的角色。你需要结合 [用户指令],[参考答案],[模型答案],[考察点]对于模型答案进行评估,按照0或1打分.
具体而言:[参考答案]和[模型答案]都是对[用户指令]的回复,[考察点]中定义了模型答案应该满足、需要被考察的点。你需要严格按照[考察点]中的每条考察点，对[于模型答案]进行打分。如果完全满足则为1，如果不满足则为0.
需要注意: [参考答案]如果为空,则[考察点]的满足不考虑[参考答案].
输出格式: 严格按照考察点的顺序，每行输出一条；每行输出考察点原文、一个制表符和 0 或 1，行间空一行。不要输出其他内容。

[用户指令]: {example['prompt']}

[参考答案]: {example.get('gold') or ''}

[模型答案]: {response}

[考察标准]: {rubric}

[你的评估]:'''
    from common.tongyi_judge import JudgeParseError, CompletionUnavailable
    if cache_api_judge and os.getenv("CC_BENCH_LOCAL") == "1" and os.getenv("CC_STRUCTURED_BITS") == "1":
        from common.tongyi_judge import judged_bits
        prompt = prompt[:prompt.index("输出格式:")] + (
            "输出格式: 严格按照考察点顺序，只输出由0或1组成的JSON数组，每个考察点对应一个整数。"
            + prompt[prompt.index("\n\n[用户指令]"):])
        decisions = judged_bits(judge, prompt, len(criteria))
    else:
        for attempt in range(3):
            suffix = "" if not attempt else f"\n第{attempt+1}次格式检查。每个考察点必须保留原文，用制表符分隔分数。"
            limit = min(4096, max(512, len(rubric) + 32 * len(criteria)))
            try:
                raw = (cached_complete(judge, prompt + suffix, max_tokens=limit) if cache_api_judge
                       else judge.complete(prompt + suffix, temperature=0.0, max_tokens=limit))
            except CompletionUnavailable:
                continue
            decisions = []
            # A criterion may itself span several lines. Match its full text in
            # order, including the tab before its score. Reject any trailing junk.
            chunks = [r"\s+".join(re.escape(t) for t in str(c[0]).split()) +
                      r"[ \r\n]*\t[ ]*([01])[ ]*" for c in criteria]
            match = re.fullmatch(r"\s*" + r"(?:\r?\n\s*)".join(chunks) + r"\s*", raw)
            if match:
                decisions = list(map(int, match.groups()))
            if len(decisions) == len(criteria):
                break
        else:
            raise JudgeParseError("Malformed CFBench judge response after three attempts")
    csr = sum(decisions) / len(decisions)
    primary = [decisions[i] for i, c in enumerate(criteria) if c[1] == "主需"]
    secondary = [decisions[i] for i, c in enumerate(criteria) if c[1] == "次需"]
    if not primary and not secondary:
        raise ValueError("CFBench criteria have no primary/secondary labels")
    if any(c[1] not in ("主需", "次需") for c in criteria):
        raise ValueError("Unknown CFBench criterion priority")
    if any(score == 0 for score in primary):
        psr = 0
    elif not primary:
        psr = int(csr > .8)
    elif not secondary:
        psr = 1
    else:
        psr = int(.5 + .5 * round(sum(secondary) / len(secondary), 2) > .8)
    return {"pass_all": int(all(decisions)), "n_instr": len(decisions), "n_pass": sum(decisions),
            "CSR": round(csr, 2), "ISR": int(all(decisions)), "PSR": psr,
            "judge_model": getattr(judge, "model", "injected")}


def score_samples(rows: list[dict], responses: list[dict], n_samples: int = 3) -> dict:
    """Average independent sample-pass rates; missing outputs remain failures."""
    if not rows or n_samples < 1:
        raise ValueError("Nonempty benchmark and positive n_samples required")
    if len({r["id"] for r in rows}) != len(rows) or len({r["benchmark"] for r in rows}) != 1:
        raise ValueError("Rows must have unique IDs and one benchmark")
    expected = {(r["id"], i) for r in rows for i in range(n_samples)}
    supplied = {}
    for r in responses:
        key = (r["id"], r["sample"])
        if key not in expected or key in supplied:
            raise ValueError(f"Unexpected/duplicate response identity: {key}")
        if not isinstance(r.get("response"), str):
            raise ValueError(f"Response must be a string: {key}")
        supplied[key] = r["response"]
    from .released_judges import info_score, complex_score, follow_score, follow_metrics
    from .planning_benchmarks import block_score, travel_score
    scored = []
    for row in rows:
        for sample in range(n_samples):
            key = (row["id"], sample)
            text = supplied.get(key, "").rsplit("</think>", 1)[-1].strip()
            name = row["benchmark"]
            from .tongyi_judge import JudgeParseError, JudgeContextLimit
            try:
                if key not in supplied or not text:
                    result = {"pass_all": 0}
                elif name in ("ifeval", "ifbench"):
                    result = instruction_score(row["source"], text, name)
                elif name == "muldimif":
                    result = table_score(row["source"], text)
                elif name == "naturalplan":
                    result = naturalplan_score(row["source"], text)
                elif name == "planbench":
                    result = block_score(row["source"], text)
                elif name == "travelplanner":
                    result = travel_score(row["source"], text)
                elif name == "infobench":
                    result = info_score(row["source"], text)
                elif name == "complexbench":
                    result = complex_score(row["source"], text)
                elif name == "followbench":
                    result = follow_score(row["source"], text)
                elif name == "cfbench":
                    result = cfbench_score(row["source"], text)
                else:
                    raise ValueError(f"No official scorer connected for {name}")
            except JudgeContextLimit:
                result = {"pass_all": 0, "judge_context_failure": True}
            except JudgeParseError:
                result = {"pass_all": 0, "judge_parse_failure": True}
            scored.append({"id": row["id"], "sample": sample, "difficulty": row["source"].get("difficulty"),
                           "missing": key not in supplied, **result})
    def mean(values):
        return sum(values) / len(values) if values and None not in values else None

    sources = {r["id"]: r["source"] for r in rows}
    def aggregate(groups):
        rates, detail, follow = [], [], []
        for group in groups:
            if name == "muldimif":
                levels = sorted({r["difficulty"] for r in group})
                rate = mean([mean([r["pass_all"] for r in group if r["difficulty"] == level]) for level in levels])
            else:
                rate = mean([r["pass_all"] for r in group])
            rates.append(rate)
            metrics = {}
            if name in ("infobench", "complexbench"):
                field = "decomposed_questions" if name == "infobench" else "scoring_questions"
                count = sum(len(sources[r["id"]][field]) for r in group)
                metrics["criteria_n"] = count
                metrics["criterion_accuracy"] = sum(r.get("n_pass", 0) for r in group) / count if count else None
            if name == "cfbench":
                metrics = {m: mean([r.get(m, 0) for r in group]) for m in ("CSR", "ISR", "PSR")}
            if name == "followbench":
                stats = follow_metrics(group, require_complete=True) if group else {}
                metrics = {m:stats.get(m) for m in ("HSR", "SSR", "CSL")}
                follow.append(stats)
            detail.append(metrics)
        result = {"sample_accuracy":rates, "accuracy":mean(rates)}
        if name in ("infobench", "complexbench"):
            result["sample_criteria_n"] = [d["criteria_n"] for d in detail]
            criterion = mean([d["criterion_accuracy"] for d in detail])
            if name == "infobench":
                result["DRFR"] = criterion
            else:
                result["complexbench_judge_metrics"] = {"criterion_accuracy":criterion,
                    "all_criteria_accuracy":result["accuracy"], "judge":benchmark_model()}
        if name in ("cfbench", "followbench"):
            key = "cfbench_metrics" if name == "cfbench" else "followbench_judge_metrics"
            result[key] = {m:mean([d[m] for d in detail]) for m in detail[0]}
        if follow:
            result["followbench_per_sample"] = follow
        return result

    groups = [[r for r in scored if r["sample"] == i] for i in range(n_samples)]
    valid = [[r for r in group if not r.get("judge_parse_failure")] for group in groups]
    result = {"n_prompts":len(rows), "n_samples":n_samples, "n_expected_outputs":len(expected),
              "n_missing":len(expected)-len(supplied), "rows":scored, **aggregate(valid)}
    if name in ("infobench", "cfbench", "followbench", "complexbench"):
        if name == "cfbench" and os.getenv("CC_BENCH_LOCAL") == "1" and os.getenv("CC_STRUCTURED_BITS") == "1":
            result["judge_output_format"] = "ordered_binary_json_schema"
        result["judge_context_failures"] = sum(bool(r.get("judge_context_failure")) for r in scored)
        result.update(judge_substitution=benchmark_model(), judge_protocol="released_multiturn_v10",
                      judge_parse_failures=sum(len(g)-len(v) for g,v in zip(groups,valid)),
                      sample_valid_n=[len(v) for v in valid],
                      aggregation="App.A.6 mean of sample rates, exclude judge parse failures only. Context overflows count as failures. CSL needs complete trajectories.")
        result.update({"full_denominator_"+key: value for key,value in aggregate(groups).items()})
    if name in ("travelplanner", "planbench"):
        result["decode_rate"] = sum(r.get("decoded", 0) for r in scored) / len(scored)
        result["pass_rate"] = result["accuracy"]
    return result
