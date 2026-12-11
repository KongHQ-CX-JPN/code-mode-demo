# 実行シーケンス

以下は保存された個別の実行例であり、呼び出し順や回数は実行ごとに変わる。

## Agent は LLM に何を渡すか

先に、Agent の動きを正確に書いておく。次の節の図は、これを前提にしている。

Agent のコードは、標準の MCP でも Code Mode でも同じで、Code Mode かどうかの判定も、Code Mode 用の指示も持たない。違うのは、接続する MCP の URL だけである。Agent は、その URL に `tools/list` を送って、返ってきた tool の定義を、そのまま LLM に渡す。質問と一緒に LLM に渡される tool は、このとき MCP サーバーが返したものだけである。tool の定義は、Agent のコードにも、システムプロンプトにも書かれていない。

```mermaid
%%{init: {'theme':'base', 'themeVariables': {'fontSize': '16px'}}}%%
sequenceDiagram
    participant A as 🤖 Agent
    participant M as 🔧 MCP サーバー
    participant L as 🧠 LLM

    A->>M: tools/list（接続先の URL は mode で決まる）
    M-->>A: tool の定義
    Note over A: そのまま OpenAI 形式の tools に直す
    A->>L: 質問と、その tools
    Note over L: tools の説明文を読んで、どう使うかを決める
    L-->>A: tool の呼び出し、または回答
```

標準の MCP と Code Mode で、MCP サーバーが `tools/list` で返す tool は、次のように違う。

| mode | 接続先 | `tools/list` が返す tool | 1 回目の LLM 呼び出しの入力 |
|---|---|---|---|
| standard | AI Gateway の `/mcp/standard` | `list_branches`、`list_customers`、`list_products`、`list_transactions` | 1,477 トークン（q1） |
| codemode | Kong Gateway の `/mcp/finance-ledger` | `list_tools`、`search`、`get_schema`、`execute` | 1,361 トークン（q1） |

Code Mode のメタツールの使い方（`execute` に Python を渡すこと、コードの中で `call_tool` を使えること）は、LLM が、各メタツールの説明文を読んで知る。この説明文は、Context Mesh の MCP サーバーが持っている。Agent は、LLM に何も教えていない。

### Code Mode の LLM は、なぜ `list_tools` から始めるのか

Code Mode の LLM に渡る情報は、質問と、4 つのメタツールの定義だけである。`tools/list` が返した説明文は、次のとおりである（引数のスキーマは省略した）。

| メタツール | 説明文（原文） |
|---|---|
| `list_tools` | List all available tools. Use to see the full catalog before searching or calling tools. |
| `search` | Search for available tools by query. Returns matching tools ranked by relevance. |
| `get_schema` | Get parameter schemas for specific tools. Use after searching to get the detail needed to call a tool. |
| `execute` | Chain `await call_tool(...)` calls in one Python block; prefer returning the final answer from a single block. Use `return` to produce output. Only `call_tool(tool_name: str, params: dict) -> Any` is available in scope. |

`execute` の説明文は、コードの中では `call_tool(tool_name, params)` しか使えないと言っている。しかし、この時点の LLM は、`call_tool` に渡す `tool_name` を 1 つも知らない。「支店別の手数料」と聞かれても、対応する operation の名前も、引数も、メタツールの定義からは分からない。`execute` をいきなり書くと、存在しない名前を推測することになる。

そこで LLM は、説明文を読んで、名前を知る手段を探す。`list_tools` は「呼ぶ前に全カタログを見るために使う」、`get_schema` は「探したあとに、呼ぶのに必要な詳細を得るために使う」と書いてある。説明文が、`list_tools`（または `search`）、`get_schema`、`execute` という順序を示唆しており、LLM はそれに従っている。このデモは tool が 4 つしかないため、`search` でキーワードを当てるより、`list_tools` で全部見るほうが確実だと判断したと思われる。

この順序は、LLM の判断であって、Agent も MCP サーバーも強制していない。実行のたびに、`search` から始める、`get_schema` を挟む、といった違いが出うる。後の図は、保存した 1 回の実行の動きである。tool が数百になれば、`list_tools` の結果は大きくなるため、実際には `search` で絞る使い方が自然になる。

### `list_tools` のあと、LLM が Python を書くまで

LLM が `execute` に Python を渡すのは、`execute` が「Python のコードを引数に取る tool」として定義されているからである。引数 `code` の説明は「Python async code to execute tool calls」で、`execute` の説明文は「コードの中では `call_tool` を `await` で呼べ」と言っている。メタツールのうち、データを取れるのは `execute` だけで（`list_tools`、`search`、`get_schema` は tool を探す道具で、取引データは返さない）、LLM には、データを取るために Python を書く以外の道がない。

保存した q1 の実行（Code Mode）を、順に追うと、次のようになる。

| step | LLM が呼んだもの | 結果 |
|---|---|---|
| 1 | `list_tools`（`detail` に `detailed` を指定） | operation の名前、説明、引数が返る（`finance_list_transactions` の `date_from`、`date_to`、`limit`、`offset` など） |
| 2 | `execute`（支店の一覧と、取引 5 件を取るコード） | 成功。戻り値の形を、実際の値で確かめている |
| 3 | `execute`（全ページを取り、支店ごとに足すコード） | `KeyError: result`。戻り値の形を推測して書き、外れた |
| 4 | `execute`（`str(r)[:300]` だけを返すコード） | 成功。形を確かめ直している |
| 5 | `execute`（`collections` を使って集計するコード） | `No module named 'collections'`。サンドボックスでは `import` できない標準ライブラリがある |
| 6 | `execute`（素の `dict` で集計するコード） | 成功。上位の支店と、合計が返る |

step 1 で `detailed` を選んだため、引数まで分かり、`get_schema` を呼ばずに `execute` へ進めた。step 2 以降は、コードの中でページを繰り返し取り、支店ごとに足し算をして、結果だけを `return` している。標準の MCP では、足し算は LLM が文章の中で行うしかないが、Code Mode ではコードに任せられる。トークンが減るのは、このためである。

エラーが出たとき、エラー文は tool の結果として LLM に返り、LLM がそれを読んで書き直している（step 3 から 4、step 5 から 6）。Agent は、何もしていない。なお、この記録は、後の図に使った実行とは別の実行である。LLM の動きは実行のたびに変わるため、回数や、エラーの内容は一致しない。

Code Mode の図に出てくる `list_tools` は、2 つの別のものを指すので、区別しておく。Agent が MCP に送る `tools/list` は、接続したときの 1 回だけで、LLM に渡す tool の定義を得るためのものである。LLM が呼ぶメタツールの `list_tools` は、元の API の operation の一覧を返す、tool の 1 つである。

Agent の実装の全体は、[Agent の実装](agent.md) にある。

## 質問ごとの動き（シーケンス）

画面の 3 つのボタンが、標準の MCP と Code Mode で、それぞれどう動くかを示す。[測定結果](results.md) とは別の 1 回の実行を、Agent が流すイベント（LLM の呼び出し、tool の呼び出し）から起こした。LLM は実行のたびに動きが変わるため、呼び出しの回数や、コードの書き直しの回数は、実行ごとに違う。ここで見るべきは、回数ではなく、生データがどこを流れるかである。

標準の MCP では、生データが LLM のコンテキストに入り、次の呼び出しから毎回読み直される。Code Mode では、生データは MCP サーバーの中（サンドボックス）に留まり、LLM に戻るのは、`return` した小さな結果だけである。図の「文字」は、tool が LLM に返した文字数である。

### q1 支店別の手数料収入 Top5

標準の MCP は、明細を 100 件ずつ 6 ページ取り、合計 11 万文字ほどの生データを LLM に渡す。LLM は、それを読んで、支店ごとの合計を自分で足す。合計トークンは 81,277 だった。

```mermaid
%%{init: {'theme':'base', 'themeVariables': {'fontSize': '16px'}}}%%
sequenceDiagram
    participant A as 🤖 Agent
    participant L as 🧠 LLM
    participant K as 🛡️ AI Gateway<br/>/mcp/standard
    participant F as 🏦 finance-api

    A->>K: tools/list
    K-->>A: tool 定義 4 つ
    A->>L: 質問と tool 定義 4 つ（入力 1,477）
    L-->>A: list_branches と list_transactions を呼ぶ
    A->>K: list_branches / list_transactions（offset 0）
    K->>F: GET /branches、/transactions
    F-->>A: 生データ 19,333 文字
    A->>L: 生データを会話に追加（入力 11,858）
    L-->>A: list_transactions の残り 5 ページを呼ぶ
    A->>K: list_transactions（offset 100〜500、5 並列）
    K->>F: GET /transactions
    F-->>A: 生データ 91,327 文字
    A->>L: 生データ全部を会話に追加（入力 60,378）
    Note over L: 600 件を自分で支店ごとに足し算（出力 6,662）
    L-->>A: 回答（Top5）

```

Code Mode では、LLM は、まず `list_tools` で operation の名前を見て、`execute` に Python を渡す。ページの繰り返しも集計も、サンドボックスの中で行われ、LLM に戻るのは短い結果である。この実行では、コードのエラーが 2 回あり、LLM がそれを読んで書き直した。合計トークンは 23,720 だった。

```mermaid
%%{init: {'theme':'base', 'themeVariables': {'fontSize': '16px'}}}%%
sequenceDiagram
    participant A as 🤖 Agent
    participant L as 🧠 LLM
    participant M as ⚡ MCP サーバー<br/>（サンドボックス）
    participant F as 🏦 finance-api

    A->>M: tools/list
    M-->>A: メタツール 4 つ（list_tools、search、get_schema、execute）
    A->>L: 質問とメタツール 4 つ（入力 1,361）
    L-->>A: list_tools を呼ぶ要求（メタツールの 1 つ）
    A->>M: tools/call list_tools
    M-->>A: operation の一覧 933 文字
    A->>L: 一覧を tool の結果として会話に足し、LLM を呼ぶ
    L-->>A: execute の要求（Python のコードを書く）
    A->>M: tools/call execute（コードを渡す）
    rect rgb(232, 245, 232)
    Note over M,F: サンドボックスの中で call_tool と集計
    M->>F: GET /branches、/transactions
    F-->>M: 生データ（LLM には戻らない）
    end
    M-->>A: 結果 2,011 文字（エラー文のこともある）
    A->>L: 結果を tool の結果として会話に足し、LLM を呼ぶ
    Note over A,L: execute の要求、実行、結果を LLM へ、を数回繰り返す<br/>（エラーなら LLM が読んで書き直す）。LLM に戻るのは 46〜300 文字ほど
    L-->>A: 回答（Top5）

```

### q2 商品カテゴリ別の売買代金

標準の MCP は、buy と sell の明細を別々にページごとに取り、商品マスタと照らして合計する。3 回目の LLM 呼び出しで、出力が上限の 8,192 トークンに達して打ち切られ（`finish_reason` が `length`）、回答の本文は空のまま終わった。この出力に何が書かれていたかは、記録していない。入力側は、1 回目が 1,486、2 回目が 21,354、3 回目が 38,903 トークンと増えている。

```mermaid
%%{init: {'theme':'base', 'themeVariables': {'fontSize': '16px'}}}%%
sequenceDiagram
    participant A as 🤖 Agent
    participant L as 🧠 LLM
    participant K as 🛡️ AI Gateway<br/>/mcp/standard
    participant F as 🏦 finance-api

    A->>K: tools/list
    K-->>A: tool 定義 4 つ
    A->>L: 質問と tool 定義 4 つ（入力 1,486）
    L-->>A: list_products、buy と sell の list_transactions
    A->>K: list_products / list_transactions（buy、sell）
    K->>F: GET /products、/transactions
    F-->>A: 生データ 37,417 文字
    A->>L: 生データを会話に追加（入力 21,354）
    L-->>A: 残りのページを呼ぶ（buy 2 ページ、sell 1 ページ）
    A->>K: list_transactions（offset 100、200）
    K->>F: GET /transactions
    F-->>A: 生データ 32,830 文字
    A->>L: 生データ全部を会話に追加（入力 38,903）
    Note over L: 380 件を自分でカテゴリごとに足し算<br/>出力が上限 8,192 トークンに達する
    L--xA: 回答なし（打ち切り）

```

Code Mode は、商品マスタと明細の結合を、サンドボックスの中のコードで行う。この実行では、戻り値の型を確かめるためのエラーが 2 回あり、LLM が書き直したあと、回答に至った。合計トークンは 27,668 だった。

```mermaid
%%{init: {'theme':'base', 'themeVariables': {'fontSize': '16px'}}}%%
sequenceDiagram
    participant A as 🤖 Agent
    participant L as 🧠 LLM
    participant M as ⚡ MCP サーバー<br/>（サンドボックス）
    participant F as 🏦 finance-api

    A->>M: tools/list
    M-->>A: メタツール 4 つ（list_tools、search、get_schema、execute）
    A->>L: 質問とメタツール 4 つ（入力 1,370）
    L-->>A: list_tools を呼ぶ要求（メタツールの 1 つ）
    A->>M: tools/call list_tools
    M-->>A: operation の一覧 933 文字
    A->>L: 一覧を tool の結果として会話に足し、LLM を呼ぶ
    L-->>A: execute の要求（商品と明細を取って結合するコード）
    A->>M: tools/call execute（コードを渡す）
    rect rgb(232, 245, 232)
    Note over M,F: サンドボックスの中で結合と集計
    M->>F: GET /products、/transactions（buy、sell）
    F-->>M: 生データ（LLM には戻らない）
    end
    M-->>A: 結果 2,091 文字ほど（エラー文のこともある）
    A->>L: 結果を tool の結果として会話に足し、LLM を呼ぶ
    Note over A,L: 戻り値の型のエラーを、LLM が読んで書き直す（2 回）<br/>そのたびに、execute の要求、実行、結果を LLM へ、を繰り返す
    L-->>A: 回答（カテゴリ別の合計）

```

### q3 深夜の高額取引（AML 疑い）Top5 顧客

標準の MCP は、500 万円以上の取引を絞って取れるため、生データが比較的少ない。ただし、顧客名とセグメントを引くために、顧客マスタを 3 ページ取る。合計トークンは 39,212 だった。

```mermaid
%%{init: {'theme':'base', 'themeVariables': {'fontSize': '16px'}}}%%
sequenceDiagram
    participant A as 🤖 Agent
    participant L as 🧠 LLM
    participant K as 🛡️ AI Gateway<br/>/mcp/standard
    participant F as 🏦 finance-api

    A->>K: tools/list
    K-->>A: tool 定義 4 つ
    A->>L: 質問と tool 定義 4 つ（入力 1,504）
    L-->>A: list_transactions（500 万円以上）と list_customers
    A->>K: list_transactions / list_customers
    K->>F: GET /transactions、/customers
    F-->>A: 生データ 18,720 文字
    A->>L: 生データを会話に追加（入力 11,649）
    L-->>A: list_customers の残り 2 ページを呼ぶ
    A->>K: list_customers（offset 100、200）
    K->>F: GET /customers
    F-->>A: 生データ 19,267 文字
    A->>L: 生データ全部を会話に追加（入力 22,283）
    Note over L: 深夜帯の絞り込みと顧客ごとの合計を自分で計算（出力 1,928）
    L-->>A: 回答（Top5）

```

Code Mode は、金額、時刻、顧客マスタとの結合を、1 本のコードで行う。この実行では、コードの書き直しが 1 回あった。合計トークンは 20,200 だった。標準の MCP との差が q1 より小さいのは、標準の側の生データが少ないためである。

```mermaid
%%{init: {'theme':'base', 'themeVariables': {'fontSize': '16px'}}}%%
sequenceDiagram
    participant A as 🤖 Agent
    participant L as 🧠 LLM
    participant M as ⚡ MCP サーバー<br/>（サンドボックス）
    participant F as 🏦 finance-api

    A->>M: tools/list
    M-->>A: メタツール 4 つ（list_tools、search、get_schema、execute）
    A->>L: 質問とメタツール 4 つ（入力 1,388）
    L-->>A: list_tools を呼ぶ要求（メタツールの 1 つ）
    A->>M: tools/call list_tools
    M-->>A: operation の一覧 933 文字
    A->>L: 一覧を tool の結果として会話に足し、LLM を呼ぶ
    L-->>A: execute の要求（取引を絞り、顧客を結合するコード）
    A->>M: tools/call execute（コードを渡す）
    rect rgb(232, 245, 232)
    Note over M,F: サンドボックスの中で、絞り込み、結合、集計
    M->>F: GET /transactions（500 万円以上）、/customers
    F-->>M: 生データ（LLM には戻らない）
    end
    M-->>A: 結果 964 文字ほど（エラー文のこともある）
    A->>L: 結果を tool の結果として会話に足し、LLM を呼ぶ
    Note over A,L: エラーの書き直しを含めて、execute を数回繰り返す
    L-->>A: 回答（Top5）

```
