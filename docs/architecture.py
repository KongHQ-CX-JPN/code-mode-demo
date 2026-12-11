# Context Mesh のアーキテクチャ図 (docs/context-mesh-architecture.svg) の生成スクリプト。
# A2A_Catalog_demo_compose/docs/architecture.py と同じ Kong ブランド (Dark テーマ) に揃えている。
# 使い方: python3 docs/architecture.py   (座標を直して再生成できる)
import os
W, H = 1360, 990
NAVY, LIME, BAY, WHITE = "#001408", "#CCFF00", "#CDD4CB", "#FFFFFF"
G700, G500, G800, GRID = "#4A4D49", "#858983", "#1A1F1B", "#313919"
FONT = "'Funnel Sans','Hiragino Sans','Noto Sans JP','Yu Gothic','Meiryo',system-ui,sans-serif"
o = []
add = o.append


def esc(t): return t.replace("&", "&amp;").replace("<", "&lt;")


def text(x, y, t, size=14, fill=WHITE, weight=700, anchor="start", extra=""):
    add(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{fill}" text-anchor="{anchor}" {extra}>{esc(t)}</text>')


def label(x, y, t, anchor="middle", fill=BAY, size=12):
    add(f'<text x="{x}" y="{y}" font-size="{size}" font-weight="700" fill="{fill}" text-anchor="{anchor}" paint-order="stroke" stroke="{NAVY}" stroke-width="4" stroke-linejoin="round">{esc(t)}</text>')


def line(pts, kind="main", dots=()):
    d = "M" + " L".join(f"{x},{y}" for x, y in pts)
    if kind == "main":
        st = f'stroke="{LIME}" stroke-opacity="0.85" stroke-width="2" stroke-dasharray="7 5"'; m = 'marker-end="url(#arr)"'
    else:
        st = f'stroke="{G500}" stroke-width="1.6" stroke-dasharray="2 5" stroke-linecap="round"'; m = 'marker-end="url(#arrg)"'
    add(f'<path d="{d}" fill="none" {st} {m}/>')
    for (x, y) in dots:
        add(f'<circle cx="{x}" cy="{y}" r="3.5" fill="{LIME if kind == "main" else G500}"/>')


def step(x, y, n):
    add(f'<circle cx="{x}" cy="{y}" r="12" fill="{LIME}"/>')
    text(x, y + 4.5, str(n), 13, NAVY, 800, "middle")


def node(x, y, w, h, title, sub, kind="app", chip=None):
    if kind == "app":
        add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="16" fill="{G700}"/>')
    elif kind == "ai":
        add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="16" fill="{G800}" stroke="{LIME}" stroke-width="1.5"/>')
    elif kind == "focal":
        add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{WHITE}"/>')
    tc, sc = (NAVY, G700) if kind == "focal" else (WHITE, BAY)
    text(x + 18, y + 29, title, 16, tc)
    text(x + 18, y + 50, sub, 12, sc, 700)
    if chip:
        cw = 20 + 7.2 * len(chip)
        add(f'<rect x="{x + w - cw - 12}" y="{y + 12}" width="{cw}" height="22" rx="11" fill="{NAVY}" stroke="{LIME}" stroke-width="1"/>')
        text(x + w - cw / 2 - 12, y + 27, chip, 11, LIME, 700, "middle")


def frame(x, y, w, h, title, dash=False):
    d = f' stroke-dasharray="6 5"' if dash else ""
    add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="none" stroke="{LIME if dash else G700}" stroke-width="1.4"{d}/>')
    text(x + 16, y + 26, title, 11, LIME, 700, "start", 'letter-spacing="1.2"')


def panel(x, y, w, h, title, lines):
    add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="none" stroke="{G700}" stroke-width="1"/>')
    text(x + 16, y + 26, title, 11, LIME, 700, "start", 'letter-spacing="1.2"')
    for i, t in enumerate(lines):
        text(x + 16, y + 52 + i * 22, t, 13, BAY, 700)



add(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="{FONT}">')
add('<title>Kong Context Mesh（Code Mode）のアーキテクチャ（Control Plane と Data Plane）</title>')
add('<desc>Konnect の Control Plane（codemode-demo と codemode-ai）が設定を持ち、Kubernetes 上の Data Plane（Kong Gateway と AI Gateway）へ配る。Code Mode の MCP は Kong Gateway と mcpserver の Pod を通り、LLM と標準の MCP は AI Gateway を通る。</desc>')
add(f'<defs><pattern id="grid" width="40" height="40" patternUnits="userSpaceOnUse"><path d="M40 0H0V40" fill="none" stroke="{GRID}" stroke-width="0.6" opacity="0.55"/></pattern>'
    f'<marker id="arr" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse"><path d="M1 1L9 5L1 9z" fill="{LIME}"/></marker>'
    f'<marker id="arrg" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M1 1L9 5L1 9z" fill="{G500}"/></marker></defs>')
add(f'<rect width="{W}" height="{H}" fill="{NAVY}"/><rect width="{W}" height="{H}" fill="url(#grid)"/>')


def bar(x0, x1, y0, y1, lines):
    add(f'<rect x="{x0}" y="{y0}" width="{x1 - x0}" height="{y1 - y0}" rx="42" fill="{LIME}"/>')
    g = f'<g transform="translate({(x0 + x1) / 2},{(y0 + y1) / 2}) rotate(-90)">'
    for (t, size, weight, dy) in lines:
        g += f'<text text-anchor="middle" font-size="{size}" font-weight="{weight}" fill="{NAVY}" y="{dy}">{esc(t)}</text>'
    add(g + '</g>')


# ---- 上段: Konnect = Control Plane（定義と配信） ----
frame(40, 30, 1280, 195, "KONNECT（SaaS）  ·  CONTROL PLANE（CP）= 設定を持ち、配る")
node(60, 80, 150, 72, "Source", "finance", "app")
node(250, 80, 170, 72, "MCP サーバー", "finance-ledger", "focal")
node(470, 80, 260, 72, "Control Plane", "codemode-demo（Kong Gateway）", "app", "CP")
node(800, 80, 300, 72, "Control Plane", "codemode-ai（AI Gateway）", "app", "CP")
line([(210, 116), (250, 116)]);   step(230, 98, "A")
line([(420, 116), (470, 116)]);   step(445, 98, "B"); label(445, 142, "配備", "middle", BAY, 11)
text(545, 176, "finance-ledger を配備", 12, BAY, 700)
text(975, 176, "llm · llm-provider · mcp-standard", 12, BAY, 700)

# ---- 下段: Kubernetes = Data Plane ----
frame(40, 250, 1280, 510, "KUBERNETES  ·  DATA PLANE（DP）= 通信を中継する")
KX0, KX1, AX0, AX1, BY0, BY1 = 490, 574, 920, 1004, 280, 560
bar(KX0, KX1, BY0, BY1, [("KONG GATEWAY", 20, 800, -22), ("データプレーン（DP）", 12, 700, -2), ("dataplane · kong-gateway:3.16", 11, 700, 16)])
bar(AX0, AX1, BY0, BY1, [("AI GATEWAY", 20, 800, -22), ("データプレーン（DP）", 12, 700, -2), ("codemode-ai-dp", 11, 700, 16), ("kong-ai-gateway:2.3.0", 11, 700, 32)])

# CP -> DP（設定の配信）
line([(532, 152), (532, 280)], "sub");  label(545, 240, "設定の配信", "start", BAY, 11)
line([(962, 152), (962, 280)], "sub");  label(975, 240, "設定の配信", "start", BAY, 11)

# Agent
node(645, 360, 200, 72, "AI Agent", "LLM と MCP のループ", "ai", "agent")
label(745, 452, "LLM の usage を集計", "middle", BAY, 11)
line([(645, 396), (574, 396)]);   step(610, 378, 1); label(610, 420, "MCP", "middle", BAY, 11)
line([(845, 396), (920, 396)]);   label(882, 388, "LLM", "middle", BAY, 11)

# Code Mode: Pod
frame(60, 300, 390, 336, "mcpserver-* の Pod（1 コンテナ）", dash=True)
node(80, 340, 350, 72, "MCP サーバー", "finance-ledger（FastMCP の CodeMode）", "focal")
node(80, 490, 350, 72, "サンドボックス", "LLM の Python を実行", "ai")
for i, t in enumerate(["メタツール: search, get_schema, execute", "箱の外へ出る道は call_tool だけ", "実行時間とメモリに上限がある"]):
    text(80, 586 + i * 18, t, 12, BAY, 700)
line([(490, 376), (430, 376)]);   step(460, 358, 2)
line([(160, 412), (160, 490)]);   step(160, 451, 3); label(178, 455, "execute", "start", BAY, 11)
line([(340, 490), (340, 412)]);   step(340, 451, 4); label(322, 455, "call_tool", "end", BAY, 11)
node(80, 676, 350, 72, "Kong Operator", "Konnect の配備を受けて Pod を作る", "app")
line([(255, 676), (255, 636)]);   step(235, 658, "C"); label(272, 662, "Pod を作成", "start", BAY, 11)

# finance-api
node(650, 604, 220, 72, "finance-api", "元の REST API（demo ns）", "app")
line([(430, 526), (470, 526), (470, 640), (650, 640)]);  step(560, 640, 5); label(560, 664, "REST（HTTP は箱の外が代行）", "middle", BAY, 11)

# AI Gateway: LLM と標準 MCP
node(1050, 330, 230, 72, "LLM（上流）", "claude-sonnet-5-5", "app")
node(1050, 480, 230, 72, "標準 MCP", "mcp-standard（tool 4 つ）", "app")
line([(1004, 366), (1050, 366)]);  label(1027, 356, "/llm", "middle", BAY, 11)
line([(1004, 516), (1050, 516)])
line([(1165, 552), (1165, 640), (870, 640)]);  label(1020, 664, "REST に変換して呼ぶ", "middle", BAY, 11)

# ---- 下: 誰の持ち物か ----
panel(40, 790, 410, 160, "KONNECT が持つもの", ["Source と MCP サーバーの定義", "MCP サーバーのコード（Basic では生成・管理）", "Control Plane の設定（Kong Gateway と AI Gateway）", "コードは実行しない"])
panel(475, 790, 410, 160, "CP と DP の役割", ["CP: Konnect 上。設定を持ち、DP へ配る", "DP: Kubernetes 上。設定に従い通信を中継する", "Kong Gateway DP: Code Mode の MCP を中継", "AI Gateway DP: LLM と標準の MCP を中継", "Kong Operator: CP、DP、Pod を作り、管理する"])
panel(910, 790, 410, 160, "POD が持つもの（サンドボックスの持ち主）", ["MCP サーバーと、サンドボックスは、同じコンテナ", "コードの実行は、すべてここで行われる", "社内 API の認証と呼び出しも、Pod が代行する"])
add('</svg>')
out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "context-mesh-architecture.svg")
open(out, "w").write("\n".join(o))
print(out)
