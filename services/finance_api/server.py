"""Code Mode デモ用の金融ダミー API（リテール銀行・証券の取引明細）。

標準ライブラリのみ。件数の多い明細を、ページ単位でしか返さない（集計用のエンドポイントは意図的に持たない）。
この API を、Kong が MCP に変換して公開する（標準 MCP）経路と、FastMCP の Code Mode が MCP にする経路の両方が使う。
乱数は固定シードで、起動のたびに同じデータになる。`/_truth/*` は、デモの答え合わせ用で、OpenAPI にも MCP にも出さない。
"""
import json
import os
import random
from collections import defaultdict
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

TXN_COUNT = int(os.environ.get("TXN_COUNT", "600"))
# OpenAPI の servers[0].url。Context Mesh の MCP サーバーは、この URL へ call_tool の HTTP リクエストを送る（クラスタ内の Service DNS）
PUBLIC_API_URL = os.environ.get("PUBLIC_API_URL", "http://finance-api.demo.svc.cluster.local")
MAX_PAGE = 100
LARGE_AMOUNT = 5_000_000          # 高額取引のしきい値（円）
NIGHT_HOURS = set(range(22, 24)) | set(range(0, 6))  # 深夜帯（22:00〜05:59）

BRANCH_NAMES = ["東京中央", "丸の内", "新宿", "渋谷", "横浜みなとみらい", "大宮", "千葉", "名古屋栄", "大阪梅田", "大阪難波",
                "京都", "神戸三宮", "広島", "福岡天神", "札幌大通", "仙台", "金沢", "静岡", "岡山", "那覇"]
REGIONS = ["関東"] * 7 + ["中部"] + ["関西"] * 4 + ["中国", "九州", "北海道", "東北", "中部", "中部", "中国", "沖縄"]
SURNAMES = ["佐藤", "鈴木", "高橋", "田中", "伊藤", "渡辺", "山本", "中村", "小林", "加藤", "吉田", "山田", "佐々木", "山口", "松本", "井上", "木村", "林", "斎藤", "清水"]
GIVEN = ["太郎", "花子", "一郎", "美咲", "健太", "陽子", "大輔", "由美", "翔", "愛", "拓也", "真理", "直樹", "恵", "亮", "裕子", "誠", "彩", "浩", "舞"]
PRODUCTS = [  # (名前, カテゴリ)
    ("国内株式（東証プライム）", "株式"), ("国内株式（グロース）", "株式"), ("米国株式", "株式"),
    ("グローバル株式ファンド", "投資信託"), ("日本債券ファンド", "投資信託"), ("バランス型ファンド", "投資信託"),
    ("米ドル建て債券", "債券"), ("個人向け国債", "債券"),
    ("米ドル定期預金", "外貨預金"), ("豪ドル定期預金", "外貨預金"),
    ("終身保険（円建て）", "保険"), ("変額年金保険", "保険"),
]
SEGMENTS = ["マス", "アフルエント", "プライベート"]
TYPES = ["buy", "sell", "deposit", "withdraw"]
CHANNELS = ["branch", "online", "mobile", "atm"]


def build():
    rnd = random.Random(20261208)
    branches = [{"branch_id": f"BR{i + 1:02d}", "name": f"{n}支店", "region": REGIONS[i]} for i, n in enumerate(BRANCH_NAMES)]
    customers = []
    for i in range(300):
        customers.append({
            "customer_id": f"C{i + 1:04d}",
            "name": f"{rnd.choice(SURNAMES)} {rnd.choice(GIVEN)}",
            "segment": rnd.choices(SEGMENTS, [70, 24, 6])[0],
            "branch_id": rnd.choice(branches)["branch_id"],
            "opened": (datetime(2026, 12, 8) - timedelta(days=rnd.randint(200, 6000))).date().isoformat(),
        })
    products = [{"product_id": f"P{i + 1:02d}", "name": n, "category": c,
                 "fee_rate": rnd.choice([0.002, 0.005, 0.0075, 0.01, 0.0165, 0.022])} for i, (n, c) in enumerate(PRODUCTS)]
    # 深夜・高額の取引を集中させる顧客（AML のデモ用）。少数の顧客に偏らせる
    suspicious = rnd.sample([c["customer_id"] for c in customers], 8)
    by_id = {c["customer_id"]: c for c in customers}
    start = datetime(2026, 10, 1)
    txns = []
    for _ in range(TXN_COUNT):
        cust = rnd.choice(customers)
        seg_scale = {"マス": 1.0, "アフルエント": 4.0, "プライベート": 12.0}[cust["segment"]]
        prod = rnd.choice(products)
        amount = int(rnd.lognormvariate(12.2, 0.9) * seg_scale / 10) * 10
        hour = rnd.choices(range(24), [1] * 6 + [4] * 4 + [6] * 8 + [3] * 4 + [1] * 2)[0]
        ts = start + timedelta(days=rnd.randint(0, 67), hours=hour, minutes=rnd.randint(0, 59), seconds=rnd.randint(0, 59))
        if rnd.random() < 0.05:
            cust = by_id[rnd.choice(suspicious)]
            amount = rnd.randint(500, 3000) * 10_000
            ts = ts.replace(hour=rnd.choice([22, 23, 0, 1, 2, 3, 4]))
        typ = rnd.choices(TYPES, [38, 28, 18, 16])[0]
        fee = int(amount * prod["fee_rate"]) if typ in ("buy", "sell") else 0
        txns.append({
            "timestamp": ts.isoformat(timespec="seconds"), "customer_id": cust["customer_id"],
            "branch_id": cust["branch_id"], "product_id": prod["product_id"], "type": typ,
            "amount_jpy": amount, "fee_jpy": fee, "channel": rnd.choice(CHANNELS),
        })
    txns.sort(key=lambda t: t["timestamp"])
    txns = [{"txn_id": f"T{n + 1:06d}", **t} for n, t in enumerate(txns)]
    return branches, customers, products, txns


BRANCHES, CUSTOMERS, PRODUCTS_T, TXNS = build()
B_BY_ID = {b["branch_id"]: b for b in BRANCHES}
C_BY_ID = {c["customer_id"]: c for c in CUSTOMERS}
P_BY_ID = {p["product_id"]: p for p in PRODUCTS_T}


def paged(items, q):
    limit = max(1, min(int(q.get("limit", ["50"])[0]), MAX_PAGE))
    offset = max(0, int(q.get("offset", ["0"])[0]))
    return 200, {"total": len(items), "limit": limit, "offset": offset, "items": items[offset:offset + limit]}


def one(q, key):
    return q.get(key, [None])[0] or None


def list_branches(q):
    return paged(BRANCHES, q)


def list_products(q):
    return paged(PRODUCTS_T, q)


def list_customers(q):
    items = CUSTOMERS
    for key in ("branch_id", "segment"):
        if one(q, key):
            items = [c for c in items if c[key] == one(q, key)]
    return paged(items, q)


def list_transactions(q):
    items = TXNS
    for key in ("customer_id", "branch_id", "product_id", "type", "channel"):
        if one(q, key):
            items = [t for t in items if t[key] == one(q, key)]
    if one(q, "date_from"):
        items = [t for t in items if t["timestamp"][:10] >= one(q, "date_from")]
    if one(q, "date_to"):
        items = [t for t in items if t["timestamp"][:10] <= one(q, "date_to")]
    if one(q, "min_amount"):
        items = [t for t in items if t["amount_jpy"] >= int(one(q, "min_amount"))]
    return paged(items, q)


# ---- 答え合わせ用（OpenAPI・MCP には出さない）----
def truth_q1(_):
    fee = defaultdict(int)
    for t in TXNS:
        fee[t["branch_id"]] += t["fee_jpy"]
    top = sorted(fee.items(), key=lambda kv: -kv[1])[:5]
    return 200, {"question": "q1", "top5": [{"branch_id": b, "branch": B_BY_ID[b]["name"], "fee_jpy": v} for b, v in top]}


def truth_q2(_):
    amt = defaultdict(int)
    for t in TXNS:
        if t["type"] in ("buy", "sell"):
            amt[P_BY_ID[t["product_id"]]["category"]] += t["amount_jpy"]
    top = sorted(amt.items(), key=lambda kv: -kv[1])
    return 200, {"question": "q2", "ranking": [{"category": c, "trade_amount_jpy": v} for c, v in top]}


def truth_q3(_):
    tot = defaultdict(lambda: [0, 0])
    for t in TXNS:
        if t["amount_jpy"] >= LARGE_AMOUNT and int(t["timestamp"][11:13]) in NIGHT_HOURS:
            tot[t["customer_id"]][0] += t["amount_jpy"]
            tot[t["customer_id"]][1] += 1
    top = sorted(tot.items(), key=lambda kv: -kv[1][0])[:5]
    return 200, {"question": "q3", "top5": [{"customer_id": c, "name": C_BY_ID[c]["name"], "segment": C_BY_ID[c]["segment"],
                                             "total_jpy": v[0], "count": v[1]} for c, v in top]}


def spec():
    def p(name, desc, typ="string"):
        return {"name": name, "in": "query", "required": False, "description": desc, "schema": {"type": typ}}
    page = [p("limit", f"1 ページの件数（既定 50、最大 {MAX_PAGE}）", "integer"), p("offset", "取得開始位置（既定 0）", "integer")]

    def op(op_id, summary, desc, params):
        return {"get": {"operationId": op_id, "summary": summary, "description": desc, "parameters": params + page,
                        "responses": {"200": {"description": "OK", "content": {"application/json": {"schema": {"type": "object"}}}}}}}
    return {
        "openapi": "3.0.3",
        "info": {"title": "Retail Banking Ledger API", "version": "1.0.0",
                 "description": "リテール銀行・証券の取引明細 API。件数が多いため、一覧はページ単位（最大100件）で返す。集計 API はない。"},
        "servers": [{"url": PUBLIC_API_URL}],
        "paths": {
            "/branches": op("list_branches", "支店の一覧", "支店 ID・名称・地域を返す。", []),
            "/products": op("list_products", "商品の一覧", "商品 ID・名称・カテゴリ（株式、投資信託、債券、外貨預金、保険）・手数料率を返す。", []),
            "/customers": op("list_customers", "顧客の一覧", "顧客 ID・氏名・セグメント・取引支店を返す。",
                             [p("branch_id", "支店 ID で絞る（例 BR01）"), p("segment", "セグメントで絞る（マス / アフルエント / プライベート）")]),
            "/transactions": op("list_transactions", "取引明細の一覧",
                                "取引 ID・日時・顧客・支店・商品・種別（buy / sell / deposit / withdraw）・金額（円）・手数料（円）・チャネルを時刻順に返す。"
                                "対象期間は 2026-10-01 から 2026-12-07。",
                                [p("customer_id", "顧客 ID"), p("branch_id", "支店 ID"), p("product_id", "商品 ID"),
                                 p("type", "種別（buy / sell / deposit / withdraw）"), p("channel", "チャネル（branch / online / mobile / atm）"),
                                 p("date_from", "開始日 YYYY-MM-DD"), p("date_to", "終了日 YYYY-MM-DD"), p("min_amount", "金額（円）の下限", "integer")]),
        },
    }


ROUTES = {"/branches": list_branches, "/products": list_products, "/customers": list_customers, "/transactions": list_transactions,
          "/openapi.json": lambda q: (200, spec()), "/_truth/q1": truth_q1, "/_truth/q2": truth_q2, "/_truth/q3": truth_q3,
          "/healthz": lambda q: (200, {"status": "ok", "transactions": len(TXNS), "customers": len(CUSTOMERS)})}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlparse(self.path)
        fn = ROUTES.get(url.path)
        try:
            status, body = fn(parse_qs(url.query)) if fn else (404, {"error": "not found"})
        except (ValueError, KeyError) as e:
            status, body = 400, {"error": str(e)}
        data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        print(f"{datetime.now().isoformat()} {fmt % args}", flush=True)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Handler).serve_forever()
