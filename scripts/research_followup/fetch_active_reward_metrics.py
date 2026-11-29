"""Reuse checksum-verified small-file transfer for the registered active arms."""
import fetch_reward_separation_metrics as fetch
from manage_active_reward import LOCAL, REMOTE

if __name__=='__main__':
    fetch.LOCAL,fetch.REMOTE=LOCAL,REMOTE
    fetch.main()
