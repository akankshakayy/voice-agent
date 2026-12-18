// Harness → Review: approvals waiting for a second admin (assistant actions), the assistant's audit log, and
// feedback on every agent (docs/ASSISTANT_FEEDBACK_LEARNING.md). Opened by the header button or ?tab=approvals|log|feedback.
(() => {
  const e = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const t = ts => ts ? new Date(ts * 1000).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) : "–";
  const get = async p => { const r = await fetch(p, { credentials: "include" }); if (!r.ok) throw new Error((await r.text()).slice(0, 200)); return r.json(); };
  const post = async p => { const r = await fetch(p, { method: "POST", credentials: "include" }); const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(j.detail || r.status); return j; };
  const head = document.querySelector(".harness-header");
  const btn = Object.assign(document.createElement("button"), { className: "secondary", textContent: "Review: approvals · log · feedback", type: "button" });
  btn.style.cssText = "padding:6px 12px;font-size:11px";
  head && head.insertBefore(btn, head.querySelector(".flex"));
  const box = document.createElement("div");
  box.style.cssText = "position:fixed;inset:6vh 4vw;z-index:50;background:var(--panel,#fff);color:var(--text);border:1px solid var(--border);border-radius:12px;box-shadow:0 12px 40px rgba(0,0,0,.25);display:none;flex-direction:column;font-size:13px";
  box.innerHTML = `<div style="display:flex;gap:8px;align-items:center;padding:10px 14px;border-bottom:1px solid var(--border)">
    <b>Review</b><button data-t="approvals" class="secondary">Approvals</button><button data-t="log" class="secondary">Assistant log</button>
    <button data-t="feedback" class="secondary">Feedback</button><span style="flex:1"></span><button data-x="1" class="secondary">Close</button></div>
    <div id="rvBody" style="flex:1;overflow:auto;padding:12px 16px"></div>`;
  document.body.appendChild(box);
  const body = box.querySelector("#rvBody");
  const table = (cols, rows) => `<table style="width:100%;border-collapse:collapse"><thead><tr>${cols.map(c => `<th style="text-align:left;border-bottom:1px solid var(--border);padding:4px 6px">${c}</th>`).join("")}</tr></thead><tbody>${rows.join("") || `<tr><td colspan="${cols.length}" style="padding:8px;color:var(--muted)">Nothing here.</td></tr>`}</tbody></table>`;
  const td = x => `<td style="padding:4px 6px;border-bottom:1px solid var(--border);vertical-align:top">${x}</td>`;
  async function show(tab) {
    box.style.display = "flex"; body.innerHTML = "Loading…";
    try {
      if (tab === "approvals") {
        const rows = await get("api/assistant/approvals");
        body.innerHTML = `<p style="color:var(--muted)">Sensitive changes asked through the Sahayak assistant. Another admin (not the person who asked) approves; it then runs as the approver.</p>` +
          table(["Asked", "By", "Change", "Route", ""], rows.map(a => `<tr>${td(t(a.asked_at))}${td(e(a.by))}${td(e(a.summary))}${td(e(a.method + " " + a.path))}${td(`<button class="primary" data-ap="${a.id}">Approve</button> <button class="secondary" data-dn="${a.id}">Deny</button>`)}</tr>`));
      } else if (tab === "log") {
        const rows = await get("api/assistant/log?limit=300");
        body.innerHTML = table(["When", "Who", "Page", "Tool", "Status", "Change", "Approver", "Steps"], rows.map(a => `<tr>${td(t(a.ts))}${td(e(a.user_name) + ` <span style="color:var(--muted)">${e(a.role)}</span>`)}${td(e(a.page))}${td(e(a.tool))}${td(e(a.status) + (a.result_status ? ` (${a.result_status})` : ""))}${td(e(a.summary))}${td(e(a.approver_name || ""))}${td(e((a.events || []).map(x => x.event).join(" → ")))}</tr>`));
      } else {
        const [sum, rows] = await Promise.all([get("api/feedback/summary?days=30"), get("api/feedback?limit=200")]);
        const L = sum.reason_labels || {};
        body.innerHTML = `<h3 style="margin:0 0 6px">Last 30 days by agent and version</h3>` +
          table(["Agent", "Version", "👍", "👎", "Comments", "Top reasons", "On"], sum.by_agent_version.map(b => `<tr>${td(e(b.agent))}${td(`<code>${e(b.version)}</code>`)}${td(b.up)}${td(b.down)}${td(b.comments)}${td(e(Object.entries(b.reasons).sort((x, y) => y[1] - x[1]).slice(0, 3).map(([k, n]) => `${L[k] || k} ${n}`).join(", ")))}${td(e(Object.entries(b.items).map(([k, n]) => `${k} ${n}`).join(", ")))}</tr>`)) +
          `<h3 style="margin:16px 0 6px">Newest</h3>` +
          table(["When", "Who", "Item", "Agent", "Rating", "What was wrong", "Comment / right value", "Status"], rows.map(f => `<tr>${td(t(f.updated_at || f.ts))}${td(e(f.user_name))}${td(e(f.item_ref))}${td(e(f.agent_id))}${td(f.rating === 1 ? "👍" : f.rating === -1 ? "👎" : "–")}${td(e(f.reasons.map(k => L[k] || k).join(", ")))}${td(e([f.comment, f.correct_value && "→ " + f.correct_value].filter(Boolean).join(" ")))}${td(e(f.status) + (f.source === "assistant_chat" ? " · said to assistant" : ""))}</tr>`));
      }
    } catch (err) { body.innerHTML = `<p>Couldn't load: ${e(err.message)}</p>`; }
  }
  box.onclick = async ev => {
    const b = ev.target;
    if (b.dataset.x) { box.style.display = "none"; return; }
    if (b.dataset.t) return show(b.dataset.t);
    const id = b.dataset.ap || b.dataset.dn;
    if (!id) return;
    if (b.dataset.ap && !confirm("Approve and run this change now, as you?")) return;
    try { await post(`api/assistant/actions/${id}/${b.dataset.ap ? "approve" : "deny"}`); } catch (err) { alert(err.message); }
    show("approvals");
  };
  btn.onclick = () => show("approvals");
  const tab = new URLSearchParams(location.search).get("tab");
  if (["approvals", "log", "feedback"].includes(tab)) show(tab);
})();
