#!/usr/bin/env bash
# 数据校验：检查文件存在性与 sha256；缺失或损坏时给出重新下载方式。用法：bash data/verify_data.sh
set -uo pipefail
cd "$(dirname "$0")/.."
export HF_ENDPOINT="${HF_ENDPOINT:-https://hf-mirror.com}"
fail=0
check() {  # check <相对路径> <sha256>
  local f="$1" want="$2"
  if [[ ! -f "$f" ]]; then echo "MISSING  $f"; fail=1; return; fi
  if command -v sha256sum >/dev/null 2>&1; then got=$(sha256sum "$f" | cut -d' ' -f1)
  else got=$(python -c "import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" "$f"); fi
  if [[ "$want" == "SKIP" ]]; then echo "OK(未固定哈希) $f"; return; fi
  [[ "$got" == "$want" ]] && echo "OK       $f" || { echo "CORRUPT  $f (sha256 $got != $want)"; fail=1; }
}
echo "== HIR-16K =="
check data/raw/cc_opd/hir/HIR_trainv1.jsonl 465a01c19dc29e2c8d1cf183ccf3135872f7ec94ef10b20b7eb35603164c183b
[[ -f data/raw/cc_opd/hir/HIR_trainv1.jsonl ]] || cat <<'EOF'
重新下载：CC-OPD 官方仓库 github.com/zhengyanzhao1997/cc-opd（commit f23636a）training/data 下的 HIR_trainv1.jsonl
EOF
echo "== TravelPlanner =="
check data/raw/travelplanner_local/train.csv 2c02c4a31bf08599ea84013565a05d9a1a0a1b0c7613ded0ca932fb964780da1
check data/raw/travelplanner_local/validation.csv 0e54b26b13c0b6d50e8683765e930bffca949488c44634e530da899914d40e80
check data/raw/travelplanner_local/train_ref_info.jsonl f9eff8c9e3056c726c4bc46b8183a51efdf63760755b0183fa36f1c9f14b6e83
check data/raw/travelplanner_local/validation_ref_info.jsonl 0555348b457226a7cff866a7ec1962b60105fd90bb9e5c030b9e9ec3f2aff1d0
DB=third_party/TravelPlannerLeaderboard_snapshot/TravelPlanner/database
check $DB/flights/clean_Flights_2022.csv 8dafdb0e3f8b79ce599a1e612a772865295bc226b46e5fb278368f7255b11cee
check $DB/restaurants/clean_restaurant_2022.csv a38ef00a3398b1ef78306a9b1851c491723d27899c6a1d4a3d6fe042929c0f26
check $DB/accommodations/clean_accommodations_2022.csv 7e70cc8cb573e824267be47153a3cf7934c839f01c955fb523d18be405921d86
check $DB/attractions/attractions.csv 8007fa851ba5b3adb205fbd298169c95116b297cef7ccd21dbea26ecce2605d8
check $DB/googleDistanceMatrix/distance.csv 44726ca74a335fd2d4824fc748f8832813550bfead37376fd51d6521a93a8b3b
check $DB/background/citySet_with_states.txt a3d18b5c692857cd561cbb4ad8d221ac3eb6c47af7c787a3489e3ffa184ca4d6
[[ -d $DB ]] || cat <<'EOF'
重新下载：HF Space osunlp/TravelPlannerLeaderboard（revision 330485fd）
  python -c "from huggingface_hub import snapshot_download; snapshot_download('osunlp/TravelPlannerLeaderboard', repo_type='space', local_dir='third_party/TravelPlannerLeaderboard_snapshot/TravelPlanner')"
EOF
echo "== IFEval 验证器 =="
check third_party/IFEval/instruction_following_eval/instructions_registry.py SKIP
check third_party/IFEval/instruction_following_eval/evaluation_lib.py SKIP
echo
if [[ $fail -eq 0 ]]; then echo "数据校验通过"; else echo "数据校验失败：请按上方提示补齐/重新下载"; exit 1; fi
