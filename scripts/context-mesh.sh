#!/bin/bash
# Context Mesh の MCP サーバーを、Konnect の API で作る・消す。
#
#   ./scripts/context-mesh.sh create   OpenAPI を Source として登録し、MCP サーバーを作って、Control Plane に配備する
#   ./scripts/context-mesh.sh delete   配備を外し、MCP サーバーと Source を消す
#   ./scripts/context-mesh.sh status   作成済みの Source / MCP サーバーと、Pod の状態を出す
#
# Konnect の UI（Context Mesh → MCP Server → Add Existing API）と同じことを API で行う。手順は公式の
# https://developer.konghq.com/context-mesh/get-started/ に沿っている。配備先の Pod は、Kong Operator（feature gate mcp-server）が作る。
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$HERE"
set -a; source .env; source .env-secret; set +a
: "${KONNECT_TOKEN:?KONNECT_TOKEN を .env-secret に設定してください}"

api() { # METHOD PATH [JSON]  → 本文を出力。失敗したら本文を出して終了
  local out code
  out=$(curl -s -m 60 -w '\n%{http_code}' -X "$1" "$KONNECT_API$2" -H "Authorization: Bearer $KONNECT_TOKEN" \
    -H 'Content-Type: application/json' ${3:+-d "$3"})
  code=$(tail -n1 <<<"$out"); out=$(sed '$d' <<<"$out")
  if [[ "$code" != 2* ]]; then echo "ERROR: $1 $2 → HTTP $code: $out" >&2; return 1; fi
  printf '%s' "$out"
}
find_id() { api GET "$1" | jq -r --arg n "$2" '[.data[]? | select(.name==$n) | .id][0] // empty'; }

CP_ID=$(api GET "/v2/control-planes?filter%5Bname%5D%5Beq%5D=$CONTROL_PLANE_NAME" | jq -r '.data[0].id // empty')
[[ -n "$CP_ID" ]] || { echo "ERROR: Control Plane '$CONTROL_PLANE_NAME' が無い。先に ./scripts/up.sh の Step 2 まで進める" >&2; exit 1; }

case "${1:-}" in
create)
  SRC_ID=$(find_id /v1/context-sources "$CONTEXT_SOURCE_NAME")
  if [[ -z "$SRC_ID" ]]; then
    BODY=$(jq -n --arg n "$CONTEXT_SOURCE_NAME" --rawfile spec k8s/finance-openapi.json \
      '{name:$n, display_name:"Retail Banking Ledger API", description:"リテール銀行・証券の取引明細 API（Code Mode デモ）", labels:{}, type:"api", source:{type:"raw", config:{spec:$spec}}}')
    SRC_ID=$(api POST /v1/context-sources "$BODY" | jq -r .id)
    echo "Source を作成: $SRC_ID"
  else echo "Source は作成済み: $SRC_ID"; fi

  MCP_ID=$(find_id /v1/context-interfaces "$MCP_SERVER_NAME")
  if [[ -z "$MCP_ID" ]]; then
    BODY=$(jq -n --arg n "$MCP_SERVER_NAME" '{name:$n, display_name:"Finance Ledger", description:"Code Mode MCP server for the Retail Banking Ledger API", labels:{}}')
    MCP_ID=$(api POST /v1/context-interfaces "$BODY" | jq -r .id)
    echo "MCP サーバーを作成: $MCP_ID"
  else echo "MCP サーバーは作成済み: $MCP_ID"; fi

  api POST "/v1/context-interfaces/$MCP_ID/context-source-mappings" "$(jq -n --arg s "$SRC_ID" '{context_source_id:$s}')" >/dev/null 2>&1 \
    && echo "Source を MCP サーバーに紐付けた" || echo "Source の紐付けは済み（または失敗。status で確認）"
  api POST "/v1/context-interfaces/$MCP_ID/control-plane-mappings" "$(jq -n --arg c "$CP_ID" '{control_plane_id:$c, mode:"basic"}')" >/dev/null 2>&1 \
    && echo "Control Plane に配備した（basic モード）" || echo "配備は済み（または失敗。status で確認）"

  echo "== MCP サーバーの Pod（Kong Operator が作る）を待つ"
  for i in $(seq 1 60); do
    POD=$(kubectl get pods -n default -o name 2>/dev/null | grep '^pod/mcpserver-' | head -1 || true)
    [[ -n "$POD" ]] && break; sleep 3
  done
  [[ -n "${POD:-}" ]] || { echo "ERROR: mcpserver-* の Pod が出ない（kubectl -n kong logs deploy/kong-operator-kong-operator-controller-manager）" >&2; exit 1; }
  kubectl wait -n default --for=condition=Ready --timeout=5m "$POD"
  echo "Done: $POD  （Kong の経路: /mcp/${MCP_SERVER_NAME}）"
  ;;
delete)
  MCP_ID=$(find_id /v1/context-interfaces "$MCP_SERVER_NAME")
  SRC_ID=$(find_id /v1/context-sources "$CONTEXT_SOURCE_NAME")
  if [[ -n "$MCP_ID" ]]; then
    api DELETE "/v1/context-interfaces/$MCP_ID/control-plane-mappings/$CP_ID" >/dev/null 2>&1 || true
    api DELETE "/v1/context-interfaces/$MCP_ID" >/dev/null && echo "MCP サーバーを削除: $MCP_ID"
  fi
  [[ -n "$SRC_ID" ]] && api DELETE "/v1/context-sources/$SRC_ID" >/dev/null && echo "Source を削除: $SRC_ID"
  true
  ;;
status)
  echo "Source:       $(find_id /v1/context-sources "$CONTEXT_SOURCE_NAME")"
  MCP_ID=$(find_id /v1/context-interfaces "$MCP_SERVER_NAME"); echo "MCP サーバー: $MCP_ID"
  [[ -n "$MCP_ID" ]] && api GET "/v1/context-interfaces/$MCP_ID/control-plane-mappings" | jq -c .
  kubectl get pods -n default 2>/dev/null | grep -E 'NAME|mcpserver-' || true
  ;;
*) echo "usage: $0 create|delete|status" >&2; exit 2 ;;
esac
