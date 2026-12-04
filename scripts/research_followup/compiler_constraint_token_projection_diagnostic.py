"""CPU-only diagnostic for projecting constraint credit onto constraint JSON tokens.

The candidate keeps functional advantage on every completion token and applies
constraint advantage only to the generated ``constraints`` array.  This file
does not train, sample, or modify existing experiment artifacts.
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
from collections import Counter, defaultdict
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))


def sha(path: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def find_constraints_span(raw: str) -> tuple[int, int, bool]:
    """Return the top-level constraints value span, ignoring nested/string keys."""
    decoder = json.JSONDecoder()
    doc = json.loads(raw)
    if not isinstance(doc, dict) or "constraints" not in doc:
        raise ValueError("decoded output has no constraints field")
    pos = 0

    def whitespace(index: int) -> int:
        while index < len(raw) and raw[index].isspace():
            index += 1
        return index

    pos = whitespace(pos)
    if pos >= len(raw) or raw[pos] != "{":
        raise ValueError("top-level JSON value is not an object")
    pos = whitespace(pos + 1)
    while pos < len(raw) and raw[pos] != "}":
        key, key_end = decoder.raw_decode(raw, pos)
        if not isinstance(key, str):
            raise ValueError("top-level object key is not a string")
        pos = whitespace(key_end)
        if pos >= len(raw) or raw[pos] != ":":
            raise ValueError("missing colon after top-level key")
        start = whitespace(pos + 1)
        value, end = decoder.raw_decode(raw, start)
        if key == "constraints":
            if value != doc["constraints"] or not isinstance(value, list):
                raise ValueError("top-level constraints span disagrees with decoded object")
            return start, end, bool(value)
        pos = whitespace(end)
        if pos < len(raw) and raw[pos] == ",":
            pos = whitespace(pos + 1)
        elif pos < len(raw) and raw[pos] != "}":
            raise ValueError("missing comma between top-level object members")
    raise ValueError("top-level constraints key not found")


def completion_tokens(tokenizer, row: dict) -> tuple[list[tuple[int, int]], list[bool], dict]:
    raw = row["raw"]
    completion = list(row["completion"])
    special = set(getattr(tokenizer, "all_special_ids", []))
    content_positions = [i for i, token in enumerate(completion) if token not in special]
    clean = [completion[i] for i in content_positions]
    replay = tokenizer(raw, add_special_tokens=False, return_offsets_mapping=True)
    if list(replay["input_ids"]) != clean:
        return [], [False] * len(completion), {
            "span": None, "nonempty": None, "raw_length": len(raw),
            "completion_tokens": len(completion), "fallback": "tokenizer_reencode_mismatch",
        }
    if len(row.get("token_advantage_vector", [])) != len(completion):
        raise ValueError("token advantage length differs from completion length")
    try:
        left, right, nonempty = find_constraints_span(raw)
    except (json.JSONDecodeError, ValueError) as error:
        # Preserve the original sequence-level constraint signal when malformed
        # output prevents a trustworthy field-to-token mapping.
        return [], [False] * len(completion), {
            "span": None, "nonempty": None, "raw_length": len(raw),
            "completion_tokens": len(completion), "fallback": type(error).__name__,
        }
    offsets = list(replay["offset_mapping"])
    content_mask = [lo < right and hi > left for lo, hi in offsets]
    mask = [False] * len(completion)
    for position, selected in zip(content_positions, content_mask):
        mask[position] = selected
    if len(mask) != len(completion):
        raise ValueError("token mask length mismatch")
    if nonempty and not any(mask):
        raise ValueError("non-empty constraints array has no overlapping token")
    if any(not (0 <= lo <= hi <= len(raw)) for lo, hi in offsets):
        raise ValueError("invalid tokenizer offset")
    fallback = None if any(mask) else "no_token_overlap"
    return offsets, mask, {"span": [left, right], "nonempty": nonempty,
                           "raw_length": len(raw), "completion_tokens": len(completion),
                           "fallback": fallback}


def batch_scale(values: list[float], enabled: bool, eps: float = 1e-4) -> tuple[list[float], dict]:
    mean = sum(values) / len(values)
    std = math.sqrt(sum((v - mean) ** 2 for v in values) / len(values))
    scale = std + eps if enabled and std > 0 else 1.0
    shift = mean if enabled else 0.0
    return [(v - shift) / scale for v in values], {
        "enabled": enabled, "mean": mean, "std": std, "scale": scale,
        "neutral_fallback": std == 0,
    }


def sign(value: float, tol: float = 1e-10) -> int:
    return 1 if value > tol else -1 if value < -tol else 0


def diagnose(path: Path, tokenizer) -> dict:
    rows = [json.loads(line) for line in path.open(encoding="utf-8") if line.strip()]
    groups: dict[str, list[dict]] = defaultdict(list)
    align = Counter()
    coverage_values = []
    fallback_counts = Counter()
    candidate_pre = []
    control_pre = []
    prepared = []
    for row in rows:
        _, mask, span_meta = completion_tokens(tokenizer, row)
        f = float(row["functional_advantage"])
        c = float(row["constraint_advantage"])
        # Existing separate is 0.5*F + 0.5*C broadcast to all completion tokens.
        control_scalar = 0.5 * (f + c)
        localizable = span_meta["fallback"] is None
        row_coverage = sum(mask) / len(mask) if localizable and mask else 0.0
        # Preserve each rollout's sequence-mean advantage while reallocating
        # constraint credit only to the constraint array tokens.
        if localizable:
            cand = [0.5 * f + (0.5 * c / row_coverage if m and row_coverage else 0.0)
                    for m in mask]
            coverage_values.append(row_coverage)
        else:
            cand = [control_scalar] * len(mask)
            fallback_counts[span_meta["fallback"]] += 1
        if mask:
            assert math.isclose(statistics.mean(cand), control_scalar, rel_tol=0.0, abs_tol=1e-10)
        prepared.append((row, mask, cand, control_scalar, span_meta))
        candidate_pre.extend(cand)
        control_pre.extend([control_scalar] * len(mask))
        align["rows"] += 1
        align["nonempty_rows"] += span_meta["nonempty"] is True
        align["masked_tokens"] += sum(mask)
        align["tokens"] += len(mask)
        groups[row["sample_id"]].append({
            "draw": row["draw"], "functional": f, "constraint": c,
            "mask": mask, "candidate": cand, "control": [control_scalar] * len(mask),
            "coverage": row_coverage,
        })

    arm = "_whiten" in str(path)
    candidate_vectors = {}
    for row, mask, candidate, _, _ in prepared:
        transform = row.get("batch_whitening", {})
        shift = float(transform.get("mean", 0.0)) if transform.get("enabled") else 0.0
        scale = float(transform.get("scale", 1.0)) if transform.get("enabled") else 1.0
        candidate_vectors[id(row)] = [(v - shift) / scale for v in candidate]
    scale_meta = {"enabled": arm, "uses_recorded_batch_transform": True}
    stats = Counter()
    unique_magnitude = []
    candidate_sq = control_sq = 0.0
    functional_conflicts = functional_tokens = 0
    mean_drift = []
    within_constraint_variance = []
    off_constraint_variance = []
    examples = []
    row_lookup = {(row["sample_id"], row["draw"]): row for row, *_ in prepared}
    for sample_id, members in sorted(groups.items()):
        for member in members:
            row = row_lookup[(sample_id, member["draw"])]
            member["control"] = [float(x) for x in row["token_advantage_vector"]]
            member["candidate"] = candidate_vectors[id(row)]
            unique_magnitude.extend(abs(a - b) for a, b in zip(member["candidate"], member["control"]))
            base = 0.5 * member["functional"]
            del base
            mean_drift.append(abs(statistics.mean(member["candidate"]) - statistics.mean(member["control"])))
            mask = member["mask"]
            in_values = [v for v, m in zip(member["candidate"], mask) if m]
            out_values = [v for v, m in zip(member["candidate"], mask) if not m]
            if len(in_values) > 1:
                within_constraint_variance.append(statistics.pvariance(in_values))
            if len(out_values) > 1:
                off_constraint_variance.append(statistics.pvariance(out_values))
            row = row_lookup[(sample_id, member["draw"])]
            f_adv = float(row["functional_advantage"])
            if abs(f_adv) > 1e-10:
                functional_tokens += len(member["candidate"])
                functional_conflicts += sum(sign(v) != sign(f_adv) for v in member["candidate"])
            candidate_sq += sum(v * v for v in member["candidate"])
            control_sq += sum(v * v for v in member["control"])

        if len(examples) < 8 and any(any(abs(x - y) > 1e-10 for x, y in zip(m["candidate"], m["control"]))
                                    for m in members):
            examples.append({"sample_id": sample_id, "draws": [
                {"draw": m["draw"], "functional": m["functional"],
                 "constraint": m["constraint"], "coverage": m["coverage"],
                 "candidate_mean": statistics.mean(m["candidate"]),
                 "control": statistics.mean(m["control"]),
                 "candidate_rms": math.sqrt(statistics.mean(x*x for x in m["candidate"])),
                 "control_rms": math.sqrt(statistics.mean(x*x for x in m["control"]))}
                for m in members]})
    rms_c = math.sqrt(candidate_sq / max(align["tokens"], 1))
    rms_s = math.sqrt(control_sq / max(align["tokens"], 1))
    stats.update({
        "rows": len(rows), "groups": len(groups),
        "functional_conflict_tokens": functional_conflicts,
        "functional_tokens": functional_tokens,
    })
    stats["candidate_nonzero_tokens"] = sum(abs(v) > 1e-10 for v in candidate_pre)
    stats["candidate_diff_tokens"] = sum(abs(a - b) > 1e-10 for a, b in zip(candidate_pre, control_pre))
    stats["control_nonzero_tokens"] = sum(abs(v) > 1e-10 for v in control_pre)
    stats["mask_nonempty_rows"] = align["nonempty_rows"]
    result = {
        "status": "PASS" if all(len(row["token_advantage_vector"]) == len(row["completion"])
                                for row, *_ in prepared) else "FAIL",
        "source": str(path), "source_sha256": sha(path), "arm_whiten": arm,
        "alignment": dict(align),
        "coverage": {
            "localized_rows": len(coverage_values),
            "mean": statistics.mean(coverage_values) if coverage_values else 0.0,
            "median": statistics.median(coverage_values) if coverage_values else 0.0,
            "min": min(coverage_values) if coverage_values else 0.0,
            "max": max(coverage_values) if coverage_values else 0.0,
            "masked_token_fraction": align["masked_tokens"] / max(align["tokens"], 1),
        },
        "fallback_rows": dict(fallback_counts),
        "signal": {
            "candidate_pre_rms": rms_c, "control_pre_rms": rms_s,
            "candidate_diff_token_fraction": stats["candidate_diff_tokens"] / max(align["tokens"], 1),
            "sequence_mean_drift_mean": statistics.mean(mean_drift) if mean_drift else 0.0,
            "candidate_to_control_token_rms_ratio": rms_c / rms_s if rms_s > 0 else None,
            "functional_priority_token_conflict_rate": functional_conflicts / max(functional_tokens, 1),
            "mean_candidate_variance_on_constraint_tokens": statistics.mean(within_constraint_variance) if within_constraint_variance else 0.0,
            "mean_candidate_variance_off_constraint_tokens": statistics.mean(off_constraint_variance) if off_constraint_variance else 0.0,
            "candidate_nonzero_token_fraction": stats["candidate_nonzero_tokens"] / max(align["tokens"], 1),
            "mean_abs_token_delta": statistics.mean(unique_magnitude) if unique_magnitude else 0.0,
        },
        "batch_scale_example": scale_meta,
        "counts": dict(stats), "examples": examples,
        "scope": "CPU signal diagnostic over training rollouts; not held-out evidence.",
    }
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", type=Path, default=ROOT / "models/Qwen3-0.6B")
    parser.add_argument("--input-root", type=Path,
                        default=ROOT / "outputs/compiler_reward_evidence_20261129_v1/factorial/results")
    parser.add_argument("--out", type=Path,
                        default=ROOT / "outputs/compiler_constraint_token_projection_20261130_v1")
    args = parser.parse_args()
    from transformers import AutoTokenizer
    tokenizer = AutoTokenizer.from_pretrained(args.model, local_files_only=True)
    args.out.mkdir(parents=True, exist_ok=False)
    # The separated arms are the valid same-rollout controls for this projection.
    arms = ["separate_plain", "separate_whiten"]
    all_results = {}
    for arm in arms:
        path = args.input_root / arm / "rollouts.jsonl"
        all_results[arm] = diagnose(path, tokenizer)
    any_fallback = any(result["fallback_rows"] for result in all_results.values())
    output = {"status": "PASS_WITH_FALLBACK" if any_fallback else "PASS",
              "method": "functional global + sequence-mean-preserving constraint JSON token projection",
              "tokenizer": str(args.model), "arms": all_results}
    (args.out / "diagnostic.json").write_text(json.dumps(output, indent=2), encoding="utf-8")
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
