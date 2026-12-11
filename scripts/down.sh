#!/bin/bash
# down.sh — デモを片付ける。Konnect の Control Plane も、Operator が管理するため、CRD を消すと一緒に消える。
#   ./scripts/down.sh          Context Mesh、AI Gateway の定義、アプリ、Control Plane 2 つとデータプレーンを消す
#   ./scripts/down.sh --all    さらに Kong Operator（Helm）を消し、Minikube を止める
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$HERE"; set -a; source .env; set +a
./scripts/context-mesh.sh delete || true
kubectl delete -f k8s/31-ai-mcp-standard.yaml -f k8s/.generated/30-ai-gateway-llm.yaml --ignore-not-found
kubectl delete -f k8s/20-apps.yaml --ignore-not-found
kubectl delete -f k8s/15-ai-gateway.yaml -f k8s/10-konnect.yaml --ignore-not-found --timeout=3m
kubectl -n default delete secret konnect-api-token llm-api-key --ignore-not-found
kubectl delete -f k8s/00-namespace.yaml --ignore-not-found
if [[ "${1:-}" == "--all" ]]; then
  helm -n "$OPERATOR_NAMESPACE" uninstall kong-operator || true
  minikube stop -p "$MINIKUBE_PROFILE"
fi
