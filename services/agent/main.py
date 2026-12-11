"""金融業務の AI Agent（トークン比較用）。

同じ質問・同じ LLM・同じ API で、MCP の経路だけを切り替えて実行し、LLM の応答に載る usage（実測のトークン数）を集計する。

  mode=standard  Kong が REST を MCP に変換した tool を、LLM が 1 つずつ呼ぶ（API の生データが LLM のコンテキストに入る）
  mode=codemode  LLM が Python を書いて execute に渡す（生データはサンドボックスの中で集計され、結果だけが戻る）

LLM も MCP も、Kong Gateway のデータプレーン（Kong Operator が Kubernetes 上に作る）を通る。進捗は NDJSON で流す（1 行 1 イベント）。
"""
import asyncio
import json
import os
import time

import httpx
from fastapi import FastAPI
from fastapi.responses import JSONResponse, StreamingResponse
from fastmcp import Client

KONG = os.environ.get("KONG_INTERNAL_URL", "http://kong-proxy").rstrip("/")
LLM_URL = os.environ.get("LLM_URL", f"{KONG}/llm")
LLM_MODEL = os.environ.get("LLM_MODEL", "bedrock/claude-sonnet-5-5")
LLM_HEADERS = json.loads(os.environ.get("LLM_HEADERS", "{}"))  # Kong 経由なら不要（キーは Kong の Vault が付ける）
MCP_URLS = {"standard": os.environ.get("MCP_STANDARD_URL", f"{KONG}/mcp/standard"),
            "codemode": os.environ.get("MCP_CODEMODE_URL", f"{KONG}/mcp/finance-ledger")}
FINANCE_API = os.environ.get("FINANCE_API_URL", "http://finance-api.demo.svc.cluster.local").rstrip("/")
MAX_STEPS = int(os.environ.get("MAX_STEPS", "30"))
TOKEN_BUDGET = int(os.environ.get("TOKEN_BUDGET", "1500000"))  # 1 質問あたりの合計トークンの上限（暴走防止）
MAX_OUTPUT_TOKENS = int(os.environ.get("MAX_OUTPUT_TOKENS", "8192"))
TOOL_RESULT_PREVIEW = 600

SYSTEM = ("あなたは銀行・証券会社の業務分析アシスタントです。提供されたツールだけを使って取引データを取得し、"
          "数値は取得したデータから算出してください。推測や概算はせず、日本語で簡潔に答えてください。"
          "ID だけでなく名称も取得して併記し、金額は円単位で、ランキングは表形式にしてください。")

QUESTIONS = [
    {"id": "q1", "title": "支店別の手数料収入 Top5",
     "text": "2026年10月から12月の全取引について、手数料収入（fee_jpy）の合計が大きい支店を上位5つ、支店名と合計手数料（円）で教えてください。"},
    {"id": "q2", "title": "商品カテゴリ別の売買代金",
     "text": "全取引のうち種別が buy と sell のものを対象に、商品カテゴリ（株式、投資信託など）ごとの売買代金（amount_jpy の合計）を、大きい順に教えてください。"},
    {"id": "q3", "title": "深夜の高額取引（AML 疑い）Top5 顧客",
     "text": "金額が 5,000,000 円以上で、取引時刻が 22:00〜05:59 の取引を対象に、顧客ごとの合計金額が大きい順に上位5名を、顧客名・セグメント・合計金額（円）・件数で教えてください。"},
]

app = FastAPI()
http = httpx.AsyncClient(timeout=180)


def question_tag(question: str) -> str:
    """プリセットの質問ならその ID（q1 など）、自由入力なら custom。Cost Management のタグに使う。"""
    return next((q["id"] for q in QUESTIONS if q["text"] == question), "custom")


def to_openai_tools(mcp_tools):
    return [{"type": "function", "function": {"name": t.name, "description": t.description or "",
                                              "parameters": t.inputSchema or {"type": "object", "properties": {}}}} for t in mcp_tools]


def result_text(res) -> str:
    parts = [c.text for c in res.content if getattr(c, "type", "") == "text"]
    if parts:
        return "\n".join(parts)
    return json.dumps(res.data, ensure_ascii=False, separators=(",", ":")) if res.data is not None else ""


async def run(mode: str, question: str):
    """イベントを yield する非同期ジェネレーター。最後のイベントは type=final。"""
    t0 = time.time()
    usage = {"prompt": 0, "completion": 0, "total": 0, "calls": 0}
    tool_chars = 0
    tool_calls_n = 0
    try:
        async with Client(MCP_URLS[mode]) as mcp:
            mcp_tools = await mcp.list_tools()
            tools = to_openai_tools(mcp_tools)
            catalog_chars = len(json.dumps(tools, ensure_ascii=False))
            yield {"type": "start", "mode": mode, "tools": [t.name for t in mcp_tools], "catalog_chars": catalog_chars}
            messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": question}]
            answer, status, nudged = "", "ok", False
            for step in range(1, MAX_STEPS + 1):
                if usage["total"] > TOKEN_BUDGET:
                    status = "budget_exceeded"
                    answer = f"トークンの上限（{TOKEN_BUDGET:,}）を超えたため中断しました。"
                    break
                # ai-cost- で始まるヘッダーは、AI Gateway 2.3 以降で、Konnect の Cost Management のタグ（mode、question）になる
                r = await http.post(LLM_URL, headers={"Content-Type": "application/json", **LLM_HEADERS,
                                                      "ai-cost-mode": mode, "ai-cost-question": question_tag(question)},
                                    json={"model": LLM_MODEL, "messages": messages, "tools": tools, "temperature": 0, "max_tokens": MAX_OUTPUT_TOKENS})
                if r.status_code != 200:
                    status, answer = "llm_error", f"LLM が {r.status_code} を返しました: {r.text[:300]}"
                    break
                body = r.json()
                u = body.get("usage") or {}
                usage["prompt"] += u.get("prompt_tokens", 0)
                usage["completion"] += u.get("completion_tokens", 0)
                usage["total"] += u.get("total_tokens", u.get("prompt_tokens", 0) + u.get("completion_tokens", 0))
                usage["calls"] += 1
                msg = body["choices"][0]["message"]
                yield {"type": "llm", "step": step, "prompt_tokens": u.get("prompt_tokens", 0),
                       "completion_tokens": u.get("completion_tokens", 0), "usage": dict(usage),
                       "finish_reason": body["choices"][0].get("finish_reason")}
                if body["choices"][0].get("finish_reason") == "length":
                    # 出力の上限で打ち切られた（生データを LLM が自分で足し算しようとして、長い推論を書いたときに起きる）
                    status = "truncated"
                    answer = (msg.get("content") or "") + "\n\n（LLM の出力が上限 {:,} トークンに達して打ち切られました。）".format(MAX_OUTPUT_TOKENS)
                    break
                messages.append({k: v for k, v in msg.items() if k in ("role", "content", "tool_calls") and v is not None})
                calls = msg.get("tool_calls") or []
                if not calls:
                    answer = msg.get("content") or ""
                    if not answer.strip():
                        # 空の応答（途中で打ち切られた等）。もう一度だけ、回答を促す
                        if step < MAX_STEPS and not nudged:
                            nudged = True
                            messages.append({"role": "user", "content": "取得したデータに基づいて、最終的な回答を日本語で示してください。"})
                            continue
                        status = "empty_answer"
                    break

                async def one(c):
                    name = c["function"]["name"]
                    try:
                        args = json.loads(c["function"].get("arguments") or "{}")
                        res = await mcp.call_tool(name, args, raise_on_error=False)
                        return c, name, args, result_text(res), bool(res.is_error)
                    except Exception as e:  # noqa: BLE001 — LLM に返して自己修正させる
                        return c, name, {}, f"tool error: {e}", True
                for c, name, args, text, is_err in await asyncio.gather(*(one(c) for c in calls)):
                    tool_chars += len(text)
                    tool_calls_n += 1
                    messages.append({"role": "tool", "tool_call_id": c["id"], "content": text})
                    yield {"type": "tool", "step": step, "name": name, "args": args if name != "execute" else {"code": args.get("code", "")},
                           "result_chars": len(text), "preview": text[:TOOL_RESULT_PREVIEW], "error": is_err}
            else:
                status, answer = "max_steps", "ステップ数の上限に達したため中断しました。"
    except Exception as e:  # noqa: BLE001
        status, answer = "error", f"{type(e).__name__}: {e}"
    yield {"type": "final", "mode": mode, "status": status, "answer": answer, "usage": usage, "llm_calls": usage["calls"],
           "tool_calls": tool_calls_n, "tool_result_chars": tool_chars, "seconds": round(time.time() - t0, 1)}


@app.get("/api/questions")
async def questions():
    return QUESTIONS


@app.get("/api/truth/{qid}")
async def truth(qid: str):
    if qid not in {q["id"] for q in QUESTIONS}:
        return JSONResponse({"error": "unknown"}, status_code=404)
    r = await http.get(f"{FINANCE_API}/_truth/{qid}")
    return JSONResponse(r.json())


@app.post("/api/ask")
async def ask(body: dict):
    mode = body.get("mode")
    if mode not in MCP_URLS:
        return JSONResponse({"error": "mode must be standard or codemode"}, status_code=400)
    question = (body.get("question") or "").strip()[:2000]
    if not question:
        return JSONResponse({"error": "question is required"}, status_code=400)

    async def gen():
        async for ev in run(mode, question):
            yield json.dumps(ev, ensure_ascii=False) + "\n"
    return StreamingResponse(gen(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}
