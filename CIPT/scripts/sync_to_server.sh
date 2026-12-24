#!/usr/bin/env bash
# 把本机 CIPT 代码增量同步到服务器 /root/autodl-tmp/CIPT（数据盘），并写入代码 hash 供 run_all.sh 校验。
# 需要 rsync + ssh（Linux / macOS / WSL / Git Bash）。Windows 无 rsync 时用：python scripts/sync_to_server.py
# 凭据来自 env/server.json（host/port/user），密码通过 SSHPASS 或交互输入；也可改用 ssh key。
set -euo pipefail
cd "$(dirname "$0")/.."
PYTHON="${PYTHON:-python}"
SERVER_JSON="env/server.json"
[[ -f "$SERVER_JSON" ]] || { echo "缺少 $SERVER_JSON（可从 env/server.example.json 复制并填写）"; exit 2; }
HOST=$("$PYTHON" -c "import json;d=json.load(open('$SERVER_JSON'));print(d['host'])")
PORT=$("$PYTHON" -c "import json;d=json.load(open('$SERVER_JSON'));print(d['port'])")
USER=$("$PYTHON" -c "import json;d=json.load(open('$SERVER_JSON'));print(d['user'])")
REMOTE="/root/autodl-tmp/CIPT"

"$PYTHON" -c "import sys; sys.path.insert(0,'.'); from common.preflight import code_hash; open('.cipt_code_hash','w').write(code_hash())"

SYNC_DIRS="common cmd-dpo cc-opd cipt hardware scripts docs env tests data third_party papers"
EXCLUDE="--exclude=__pycache__ --exclude=*.pyc --exclude=.pytest_cache --exclude=models --exclude=runs --exclude=logs --exclude=archive
 --exclude=.git --exclude=.cache --exclude=*.env --exclude=.env* --exclude='*.incomplete' --exclude=server.json --exclude=judge.env --exclude=deepseek.env --exclude='*.tar.gz'
 --exclude=TravelPlanner --exclude=TravelPlannerLeaderboard_snapshot --exclude=nltk_data
 --exclude=raw --exclude=processed --exclude=.hf_home"
FILES="run_all.sh README.md EXPERIMENT_PLAN.md STATUS.md .gitignore .cipt_code_hash"

SSH_OPTS="-p $PORT -o StrictHostKeyChecking=no"
if command -v sshpass >/dev/null 2>&1; then
  SSH="sshpass -e ssh $SSH_OPTS"; RSH="sshpass -e ssh -p $PORT -o StrictHostKeyChecking=no"
else
  SSH="ssh $SSH_OPTS"; RSH="ssh -p $PORT -o StrictHostKeyChecking=no"
fi
$SSH "$USER@$HOST" "mkdir -p $REMOTE"
for d in $SYNC_DIRS; do [[ -d "$d" ]] && rsync -az $EXCLUDE -e "$RSH" "$d/" "$USER@$HOST:$REMOTE/$d/"; done
for f in $FILES; do [[ -f "$f" ]] && rsync -az -e "$RSH" "$f" "$USER@$HOST:$REMOTE/"; done
$SSH "$USER@$HOST" "cd $REMOTE && find . -name __pycache__ -type d -prune -exec rm -rf {} + && cat .cipt_code_hash && echo ' <- 服务器代码 hash'"
echo "同步完成：$REMOTE"
