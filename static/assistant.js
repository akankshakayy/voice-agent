// Sahayak assistant: the chat panel on every page (docs/ASSISTANT_FEEDBACK_LEARNING.md). Self-contained: works on
// pages with or without common.js. Pages say what is open with window.SAHAYAK_ITEM = {type, id}.
(() => {
  if (window.__sahayak) return;
  window.__sahayak = true;
  const PAGE = "/" + (location.pathname.split("/").filter(Boolean).pop() || "").replace(/\.html$/, "");
  const page = ["/index", "/rm-voice-agent"].includes(PAGE) ? "/" : PAGE;
  if (["/login", "/signup", "/forgot", "/reset", "/verify-email"].includes(page)) return;
  const e = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const call = async (path, body) => {
    const r = await fetch(path, { method: body === undefined ? "GET" : "POST", credentials: "include",
      headers: { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
    const t = await r.text();
    let j; try { j = JSON.parse(t); } catch { j = { detail: t }; }
    if (!r.ok) throw new Error(j.detail || r.status);
    return j;
  };
  const REASONS = { wrong_fact: "Not true", not_grounded: "Guessed / no source", did_not_do_it: "Didn't do what I asked",
    wrong_use_case: "Misunderstood me", too_long: "Too long", language_tone: "Language or tone", other: "Other" };

  const css = document.createElement("style");
  css.textContent = `
  #sh-btn{position:fixed;right:18px;bottom:18px;z-index:60;border:0;border-radius:999px;padding:11px 16px;cursor:pointer;
    background:var(--accent,#4152e6);color:var(--on-accent,#fff);font:600 14px/1 system-ui,sans-serif;box-shadow:0 6px 20px rgba(0,0,0,.18)}
  #sh-panel{position:fixed;right:18px;bottom:70px;z-index:60;width:min(400px,calc(100vw - 36px));height:min(560px,calc(100vh - 110px));
    display:flex;flex-direction:column;background:var(--panel,#fff);color:var(--text,#12172b);border:1px solid var(--border,#e3e6f0);
    border-radius:14px;box-shadow:0 12px 40px rgba(0,0,0,.22);font:14px/1.45 system-ui,sans-serif}
  #sh-panel[hidden]{display:none}
  .sh-meta{color:var(--muted,#5b6480);font-size:11px;margin-top:4px}
  #sh-head{display:flex;justify-content:space-between;align-items:center;padding:10px 14px;border-bottom:1px solid var(--border,#e3e6f0);font-weight:600}
  #sh-head button{border:0;background:none;color:var(--muted,#5b6480);cursor:pointer;font-size:13px}
  #sh-log{flex:1;overflow:auto;padding:12px 14px;display:flex;flex-direction:column;gap:10px}
  .sh-m{max-width:88%;padding:8px 11px;border-radius:12px;white-space:pre-wrap;word-wrap:break-word}
  .sh-u{align-self:flex-end;background:var(--accent-soft,#eaedfd)}
  .sh-a{align-self:flex-start;background:var(--panel-2,#f0f2f9)}
  .sh-cite{display:inline-block;margin:4px 4px 0 0;padding:1px 7px;border-radius:999px;font-size:11.5px;background:var(--panel,#fff);
    border:1px solid var(--border,#e3e6f0);color:var(--muted,#5b6480)}
  .sh-card{border:1px solid var(--border,#e3e6f0);border-radius:10px;padding:9px 11px;margin-top:6px;background:var(--panel,#fff)}
  .sh-card b{display:block;margin-bottom:4px}
  .sh-card button,.sh-fb button{margin:6px 6px 0 0;border:1px solid var(--border,#e3e6f0);border-radius:8px;padding:4px 10px;cursor:pointer;
    background:var(--panel,#fff);color:var(--text,#12172b);font-size:13px}
  .sh-card button.ok{background:var(--accent,#4152e6);color:var(--on-accent,#fff);border-color:transparent}
  .sh-fb{font-size:12px;color:var(--muted,#5b6480);margin-top:4px}
  .sh-fb button{padding:1px 7px;margin-top:2px}
  .sh-secret{font-family:monospace;user-select:all;background:var(--panel-2,#f0f2f9);padding:3px 6px;border-radius:6px;display:block;margin-top:4px}
  #sh-form{display:flex;gap:6px;padding:10px;border-top:1px solid var(--border,#e3e6f0)}
  #sh-in{flex:1;resize:none;border:1px solid var(--border,#e3e6f0);border-radius:9px;padding:8px;font:inherit;background:var(--bg,#fff);color:inherit}
  #sh-send{border:0;border-radius:9px;padding:0 14px;background:var(--accent,#4152e6);color:var(--on-accent,#fff);cursor:pointer;font-weight:600}`;
  document.head.appendChild(css);

  const btn = Object.assign(document.createElement("button"), { id: "sh-btn", textContent: "Ask Sahayak", type: "button" });
  const panel = document.createElement("div");
  panel.id = "sh-panel"; panel.hidden = true;
  panel.innerHTML = `<div id="sh-head"><span>Sahayak assistant</span><span><button type="button" id="sh-new">New chat</button>
    <button type="button" id="sh-x" aria-label="Close">✕</button></span></div><div id="sh-log" aria-live="polite"></div>
    <form id="sh-form"><textarea id="sh-in" rows="2" placeholder="Ask how something works, or what to do…"></textarea>
    <button id="sh-send">Send</button></form>`;
  document.body.append(btn, panel);
  const log = panel.querySelector("#sh-log"), input = panel.querySelector("#sh-in");
  let conv = sessionStorage.getItem("sahayak-conv") || null;

  const add = (cls, html) => { const d = document.createElement("div"); d.className = "sh-m " + cls; d.innerHTML = html;
    log.appendChild(d); log.scrollTop = log.scrollHeight; return d; };
  const hello = () => add("sh-a", "Hi! Ask me how a page works, ask me to open something (\"open recording 812\"), or to do a setup task. "
    + "I only change things after you click Confirm.");
  btn.onclick = () => { panel.hidden = !panel.hidden; if (!panel.hidden) { if (!log.children.length) hello(); input.focus(); } };
  panel.querySelector("#sh-x").onclick = () => { panel.hidden = true; };
  panel.querySelector("#sh-new").onclick = () => { conv = null; sessionStorage.removeItem("sahayak-conv"); log.innerHTML = ""; hello(); };
  input.addEventListener("keydown", ev => { if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); panel.querySelector("#sh-form").requestSubmit(); } });

  const textHtml = t => e(t).replace(/\[(docs\/help\/[\w.\-]+(?:#[\w\-]+)?)\]/g, (_, c) => `<span class="sh-cite" title="${e(c)}">${e(c.replace("docs/help/", ""))}</span>`);

  function feedbackBar(el, messageId) {
    const fb = document.createElement("div"); fb.className = "sh-fb";
    fb.innerHTML = `Was this right? <button type="button" data-r="1">👍</button><button type="button" data-r="-1">👎</button>`;
    fb.onclick = async ev => {
      const r = ev.target.dataset.r; if (!r) return;
      if (r === "1") { await send(1, [], ""); return; }
      fb.innerHTML = "What was wrong? " + Object.entries(REASONS).map(([k, v]) => `<button type="button" data-k="${k}">${e(v)}</button>`).join("")
        + `<input placeholder="A few words (optional)" style="width:100%;margin-top:4px;padding:4px;border:1px solid var(--border,#ddd);border-radius:6px">`
        + `<button type="button" data-go="1">Send</button>`;
      const picked = new Set();
      fb.onclick = async ev2 => {
        const k = ev2.target.dataset.k;
        if (k) { picked.has(k) ? picked.delete(k) : picked.add(k); ev2.target.style.fontWeight = picked.has(k) ? "700" : ""; }
        if (ev2.target.dataset.go) await send(-1, [...picked], fb.querySelector("input").value);
      };
    };
    async function send(rating, reasons, comment) {
      try { await call("api/feedback", { item_type: "assistant_answer", item_id: String(messageId), rating: +rating, reasons, comment });
        fb.textContent = "Thanks: saved."; } catch (err) { fb.textContent = "Couldn't save: " + err.message; }
    }
    el.appendChild(fb);
  }

  function actionCard(el, a) {
    const c = document.createElement("div"); c.className = "sh-card";
    c.innerHTML = `<b>${a.needs_second_approver ? "Needs your OK and another admin's approval" : "Needs your OK"}</b>${e(a.summary)}
      <div class="small" style="color:var(--muted,#5b6480);font-size:12px">Runs as you, through ${e(a.method)} ${e(a.path)}</div>
      <button type="button" class="ok">Confirm</button><button type="button" data-cancel="1">Cancel</button>`;
    c.onclick = async ev => {
      if (ev.target.tagName !== "BUTTON") return;
      c.querySelectorAll("button").forEach(b => b.disabled = true);
      try {
        if (ev.target.dataset.cancel) { await call(`api/assistant/actions/${a.id}/cancel`, {}); c.innerHTML = "Cancelled: nothing changed."; return; }
        const r = await call(`api/assistant/actions/${a.id}/confirm`, {});
        if (r.status === "awaiting_approval") { c.innerHTML = `<b>Sent for approval</b>${e(r.note || "")}`; return; }
        const ok = r.status === "executed";
        let extra = "";
        if (ok && r.result && typeof r.result === "object" && r.result.token)
          extra = `<span>Copy this now; it is shown only once:</span><span class="sh-secret">${e(r.result.token)}</span>`;
        c.innerHTML = ok ? `<b>Done</b>${e(a.summary)}${extra}` : `<b>It didn't work (${e(r.result_status)})</b>${e(typeof r.result === "string" ? r.result : r.result?.detail || "")}`;
      } catch (err) { c.innerHTML = `<b>Not done</b>${e(err.message)}`; }
    };
    el.appendChild(c);
  }

  panel.querySelector("#sh-form").onsubmit = async ev => {
    ev.preventDefault();
    const msg = input.value.trim(); if (!msg) return;
    input.value = ""; add("sh-u", e(msg));
    const wait = add("sh-a", "…");
    try {
      let r = await call("api/assistant/ask", { message: msg, page, item: window.SAHAYAK_ITEM || null, conversation: conv });
      conv = r.conversation || conv; sessionStorage.setItem("sahayak-conv", conv);
      // A slow answer (the backup brain on our own server) comes back later: say so and poll for it
      for (let i = 0; r.pending && i < 240; i++) {
        wait.textContent = r.slow ? r.reply : "Still thinking…";
        await new Promise(ok => setTimeout(ok, 3000));
        r = await call(`api/assistant/pending/${r.pending}`);
      }
      if (r.pending) throw new Error("no answer after 12 minutes; try again later");
      wait.innerHTML = textHtml(r.reply || (r.navigate ? "Opening it." : ""));
      (r.actions || []).forEach(a => actionCard(wait, a));
      if (r.brain) {   // which free model answered and how long it took (docs/help/assistant.md)
        const m = document.createElement("div"); m.className = "sh-meta";
        m.textContent = `answered by ${String(r.brain).split(":").slice(1).join(":")}` + (r.ms ? ` · ${Math.round(r.ms / 1000)} s` : "");
        wait.appendChild(m);
      }
      if (r.message_id && !r.busy) feedbackBar(wait, r.message_id);
      if (r.navigate) { sessionStorage.setItem("sahayak-open", "1"); setTimeout(() => { location.href = r.navigate; }, 600); }
    } catch (err) { wait.textContent = "The assistant couldn't answer: " + err.message; }
  };
  if (sessionStorage.getItem("sahayak-open")) { sessionStorage.removeItem("sahayak-open"); panel.hidden = false; hello(); }
})();
