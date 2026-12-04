import json
import os
import paramiko


HOST = 'connect.westc.seetacloud.com'
PORT = 40958
USER = 'root'


def run(client, command, timeout=60):
    _, stdout, stderr = client.exec_command(command, timeout=timeout)
    return {
        'stdout': stdout.read().decode('utf-8', errors='replace'),
        'stderr': stderr.read().decode('utf-8', errors='replace'),
        'returncode': stdout.channel.recv_exit_status(),
    }


def main():
    password = os.environ['SEETA_PASSWORD']
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, port=PORT, username=USER, password=password,
                   look_for_keys=False, allow_agent=False, timeout=20)
    try:
        commands = {
            'gpu': "nvidia-smi --query-gpu=timestamp,name,utilization.gpu,memory.used,memory.total --format=csv,noheader",
            'processes': "ps -eo pid,etime,pcpu,pmem,cmd | grep -E 'consdag|compiler|strict|reward|python' | grep -v grep | tail -n 100",
            'recent_artifacts': "find /root/autodl-tmp -maxdepth 5 -type f \\(-name 'status.json' -o -name 'completion.json' -o -name 'audit.json' -o -name 'failure.json' \\) -printf '%TY-%Tm-%Td %TH:%TM %p\\n' | sort -r | head -n 120",
            'target_tree': "find /root/autodl-tmp/consdag-compiler-reward-separation-early128-20261129-v1 -maxdepth 4 -type f -printf '%TY-%Tm-%Td %TH:%TM %p\\n' | sort -r | head -n 80",
            'consdag_dirs': "find /root/autodl-tmp -maxdepth 3 -type d -iname '*consdag*' -printf '%p\\n' | sort",
        }
        print(json.dumps({name: run(client, command) for name, command in commands.items()}, ensure_ascii=False))
    finally:
        client.close()


if __name__ == '__main__':
    main()
