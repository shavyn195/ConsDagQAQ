"""Same registered replay auditor, directed to corrected-loader experiment v2."""
import audit_compiler_reward as audit

if __name__ == '__main__':
    audit.OUT = audit.ROOT/'outputs/compiler_reward_separation_20261129_v3'
    audit.main()
