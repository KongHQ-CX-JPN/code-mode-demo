# スクリプトの動き

このデモには、`scripts/up.sh`、`scripts/context-mesh.sh`、`scripts/down.sh`、`test.sh` の 4 つのスクリプトがある。どれも「何を、誰に、どの順で頼んでいるか」を知らないと中身が見えにくい。そこで本書では、スクリプトごとにシーケンス図を示す。図の登場人物は、スクリプト自身（シェル）、Kubernetes、Kong Operator、Konnect、Minikube の中の Docker などである。スクリプトは、Kubernetes や Konnect に「あるべき姿」を宣言し、あとは Kong Operator などが実現するのを待つ、という作りになっている。

## up.sh

`up.sh` は、Minikube 上にデモの全体を作る。`apply` や `upgrade --install` により既存リソースを更新し、アプリの Deployment を再起動する。Context Mesh の同名リソースは再利用するため、既存の設定が期待どおりか確認する。最初に `.env` と `.env-secret` を読み、必須の値（`KONNECT_TOKEN`、`LLM_API_KEY`、`LLM_URL`、`LLM_MODEL`）が空なら、ここで止まる。`LLM_URL` からは scheme、host、port を取り出し、Step 4 で Kong の Service に差し込む。

重要なのは、Konnect の Control Plane とデータプレーンを、スクリプトが直接作っているわけではない点である。スクリプトは Kubernetes に CRD（`KonnectGatewayControlPlane`、`DataPlane`）を登録するだけで、Konnect の API を呼んで Control Plane を作るのは Kong Operator である。Context Mesh だけは CRD で定義できないため、Step 5 で `context-mesh.sh` が Konnect の API を直接呼ぶ。

```mermaid
%%{init: {'theme':'base', 'themeVariables': {'fontSize': '16px'}}}%%
sequenceDiagram
    autonumber
    participant U as 👤 up.sh
    participant M as 🖥️ Minikube / Docker
    participant K as ☸️ Kubernetes API
    participant O as ⚙️ Kong Operator
    participant N as ☁️ Konnect

    rect rgb(240, 248, 255)
    Note over U,O: Step 1 Minikube と Kong Operator
    U->>M: minikube start（未起動のときだけ。CNI は kindnet）
    U->>M: ノード内の FORWARD で、Pod CIDR の転送を許可（毎回、冪等に）
    U->>K: helm upgrade --install kong-operator（feature gate mcp-server）
    K-->>O: Operator の Pod を起動
    U->>K: rollout status で Ready を待つ
    end

    rect rgb(255, 243, 224)
    Note over U,N: Step 2 Control Plane とデータプレーン
    U->>K: Secret konnect-api-token を作成（Konnect のトークン）
    U->>K: apply 00-namespace、10-konnect、15-ai-gateway（CRD を登録）
    K-->>O: KonnectGatewayControlPlane、KonnectAIGateway と各 DataPlane の変更を通知
    O->>N: Control Plane codemode-demo と codemode-ai-cp を作成
    O->>K: Kong Gateway と AI Gateway の Pod、ingress Service を作成
    O->>N: 2 つのデータプレーンを各 Control Plane に接続
    U->>K: Programmed と Ready を待つ
    U->>K: ingress Service の名前を取得
    end

    rect rgb(232, 245, 232)
    Note over U,K: Step 3 アプリのビルドと配備
    U->>M: minikube image build で finance-api、agent、edge を作る（Minikube 内）
    U->>K: ConfigMap demo-endpoints を作成（Kong の URL、LLM_MODEL）
    U->>K: apply 20-apps、rollout restart、Ready を待つ
    end

    rect rgb(243, 229, 245)
    Note over U,O: Step 4 AI Gateway の経路（LLM と標準 MCP）
    U->>K: Secret llm-api-key を作成（API キー、label konghq.com/secret=true）
    U->>U: envsubst で 30-ai-gateway-llm.yaml.tmpl に LLM_URL、LLM_MODEL などを差し込む（k8s/.generated）
    U->>K: apply 30-ai-gateway-llm と 31-ai-mcp-standard
    K-->>O: AIGatewayModelProvider、AIGatewayModel、AIGatewayMCPServer の変更を通知
    O->>N: Model、Provider、MCP サーバーを AI Gateway の Control Plane に書き込む
    N-->>O: データプレーンへ設定を配信
    end

    rect rgb(255, 249, 196)
    Note over U,N: Step 5 Context Mesh の MCP サーバー
    U->>U: context-mesh.sh create を呼ぶ（次節の図）
    end
```

Step 2 の待ち時間は、Operator が Konnect に Control Plane を作り、データプレーンの Pod が起動して接続するまでで、ここが最も長い。Step 4 の API キーは、Secret `llm-api-key` に入れ、`AIGatewayModelProvider` の `secretRef` から読ませる。マニフェストに鍵は書かれず、Agent も鍵を持たない。

## context-mesh.sh

`context-mesh.sh create` は、Konnect の UI で行う「Context Mesh → MCP Server → Add Existing API」と同じ操作を API で行う。作るものは 3 つで、API の仕様（OpenAPI）を登録した Source、MCP サーバーそのもの（context-interface）、そして Source と Control Plane への紐付けである。ここまでは Konnect の中の登録にすぎない。実際に Code Mode の Pod を起動するのは、Control Plane に配備されたことを検知した Kong Operator であり、スクリプトは `mcpserver-*` という名前の Pod が現れて Ready になるのを待つ。

各リソースは、先に名前で検索し、あれば作らない作りにしてある。紐付けの 2 つの呼び出しは、すでに紐付け済みの場合に失敗しても続行する。そのため、失敗が本当のエラーかは `status` で確認する。

```mermaid
%%{init: {'theme':'base', 'themeVariables': {'fontSize': '16px'}}}%%
sequenceDiagram
    autonumber
    participant U as 👤 context-mesh.sh create
    participant N as ☁️ Konnect API
    participant O as ⚙️ Kong Operator
    participant K as ☸️ Kubernetes
    participant G as 🦍 Kong Gateway

    U->>N: GET /v2/control-planes（名前 codemode-demo を検索）
    N-->>U: Control Plane の ID
    U->>N: GET /v1/context-sources（名前 finance を検索）
    alt Source が無い
        U->>N: POST /v1/context-sources（k8s/finance-openapi.json を raw で登録）
        N-->>U: Source の ID
    end
    U->>N: GET /v1/context-interfaces（名前 finance-ledger を検索）
    alt MCP サーバーが無い
        U->>N: POST /v1/context-interfaces
        N-->>U: MCP サーバーの ID
    end
    U->>N: POST .../context-source-mappings（Source を紐付け）
    U->>N: POST .../control-plane-mappings（Control Plane に basic モードで配備）
    N-->>O: 配備を検知（Operator が Konnect を監視）
    O->>K: mcpserver-* の Pod を作成
    O->>G: Service と経路 /mcp/finance-ledger を設定
    loop 最大 3 分
        U->>K: mcpserver-* の Pod を探す
    end
    U->>K: kubectl wait で Pod が Ready になるのを待つ
    K-->>U: Ready
```

`delete` は、この逆順である。Control Plane への配備を外し、MCP サーバーを消し、最後に Source を消す。`status` は、Source と MCP サーバーの ID、配備の状態、Pod の一覧を表示するだけで、何も変更しない。

## down.sh

`down.sh` は、`up.sh` の逆順に消す。Konnect 上の Control Plane は、スクリプトではなく Kong Operator が消す点が要である。`KonnectGatewayControlPlane` の CRD を消すと、Operator が Konnect の Control Plane も消す。このため、Control Plane を消す前に Context Mesh の配備を外しておく必要がある。`--all` を付けたときだけ、Operator と Minikube まで止める。

```mermaid
%%{init: {'theme':'base', 'themeVariables': {'fontSize': '16px'}}}%%
sequenceDiagram
    autonumber
    participant U as 👤 down.sh
    participant N as ☁️ Konnect API
    participant K as ☸️ Kubernetes
    participant O as ⚙️ Kong Operator
    participant M as 🖥️ Minikube

    U->>N: context-mesh.sh delete（配備、MCP サーバー、Source を削除）
    U->>K: delete 31-ai-mcp-standard と 30-ai-gateway-llm
    K-->>O: Model、Provider、MCP サーバーの削除を通知
    O->>N: Control Plane から設定を削除
    U->>K: delete 20-apps（finance-api、agent、edge）
    U->>K: delete 15-ai-gateway と 10-konnect（Control Plane と DataPlane）
    K-->>O: 削除を通知
    O->>N: Control Plane codemode-demo と codemode-ai-cp を削除
    O->>K: Kong Gateway と AI Gateway の Pod を削除
    U->>K: Secret konnect-api-token と llm-api-key を削除
    U->>K: delete 00-namespace
    opt --all を付けたとき
        U->>K: helm uninstall kong-operator
        U->>M: minikube stop
    end
```

途中の削除が失敗しても、`set -e` を使っていないため、残りの削除は続く。`--ignore-not-found` を付けているので、途中まで消えた状態から再実行してもよい。

## test.sh

`test.sh` は、起動後の確認と、トークン数の比較をする。Minikube の中の画面（edge）へ届かなければ、`kubectl port-forward` を一時的に張り、終了時に止める。引数なしの確認では、画面、Agent、finance-api の答え合わせ用の集計、Kong 経由の LLM、2 つの MCP の tool 一覧を順に調べる。MCP の一覧は Agent コンテナ内から直接取得する。`compare` は、同じ質問を標準 MCP と Code Mode で同時に実行し、LLM の応答に載る `usage` を足した値を表にする。

```mermaid
%%{init: {'theme':'base', 'themeVariables': {'fontSize': '16px'}}}%%
sequenceDiagram
    autonumber
    participant U as 👤 test.sh
    participant E as 🌐 edge（nginx）
    participant A as 🤖 agent
    participant G as 🦍 AI Gateway
    participant C as 🦍 Kong Gateway
    participant L as 🧠 LLM
    participant S as 🔧 MCP サーバー

    opt edge に届かないとき
        U->>E: kubectl port-forward svc/edge（一時的）
    end
    U->>E: GET /（画面）と /api/questions と /api/truth/q1
    E->>A: /api/ を中継
    A-->>U: 質問 3 件、正解の集計
    Note over U,L: 引数なしの確認だけ
    U->>A: kubectl exec で /llm を直接呼ぶ
    A->>G: POST /llm
    G->>L: AIGatewayModel が API キーを付けて中継
    L-->>U: 応答と usage
    loop mode が standard と codemode
        U->>A: kubectl exec で tools/list を取得（LLM は呼ばない）
        A->>G: standard は MCP の tools/list（AI Gateway）
        A->>C: codemode は MCP の tools/list（Kong Gateway）
        C->>S: Context Mesh の Pod
        A-->>U: tools/list の結果
    end
    Note over U,S: compare のときだけ
    par standard
        U->>A: POST /api/ask（質問 qN）
        A->>G: LLM と標準 MCP の呼び出しを繰り返す（AI Gateway）
    and codemode
        U->>A: POST /api/ask（質問 qN）
        A->>G: LLM の呼び出し（AI Gateway）
        A->>C: Code Mode の MCP の呼び出し（Kong Gateway）
    end
    A-->>U: final イベント（usage、回答）
    U->>E: GET /api/truth/qN（正解）
    U->>U: 合計トークンの比を計算して表示
```

`compare` の 2 つの実行は、Agent の中で LLM と MCP の往復を繰り返す。往復の詳細は、[Agent の実装](agent.md)を参照してほしい。

## 確認済みの環境と依存事項

`up.sh` は、Minikube v1.39.0（Kubernetes v1.37.0）、Kong Operator 2.4.0-rapid.3.1（Helm chart 1.5.0-rapid.3.1）、実際の Konnect で、最後まで通ることを確認した。その過程で、設定を足さないと動かない点が見つかった。いずれも `up.sh` かマニフェストに入れてあるが、別の環境で詰まったときの手がかりとして残す。

まず Minikube である。rootless の Docker 環境では、カーネルモジュール `br_netfilter` を読み込めず、既定の `bridge` CNI だと Pod から Service（ClusterIP）に届かない。このため CNI は `kindnet` にした。ただし kindnet は、ノード内の `FORWARD` の既定（`DROP`）を変えないため、Pod CIDR（`10.244.0.0/16`）の転送を `iptables` で許可している。ノードを再起動すると消えるので、`up.sh` が毎回入れ直す。イメージのビルドは `minikube image build` で行う。`-f` を使うときは、コンテキストのディレクトリを cwd にして `.` を渡さないと、何も作らずに終了コード 0 で終わる。

次に Kong Operator である。Operator は、`konghq.com/secret=true` のラベルが付いた Secret しか読まない。ラベルが無いと、Konnect のトークンの Secret が見つからず、Control Plane が作られない。DataPlane の Service は、Minikube に LoadBalancer の実装が無く EXTERNAL-IP が `<pending>` のままになり、Operator が Ready と見なさないため、ClusterIP にした。AI Gateway を Operator で動かすには、`1.5.0-rapid.3.1` 以降の chart と `ENABLE_CONTROLLER_AIGATEWAYDATAPLANE=true` が要る。AI Gateway の DataPlane は、既定では TLS の 8443 しか公開しないため、`network.services.ingress.ports` で HTTP の 80 を足している。LLM の API キーは、`AIGatewayModelProvider` の `secretRef` で Secret（`llm-api-key`）から読ませる。

最後に、トークン比較の公平さに効く点がある。AI Gateway の `AIGatewayModel` は、クライアントが送る `model` に Model の名前（`/` を含められない。このデモでは `LLM_MODEL` の末尾を使う）を、上流へ送る名前に target の `name`（`LLM_MODEL` そのまま）を使う。両者が食い違うと 404 や 503 になる。なお、旧構成（Kong Gateway の `ai-proxy-advanced` と `ai-mcp-proxy`）では、標準の MCP の tool 用に Route を足す必要と、`max_request_body_size` が既定 8,192 バイトで LLM が 400 を返す問題があったが、AI Gateway では不要になった。
