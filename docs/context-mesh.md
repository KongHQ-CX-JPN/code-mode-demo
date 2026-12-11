# Kong Context Mesh とは

Kong Context Mesh は、社内にある API を、AI Agent が使いやすい MCP サーバーとして生成・配備し、Kong で管理するための仕組みである。OpenAPI などの定義を登録すれば、MCP サーバーが作られ、Kong Gateway の背後で動く。Context Mesh が解くのは、「コスト」と「ガバナンス」を両立させる問題である。本書は、既存の仕組みの限界から順に説明し、その後で仕組みと構成を示す。製品の仕様は更新されるため、細部は公式の [Get started](https://developer.konghq.com/context-mesh/get-started/) を正とする。

## 1. そもそもの課題

AI Agent に社内の API を使わせる方法を説明する前に、用語を 1 つ決めておく。LLM のモデルは、テキストを入力して、テキストを出力するだけの存在で、ツールを呼ぶことも、コードを動かすことも、自分ではできない。モデルの外側には、モデルを呼び出し、出力から「ツールを呼びたい」という依頼を読み取り、実際にツールを実行して、結果をモデルに戻すプログラムがある。これを、本書では「ハーネス」と呼ぶ。Claude Code や、claude.ai、ChatGPT のアプリ、このデモの `services/agent/main.py` は、いずれもハーネスである。ツールの実行は、常に、ハーネス（またはハーネスが委ねた先）の仕事である。

AI Agent に社内の API を使わせる方法は、大きく 2 つに分かれる。1 つは、LLM が MCP の tool を呼ぶたびに結果を読む方法で、もう 1 つは、LLM がコードを書いて、まとめて呼ぶ方法である。どちらも、取引明細のように件数が多いデータを集計する質問で、限界が見える。以下では、同じ質問「手数料収入の上位 5 支店は？」を例に、2 つの流れを描く。取引明細は 1 回に最大 100 件しか取れず、600 件なら 6 ページ分を呼ぶ必要がある。

### パターン 1: LLM が MCP を呼ぶたびに、結果を読む

最も単純な方法は、API の operation を 1 つずつ MCP の tool として LLM に見せ、LLM が必要なぶんだけ呼ぶ形である。LLM が tool の呼び出しを出力すると、ハーネスが MCP サーバーを呼び、返ってきた結果を会話に加えて、LLM をもう一度呼ぶ。MCP サーバーは、Kong AI Gateway の MCP サーバー（`AIGatewayMCPServer`）のように、REST を MCP に変換するものが使われる。

```mermaid
%%{init: {'theme':'base', 'themeVariables': {'fontSize': '16px'}}}%%
sequenceDiagram
    autonumber
    participant L as 🧠 LLM
    participant G as 🦍 AI Gateway<br/>MCP サーバー
    participant A as 🏦 元の API

    Note over L,G: 会話の履歴 = 質問 + tool 定義 4 個
    L->>G: list_transactions（page 1）
    G->>A: GET /transactions?page=1
    A-->>G: 取引 100 件
    G-->>L: 生データ 100 件
    Note over L: 履歴に 100 件ぶん追加
    L->>G: list_transactions（page 2）
    Note over L,G: ここで LLM に送る入力は、質問 + page 1 の生データ
    G->>A: GET /transactions?page=2
    A-->>G: 取引 100 件
    G-->>L: 生データ 100 件
    Note over L: 履歴に 200 件ぶん
    L->>G: list_transactions（page 3 から 6 まで同じ繰り返し）
    G-->>L: 生データ（合計 600 件ぶんが履歴に残る）
    Note over L,G: 最後の呼び出しの入力は、600 件ぶんの生データを含む
    L->>L: 支店ごとの手数料を、LLM 自身が暗算で集計
    L-->>L: 上位 5 支店を回答
```

### パターン 2: LLM がコードを書いて、まとめて呼ぶ

LLM が「このコードを実行したい」と判断すると、モデルは、決まった形式の文字列（tool call）として依頼を出力する。ハーネスは、それを読み取ってコードを実行し、結果をモデルに返す。ChatGPT の「分析中」の表示や、Claude Code が Python や Bash を動かす様子は、この仕組みである。LLM がコードを書き、ページを繰り返し呼ぶ処理や集計をコードにまとめれば、LLM の往復は大きく減る。ここで重要なのは、コードを動かすのは、モデルではなく、ハーネスが（自分で、または隔離した実行環境に委ねて）行うという点である。

```mermaid
%%{init: {'theme':'base', 'themeVariables': {'fontSize': '16px'}}}%%
sequenceDiagram
    autonumber
    participant L as 🧠 LLM のモデル
    participant H as 🧰 ハーネス<br/>Claude Code や claude.ai など
    participant S as 🧪 実行環境<br/>ハーネスが用意するサンドボックス
    participant A as 🏦 社内 API

    L->>H: tool call（Python のコードを文字列で出力）
    H->>S: コードを実行
    loop 全ページ分
        S->>A: 社内 API を呼ぶ（届く場合だけ）
        A-->>S: 取引 100 件
    end
    S->>S: 支店ごとに手数料を集計
    S-->>H: 集計後の結果
    H-->>L: 結果を会話に追加
    L-->>L: 結果を読んで回答を出力
```

この仕組みは、OpenAI と Anthropic が、API の機能として提供している。OpenAI の Code Interpreter は、モデルが「python tool」として呼び出し、隔離された仮想マシン（コンテナ）で Python を動かす。Anthropic の code execution tool は、Claude が Python や Bash を書き、Anthropic が管理するコンテナでサーバー側で実行する。このコンテナは、インターネット接続が無効で、メモリ 5 GiB、CPU 1 つ、ディスク 5 GiB の制約がある。Anthropic には、サンドボックスの中のコードから、利用者が定義した tool を呼べる programmatic tool calling という機能もある。どちらの API でも、ハーネスの役を、ベンダーのサーバーが担う。Anthropic のドキュメントには、API がすべてのコマンドをサーバー側で実行し、結果を同じリクエストの中で Claude に返す、と書かれている。実行環境の持ち主はベンダーで、動く場所はベンダーのクラウドである。Claude Code のようにハーネスが利用者のマシンで動く製品では、Bash はそのマシンで実行され、利用者のマシンの権限と承認の仕組みが、隔離の代わりになる。以上の仕様は、2026 年 12 月 9 日時点の公式ドキュメントに基づく。

## 2. 既存の仕組みの問題点

課題は、一言で言えば次のとおりである。

> **安く正確に動かすには、LLM にコードで処理させる必要がある。しかし、そのコードを動かす場所が、API の統制（Kong）を通らない。Context Mesh は、その場所を、Kong の管理下に置く。**

パターン 1 の問題は、中心がコストである。生データが LLM のトークンとして繰り返し数えられ、精度の低下（LLM の暗算による誤り）と遅さも、同じ原因から生じる。パターン 2 の問題は、中心がガバナンスである。ただし、その中身は、コードを動かすハーネスによって違う。ベンダーのクラウドで動くものから社内 API に到達できるかはネットワーク構成に依存する。利用者の PC で動くツールでは、認証情報や権限の配置を考える必要がある。どちらの場合も、API の認可や記録が Kong を通るかは経路と設定次第である。Context Mesh の Code Mode は、コードによる集計と、Kong を経由した MCP アクセスの管理を組み合わせる選択肢となる。

| 方法 | コスト | ガバナンス |
|------|--------|-----------|
| パターン 1（MCP を 1 回ずつ呼ぶ） | 高い（生データが積み上がる） | 効く（Kong 経由） |
| パターン 2（ベンダーのクラウドのコード実行） | 低い（コードで集計する） | 効かない（社内 API に届かない） |
| パターン 2（社内 PC の Claude Code など） | 低い（コードで集計する） | 端末の単位にとどまる（認証情報が PC にあり、Kong を通らない） |
| Context Mesh の Code Mode | 低い | 効く（Kong 経由で、社内で実行する） |

以下に、2 つのパターンの問題を、詳しく列挙する。

パターン 1 には、次の問題がある。

1. 生データが LLM の会話に積み上がる。LLM は呼び出しのたびに会話の全部を読み直すので、一度入った生データは、以降の呼び出しのたびに入力トークンとして繰り返し数えられる。合計は、呼び出し回数の二乗に近い形で膨らむ。
2. 集計を LLM が自分で行う。LLM の計算は、「それらしい文字列を出力する」ことで行われるため、600 件の合計は誤りやすく、長い推論でトークンも使う。このデモの測定では、出力の上限で打ち切られ、回答が空になった例がある。
3. tool の定義が、API の数に比例して増える。定義だけで、毎回のコンテキストを圧迫する。
4. 呼び出しの往復が多く、遅い。ページ数だけ、LLM の推論を挟む。

パターン 2 には、次の問題がある。

5. ベンダーのクラウドで動く実行環境は、ネットワークが無効な場合、社内 API に届かない。
6. 届かせるには、API の認証情報を実行環境に渡すか、tool として別に用意する必要があり、その設計と責任は利用者にある。認証情報を LLM が書くコードの近くに置くことになり、プロンプトインジェクションの影響範囲が広がる。
7. 使えるのは、そのベンダーのモデルだけで、LLM を切り替えられない。
8. 実行の記録や認可が、ベンダーの仕様や端末の権限に従い、API 単位の統制（Kong のログやプラグイン）を通らない。社内 PC の Claude Code は、社内 API に届くが、「この Agent はこの operation だけ」のような絞り方や、全利用者の一元的な記録は、端末の側ではしにくい。認証情報も、LLM が書いたコードの動く PC に置くことになる。

両方に共通する問題として、社内の API ごとに MCP サーバーを手で作ると、作成と運用の手間が API の数に比例して増え、認証やログの実装がばらばらになる。

Context Mesh は、これらを、MCP サーバーの作り方を変えることで解く。コードの実行環境を、社内の MCP サーバーの中に置き、Kong の管理下で配備する。

## 3. Code Mode の仕組み

Code Mode の MCP サーバーは、LLM に元の tool を見せない。かわりに、少数のメタツールだけを見せる（このデモで `tools/list` が返したのは、`list_tools`、`search`、`get_schema`、`execute` の 4 つだった。`list_tools` は operation の一覧を返す）。`search` は、元の API の operation を名前や説明で探す。`get_schema` は、見つけた operation の引数のスキーマを返す。`execute` は、LLM が書いた Python のコードを、サンドボックスで実行する。

ここでのハーネスは、このデモでは Agent である。Agent は、LLM が出力した `search`、`get_schema`、`execute` の呼び出しを、MCP で Kong 経由の MCP サーバーに渡すだけで、コードは実行しない。コードは MCP サーバーが提供するサンドボックスで実行される。実行場所の推定と確認範囲は「アーキテクチャ」に記す。

LLM は、例えば `search` で必要な operation を探し、`get_schema` で引数を確かめ、`execute` に Python を渡す。実際の順序は LLM の判断によって変わる。このコードの中では、`await call_tool("finance_list_transactions", {...})` のように、元の operation を関数として呼べる。tool の名前は `<Source 名>_<operationId>` の形になる。HTTP の呼び出しはサンドボックスの外で行われ、結果が Python のオブジェクトとして中に渡される。集計や絞り込みはサンドボックスの中で行われ、`return` した値だけが LLM に戻る。

```mermaid
%%{init: {'theme':'base', 'themeVariables': {'fontSize': '16px'}}}%%
sequenceDiagram
    autonumber
    participant L as 🧠 LLM
    participant C as 🔧 Code Mode MCP
    participant X as 📦 サンドボックス
    participant A as 🏦 元の API

    L->>C: search（取引を取る operation を探す）
    C-->>L: finance_list_transactions など
    L->>C: get_schema（引数を確認）
    C-->>L: ページ、期間、支店の指定方法
    L->>C: execute（Python のコード）
    C->>X: コードを実行
    loop 全ページ分
        X->>C: call_tool（finance_list_transactions）
        C->>A: GET /transactions
        A-->>C: 取引 100 件
        C-->>X: Python のオブジェクト
    end
    X->>X: 支店ごとに手数料を集計
    X-->>C: return（上位 5 件だけ）
    C-->>L: 集計後の小さな結果
```

LLM の会話に入るのは、メタツールの定義、LLM が書いたコード、そして集計後の結果だけである。取引の生データは、サンドボックスの中で閉じる。前節の問題との対応は、次のとおりである。

| 前節の問題 | Code Mode での扱い |
|-----------|-------------------|
| 1 生データの積み上がり | 生データは、サンドボックスの中で閉じ、LLM の会話に入らない |
| 2 LLM の暗算 | 集計は、LLM が書いたコードが正確に行う |
| 3 tool 定義の肥大 | メタツールは固定で、API の数に関係しない |
| 4 往復の多さ | ページの繰り返しは、コードの中の `loop` で行い、LLM の推論を挟まない |
| 5 6 社内 API への到達と認証 | 実行環境は、社内の MCP サーバー（Pod）の中にある。API の認証と呼び出しは、箱の外の MCP サーバーが代行し、箱の中のコードは `call_tool` だけを使う。認証情報は、箱に入らない |
| 7 ベンダー依存 | MCP でつなげる Agent と LLM なら、何でも使える |
| 8 API 単位の統制を通らない | MCP サーバーは Kong Gateway の背後にあり、Kong のプラグインとログが効く |
| 共通 手作りの手間 | OpenAPI を Source として登録すれば、MCP サーバーが生成される |

一方で、LLM がコードを書くぶんの出力は増える。件数の少ない質問では、差が小さいか、逆転する。LLM が書くコードの品質にも依存する。

## 4. 構成要素

Context Mesh は、次の要素でできている。

Source は、元になる API の定義である。OpenAPI の仕様を登録するのが基本で、このデモでは、金融 API の OpenAPI を `finance` という名前の Source として登録する。MCP サーバーは、1 つ以上の Source を束ね、Agent に公開する単位である。Source と MCP サーバーは別々に作って紐付けるため、同じ Source を複数の MCP サーバーで使い回せる。

作った MCP サーバーは、Konnect の Control Plane に配備する。Control Plane は、設定を持ち、データプレーンの Kong Gateway に配る役割で、コードは実行しない。配備された MCP サーバーは、Kong Operator が Kubernetes の Deployment として作り、管理する。Pod の名前には `mcpserver-` がつく。Kong Gateway は、その Pod を指す Service を作り、`/mcp/<MCP サーバー名>` で公開する。Agent は、この Kong の URL に MCP でつなぐだけでよい。

配備のモードには、Basic と Advanced（Tech Preview）がある。Basic は、既定の設定で、Konnect が Source から MCP サーバーのコードを生成し、デプロイの管理も Konnect が行う。このデモは Basic である。Advanced は、レプリカ数、CPU とメモリ、ラベルを、利用者が Kong Operator の CRD（`McpServerDataPlane`）で指定できる。ただし、MCP サーバーのコードの管理は、どちらのモードでも Konnect が行い、本番での使用は勧められていない。

定義は、Konnect の API または UI で行う。Kubernetes の CRD（`McpServer`）は、配備された MCP サーバーを写し取るだけで、定義そのものは `kubectl apply` では作れない。このデモの `scripts/context-mesh.sh` が Konnect の API を呼ぶのは、そのためである。

## 5. アーキテクチャ

下の図は、定義から実行までの全体を示す。上段の Konnect で Source と MCP サーバーを定義して配備し（A、B）、Kong Operator が Kubernetes に Pod を作る（C）。実行時は、Agent が Kong 経由で MCP サーバーにつなぎ（1、2）、LLM が書いたコードがサンドボックスで実行され（3）、`call_tool` の呼び出しを MCP サーバーが REST に変えて元の API を呼ぶ（4、5）。

![Context Mesh のアーキテクチャ](context-mesh-architecture.svg)

この図は、観察した構成に基づき、サンドボックスを MCP サーバーのプログラム内に描いている。この配置は以下のプロセス観察からの推定であり、内部実装を直接確認したものではない。

- **Konnect:** 定義と、MCP サーバーのコード（Basic では生成と管理）を持つ。コードは実行しない。
- **Kong Gateway:** MCP のリクエストを Pod に中継するだけで、LLM のコードには触れない。
- **Kong Operator:** Pod を、`mcpserver-` を頭につけた Deployment として作り、管理する。
- **Pod:** MCP サーバーが動き、API を呼び出す。サンドボックスもここにあると推定している。

Pod の構成とプロセスは、実機で確かめた（Kong Operator 2.4、`kong/mcp-server-runner:0.10.0`）。`mcpserver-*` の Pod のコンテナは、`mcp-server` の 1 つだけで、起動時に動く init コンテナ（`init-mcp-server`）が 1 つ付く。`mcp-server` の中で動くプロセスは、`python /mcp-server/app.py` の 1 つだけだった。サンドボックスのための別のコンテナ（サイドカー）はない。サンドボックスは、この Python のプロセスの中で動くものと判断している。プロセスの一覧からは、サンドボックスがその内部にあることまでは見えないが、別のプロセスもコンテナも無いことから、そう読むのが自然である。公式ドキュメントに、サンドボックスの場所を明記した記述は見つかっていない。確認には、次のコマンドを使った。

```bash
kubectl -n default get pods -o name | grep mcpserver-
kubectl -n default get <上で出た pod/mcpserver-... の名前> -o jsonpath='containers={.spec.containers[*].name} init={.spec.initContainers[*].name}{"\n"}'
kubectl -n default exec <同じ pod の名前> -- ps -eo pid,args
```

サンドボックスは、LLM が書いた Python を、できることを絞った箱の中で実行する。箱の中でできるのは、計算、ループ、データの加工など、純粋な Python の処理だけである。説明上はファイルやネットワーク、OS コマンドへのアクセスを制限し、`call_tool` の呼び出しを MCP サーバーが代行する。ただし、このデモでは分離境界を網羅的に検証していない。FastMCP の既定のサンドボックス（`MontySandboxProvider`）には、実行時間 30 秒、メモリ 100 MB、`call_tool` の呼び出し 50 回までという上限がある。この値は FastMCP の既定であり、Context Mesh が同じ値を使うかは、確認できていない。

## 6. どんな場面で効くか

効果が出る場面と、限られる場面がある。開発者が、自分の PC で Claude Code を使い、自分の権限で社内 API を呼ぶ場面では、コードで集計できるため、中間データをモデルに渡す量を抑えられる場合がある。統制も、PC の権限と承認の仕組みが担う。この場面で Code Mode が足すのは、得られる効果は既存の実行環境や統制の設計に依存する。

効果が大きいのは、組織が運用する Agent の基盤である。業務アプリや社内 Agent に LLM を組み込み、PC 上の Claude Code のような手元の実行環境がない場合が、その代表である（このデモの Agent がこれにあたる）。利用者が開発者ではなく、PC に API の認証情報を置けない場合も、同じである。金融のように、API や operation の単位で認可と監査を、全利用者に適切に設定したい場合や、LLM とハーネスをベンダーに依存せず切り替えたい場合にも、Code Mode が効く。つまり、Context Mesh は、個人の開発者ツールの代わりではなく、組織が運用する Agent の、コストとガバナンスを担うものである。なお、Code Mode を使わなくても、「OpenAPI から MCP サーバーを生成し、Kong で管理する」という価値は残る。

## 7. Kong で運用する意味

Context Mesh の MCP サーバーは、Kong Gateway を通って公開される。Agent から MCP サーバーへの経路に、認証、認可、レート制限、ログなど、Kong のプラグインを重ねられる。MCP サーバーを個別に作って散らすと、これらを 1 つずつ実装し直すことになる。Context Mesh は、「API から MCP を作る」ことと、「作った MCP を Kong で統制する」ことを、一続きにする点に価値がある。このデモでは認証と認可を主題にしていないため付けていないが、同じ経路に重ねられる。

## 8. 前提と制約

Context Mesh の MCP サーバーは、Kong Operator が管理する Kong Gateway の Control Plane の上で動く。Operator には、feature gate `mcp-server` を有効にする必要がある。Context Mesh のドキュメントは、配備先を「Kong Operator を入れた Kong Gateway の Control Plane」としている。AI Gateway の Control Plane は、AI のワークロード向けで、Service や Route を持たないとされる。ここに Context Mesh を配備しようとして、Konnect API が 400 を返すことは、このデモで確認した。ただし、この 400 の原因が AI Gateway であることによる仕様上の制約かどうかは、確認できていない（社内の情報では、Context Mesh は tech preview で、将来 AI Gateway に統合される可能性にも触れられているが、時期は不明である）。

Kong AI Gateway の MCP 機能（`AIGatewayMCPServer`）は、tool を 1 つずつ定義する方式で、Code Mode の MCP サーバーを作る機能は見当たらなかった。一方で、Kong のブログには、AI Gateway の AI MCP Proxy を passthrough で前段に置き、Context Mesh が生成した Code Mode のサーバーへ中継する構成が紹介されている。このデモでは、LLM と標準の MCP を AI Gateway に、Code Mode の MCP を Kong Gateway に置いているが、AI Gateway を Code Mode の前段に置く構成は試していない。

以上は、2026 年 12 月時点の観察である。「未対応」と断定せず、顧客に伝えるときは Product に確認するのがよい。

本書には公式ドキュメントの記述、このデモでの観察、そこからの推定が含まれる。未確認の項目は各箇所に記載している。

関連する資料として、全体の構成は [README.md](../README.md)、測定結果は [results.md](results.md)、スクリプトの動きは [scripts.md](scripts.md) にある。図の元データは [architecture.py](architecture.py) で、座標を直して再生成できる。
