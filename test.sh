#!/bin/bash
# test.sh — 起動後の確認と、トークン数の比較（CLI 版）。Minikube の上のデモを対象にする。
#
#   ./test.sh             画面の入口、Kong 経由の LLM、Agent の疎通を確認する
#   ./test.sh compare [q1|q2|q3]   同じ質問を標準 MCP と Code Mode で実行し、LLM の usage（実測）を表で出す（既定 q1）
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/.env"
EDGE="http://localhost:${EDGE_PORT}"

# 画面（edge）へ届かなければ、一時的に port-forward を張る（このスクリプトが張ったものだけを終了時に止める）
if ! curl -fs -m 3 "$EDGE/" >/dev/null 2>&1; then
  kubectl -n demo port-forward svc/edge "${EDGE_PORT}:80" >/dev/null 2>&1 &
  PF_PID=$!
  trap 'kill $PF_PID 2>/dev/null' EXIT
  for _ in $(seq 1 20); do curl -fs -m 2 "$EDGE/" >/dev/null 2>&1 && break; sleep 1; done
fi

ask() { # mode qid → final イベント(JSON)
  local text
  text=$(curl -s "$EDGE/api/questions" | jq -r --arg id "$2" '.[] | select(.id==$id) | .text')
  curl -sN -X POST "$EDGE/api/ask" -H 'Content-Type: application/json' \
    -d "$(jq -n --arg m "$1" --arg q "$text" '{mode:$m, question:$q}')" | jq -c 'select(.type=="final")'
}

if [[ "${1:-}" == "compare" ]]; then
  QID="${2:-q1}"
  echo "== 質問 $QID: $(curl -s "$EDGE/api/questions" | jq -r --arg id "$QID" '.[] | select(.id==$id) | .title')"
  # 引数なしの wait は、上で張った port-forward の終了も待ってしまうため、ask の PID だけを待つ
  ask standard "$QID" > /tmp/cm-standard.json & P1=$!
  ask codemode "$QID" > /tmp/cm-codemode.json & P2=$!
  wait "$P1" "$P2"
  printf '\n%-10s %-9s %12s %12s %12s %6s %6s %14s %7s\n' mode status prompt completion total llm tools tool_chars sec
  for m in standard codemode; do
    jq -r --arg m "$m" '[$m, .status, .usage.prompt, .usage.completion, .usage.total, .llm_calls, .tool_calls, .tool_result_chars, .seconds] | @tsv' /tmp/cm-$m.json |
      awk -F'\t' '{printf "%-10s %-9s %12d %12d %12d %6d %6d %14d %7.1f\n",$1,$2,$3,$4,$5,$6,$7,$8,$9}'
  done
  S=$(jq .usage.total /tmp/cm-standard.json); C=$(jq .usage.total /tmp/cm-codemode.json)
  echo; echo "Code Mode の合計トークンは、標準 MCP の $(awk -v s="$S" -v c="$C" 'BEGIN{printf "%.1f%%", c/s*100}')（$(awk -v s="$S" -v c="$C" 'BEGIN{printf "%.1f", s/c}') 倍の差）"
  echo; echo "--- 正解（finance-api 側の集計）"; curl -s "$EDGE/api/truth/$QID" | jq -c .
  for m in standard codemode; do echo; echo "--- $m の回答"; jq -r .answer /tmp/cm-$m.json; done
  exit 0
fi

pass() { printf '  OK   %s\n' "$1"; }
fail() { printf '  FAIL %s\n' "$1"; FAILED=1; }
FAILED=0

echo "== 画面と Agent"
curl -fs "$EDGE/" | grep -q "Code Mode Lab" && pass "edge: 画面 ($EDGE)" || fail "edge: 画面"
curl -fs "$EDGE/api/questions" | jq -e 'length==3' >/dev/null && pass "agent: /api/questions" || fail "agent: /api/questions"
curl -fs "$EDGE/api/truth/q1" | jq -e '.top5|length==5' >/dev/null && pass "finance-api: 答え合わせ用の集計" || fail "finance-api"

echo "== AI Gateway 経由の LLM（agent Pod から LLM_URL を呼ぶ。AIGatewayModel → 上流の LLM。ここだけが LLM を 1 回呼ぶ）"
OUT=$(kubectl -n demo exec deploy/agent -- python -c "
import httpx, os, json
r = httpx.post(os.environ['LLM_URL'], timeout=60, json={'model': os.environ.get('LLM_MODEL', ''), 'max_tokens': 5, 'messages': [{'role': 'user', 'content': '1+1= (answer with the number only)'}]})
print(r.text)" 2>&1)
echo "$OUT" | jq -e '.usage.total_tokens > 0' >/dev/null 2>&1 && pass "LLM 応答と usage: $(echo "$OUT" | jq -c '{content:.choices[0].message.content, usage}')" || { fail "LLM"; echo "$OUT" | head -c 400; echo; }

echo "== MCP（Agent が tool 一覧を取れるか。LLM は呼ばない。standard=AI Gateway の MCP サーバー、codemode=Context Mesh）"
for m in standard codemode; do
  OUT=$(kubectl -n demo exec -i deploy/agent -- python - "$m" <<'PY' 2>&1
import asyncio, os, sys, json
from fastmcp import Client
url = {"standard": os.environ["MCP_STANDARD_URL"], "codemode": os.environ["MCP_CODEMODE_URL"]}[sys.argv[1]]
async def main():
    async with Client(url) as c:
        print(json.dumps([t.name for t in await c.list_tools()]))
asyncio.run(main())
PY
)
  echo "$OUT" | tail -1 | jq -e 'length>0' >/dev/null 2>&1 && pass "$m: tools=$(echo "$OUT" | tail -1)" || { fail "$m"; echo "$OUT" | tail -3; }
done
exit $FAILED
