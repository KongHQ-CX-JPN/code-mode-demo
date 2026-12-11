// Code Mode Lab: 同じ質問を、標準 MCP と Code Mode の 2 経路で同時に実行し、LLM の usage（実測）を並べる。
const MODES = ["standard", "codemode"];
const $ = (id) => document.getElementById(id);
const nf = new Intl.NumberFormat("ja-JP");
let questions = [];
let selectedId = null;

function col(run, mode) {
  const root = run.root.querySelector(`.col[data-mode="${mode}"]`);
  const q = (role) => root.querySelector(`[data-role="${role}"]`);
  return { root, status: q("status"), total: q("total"), split: q("split"), calls: q("calls"), chars: q("chars"),
           timeline: q("timeline"), answer: q("answer"), check: q("check") };
}

const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

// 回答（Markdown の表と段落だけ）を HTML にする
function renderAnswer(text) {
  const lines = String(text || "").split("\n");
  let html = "", i = 0;
  while (i < lines.length) {
    if (/^\s*\|/.test(lines[i])) {
      const rows = [];
      while (i < lines.length && /^\s*\|/.test(lines[i])) rows.push(lines[i++]);
      const cells = (r) => r.trim().replace(/^\||\|$/g, "").split("|").map((c) => esc(c.trim()));
      const body = rows.filter((r) => !/^\s*\|[\s:|-]+\|\s*$/.test(r));
      html += "<table>" + body.map((r, k) => "<tr>" + cells(r).map((c) => (k === 0 ? `<th>${c}</th>` : `<td>${c}</td>`)).join("") + "</tr>").join("") + "</table>";
    } else {
      if (lines[i].trim()) html += `<p>${esc(lines[i])}</p>`;
      i++;
    }
  }
  return html || "-";
}

function resetCol(run, mode) {
  const c = col(run, mode);
  c.status.textContent = "実行中…"; c.status.className = "status-pill run";
  c.total.textContent = "0"; c.split.textContent = "0 / 0"; c.calls.textContent = "0"; c.chars.textContent = "0";
  c.timeline.innerHTML = ""; c.answer.textContent = "-"; c.check.textContent = ""; c.check.className = "check";
}

function addStep(run, mode, ev) {
  const c = col(run, mode);
  const li = document.createElement("li");
  if (ev.type === "start") {
    li.className = "llm";
    li.innerHTML = `<span class="tag">TOOLS</span>LLM に見せる tool: ${ev.tools.map(esc).join(", ")}（定義 ${nf.format(ev.catalog_chars)} 文字）`;
  } else if (ev.type === "llm") {
    li.className = "llm";
    li.innerHTML = `<span class="tag">LLM #${ev.step}</span>入力 ${nf.format(ev.prompt_tokens)} / 出力 ${nf.format(ev.completion_tokens)} トークン`;
  } else if (ev.type === "tool") {
    const big = ev.result_chars > 20000;
    li.className = "tool" + (big ? " big" : "");
    const code = ev.name === "execute" ? ev.args.code : JSON.stringify(ev.args);
    li.innerHTML = `<span class="tag">TOOL</span>${esc(ev.name)} → ${nf.format(ev.result_chars)} 文字${ev.error ? "（エラー）" : ""}` +
      `<details><summary>${ev.name === "execute" ? "LLM が書いたコード" : "引数"}と結果</summary><pre>${esc(code)}\n\n── result ──\n${esc(ev.preview)}${ev.result_chars > ev.preview.length ? " …" : ""}</pre></details>`;
  }
  c.timeline.appendChild(li);
  c.timeline.scrollTop = c.timeline.scrollHeight;
}

function setCounters(run, mode, usage, chars) {
  const c = col(run, mode);
  c.total.textContent = nf.format(usage.total);
  c.split.textContent = `${nf.format(usage.prompt)} / ${nf.format(usage.completion)}`;
  c.calls.textContent = nf.format(usage.calls);
  c.chars.textContent = nf.format(chars);
}

async function runMode(run, mode, question) {
  const state = run.state;
  resetCol(run, mode);
  const c = col(run, mode);
  let chars = 0, final = null;
  try {
    const res = await fetch("/api/ask", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ mode, question }) });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let nl;
      while ((nl = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, nl).trim(); buf = buf.slice(nl + 1);
        if (!line) continue;
        const ev = JSON.parse(line);
        if (ev.type === "final") { final = ev; continue; }
        addStep(run, mode, ev);
        if (ev.type === "tool") chars += ev.result_chars;
        if (ev.type === "llm") { state[mode] = ev.usage; setCounters(run, mode, ev.usage, chars); updateBars(run); }
      }
    }
  } catch (e) {
    final = { status: "error", answer: String(e), usage: state[mode] || { prompt: 0, completion: 0, total: 0, calls: 0 }, tool_result_chars: chars };
  }
  state[mode] = final.usage; state.final[mode] = final;
  setCounters(run, mode, final.usage, final.tool_result_chars);
  const ok = final.status === "ok";
  c.status.textContent = ok ? `完了 ${final.seconds}s` : `${final.status}`; c.status.className = "status-pill " + (ok ? "ok" : "ng");
  c.answer.innerHTML = renderAnswer(final.answer) + (ok ? "" : `<p style="color:#ff8585">状態: ${esc(final.status)}</p>`);
  updateBars(run);
}

function updateBars(run) {
  const state = run.state, q = (s) => run.root.querySelector(s);
  q(".summary").hidden = false;
  const s = state.standard?.total || 0, m = state.codemode?.total || 0, max = Math.max(s, m, 1);
  for (const [mode, v] of [["standard", s], ["codemode", m]]) {
    const row = q(`[data-row="${mode}"]`);
    row.querySelector(".bar-fill").style.width = (v / max * 100) + "%";
    row.querySelector(".bar-num").textContent = v ? nf.format(v) : "-";
  }
  const fs = state.final.standard, fm = state.final.codemode;
  if (fs && fm && s > 0 && m > 0) {
    const pct = (1 - m / s) * 100;
    q(".reduction").innerHTML = m <= s ? `Code Mode は <b>${pct.toFixed(0)}%</b> 少ないトークンで完了（${(s / m).toFixed(1)} 倍の差）` : `この質問では、Code Mode のほうが ${nf.format(m - s)} トークン多い`;
    const note = [];
    if (fs.status !== "ok") note.push(`標準 MCP は ${fs.status} で、回答を完了できなかった（そこまでに使ったトークンの数字）。`);
    if (fm.status !== "ok") note.push(`Code Mode は ${fm.status}。`);
    q(".verdict").textContent = note.join(" ");
  }
}

// 答え合わせ: finance-api が持つ正解の数値が、回答に含まれるかを数える
async function verify(run, qid, mode) {
  if (!qid) return;
  const c = col(run, mode), final = run.state.final[mode];
  if (!final || final.status !== "ok") { c.check.textContent = "答え合わせ: 回答なし"; c.check.className = "check ng"; return; }
  const truth = await (await fetch(`/api/truth/${qid}`)).json();
  const items = truth.top5 || truth.ranking || [];
  const nums = items.map((x) => x.fee_jpy ?? x.trade_amount_jpy ?? x.total_jpy);
  const text = final.answer.replace(/[,，]/g, "");
  const hit = nums.filter((n) => text.includes(String(n))).length;
  c.check.textContent = `答え合わせ（サーバー側の集計との一致）: ${hit} / ${nums.length} 件`;
  c.check.className = "check " + (hit === nums.length ? "ok" : "ng");
}

// ---- 会話（A2A Catalog Lab と同じ、チャット形式） ----
const messages = $("messages");
const scrollDown = () => { messages.scrollTop = messages.scrollHeight; };
function addMessage(role, text) {
  const art = document.createElement("article");
  art.className = `message ${role}-message`;
  art.innerHTML = `<div class="avatar" aria-hidden="true">${role === "user" ? "YOU" : "AI"}</div><div><p class="message-label">${role === "user" ? "You" : "Finance Agent"}</p><p></p></div>`;
  art.querySelector("div:last-child p:last-child").textContent = text;
  messages.append(art); scrollDown();
}

const ROUTES = [["both", "両方", MODES], ["standard", "標準 MCP のみ", ["standard"]], ["codemode", "Code Mode のみ", ["codemode"]]];
let routeIdx = 0;
$("route-button").addEventListener("click", () => { routeIdx = (routeIdx + 1) % ROUTES.length; $("route-button").textContent = `経路: ${ROUTES[routeIdx][1]}`; $("route-button").classList.toggle("is-on", routeIdx > 0); });
$("clear-button").addEventListener("click", () => { messages.querySelectorAll(":scope > :not(:first-child)").forEach((n) => n.remove()); });

$("q-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const question = $("question").value.trim();
  if (!question) return;
  const preset = questions.find((q) => q.id === selectedId && q.text === question);
  const modes = ROUTES[routeIdx][2];
  $("run").disabled = true;
  addMessage("user", question);
  $("question").value = ""; selectedId = null;
  document.querySelectorAll("#presets button").forEach((x) => x.classList.remove("is-active"));
  const root = $("run-tpl").content.firstElementChild.cloneNode(true);
  const run = { root, state: { final: {} } };
  MODES.forEach((m) => { if (!modes.includes(m)) col(run, m).root.hidden = true; });
  if (modes.length < 2) root.querySelector(".compare").style.gridTemplateColumns = "1fr";
  messages.append(root); scrollDown();
  await Promise.all(modes.map((m) => runMode(run, m, question)));
  await Promise.all(modes.map((m) => verify(run, preset?.id, m).catch(() => {})));
  $("run").disabled = false; scrollDown();
});

(async function init() {
  questions = await (await fetch("/api/questions")).json();
  const box = $("presets");
  questions.forEach((q) => {
    const b = document.createElement("button");
    b.type = "button"; b.textContent = q.title; b.title = q.text;
    b.addEventListener("click", () => {
      selectedId = q.id; $("question").value = q.text; $("question").focus();
      box.querySelectorAll("button").forEach((x) => x.classList.toggle("is-active", x === b));
    });
    box.appendChild(b);
  });
})();
