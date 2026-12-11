# Code Mode デモ（金融 / Minikube 版）

Kong Context Mesh の Code Mode と標準の MCP を、同じ金融 API と Agent で比較するデモです。ブラウザから質問を送ると、各経路の回答、処理の流れ、LLM の応答に含まれる `usage` の合計を表示します。

![q1 の実行画面](docs/ui-q1.png)

画面は支店別の手数料収入 Top5 を尋ねた一例です。Code Mode は 24,793 トークンで、答え合わせの数値が 5 件一致しました。標準 MCP は 82,798 トークンを使い、出力上限に達して回答を出せませんでした。実行ごとに結果は変わります。答え合わせは数値の簡易照合であり、順位や名前との対応までは検証しません。条件と他の実行結果は [比較条件と測定結果](docs/results.md) を参照してください。

## デモの内容

取引明細 600 件を持つ金融 API に、3 つの集計を依頼します。

| 質問 | 内容 | 比較の観点 | 期待する結果 |
| --- | --- | --- | --- |
| q1 | 支店別の手数料収入 Top5 | 全明細を集計する中心シナリオ | Code Mode は数値が一致し、トークンは標準 MCP の約 1/3〜1/5（実測で 3.3〜5.4 倍の差）。標準 MCP は 8 万トークン前後を使い、数値が一致する場合と、出力上限で回答できない場合がある |
| q2 | 商品カテゴリ別の売買代金 | 明細と商品マスタの結合 | Code Mode は数値が一致し、約 2.2 万トークン。標準 MCP は約 7 万トークンを使っても、出力上限で回答できないことがある |
| q3 | 深夜の高額取引（AML 疑い）Top5 顧客 | API の絞り込みで取得件数が少ない場合 | 両経路とも数値が一致する。標準 MCP は約 3.9 万、Code Mode は約 1.8 万トークンで、差は約 2 倍と q1 より小さい |

期待する結果は、[比較条件と測定結果](docs/results.md) の測定値（各質問 1〜3 回）に基づく目安です。LLM の動きは実行のたびに変わるため、同じ数字になるとは限りません。見るべきは、数値の一致、トークンの差の大きさ、そして差が質問によって変わることです。

標準 MCP は API の各 operation を tool として公開し、このデモの Agent は取得した結果を LLM に渡します。Code Mode は LLM が書いた Python で tool を呼び、集計結果を返します。比較対象の標準側には集計 API や別の計算ツールを用意していません。この条件での比較であり、標準 MCP 全般の性能を示すものではありません。

## 構成

![Konnect、Kong Gateway、AI Gateway、Agent の構成](docs/context-mesh-architecture.svg)

Kong Operator が Minikube 上に Gateway と Context Mesh の MCP サーバーを配備します。Agent は LLM と標準 MCP を AI Gateway 経由で呼び、Code Mode の MCP は Kong Gateway 経由で呼びます。finance-api は両経路で共通です。

| 部品 | 役割 |
| --- | --- |
| AI Gateway | LLM と標準 MCP の入口 |
| Kong Gateway / Context Mesh | Code Mode の MCP サーバーを公開 |
| finance-api | 固定シードの金融データと答え合わせ用の集計を提供 |
| agent | LLM と MCP の呼び出しを繰り返し、usage と進捗を出力 |
| edge / web | ブラウザ画面と Agent への入口 |

## 起動する

### 前提

Docker（メモリ 8 GB 以上を推奨）、Minikube、kubectl、Helm、curl、jq、`envsubst` が必要です。確認済みの構成は Minikube v1.39.0、Kubernetes v1.37.0、Kong Operator 2.4.0-rapid.3.1（Helm chart 1.5.0-rapid.3.1）です。[環境依存の事項](docs/scripts.md#確認済みの環境と依存事項) も参照してください。

Konnect の Control Plane と Context Mesh を作成できる個人アクセストークン、Context Mesh が有効な組織、および OpenAI 互換の chat/completions URL、モデル名、API キーが必要です。構築時に Konnect と LLM の利用が発生します。

### 設定

初回は例をコピーします。既存ファイルがある場合、次のコマンドは上書きするため実行しないでください。

```bash
cp .env.example .env
cp .env-secret.example .env-secret
chmod 600 .env-secret
```

`.env` の空欄を埋めます。以下は設定例です。Operator のバージョンと Control Plane 名は確認済み構成に合わせています。LLM の URL とモデル名は利用環境に合わせてください。

```bash
MINIKUBE_PROFILE=minikube
MINIKUBE_CPUS=4
MINIKUBE_MEMORY=6000
OPERATOR_CHART_VERSION=1.5.0-rapid.3.1
OPERATOR_NAMESPACE=kong
KONNECT_API=https://us.api.konghq.com
CONTROL_PLANE_NAME=codemode-demo
CONTEXT_SOURCE_NAME=finance
MCP_SERVER_NAME=finance-ledger
EDGE_PORT=8081
LLM_URL=https://example.com/chat/completions
LLM_MODEL=your-model
LLM_AUTH_HEADER=apikey
```

`KONNECT_API` はマニフェスト `k8s/10-konnect.yaml` の `serverURL` と同じリージョンを指定します。`CONTROL_PLANE_NAME` は同マニフェスト内の `createControlPlaneRequest.name` と一致させます。LLM の認証ヘッダー名は接続先に合わせ、空欄の場合は `apikey` です。

`.env-secret` に `KONNECT_TOKEN` と `LLM_API_KEY` を設定します。`.env` と `.env-secret` は `.gitignore` の対象です。ディレクトリを直接コピーして共有する場合は両ファイルを除外してください。

### 構築と操作

次の順に実行します。

- `./scripts/up.sh`：Minikube と Kong Operator を準備し、Konnect の Control Plane、Gateway、金融 API、Agent、画面、Context Mesh の MCP サーバーを構築します。
- `./test.sh`：画面と Agent、答え合わせ用の API、AI Gateway 経由の LLM、標準 MCP と Code Mode の tool 一覧を確認し、結果を `OK` / `FAIL` で表示します。LLM は疎通確認のため 1 回呼び出します。
- `kubectl ... port-forward`：ブラウザから画面にアクセスできるよう、ローカルポートを接続します。

```bash
./scripts/up.sh
./test.sh
kubectl -n demo port-forward svc/edge 8081:80
```

最後のコマンドは端末を占有します。ブラウザで <http://localhost:8081> を開き、質問を選んで送信してください。`EDGE_PORT` を変更した場合は、port-forward のポートとブラウザの URL も変更します。画面右上で比較する経路を選択できます。

CLI では `./test.sh compare q1` で比較できます（`q2`、`q3` も指定可能）。疎通確認を含め LLM を呼び出す操作には利用量が発生します。

構築スクリプトは Kubernetes のコンテキストを切り替え、Minikube 内の転送設定を変更します。また、既存の同名リソースを利用・更新する場合があります。[スクリプトの動き](docs/scripts.md) を確認してから実行してください。

### Konnect でコストを比較する

Agent は、LLM を呼ぶたびに、`ai-cost-mode`（`standard` か `codemode`）と `ai-cost-question`（`q1` から `q3`、自由入力は `custom`）のヘッダーを付けます。AI Gateway 2.3 以降は、`ai-cost-` で始まるヘッダーを、設定なしで Konnect の Cost Management のタグ（`mode`、`question`）として記録します。Konnect の **AI** の **Cost Management** で、Dashboard の「Where is it going?」を `mode` のタグでグループ化するか、Explorer の Add filter で `tags.mode` を指定すると、経路ごとの金額を並べて見られます。

金額は、`AIGatewayModel` に設定した単価から計算されます。このデモのモデルは価格カタログにない可能性があるため、`.env` の `LLM_INPUT_COST` と `LLM_OUTPUT_COST`（100 万トークンあたりの米ドル、既定は 2 と 10）を、モデルの target に設定しています。Konnect の金額は、この単価による計算値であり、LLM の提供元の実際の請求額ではありません。

q1 を両経路で 1 回ずつ流したときの、Konnect の API（`POST /v1/ai-cost-management/events/query`、`tags.mode` でグループ化）の結果は、次のとおりでした。画面の `usage` の合計と、一致しています。

| `mode` | イベント数 | 入力 / 出力トークン | 金額（USD） |
| --- | --- | --- | --- |
| standard | 3 | 73,761 / 8,790 | 0.235 |
| codemode | 6 | 16,363 / 1,134 | 0.044 |

呼び出し元の識別（`subject`）は設定していないため、これらのイベントは Unattributed として扱われますが、タグでの集計には影響しません。同じ組織の他の AI Gateway の利用も、同じ画面に出るため、`tags.mode` のフィルターで絞ってください。イベントが画面に反映されるまでに、時間がかかることがあります。

### 片付け

```bash
./scripts/down.sh
```

Context Mesh の Source と MCP サーバー、Konnect の Control Plane、Kubernetes のデモリソースを削除します。`--all` を付けると Kong Operator の Helm リリースも削除し、指定した Minikube プロファイルを停止します。同名の既存リソースを使った場合も削除対象になり得ます。削除途中のエラーでも処理は続くため、残存リソースを確認してください。

## 資料

- [比較条件と測定結果](docs/results.md)：測定方法、数値、答え合わせの限界
- [Context Mesh の背景と構成](docs/context-mesh.md)：Code Mode、サンドボックス、製品上の前提と未確認事項
- [Agent の実装](docs/agent.md)：Agent のループ、イベント、設定
- [実行シーケンス](docs/execution-traces.md)：各質問と tool 呼び出しの実行例
- [スクリプトの動き](docs/scripts.md)：構築・削除・確認と環境依存の事項

このデモはローカル検証用で、MCP 経路に認証・認可を設定していません。Context Mesh の仕様や API、AI Gateway との組み合わせは変更される可能性があります。確認済みの範囲と未確認事項は各資料を参照してください。

## ディレクトリ

| パス | 内容 |
| --- | --- |
| `k8s/` | Kubernetes マニフェストと金融 API の OpenAPI 定義 |
| `scripts/`、`test.sh` | 構築、削除、疎通確認、比較 |
| `services/` | 金融 API と Agent |
| `web/`、`edge/` | 画面と nginx |
| `docs/` | 解説、測定結果、構成図と実行例 |

## 参考資料

- [Kong Context Mesh](https://developer.konghq.com/context-mesh/)
- [Context Mesh と Kong Operator の導入手順](https://developer.konghq.com/context-mesh/get-started/)
- [Code Mode の元のデモ](https://github.com/picketfence-labs/konnect-code-mode-mcp)
- [FastMCP Code Mode](https://gofastmcp.com/servers/transforms/code-mode)
