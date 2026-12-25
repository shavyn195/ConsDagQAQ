"""Adapters for released rubric, extraction and aggregation programs. Only the API is replaced."""
import ast
import re
from functools import lru_cache

from common.official_benchmarks import BENCHMARKS, load_module
from common.tongyi_judge import benchmark_judge, benchmark_model, JudgeParseError, cached_complete, CompletionUnavailable


def answer(prompt, judge, parse):
    for retry in range(3):
        request = prompt + (f"\nAttempt {retry+1}: strictly follow the required output format." if retry else "")
        try:
            raw = judge.complete(request) if judge else cached_complete(benchmark_judge(), request)
            return parse(raw.strip())
        except (SyntaxError, ValueError, IndexError, TypeError, CompletionUnavailable):
            if retry == 2:
                raise JudgeParseError("Malformed judge output, no score assigned") from None


def binary(scores):
    return {"pass_all": int(all(scores)), "n_instr": len(scores), "n_pass": sum(scores),
            "criterion_scores": scores, "judge_model": benchmark_model()}


@lru_cache(None)
def info_prompt():
    source = (BENCHMARKS / "InfoBench/evaluation.py").read_text(encoding="utf-8")
    return next(ast.literal_eval(n.value) for n in ast.parse(source).body
                if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) == "SYS_MSG")


def info_score(example, response, judge=None):
    prefix = info_prompt()
    if example["input"]:
        prefix += '\n\nInput:\n"' + example["input"] + '"'
    prefix += '\n\nGenerated Text:\n"' + response + '"\n\nQuestion:\n'

    history, bits = [], []
    client = judge or benchmark_judge()
    if not example["decomposed_questions"]:
        raise ValueError("No InfoBench questions")
    for q in example["decomposed_questions"]:
        question = (prefix if not history else "") + q + "\n"
        for attempt in range(3):
            text = question + (f"\nAttempt {attempt+1}: answer only YES or NO." if attempt else "")
            # Never append malformed completions or mutate a previously submitted payload.
            options = {"history": list(history)}
            try:
                raw = (client.complete(text, **options) if judge else cached_complete(client, text, **options))
            except CompletionUnavailable:
                continue
            first = re.match(r"^(yes|no)\b", raw.strip(), re.I)
            choices = set(re.findall(r"\b(YES|NO)\b", raw.upper()))
            if first or len(choices) == 1:
                decision = first[1].upper() if first else next(iter(choices))
                bits.append(int(decision == "YES"))
                history.extend([{"role":"user", "content":text}, {"role":"assistant", "content":raw}])
                break
        else:
            raise JudgeParseError("Malformed InfoBench answer after three attempts")
    return {**binary(bits), "judge_protocol": "infobench_multiturn_v10"}


def complex_score(example, response, judge=None):
    base = BENCHMARKS / "complex_upstream/evaluation"
    evaluator = load_module(str(base / "prompts/RAL_evaluator.py"))
    extractor = load_module(str(base / "prompts/RAL_extractor.py"))
    rules = load_module(str(base / "rule_based_evaluation.py"), (), ("con_rule",))
    direct = []
    task, text = example["instruction_en"], response[:4000] or "None"

    def parse(raw):
        matched = re.findall("答案：([是否])", raw)
        if len(matched) == 1:
            return int(matched[0] == "是")
        if ("是" in raw) != ("否" in raw):
            return int("是" in raw)
        raise ValueError
    for q in example["scoring_questions"]:
        rule = q["rule"]
        if rule is None:
            prompt = evaluator.EVALUATION_PROMPT.format(input=task, output=text, question=q["question_en"])
            direct.append(answer(prompt, judge, parse))
        else:
            template = extractor.EXTRACTION_PROMPT_EACH if "each" in rule else extractor.EXTRACTION_PROMPT
            prompt = template.format(instruction=task, response=text, question=q["question_en"])
            extracted = answer(prompt, judge, str)
            _, spans = rules.preprocess(text, extracted)
            direct.append(int(bool(rules.decompose_judge(rule, spans))))
    effective = [int(direct[i] and all(direct[k] for k in q["dep"]))
                 for i, q in enumerate(example["scoring_questions"])]
    return {**binary(effective), "criterion_scores": direct, "dependent_scores": effective}


RULE_SOURCES = {"E2E", "WIKIEVENTS", "CONLL2003", "text_editing", "cnn_dailymail", "xsum", "samsum",
                "gigaword", "arxiv", "BBH_logical", "BBH_time", "self_made_space", "gsm_8k"}


def follow_score(example, response, judge=None):
    base = BENCHMARKS / "follow_upstream/code"
    rules = load_module(str(base / "rule_based_evaluation.py"), (), ("utils",))
    level, category, source = int(example["level"]), example.get("suite", example["category"]), example["source"]
    ident = int(example["example_id"])
    backend = "rules"
    if category == "example":
        value = rules.check_match(example["target"].replace("{instruction}\n", ""), response)
    elif source in RULE_SOURCES:
        value = getattr(rules, "rule_evaluation_" + source)(response, example["target"], level)
    elif category == "format" and ident in (22, 30):
        value = rules.rule_evaluation_format(response, ident, level)
    else:
        module = load_module(str(base / "gpt4_based_evaluation.py"), (), ("utils", "rule_based_evaluation"))
        path = example["evolve_instructions"]
        if len(path) != level + 1 or category not in ("format", "content", "situation", "mixed", "style"):
            raise ValueError("Invalid FollowBench evolution")
        prompt = getattr(module, category + "_evaluation_prompt")(path, response)

        def parse(raw):
            last = raw.strip(chr(96)).strip().splitlines()[-1]
            if level == 1 and last in ("YES", "NO"):
                return [int(last == "YES")]
            found = re.search(r"\[.*\]", last)
            if not found:
                raise ValueError
            decisions = ast.literal_eval(found.group())
            if not isinstance(decisions, list) or len(decisions) != level or any(
                    s not in ("YES", "NO", "PARTIAL", "MAYBE", "UNKNOWN", "N/A") for s in decisions):
                raise ValueError
            return [int(s == "YES") for s in decisions]
        bits = answer(prompt, judge, parse)
        return {**binary(bits), "level": level, "soft": sum(bits) / level, "backend": benchmark_model()}
    return {"pass_all": int(bool(value)), "level": level, "soft": float(bool(value)), "backend": backend}


def follow_metrics(group, *, require_complete=False):
    by_level, trajectories = {}, {}
    for row in group:
        key, level = row["id"].rsplit(":", 1)
        trajectories.setdefault(key, {})[int(level)] = row["pass_all"]
        by_level.setdefault(level, []).append(row)
    def rates(rows):
        return {"HSR": sum(r["pass_all"] for r in rows) / len(rows),
                "SSR": sum(r.get("soft", 0) for r in rows) / len(rows)}
    # CSL is the length of the successful prefix of the five-level trajectory.
    lengths = [next((level - 1 for level in range(1, 6) if not path.get(level)), 5)
               for path in trajectories.values() if not require_complete or set(path) == set(range(1, 6))]
    return {**rates(group), "CSL": sum(lengths) / len(lengths) if lengths else None, "n_trajectories": len(lengths),
            "by_level": {l: rates(rows) for l, rows in by_level.items()}}
