#!/bin/bash
# up.sh — Minikube 上に、Code Mode デモの全体を作る。何度実行してもよい。
#
#   Step 1  Minikube と Kong Operator（Helm。feature gate mcp-server と、AI Gateway のコントローラー）
#   Step 2  Konnect の Control Plane 2 つと、データプレーン 2 つ（Operator が作る）
#             Kong Gateway   … Context Mesh（Code Mode）の MCP サーバー用
#             AI Gateway     … LLM と標準 MCP 用
#   Step 3  アプリ（finance-api、agent、edge）のビルドと配備
#   Step 4  AI Gateway の定義: LLM（AIGatewayModel）と標準 MCP（AIGatewayMCPServer）
#   Step 5  Context Mesh の MCP サーバー（Konnect の API で作り、Operator が Pod を作る）
#
# 前提: minikube、kubectl、helm、docker、curl、jq。.env に LLM_URL / LLM_MODEL、.env-secret に KONNECT_TOKEN と LLM_API_KEY。
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$HERE"
for bin in minikube kubectl helm docker curl jq; do command -v "$bin" >/dev/null || { echo "ERROR: '$bin' が無い" >&2; exit 1; }; done
set -a; source .env; source .env-secret; set +a
: "${KONNECT_TOKEN:?.env-secret に KONNECT_TOKEN が要る}"
LLM_API_KEY="${LLM_API_KEY:-${KONGAI_VIRTUAL_KEY:-}}"
: "${LLM_API_KEY:?.env-secret に LLM_API_KEY が要る}"
: "${LLM_URL:?.env に LLM_URL が要る（例: https://example.com/chat/completions）}"
: "${LLM_MODEL:?.env に LLM_MODEL が要る}"
LLM_AUTH_HEADER="${LLM_AUTH_HEADER:-apikey}"
# クライアントが body の model に送る名前。AIGatewayModel の名前に / は使えないので、LLM_MODEL の最後の部分を使う
# （例: bedrock/claude-sonnet-5-5 → claude-sonnet-5-5）。上流に渡る名前は LLM_MODEL のまま。
LLM_ALIAS="${LLM_ALIAS:-${LLM_MODEL##*/}}"
# Konnect の Cost Management に渡す単価（100 万トークンあたりの米ドル）。価格カタログに無いモデルは 0 円になるため、明示する
LLM_INPUT_COST="${LLM_INPUT_COST:-2}"
LLM_OUTPUT_COST="${LLM_OUTPUT_COST:-10}"
export LLM_URL LLM_MODEL LLM_ALIAS LLM_AUTH_HEADER

echo "== Step 1: Minikube と Kong Operator"
if ! minikube status -p "$MINIKUBE_PROFILE" >/dev/null 2>&1; then
  minikube start -p "$MINIKUBE_PROFILE" --driver=docker --cni=kindnet --cpus="$MINIKUBE_CPUS" --memory="$MINIKUBE_MEMORY"
fi
# rootless な Docker 環境では br_netfilter が読み込めず、既定の bridge CNI だと Pod から Service（ClusterIP）に届かない。
# そのため CNI は kindnet を使う。ただしノード内の FORWARD の既定が DROP なので、Pod CIDR の転送を許可する（毎回、冪等に入れる）。
for d in -s -d; do
  minikube -p "$MINIKUBE_PROFILE" ssh -- "sudo iptables -C FORWARD $d 10.244.0.0/16 -j ACCEPT 2>/dev/null || sudo iptables -I FORWARD 1 $d 10.244.0.0/16 -j ACCEPT"
done
kubectl config use-context "$MINIKUBE_PROFILE" >/dev/null
helm repo add kong https://charts.konghq.com >/dev/null 2>&1 || true
helm repo update kong >/dev/null
# AI Gateway のコントローラー（AIGatewayDataPlane）には、2.4.0-rapid.3.1（チャート 1.5.0-rapid.3.1）以降の Operator が要る。
# 安定版の 2.4 には、AI Gateway の CRD が無い。
helm upgrade --install kong-operator kong/kong-operator --version "$OPERATOR_CHART_VERSION" \
  -n "$OPERATOR_NAMESPACE" --create-namespace --reset-values \
  --set env.ENABLE_CONTROLLER_KONNECT=true --set env.FEATURE_GATES=mcp-server \
  --set env.ENABLE_CONTROLLER_AIGATEWAYDATAPLANE=true
kubectl -n "$OPERATOR_NAMESPACE" rollout status deploy/kong-operator-kong-operator-controller-manager --timeout=180s

echo "== Step 2: Konnect の Control Plane（Kong Gateway と AI Gateway）と、データプレーン"
# トークンは、ファイルに残さず、Secret に直接入れる
# Operator の webhook が一時的に接続を拒否することがある（Pod の再起動直後など）ため、数回やり直す。
for i in 1 2 3 4 5 6; do
  kubectl -n default create secret generic konnect-api-token --from-literal=token="$KONNECT_TOKEN" --dry-run=client -o yaml | kubectl apply -f - >/dev/null && break
  [ "$i" = 6 ] && { echo "Operator の webhook に接続できません。kubectl -n $OPERATOR_NAMESPACE get pods を確認してください" >&2; exit 1; }
  echo "  webhook の準備待ち（$i/6）..."; sleep 10
done
kubectl -n default label secret konnect-api-token konghq.com/credential=konnect konghq.com/secret=true --overwrite >/dev/null
kubectl apply -f k8s/00-namespace.yaml -f k8s/10-konnect.yaml -f k8s/15-ai-gateway.yaml
kubectl -n default wait --for=condition=Programmed --timeout=3m konnectgatewaycontrolplane/codemode-cp konnectaigateway/codemode-ai-cp
kubectl -n default wait --for=condition=Ready --timeout=5m dataplane/dataplane aigatewaydataplane/codemode-ai-dp
AI_SVC=codemode-ai-dp-ingress
KONG_SVC=$(kubectl -n default get svc -l app=dataplane,gateway-operator.konghq.com/dataplane-service-type=ingress -o jsonpath='{.items[0].metadata.name}')
echo "Kong Gateway の proxy Service: $KONG_SVC / AI Gateway の Service: $AI_SVC"

echo "== Step 3: アプリのビルドと配備（イメージは minikube の中でビルドする）"
# minikube image build は、-f を使うとき、コンテキストのディレクトリを cwd にして "." を渡さないと、何も作らずに終了コード 0 で終わる
(cd services && minikube -p "$MINIKUBE_PROFILE" image build -t codemode-finance-api:0.1.0 -f finance_api/Dockerfile .)
(cd services && minikube -p "$MINIKUBE_PROFILE" image build -t codemode-agent:0.1.0 -f agent/Dockerfile .)
minikube -p "$MINIKUBE_PROFILE" image build -t codemode-edge:0.1.0 -f edge/Dockerfile .
# Agent の向き先。LLM と標準 MCP は AI Gateway、Code Mode の MCP は Kong Gateway（Context Mesh）。
kubectl -n demo create configmap demo-endpoints \
  --from-literal=LLM_URL="http://${AI_SVC}.default.svc.cluster.local/llm/chat/completions" --from-literal=LLM_MODEL="$LLM_ALIAS" \
  --from-literal=MCP_STANDARD_URL="http://${AI_SVC}.default.svc.cluster.local/mcp/standard" \
  --from-literal=MCP_CODEMODE_URL="http://${KONG_SVC}.default.svc.cluster.local/mcp/${MCP_SERVER_NAME}" \
  --from-literal=KONG_INTERNAL_URL="http://${KONG_SVC}.default.svc.cluster.local" --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -f k8s/20-apps.yaml
kubectl -n demo rollout restart deploy/finance-api deploy/agent deploy/edge >/dev/null
kubectl -n demo rollout status deploy/finance-api --timeout=120s
kubectl -n demo rollout status deploy/agent --timeout=120s
kubectl -n demo rollout status deploy/edge --timeout=120s

echo "== Step 4: AI Gateway の定義（LLM と標準 MCP）"
# API キーは、ラベル konghq.com/secret=true の Secret に入れる（Operator はこのラベルの Secret しか読まない）。YAML には載らない。
kubectl -n default create secret generic llm-api-key --from-literal=token="$LLM_API_KEY" --dry-run=client -o yaml | kubectl apply -f - >/dev/null
kubectl -n default label secret llm-api-key konghq.com/secret=true --overwrite >/dev/null
mkdir -p k8s/.generated
envsubst '${LLM_URL} ${LLM_MODEL} ${LLM_ALIAS} ${LLM_AUTH_HEADER} ${LLM_INPUT_COST} ${LLM_OUTPUT_COST}' < k8s/30-ai-gateway-llm.yaml.tmpl > k8s/.generated/30-ai-gateway-llm.yaml
kubectl apply -f k8s/.generated/30-ai-gateway-llm.yaml -f k8s/31-ai-mcp-standard.yaml
kubectl -n default wait --for=condition=Programmed --timeout=3m aigatewaymodelprovider/llm-provider aigatewaymodel/llm aigatewaymcpserver/mcp-standard

echo "== Step 5: Context Mesh の MCP サーバー"
./scripts/context-mesh.sh create

echo
echo "Done. 次の順に実行する（上から順にコピペしてよい）。"
echo
echo "  1. 疎通の確認:       ./test.sh"
echo "  2. トークンの比較:   ./test.sh compare q1      （q2、q3 もある。数分かかる）"
echo "  3. 画面を開く:       kubectl -n demo port-forward svc/edge ${EDGE_PORT}:80"
echo "                       → http://localhost:${EDGE_PORT} を開く。このコマンドは Ctrl-C まで端末を占有するので、最後に実行する"
echo "  4. 片付け:           ./scripts/down.sh"
