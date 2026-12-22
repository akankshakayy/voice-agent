// Harness → Review: the approvals inbox of every agent (app/approvals_step.py; the assistant's sensitive actions too), the assistant's audit log, and
// feedback on every agent (docs/ASSISTANT_FEEDBACK_LEARNING.md), and the learning agent's proposals (docs/LEARNING_AGENT.md).
// Opened by the header button or ?tab=approvals|log|feedback|proposals.
(() => {
  const e = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const t = ts => ts ? new Date(ts * 1000).toLocaleString("en-IN", { timeZone: "Asia/Kolkata", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) : "–";
  const get = async p => { const r = await fetch(p, { credentials: "include" }); if (!r.ok) throw new Error((await r.text()).slice(0, 200)); return r.json(); };
  const post = async (p, data) => { const r = await fetch(p, { method: "POST", credentials: "include", ...(data ? { headers: { "content-type": "application/json" }, body: JSON.stringify(data) } : {}) }); const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(j.detail || r.status); return j; };
  const head = document.querySelector(".harness-header");
  const btn = Object.assign(document.createElement("button"), { className: "secondary", textContent: "Review: approvals · log · feedback · proposals", type: "button" });
  btn.style.cssText = "padding:6px 12px;font-size:11px";
  head && head.insertBefore(btn, head.querySelector(".flex"));
  const box = document.createElement("div");
  box.style.cssText = "position:fixed;inset:6vh 4vw;z-index:50;background:var(--panel,#fff);color:var(--text);border:1px solid var(--border);border-radius:12px;box-shadow:0 12px 40px rgba(0,0,0,.25);display:none;flex-direction:column;font-size:13px";
  box.innerHTML = `<div style="display:flex;gap:8px;align-items:center;padding:10px 14px;border-bottom:1px solid var(--border)">
    <b>Review</b><button data-t="approvals" class="secondary">Approvals</button><button data-t="log" class="secondary">Assistant log</button>
    <button data-t="feedback" class="secondary">Feedback</button><button data-t="proposals" class="secondary">Proposals</button><span style="flex:1"></span><button data-x="1" class="secondary">Close</button></div>
    <div id="rvBody" style="flex:1;overflow:auto;padding:12px 16px"></div>`;
  document.body.appendChild(box);
  const body = box.querySelector("#rvBody");
  const table = (cols, rows) => `<table style="width:100%;border-collapse:collapse"><thead><tr>${cols.map(c => `<th style="text-align:left;border-bottom:1px solid var(--border);padding:4px 6px">${c}</th>`).join("")}</tr></thead><tbody>${rows.join("") || `<tr><td colspan="${cols.length}" style="padding:8px;color:var(--muted)">Nothing here.</td></tr>`}</tbody></table>`;
  const td = x => `<td style="padding:4px 6px;border-bottom:1px solid var(--border);vertical-align:top">${x}</td>`;
  async function show(tab) {
    box.style.display = "flex"; body.innerHTML = "Loading…";
    try {
      if (tab === "approvals") {
        const st = box.dataset.st || "waiting";
        const d = await get(`api/approvals-inbox?status=${st}`);
        const filt = ["waiting", "all"].map(x => `<button class="secondary" data-st="${x}" ${x === st ? "disabled" : ""}>${x === "waiting" ? "Waiting" : "All (history)"}</button>`).join(" ");
        const steps = a => (a.events || []).map(x => `${x.event}${x.by_name ? " · " + x.by_name : ""}${x.via && x.via !== "system" ? " (" + x.via + ")" : ""}`).join(" → ");
        const res = a => a.status === "approved_manual" && a.result ? `<div style="color:var(--muted)">${e(a.result.instructions)}</div>` : a.result ? `<div style="color:var(--muted)">${e(JSON.stringify(a.result).slice(0, 200))}</div>` : "";
        body.innerHTML = `<p style="color:var(--muted)">Gated actions from every agent wait here. Medium tier: the product owner approves. High tier: the product owner and a second admin. The assistant's sensitive changes: another admin (not the person who asked). Escalations never wait.${d.product_owner_set ? "" : " <b>No product owner is set (PRODUCT_OWNER_EMAILS / ADMIN_EMAILS): medium and high requests can't be approved yet.</b>"}${d.you.product_owner ? " You are the product owner." : ""}</p><p>${filt}</p>` +
          table(["Asked", "Agent", "Action", "Tier · needs", "What", "Status · steps", ""], d.requests.map(a => `<tr>${td(t(a.requested_at) + `<div style="color:var(--muted)">#${a.id} · expires ${t(a.expires_at)}</div>`)}${td(e(a.agent) + `<div style="color:var(--muted)">${e(a.requested_by)}</div>`)}${td(`<code>${e(a.action)}</code>`)}${td(e(a.tier) + `<div style="color:var(--muted)">${e(a.needs)}; ${(a.approvals || []).length} of ${a.needed}</div>`)}${td(e(a.summary) + res(a))}${td(`<b>${e(a.status)}</b><div style="color:var(--muted)">${e(steps(a))}</div>`)}${td(a.status === "waiting" && d.you.can_approve ? `<button class="primary" data-ap="${a.id}">Approve</button> <button class="secondary" data-dn="${a.id}">Deny</button>` : "")}</tr>`));
      } else if (tab === "log") {
        const rows = await get("api/assistant/log?limit=300");
        body.innerHTML = table(["When", "Who", "Page", "Tool", "Status", "Change", "Approver", "Steps"], rows.map(a => `<tr>${td(t(a.ts))}${td(e(a.user_name) + ` <span style="color:var(--muted)">${e(a.role)}</span>`)}${td(e(a.page))}${td(e(a.tool))}${td(e(a.status) + (a.result_status ? ` (${a.result_status})` : ""))}${td(e(a.summary))}${td(e(a.approver_name || ""))}${td(e((a.events || []).map(x => x.event).join(" → ")))}</tr>`));
      } else if (tab === "proposals") {
        const [st, rows] = await Promise.all([get("api/proposals/status"), get("api/proposals?limit=200")]);
        const tierC = { low: "#2e7d32", medium: "#b26a00", high: "#c62828", refused: "#666" };
        const tests = p => p.test_verdict === "untested" || !p.test_after ? e(p.test_verdict || "untested") :
          e(p.test_verdict) + `<br><span style="color:var(--muted)">${["inbound_recognition", "inbound_heldout", "cards"].filter(k => p.test_after[k]).map(k => {
            const b = (p.test_before || {})[k] || {}, a = p.test_after[k], m = k === "cards" ? "use_case_right" : "right_by_turn2";
            return `${k === "inbound_heldout" ? "held-out" : k === "cards" ? "cards" : "recognition"} ${b[m] ?? "–"} → ${a[m] ?? "–"}`; }).join("<br>")}</span>`;
        const acts = p => p.status === "proposed" && p.tier !== "refused" ? `<button class="primary" data-pa="${p.id}">Approve</button> <button class="secondary" data-pd="${p.id}">Deny</button>`
          : p.status === "auto_applied" ? `<button class="secondary" data-pr="${p.id}">Roll back</button>` : "";
        body.innerHTML = `<p style="color:var(--muted)">The learning agent's weekly proposals. The tier is decided in code from the files and fields a change touches. Low (misheard hints, recognition phrasings): applied by the agent only when the card and recognition tests are not worse, after 2 clean cycles (now ${st.clean_cycles}); until then the product owner approves. Medium: the product owner approves. High: the product owner and a second admin. An approved proposal becomes a commit on its own branch and ships only through the release gate.${st.owner_set ? "" : " <b>PRODUCT_OWNER_EMAILS is not set: nobody can approve medium or high proposals yet.</b>"}</p>` +
          table(["#", "When", "Kind", "Tier", "Proposal", "Tests (before → after)", "Status", "Approvals", ""], rows.map(p => `<tr>${td(p.id)}${td(t(p.ts) + `<br><span style="color:var(--muted)">${e(p.cycle || "")}</span>`)}${td(e(p.kind))}${td(`<b style="color:${tierC[p.tier] || "inherit"}" title="${e((p.tier_reasons || []).join("\n"))}">${e(p.tier)}</b>` + (p.base_tier && p.base_tier !== p.tier ? `<br><span style="color:var(--muted)">was ${e(p.base_tier)}</span>` : ""))}${td(`<b>${e(p.title)}</b><br><span style="color:var(--muted)">${e(p.rationale || "")}</span><details><summary>diff · evidence</summary><pre style="white-space:pre-wrap;font-size:11px;max-height:40vh;overflow:auto">${e(p.diff || "")}</pre><pre style="white-space:pre-wrap;font-size:11px">${e(JSON.stringify(p.evidence || {}, null, 1))}</pre><span style="color:var(--muted)">skill v${e(p.skill_version)} · agent ${e(p.agent_version)}${p.branch ? " · branch " + e(p.branch) + " " + e(p.commit_sha || "") : ""}</span></details>`)}${td(tests(p))}${td(e(p.status) + (p.decision_note ? `<br><span style="color:var(--muted)">${e(p.decision_note)}</span>` : ""))}${td(e((p.approvals || []).map(a => `${a.name} (${a.as})`).join(", ")) + `<br><span style="color:var(--muted)">needs ${p.tier === "high" ? "owner + another admin" : p.tier === "refused" ? "–" : "owner"}</span>`)}${td(acts(p))}</tr>`));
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
    if (b.dataset.st) { box.dataset.st = b.dataset.st; return show("approvals"); }
    const pid = b.dataset.pa || b.dataset.pd || b.dataset.pr;
    if (pid) {
      const what = b.dataset.pa ? "approve" : b.dataset.pd ? "deny" : "rollback";
      const note = what === "approve" ? (confirm(`Approve proposal #${pid}? It becomes a commit on its own branch and ships only through the release gate.`) ? "" : null)
        : prompt(what === "deny" ? `Why deny #${pid}? (its feedback goes back to new)` : `Roll back #${pid} to the previous file version? Reason:`, "");
      if (note === null) return;
      try { await post(`api/proposals/${pid}/${what}`, { note }); } catch (err) { alert(err.message); }
      return show("proposals");
    }
    const id = b.dataset.ap || b.dataset.dn;
    if (!id) return;
    if (b.dataset.ap && !confirm("Approve this request? If it is the last approval needed, it runs now, as you.")) return;
    const note = b.dataset.dn ? (prompt("Why deny it? (optional)") ?? null) : "";
    if (note === null) return;
    try { await post(`api/approvals-inbox/${id}/${b.dataset.ap ? "approve" : "deny"}`, { note }); } catch (err) { alert(err.message); }
    show("approvals");
  };
  btn.onclick = () => show("approvals");
  const tab = new URLSearchParams(location.search).get("tab");
  if (["approvals", "log", "feedback", "proposals"].includes(tab)) show(tab);
})();
