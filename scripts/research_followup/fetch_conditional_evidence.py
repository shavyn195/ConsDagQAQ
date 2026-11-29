"""Extend the immutable evidence cache; existing verified files are not downloaded again."""
import fetch_compiler_reward_evidence as fetch

if __name__ == '__main__':
    fetch.RUNS['conditional'] = 'outputs/compiler_conditional_fixed128_20261129_v1'
    fetch.main()
