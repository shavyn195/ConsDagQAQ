# Functional-first hierarchical reward protocol

This confirmation experiment isolates the GRPO advantage rule. It reuses the audited fixed-128-step Qwen3-0.6B SFT adapter, the same frozen train/evaluation panels, seed, sampling law, optimizer, update budget, and compiler reward signals as the preceding four-arm experiment.

The control is ordinary separated advantages. The candidate is hierarchical: when functional outcomes vary inside a group, only the functional group advantage is used; when functional outcomes tie, the constraint advantage is used as a tie-break. Plain and batch-whitened variants are paired. The candidate is accepted only if it improves paired core micro-F1 without the preregistered functional or none-preservation regressions.

This is a method-boundary test, not a claim that reward separation alone is novel. The claimed increment is protecting functional completion from contradictory constraint updates while retaining constraint supervision in functional ties.
