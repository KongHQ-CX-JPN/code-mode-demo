# Agent の実装とシーケンス

デモの AI Agent は、[services/agent/main.py](../services/agent/main.py) の 1 ファイル（FastAPI）である。ブラウザから届いた質問を受け取り、LLM と MCP サーバーのあいだを行き来して回答を作る。そのあいだ、LLM の応答に載る `usage`（実測のトークン数）を足し上げ、進捗を 1 行 1 イベントの NDJSON で流す。標準の MCP と Code Mode の差は、接続する MCP の URL（`mode`）だけで、ループの実装は同じである。ここでは、そのループを、コードの順に追う。

## 一般的な Agent の動き

このデモの Agent を読む前に、LLM を使う Agent の一般的な動きを押さえておく。ポイントは、LLM は tool を実行せず、「この tool を、この引数で呼んでほしい」という要求を返すだけだということである。実際に MCP サーバーを呼ぶのは、Agent である。

```mermaid
sequenceDiagram
    participant C as 🌐 クライアント
    participant A as 🤖 Agent
    participant M as 🔧 MCP サーバー
    participant L as 🧠 LLM

    C->>A: 質問
    A->>M: tools/list
    M-->>A: tool の定義（名前、説明文、引数のスキーマ）
    loop LLM が tool を要求しなくなるまで
        A->>L: 質問、これまでの会話、tool の定義
        L-->>A: tool の呼び出しの要求（実行はしない）、または回答
        opt tool の呼び出しの要求があるとき
            A->>M: tools/call（LLM が指定した tool と引数）
            M-->>A: 結果
            Note over A: 結果を会話に足す
        end
    end
    A-->>C: 最終回答
```

流れは、次のとおりである。

1. Agent は、MCP サーバーから `tools/list` で tool の定義を取る。1 つのサーバーが複数の tool を持つ。
2. Agent は、質問と tool の定義を、1 回の呼び出しでまとめて LLM に渡す。「どの MCP が適切か」を別に聞くことはしない。
3. LLM は、tool の説明文を読んで、tool を呼ぶか、回答するかを決める。tool を呼ぶ場合に返すのは、tool の名前と引数の要求だけである。
4. Agent は、その要求どおりに MCP サーバーの tool を実行し、結果を会話に足す。
5. Agent は、これまでの会話の全部を付けて、LLM をもう一度呼ぶ。LLM は、足りなければ次の tool を要求し、足りれば回答する。tool の結果を渡すときに、「回答せよ」と改めて指示はしない。
6. LLM が tool を要求しなくなった応答が、最終回答である。Agent は、それをクライアントに返す。

LLM が選ぶのは、サーバーではなく、tool である。サーバーを選ぶのは、Agent の設定（このデモでは `mode`）である。また、手順 5 のたびに会話の全部を渡し直すため、tool の結果が大きいと、以後の呼び出しごとにその分の入力トークンがかかる。

## 全体の流れ

`POST /api/ask` が `mode`（`standard` か `codemode`）と質問を受け取ると、Agent は `mode` に対応する MCP の URL に接続し、tool の一覧を取る。標準の MCP では URL が AI Gateway の `/mcp/standard`、Code Mode では Kong Gateway の `/mcp/finance-ledger` になる。LLM の呼び先は、どちらも AI Gateway の `/llm` である。この一覧を OpenAI 形式の `tools` に直して、LLM に渡す。

Agent のコードは、標準の MCP でも Code Mode でも同じで、Code Mode かどうかを判定しない。tool の定義は、Agent にも、システムプロンプトにも書かれておらず、`tools/list` が返したものだけを LLM に渡す。標準の MCP では、API の operation を変換した 4 つの tool（`list_branches`、`list_customers`、`list_products`、`list_transactions`）が返る。Code Mode では、4 つのメタツール（`list_tools`、`search`、`get_schema`、`execute`）が返る。メタツールの使い方は、LLM が説明文を読んで知る。

その後は、LLM を呼び、tool の呼び出しが返ればそれを MCP サーバーで実行し、結果を会話に足して、また LLM を呼ぶ。tool の呼び出しが無くなったとき、その応答が最終回答になる。

```mermaid
sequenceDiagram
    autonumber
    participant B as 🌐 ブラウザ
    participant A as 🤖 Agent
    participant M as 🔧 MCP サーバー<br/>（standard は AI Gateway、codemode は Kong Gateway 経由）
    participant L as 🧠 LLM<br/>（AI Gateway の /llm 経由）

    B->>A: POST /api/ask（mode と question）
    A->>M: tools/list
    M-->>A: tool の一覧
    A-->>B: start イベント（tool 名、カタログの文字数）
    Note over A: messages = system + user（質問）

    loop 最大 MAX_STEPS 回（既定 30）
        alt usage の合計が TOKEN_BUDGET を超えた
            A-->>B: final（status = budget_exceeded）
        end
        A->>L: POST chat/completions（messages と tools、temperature 0）
        L-->>A: 応答と usage
        Note over A: prompt、completion、total、calls を加算
        A-->>B: llm イベント（このステップと累計の usage）
        alt finish_reason が length（出力の上限）
            A-->>B: final（status = truncated）
        else tool_calls が無い
            alt 回答が空で、まだ促していない
                Note over A: 「最終回答を示してください」を 1 度だけ足して続行
            else
                A-->>B: final（status = ok、または empty_answer）
            end
        else tool_calls がある
            par 同じ応答の tool_calls を並列に
                A->>M: tools/call（name と arguments）
                M-->>A: 結果（失敗はエラー文で返す）
            end
            Note over A: 結果を role=tool で messages に足す
            A-->>B: tool イベント（名前、引数、結果の文字数、先頭 600 字）
        end
    end
    A-->>B: final（status = max_steps）
```

## 押さえておく点

トークンの数は、Agent 自身が数えているのではなく、LLM の応答にある `usage` の合計である。LLM は毎回、これまでの会話（`messages`）の全部を受け取るため、tool の結果が大きいと、その後の呼び出しごとに同じ分が入力に再び載る。標準の MCP は、API が返す生データがそのまま `messages` に入る。Code Mode は、LLM が書いた Python がサンドボックスの中で集計し、結果だけが戻る。このデモの差は、この違いから生じる。

終わり方は、`final` イベントの `status` で区別できる。

| `status` | 起きる条件 |
|---|---|
| `ok` | tool の呼び出しが無く、回答がある応答が返った |
| `empty_answer` | 回答が空で、一度促しても空のままだった |
| `truncated` | 出力が `MAX_OUTPUT_TOKENS`（既定 8,192）に達して切れた。生データを LLM 自身が足し算しようとしたときに起きる |
| `budget_exceeded` | 累計の合計が `TOKEN_BUDGET`（既定 1,500,000）を超えた |
| `max_steps` | `MAX_STEPS`（既定 30）回のループで終わらなかった |
| `llm_error` | LLM が 200 以外を返した |
| `error` | 上のどれでもない例外（MCP への接続失敗など） |

tool の呼び出しが失敗しても、ループは止まらない。エラー文を結果として LLM に返し、LLM が自分で修正できるようにしている。

## エンドポイント

| パス | 役割 |
|---|---|
| `GET /api/questions` | プリセットの質問（q1、q2、q3）を返す |
| `GET /api/truth/{qid}` | finance-api が持つ正解を返す。画面で回答と照合する |
| `POST /api/ask` | 上のループを実行し、イベントを NDJSON で流す |
| `GET /healthz` | 死活確認 |

## Cost Management 用のヘッダー

LLM を呼ぶたびに、`ai-cost-mode`（`standard` か `codemode`）と `ai-cost-question`（プリセットなら `q1` から `q3`、自由入力なら `custom`）を付ける（[main.py](../services/agent/main.py) の `question_tag`）。AI Gateway 2.3 以降は、`ai-cost-` で始まるヘッダーを、Konnect の Cost Management のタグとして記録する。タグの使い方は、[README](../README.md) の「Konnect でコストを比較する」にある。

## 設定

URL と上限は、環境変数で変えられる。`up.sh` が作る ConfigMap `demo-endpoints` が、`LLM_URL`、`LLM_MODEL`、`MCP_STANDARD_URL`、`MCP_CODEMODE_URL` を渡す。API キーは、Agent は持たない。AI Gateway が付ける。
