# Functional-First Hierarchical GRPO Follow-Up

## Question

When four sampled compiler outputs for one request differ in functional
success, does allowing constraint quality to affect their GRPO ranking dilute
the primary execution objective? Compare a functional-first hierarchy with
the existing separate-channel objective, while keeping the reward channels,
model initialization, sampler, data panel, update budget, and evaluation fixed.

## Registered arms

- `separate_plain` and `separate_whiten`: the existing equal-weight mean of
  functional and semantic advantages.
- `hierarchical_plain` and `hierarchical_whiten`: use functional advantages
  when functional outcomes vary within a prompt group; use semantic
  advantages only when all functional outcomes tie.
- `sft`: the shared, fixed 128-step supervised checkpoint.

The plain/whiten factor is inherited from the prior factorial. All four GRPO
arms use the same seed, 32 training groups, four samples per prompt, 24
optimizer updates, and 216-item evaluation panel per arm. No evaluation result
selects initialization or training data.

## Primary readout and gate

Primary: paired group-bootstrap difference in core micro-F1, resampling the
same group IDs for both arms. Report each normalization separately. Continue
to a second seed only if each hierarchy has nonnegative point difference and
its 95% paired interval is not wholly below zero, and at least one has a gain
of 0.02 core-F1 while losing no more than two functional completions, adding
no more than one false alarm on the unconstrained split, and regressing by no
more than 0.02 on any evaluation split.

The replay audit verifies the frozen source/data/model/adapter hashes, every
sampled reward and advantage, unchanged reference weights, completion hash,
and per-sample compiler outcomes before applying the gate. A single run can
only establish a bounded same-seed signal; it cannot establish seed
robustness or a CCF-B-level contribution by itself.
