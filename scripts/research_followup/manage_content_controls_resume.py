"""Separate bounded continuation; preserve the timed-out first-stage run."""
import json
import manage_content_controls as control

manager=control.manager
manager.REMOTE='/root/consdag_audits/matched-generic-pe-planner-sft-20261126-v2'
manager.LOCAL=manager.ROOT/'outputs/matched_content_controls_resume_20261126'
manager.CONFIG='configs/matched_content_controls_resume_20261126.json'

if __name__=='__main__':
    with manager.connect() as client,client.open_sftp() as sftp:
        print('Ready: deploy, status, fetch, quit',flush=True)
        while True:
            op=input().strip()
            if op=='quit':break
            try:{'deploy':control.queue.deploy,'status':control.status,'fetch':manager.fetch}[op](client,sftp)
            except Exception as exc:print(json.dumps(dict(error=type(exc).__name__,message=str(exc))),flush=True)
