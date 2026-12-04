# Actual multi-constraint omissions in saved v6 compiler predictions

Frozen CPU-only audit, registered 2026-11-28 before calculating outcomes.

## Question

The leave-one-clause-out diagnostic found a deterministic planning boundary under an oracle deletion. This audit asks whether the same event occurs in the already-generated Qwen3-4B v6 predictions: the compiler emits a usable, non-empty strict subset of the gold action constraints; the planner preserves the default plan while satisfying that partial contract; and the plan violates at least one omitted gold clause.

This uses historical saved predictions only. It performs no generation, training, remote work, or GPU computation.

## Pre-outcome integrity correction

The first execution stopped at the seed-43 SHA-256 guard before any records or outcomes were calculated. The config hash had a one-character transcription error. It was corrected to `6592abda03f2629b8b63b5dd1c6cc2bdbff7b33b1f5e1e375e393366337a1b94`, matching the saved file and both contemporaneous recovery receipt/completion manifests. Dataset and other seed hashes matched. No prediction file was changed; the audit output directory was not created. This correction was recorded before the first completed analysis.

## Frozen population and matching

Use `data/processed_v6/test_struct_ho.jsonl`. Select the single canonical explicit row from each group with at least two gold constraints: 170 groups (137 with two clauses and 33 with three). Evaluate the saved predictions from v6 4B training seeds 42, 43, and 44, giving 510 task-group/model-seed records. The paired implicit and none variants are not additional primary units.

Clause action-core matching uses the existing `run_e1.core_key` (type plus parameters) as a multiset. Evidence span, state, severity, and scope are not used for this comparison. A “valid incomplete contract” must pass the existing strict parser, contain at least one clause, have every clause accepted by the symbolic planner, and be a strict core-subset of the row's gold contract. Missing clauses with extra or mismatched predicted clauses are reported separately, not counted as pure omission.

The primary event requires that the existing planner, given only the model-predicted clauses, returns the unchanged default plan; the independent checker confirms that plan completes the task and satisfies all predicted clauses; and the same checker finds at least one violation against the full gold contract. Gold is used only for outcome assessment, never for prediction or planning.

## Analysis and limits

Report all three model seeds, clause types, invalid/empty/non-subset outputs, partial-plan safety, and all 510 denominators. Bootstrap task groups 10,000 times, preserving the three model-seed outcomes within each group. The three model seeds are a fixed, small set; the group interval is conditional on this synthetic test population and is not a training-seed stability claim.

The outputs come from an already exposed synthetic benchmark. This analysis estimates neither natural production error prevalence nor real-user behavior, and it is not an independent confirmation set. The core match intentionally treats parameter mismatches as unmatched clauses; those are not labeled pure omissions. A positive result would establish that the mechanism occurs in these saved model outputs under the project's symbolic evaluator, not that it is common in deployment or novel for CCF-B. A zero result would stop this specific mechanism branch on this frozen population.
