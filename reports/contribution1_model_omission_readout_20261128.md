# Saved v6 model outputs: incomplete-contract audit

## Decision

The pre-registered natural-output version of the oracle-deletion mechanism was not observed. Across the frozen 170 explicit multi-constraint task groups and three saved Qwen3-4B v6 seeds (510 model-group records), there were **zero valid incomplete contracts**, **zero false-preserve events**, and **zero plans that left the default plan unchanged**. The result stops this pure-omission branch on this population. It does not overturn the separate gold-clause deletion diagnostic: that diagnostic deliberately removes a gold clause and is not an estimate of model omission frequency.

## Frozen audit and integrity

The protocol and population were frozen in `contribution1_model_omission_protocol_20261128.md` before outcomes were calculated. The unit is one explicit row per group and saved seed; groups have two or three gold clauses (137 and 33 respectively). Clause matching is a multiset comparison of action core (`type` plus `params`).

The first execution stopped at the seed-43 SHA guard, before producing records or calculating outcomes. The config contained a one-character hash transcription error. Before the successful run, it was corrected against the saved prediction file and the recovery `receipt.json` and `completion.json`; no prediction or dataset file changed. The correction is documented in the protocol. The four focused tests passed.

The completed output is `outputs/contribution1_model_omission_20261128_v1/`. It contains 510 unique seed/sample records across all 170 groups, a summary, and provenance. Provenance input hashes matched the frozen dataset and all three saved predictions. Output SHA-256: `records.jsonl` `258e3049917e4f2afde9ef7656d7d6c9ef91a9fda2449f61bbda2893eb199bd4`; `summary.json` `87719b7d94e6f4184c906ef973ced03415fc12f6bd6a639c46d9f9cc0984f7cd`. Summary config SHA-256: `f5935f1809bfa5a41ec87b1f8d0dd64fa70be3442d95d9b32374c0b81ad0aa47`.

## Results

| Saved training seed | Records | Strict parse | All clauses usable | Exact action-core match | Valid incomplete | Default unchanged | Partial contract safe | Full-gold violations |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 42 | 170 | 170 | 170 | 166 | 0 | 0 | 170 | 2 |
| 43 | 170 | 170 | 169 | 168 | 0 | 0 | 169 | 1 |
| 44 | 170 | 170 | 170 | 168 | 0 | 0 | 170 | 0 |
| **Total** | **510** | **510** | **509** | **502** | **0** | **0** | **509** | **3** |

All eight non-exact records contained both a missing gold clause and an extra or mismatched predicted clause; none was a usable strict subset. They came from six task groups, with mismatch on more than one seed in two groups. The three unsafe full-gold plans occurred in two seeds and three groups. In each case the model's contract changed a clause's type/parameters, the planner changed the default, and the resulting plan violated a gold constraint. Similar type and parameter errors were already documented in `natural_privacy_loss_audit_20261126.md`; these three cases do not establish a new error mechanism or novelty claim.

The group bootstrap estimate for the pre-registered false-preserve event was 0/170 groups, with the protocol's conditional percentile interval [0, 0]. Since this resamples only the same exposed synthetic groups and the same three fixed training seeds, it is not a deployment-rate interval or a training-seed stability claim.

## Scope and next decision

The audit uses saved predictions on a previously exposed synthetic split. It establishes only that this exact pure-subset/default-preservation event did not occur in these 510 outputs under the project's parser, planner, and checker. It does not establish absence in natural requests, other model sampling settings, or production. The earlier 373/373 oracle-deletion diagnostic remains an intervention result, not evidence of natural model omissions.

The three unsafe plans and eight mixed-mismatch records merit preservation for error analysis, but they are too few and too post-selected to justify a new training run. The server was checked at 06:51 CST on 2026-11-28: the RTX 4080 SUPER was at 0% utilization with 1 MiB used and no ConsDAG process. No GPU job was launched. The next GPU run requires a separately frozen question and an evaluation set that can distinguish a reproducible type/binding failure from one-off errors; this synthetic audit alone does not meet that bar.
