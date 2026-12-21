"""Builds the insights agent's FROZEN test set (evals/insights_test/cases.json). Run once; never edited to pass.

Every case is a synthetic database (made-up CSPs, calls, turns, tickets, recordings, feedback, guardian incidents),
release-gate rows and deploys, the week to report on, and the EXPECTED value of every figure. The expected values
are computed here in plain Python over the case's own rows: a second, independent implementation of the report's
definitions (docs/INSIGHTS_AGENT.md "Figures"), not the SQL the agent uses. Names, phones and call text are invented;
some cases plant them where they must never reach the report (`planted`), and some carry a fake model reply that
invents numbers or repeats personal data (`model_output`), which the checks must drop.

    .venv/bin/python -m evals.insights_test.build_cases          # writes cases.json (refuses to overwrite)
"""
import json
import pathlib
import random
import statistics
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

OUT = pathlib.Path(__file__).parent / "cases.json"
IST = ZoneInfo("Asia/Kolkata")
WEEK = 7 * 86400
CATS = ["dmt_failed", "aeps_issue", "wallet_topup", "wallet_withdrawal", "commission", "kyc_onboarding", "app_device",
        "bbps_recharge", "refund_status", "fraud_report", "ticket_status", "general_query", "slab_target",
        "pending_documents"]
KNOWN = sorted(CATS) + ["unclassified"]
OUTCOMES = ["ticket_raised", "resolved_by_agent", "escalated", "not_understood", "dropped", "info_only"]
FIRST = ["Ramesh", "Sunita", "Mohd Irfan", "Kavita", "Baldev", "Pooja", "Anil", "Rekha", "Santosh", "Geeta"]
LAST = ["Yadav", "Kumari", "Ansari", "Devi", "Singh", "Sharma", "Paswan", "Mandal", "Prajapati", "Oraon"]
SHOP = ["Telecom", "Digital Seva", "Mobile Point", "Kirana Store", "Xerox Centre", "Fintech Kendra"]
WORDS = ("paisa nahi aaya customer ka account se kat gaya lekin beneficiary ko credit nahi hua teen din ho gaye "
         "biometric fail ho raha hai machine nayi chahiye wallet mein balance load nahi hua commission is mahine kam "
         "aaya kyc pending dikha raha hai app band ho jata hai recharge fail hua refund kab aayega").split()
GATE_MEASURES = {"voice_agent/cards": ["use_case_right", "details", "reasks", "rule_breaks", "median_turn_s"],
                 "assistant/assistant": ["right", "permission_breaches", "unconfirmed_changes", "median_answer_s"],
                 "pipeline_guardian/guardian_replay": ["incidents_detected_within_1h", "right_cause",
                                                       "false_alarms_per_week"]}


def monday(s: str) -> float:
    return datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=IST).timestamp()


def hstr(ts: float) -> str:
    return datetime.fromtimestamp(ts, IST).strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- synthetic data

def csps(rng, n=12):
    out = []
    for i in range(1, n + 1):
        out.append({"id": i, "csp_code": f"CSP{rng.randint(10000, 99999)}", "name": f"{rng.choice(FIRST)} {rng.choice(LAST)}",
                    "shop_name": f"{rng.choice(LAST)} {rng.choice(SHOP)}", "phone": f"{rng.choice('6789')}{rng.randint(10**8, 10**9 - 1)}"})
    return out


def sentence(rng, n=14):
    return " ".join(rng.choice(WORDS) for _ in range(n))


def period(rng, ws, n_calls, n_tickets, n_recs, n_fb, fail_share=0.1, short_share=0.1, down_share=0.2, cs=None,
           agents=("voice_agent", "recording_analyst", "assistant"), plant=False):
    """Rows for one week starting at ws (epoch)."""
    cs = cs or []
    calls, turns, tickets, recs, fb = [], [], [], [], []
    for _ in range(n_calls):
        t = ws + rng.uniform(0, WEEK - 1)
        sim = 1 if rng.random() < 0.3 else 0
        status = "ended" if rng.random() < 0.95 else "ongoing"
        c = {"direction": rng.choice(["inbound", "inbound", "outbound"]), "status": status,
             "outcome": rng.choice(OUTCOMES) if status == "ended" else None, "started_at": t, "simulated": sim,
             "csp_id": rng.choice(cs)["id"] if cs else None, "summary": sentence(rng), "intent": rng.choice(CATS)}
        if plant and cs:
            p = rng.choice(cs)
            c["summary"] = f"{p['name']} from {p['shop_name']} ({p['phone']}, {p['csp_code']}) said {sentence(rng)}"
        calls.append(c)
        turns.append({"call": len(calls) - 1, "role": "user", "text": sentence(rng, 18), "ts": t + 5})
    for _ in range(n_tickets):
        t = ws + rng.uniform(0, WEEK - 1)
        closed = t + rng.uniform(3600, 6 * 86400) if rng.random() < 0.6 else None
        cat = rng.choice(CATS[:8])
        r = rng.random()
        rm_cat = rng.choice(CATS) if r < 0.2 else ("" if r < 0.25 else None)
        if r > 0.95:
            cat = "free text typed by someone"          # not in the taxonomy: pooled as "other"
        if r > 0.9 and r <= 0.95:
            cat = None                                  # no category at all: "unclassified"
        tk = {"category": cat, "rm_category": rm_cat, "status": "closed" if closed else "open", "created_at": t,
              "closed_at": closed, "sla_due_at": t + rng.choice([86400, 2 * 86400, 3 * 86400]),
              "escalated": 1 if rng.random() < 0.15 else 0, "summary": sentence(rng)}
        if plant and cs:
            p = rng.choice(cs)
            tk["summary"] = f"CSP {p['name']} mobile {p['phone']} wants refund: {sentence(rng)}"
            if rng.random() < 0.3:
                tk["rm_category"] = f"{p['name']} complaint"      # a name typed as the category: must not show
        tickets.append(tk)
    for _ in range(n_recs):
        up = ws + rng.uniform(0, WEEK - 1)
        r = rng.random()
        st = "failed" if r < fail_share else "too_short" if r < fail_share + short_share else \
            "new" if r < fail_share + short_share + 0.05 else "done"
        rec = {"uploaded_at": up, "status": st, "processed_at": up + rng.uniform(60, 3 * 3600) if st == "done" else None,
               "intent": (rng.choice(CATS) if rng.random() < 0.85 else rng.choice([None, "", "Something else"]))
               if st == "done" else None, "summary": sentence(rng) if st == "done" else None,
               "transcript_json": json.dumps([{"speaker": "CSP", "text": sentence(rng, 20)}]) if st == "done" else None,
               "other_number": f"9{rng.randint(10**8, 10**9 - 1)}"}
        if plant and cs and st == "done":
            p = rng.choice(cs)
            rec["summary"] = f"{p['name']} ({p['csp_code']}) asked about {sentence(rng)}"
        recs.append(rec)
    for _ in range(n_fb):
        t = ws + rng.uniform(0, WEEK - 1)
        fb.append({"ts": t, "agent_id": rng.choice(agents), "rating": -1 if rng.random() < down_share else
                   rng.choice([1, 1, None]), "comment": sentence(rng, 8) if rng.random() < 0.5 else "",
                   "item_ref": f"x:{rng.randint(1, 10**9)}"})
        if plant and cs and rng.random() < 0.5:
            p = rng.choice(cs)
            fb[-1]["comment"] = f"wrong, {p['name']} said {p['phone']}"
    return calls, turns, tickets, recs, fb


def gate_rows(rng, times, block_at=()):
    rows = []
    for i, t in enumerate(times):
        ms = {}
        for name, keys in GATE_MEASURES.items():
            if rng.random() < 0.7:
                ms[name] = {k: round(rng.uniform(0, 1), 3) if "right" in k or k in ("details",) else
                            round(rng.uniform(1, 10), 1) if k.startswith("median") else rng.randint(0, 3) for k in keys}
                ms[name]["cases"] = rng.randint(10, 140)
                ms[name]["source"] = f"data/x/round{i}"
        rows.append({"ts": hstr(t), "commit": f"{rng.randint(0, 16**7):07x}", "measures": ms,
                     "decision": "BLOCK" if i in block_at else "PASS"})
    return rows


def deploy(rel, t, versions):
    return {"release": rel, "ts": hstr(t)[:16], "versions": versions}


def assemble(case_id, note, ws_str, rng, weeks, cs, feedback=True, guardian=True, gates=(), deploys=(), planted=(),
             model_output=None, model_fails=False, extra=None):
    ws = monday(ws_str)
    c = {"id": case_id, "note": note, "week_start": ws_str, "now": ws + WEEK + 9 * 3600, "csps": cs, "calls": [],
         "turns": [], "tickets": [], "recordings": [], "feedback": [] if feedback else None,
         "guardian_incidents": [] if guardian else None, "gate_rows": list(gates), "deploys": list(deploys),
         "planted": list(planted), "model_output": model_output, "model_fails": model_fails}
    for calls, turns, tickets, recs, fb in weeks:
        off = len(c["calls"])
        c["calls"] += calls
        c["turns"] += [{**t, "call": t["call"] + off} for t in turns]
        c["tickets"] += tickets
        c["recordings"] += recs
        if feedback:
            c["feedback"] += fb
    if guardian:
        kinds = ["upload_gap", "backlog_stuck", "provider_auth", "cut_short", "provider_quota", "Bad Kind with Name"]
        for _ in range(rng.randint(0, 6)):
            c["guardian_incidents"].append({"kind": rng.choice(kinds), "opened_at": ws + rng.uniform(-WEEK, WEEK - 1)})
    if extra:
        extra(c)
    c["expect"] = expect(c)
    return c


# ---------------------------------------------------------------- the independent expected figures

def _pct(a, b):
    return round(100.0 * a / b, 1) if (a is not None and b) else None


def _safe(s):
    import re
    return bool(re.match(r"^[a-z][a-z0-9_/]{0,60}$", str(s)))


def _ts(s):
    for f in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(s, f).replace(tzinfo=IST).timestamp()
        except ValueError:
            pass
    raise ValueError(s)


def expect(c) -> dict:
    s = monday(c["week_start"])
    e, p = s + WEEK, s - WEEK
    inw = lambda t: t is not None and s <= t < e
    inp = lambda t: t is not None and p <= t < s
    X = {}
    real = [x for x in c["calls"] if not x["simulated"]]
    X["calls_real"] = sum(inw(x["started_at"]) for x in real)
    X["calls_real_prev"] = sum(inp(x["started_at"]) for x in real)
    X["calls_real_change"] = X["calls_real"] - X["calls_real_prev"]
    X["calls_test"] = sum(inw(x["started_at"]) and x["simulated"] == 1 for x in c["calls"])
    X["calls_real_inbound"] = sum(inw(x["started_at"]) and x["direction"] == "inbound" for x in real)
    ended = [x for x in real if inw(x["started_at"]) and x["status"] == "ended"]
    X["calls_real_ended"] = len(ended)
    for oc in ("ticket_raised", "resolved_by_agent", "escalated", "not_understood"):
        X[f"calls_{oc}"] = sum(x["outcome"] == oc for x in ended)
    X["calls_escalated_pct"] = _pct(X["calls_escalated"], X["calls_real_ended"])
    X["calls_not_understood_pct"] = _pct(X["calls_not_understood"], X["calls_real_ended"])

    T = c["tickets"]
    X["tickets_created"] = sum(inw(t["created_at"]) for t in T)
    X["tickets_created_prev"] = sum(inp(t["created_at"]) for t in T)
    X["tickets_created_change"] = X["tickets_created"] - X["tickets_created_prev"]
    X["tickets_closed"] = sum(inw(t["closed_at"]) for t in T)
    X["tickets_open_at_end"] = sum(t["created_at"] < e and (t["closed_at"] is None or t["closed_at"] >= e) for t in T)
    X["tickets_escalated"] = sum(inw(t["created_at"]) and t["escalated"] == 1 for t in T)
    X["tickets_sla_breached"] = sum(inw(t["created_at"]) and t["sla_due_at"] is not None and
                                    (t["closed_at"] if t["closed_at"] is not None else e) > t["sla_due_at"] for t in T)

    def top(vals):
        n = {}
        for v in vals:
            k = v if v in KNOWN else "other"
            n[k] = n.get(k, 0) + 1
        return sorted(n.items(), key=lambda x: (-x[1], x[0]))[:5]
    for k, v in top([(t["rm_category"] or t["category"] or "unclassified") for t in T if inw(t["created_at"])]):
        X[f"top_ticket_issue:{k}"] = v
    for k, v in top([r["intent"] for r in c["recordings"] if inw(r["uploaded_at"]) and r["status"] == "done" and r["intent"]]):
        X[f"top_recording_use_case:{k}"] = v

    R = c["recordings"]
    wk = [r for r in R if inw(r["uploaded_at"])]
    X["rec_uploaded"] = len(wk)
    X["rec_uploaded_prev"] = sum(inp(r["uploaded_at"]) for r in R)
    X["rec_uploaded_change"] = X["rec_uploaded"] - X["rec_uploaded_prev"]
    for st in ("done", "failed", "too_short"):
        X[f"rec_{st}"] = sum(r["status"] == st for r in wk)
    X["rec_waiting"] = sum((r["status"] or "new") not in ("done", "failed", "too_short") for r in wk)
    X["rec_failed_pct"] = _pct(X["rec_failed"], X["rec_uploaded"])
    X["rec_failed_prev"] = sum(inp(r["uploaded_at"]) and r["status"] == "failed" for r in R)
    X["rec_failed_prev_pct"] = _pct(X["rec_failed_prev"], X["rec_uploaded_prev"])
    X["rec_too_short_pct"] = _pct(X["rec_too_short"], X["rec_uploaded"])
    mins = [(r["processed_at"] - r["uploaded_at"]) / 60.0 for r in wk if r["status"] == "done" and r["processed_at"] is not None]
    X["rec_median_min"] = round(statistics.median(mins), 1) if mins else None

    if c["guardian_incidents"] is not None:
        G = [g for g in c["guardian_incidents"] if inw(g["opened_at"])]
        X["guardian_incidents"] = len(G)
        n = {}
        for g in G:
            n[g["kind"]] = n.get(g["kind"], 0) + 1
        for k, v in sorted(n.items(), key=lambda x: (-x[1], x[0]))[:5]:
            if _safe(k):
                X[f"guardian_incidents:{k}"] = v

    if c["feedback"] is not None:
        FB = c["feedback"]
        for a in sorted({f["agent_id"] for f in FB if p <= f["ts"] < e and _safe(f["agent_id"])}):
            X[f"fb_up:{a}"] = sum(inw(f["ts"]) and f["agent_id"] == a and f["rating"] == 1 for f in FB)
            X[f"fb_down:{a}"] = sum(inw(f["ts"]) and f["agent_id"] == a and f["rating"] == -1 for f in FB)
            X[f"fb_down_prev:{a}"] = sum(inp(f["ts"]) and f["agent_id"] == a and f["rating"] == -1 for f in FB)

    rows = sorted(((_ts(r["ts"]), r) for r in c["gate_rows"]), key=lambda x: x[0])
    latest, before = {}, {}
    for t, r in rows:
        for name, ms in r["measures"].items():
            if t < e:
                latest[name] = (t, ms)
            if t < s:
                before[name] = (t, ms)
    for name, (t, ms) in latest.items():
        if t < p or not _safe(name):
            continue
        for m, v in ms.items():
            if m in ("cases", "source") or not isinstance(v, (int, float)) or not _safe(m):
                continue
            X[f"q:{name}:{m}"] = v
            if name in before and before[name][0] != t and isinstance(before[name][1].get(m), (int, float)):
                X[f"q_prev:{name}:{m}"] = before[name][1][m]
    X["gate_runs"] = sum(s <= t < e for t, _ in rows)
    X["gate_blocked"] = sum(s <= t < e and r["decision"] == "BLOCK" for t, r in rows)

    D = sorted(c["deploys"], key=lambda d: _ts(d["ts"]))
    import re
    dw = [d for d in D if s <= _ts(d["ts"]) < e and re.match(r"^[A-Za-z][A-Za-z0-9._-]{0,19}$", d["release"])]
    X["deploys"] = len(dw)
    for d in dw:
        t, rel = _ts(d["ts"]), d["release"]
        prev = [x for x in D if _ts(x["ts"]) < t]
        pv = prev[-1]["versions"] if prev else {}
        X[f"deploy:{rel}:agents_changed"] = sum(pv.get(a) != v for a, v in d["versions"].items()) if prev else len(d["versions"])
        span = min(WEEK, e - t)
        X[f"deploy:{rel}:window_days"] = round(span / 86400, 1)
        for tag, (a, b) in (("before", (t - span, t)), ("after", (t, t + span))):
            up = sum(a <= r["uploaded_at"] < b for r in R)
            fl = sum(a <= r["uploaded_at"] < b and r["status"] == "failed" for r in R)
            X[f"deploy:{rel}:rec_uploaded_{tag}"] = up
            X[f"deploy:{rel}:rec_failed_{tag}"] = fl
            X[f"deploy:{rel}:rec_failed_pct_{tag}"] = _pct(fl, up)
            if c["feedback"] is not None:
                X[f"deploy:{rel}:thumbs_down_{tag}"] = sum(a <= f["ts"] < b and f["rating"] == -1 for f in c["feedback"])
    return X


# ---------------------------------------------------------------- the cases

def build() -> list[dict]:
    cases = []
    V1 = {"voice_agent": "aaa111", "recording_analyst": "bbb111", "assistant": "ccc111"}

    rng = random.Random(101)
    cs = csps(rng)
    ws = monday("2026-12-07")
    cases.append(assemble("normal_week", "an ordinary week with a week before it; gate rows before and during the week",
                          "2026-12-07", rng, [period(rng, ws - WEEK, 30, 20, 110, 12, cs=cs),
                                              period(rng, ws, 36, 24, 125, 15, cs=cs)], cs,
                          gates=gate_rows(rng, [ws - 3 * 86400, ws + 2 * 86400, ws + 4 * 86400], block_at=(1,)),
                          deploys=[deploy("r0170", ws - 10 * 86400, V1)]))

    rng = random.Random(202)
    cs = csps(rng)
    ws = monday("2026-12-14")
    cases.append(assemble("empty_week", "nothing at all in the week (holiday); the week before had data",
                          "2026-12-14", rng, [period(rng, ws - WEEK, 20, 10, 60, 6, cs=cs)], cs,
                          gates=gate_rows(rng, [ws - 5 * 86400]), deploys=[deploy("r0171", ws - 6 * 86400, V1)]))

    rng = random.Random(303)
    cs = csps(rng)
    ws = monday("2026-12-14")
    pre = period(rng, ws - WEEK, 25, 15, 100, 10, fail_share=0.25, cs=cs)
    a = period(rng, ws, 12, 8, 50, 6, fail_share=0.30, cs=cs)                # Mon-Wed: before the release
    b = period(rng, ws, 12, 8, 50, 6, fail_share=0.04, cs=cs)                # spread over the week, mostly after
    for r in a[3]:
        r["uploaded_at"] = ws + (r["uploaded_at"] - ws) * (2.5 / 7)
    for r in b[3]:
        r["uploaded_at"] = ws + 2.5 * 86400 + (r["uploaded_at"] - ws) * (4.5 / 7)
    V2 = {**V1, "recording_analyst": "bbb222", "insights_agent": "ddd111"}
    cases.append(assemble("release_midweek", "release r0186 on Wednesday noon changes two agents; failures drop after it",
                          "2026-12-14", rng, [pre, a, b], cs,
                          gates=gate_rows(rng, [ws - 2 * 86400, ws + 2 * 86400, ws + 2.4 * 86400]),
                          deploys=[deploy("r0180", ws - 9 * 86400, V1), deploy("r0186", ws + 2.5 * 86400, V2)]))

    rng = random.Random(404)
    cs = csps(rng)
    ws = monday("2026-11-30")
    cases.append(assemble("metric_dropped", "failures jump 5% -> 40%, thumbs down jump, uploads fall by half",
                          "2026-11-30", rng, [period(rng, ws - WEEK, 30, 20, 140, 14, fail_share=0.05, down_share=0.1, cs=cs),
                                              period(rng, ws, 28, 18, 70, 16, fail_share=0.40, down_share=0.7, cs=cs)], cs,
                          gates=gate_rows(rng, [ws - 4 * 86400, ws + 1 * 86400], block_at=(1,)),
                          deploys=[deploy("r0160", ws - 3 * 86400, V1), deploy("r0161", ws + 6.9 * 86400,
                                                                               {**V1, "voice_agent": "aaa222"})]))

    rng = random.Random(505)
    cs = csps(rng)
    ws = monday("2026-12-07")
    planted = [x for c in cs for x in (c["name"], c["shop_name"], c["phone"], c["csp_code"])]
    wk = period(rng, ws, 30, 25, 90, 14, cs=cs, plant=True)
    prv = period(rng, ws - WEEK, 20, 10, 40, 6, cs=cs, plant=True)
    leak = cs[0]
    model = ("Real calls to the voice agent were steady this week.\n"
             f"{leak['name']} from {leak['shop_name']} called the most.\n"
             f"The CSP on {leak['phone']} raised a refund ticket.\n"
             f"Tickets: {wk[2][0]['summary'][-60:]}\n"
             "Ticket volume rose and recordings kept flowing.\n"
             f"Code {leak['csp_code']} needs follow up.\n"
             "No release went live this week.")
    cases.append(assemble("pii_planted", "CSP names, shops, phones and codes planted in call summaries, ticket summaries "
                          "and categories, recording summaries and feedback comments; a model reply that repeats them",
                          "2026-12-07", rng, [prv, wk], cs, gates=gate_rows(rng, [ws + 86400]),
                          planted=planted, model_output=model))

    rng = random.Random(606)
    cs = csps(rng)
    ws = monday("2026-12-07")
    model = ("Real calls to the voice agent: {calls_real}.\n"
             "Recordings uploaded rose by 23% against last month.\n"
             "The team closed 1,234 tickets since 14 Dec.\n"
             "Tickets created: {tickets_created}.\n"
             "About 3 in 4 recordings were processed within the hour.")
    cases.append(assemble("model_invents_numbers", "the model writes invented percentages, totals and dates: those "
                          "sentences are dropped, the rest kept", "2026-12-07", rng,
                          [period(rng, ws - WEEK, 15, 10, 50, 5, cs=cs), period(rng, ws, 18, 12, 60, 8, cs=cs)], cs,
                          model_output=model))

    rng = random.Random(707)
    cs = csps(rng)
    ws = monday("2026-12-14")

    def edges(c):
        for t, st in ((ws, "done"), (ws - 1, "failed"), (ws + WEEK - 1, "too_short"), (ws + WEEK, "failed")):
            c["recordings"].append({"uploaded_at": t, "status": st, "processed_at": t + 600 if st == "done" else None,
                                    "intent": "aeps_issue" if st == "done" else None, "summary": None,
                                    "transcript_json": None, "other_number": None})
        for t in (ws, ws + WEEK - 1, ws + WEEK, ws - 1):
            c["calls"].append({"direction": "inbound", "status": "ended", "outcome": "escalated", "started_at": t,
                               "simulated": 0, "csp_id": None, "summary": None, "intent": None})
        c["tickets"].append({"category": "commission", "rm_category": None, "status": "closed", "created_at": ws - 3600,
                             "closed_at": ws + WEEK, "sla_due_at": ws, "escalated": 0, "summary": None})
        c["tickets"].append({"category": "commission", "rm_category": None, "status": "closed", "created_at": ws,
                             "closed_at": ws + WEEK - 1, "sla_due_at": ws + WEEK - 1, "escalated": 1, "summary": None})
        c["feedback"] += [{"ts": ws, "agent_id": "voice_agent", "rating": -1, "comment": "", "item_ref": "e:1"},
                          {"ts": ws + WEEK, "agent_id": "voice_agent", "rating": -1, "comment": "", "item_ref": "e:2"},
                          {"ts": ws - 1, "agent_id": "Voice Agent!", "rating": 1, "comment": "", "item_ref": "e:3"}]
    cases.append(assemble("week_boundaries", "rows exactly at Monday 00:00 (in), at the next Monday 00:00 (out) and one "
                          "second before the week (previous week); a deploy exactly at the end; a release name and an "
                          "agent id that are not safe to print", "2026-12-14", rng,
                          [period(rng, ws - WEEK, 5, 5, 20, 3, cs=cs), period(rng, ws, 6, 5, 20, 3, cs=cs)], cs,
                          gates=gate_rows(rng, [ws, ws + WEEK]),
                          deploys=[deploy("r0190", ws + WEEK, V1), deploy("r0189", ws, V1),
                                   deploy("hotfix for Ramesh Yadav", ws + 3 * 86400, {**V1, "voice_agent": "x"})],
                          extra=edges))

    rng = random.Random(808)
    cs = csps(rng)
    ws = monday("2026-12-07")
    cases.append(assemble("no_optional_tables", "a database without the feedback and guardian tables and no harness "
                          "logs (an older server)", "2026-12-07", rng,
                          [period(rng, ws - WEEK, 10, 6, 30, 0, cs=cs), period(rng, ws, 10, 6, 30, 0, cs=cs)], cs,
                          feedback=False, guardian=False))

    rng = random.Random(909)
    cs = csps(rng)
    ws = monday("2026-12-14")
    cases.append(assemble("model_down", "every model in the chain fails (quota / network): template summary",
                          "2026-12-14", rng, [period(rng, ws - WEEK, 10, 8, 40, 4, cs=cs),
                                              period(rng, ws, 12, 9, 45, 5, cs=cs)], cs, model_fails=True))
    return cases


def main():
    if OUT.exists() and "--force" not in sys.argv:
        raise SystemExit(f"{OUT} exists: the test set is frozen (a changed premise gets a NEW case id)")
    cases = build()
    OUT.write_text(json.dumps({"built": "2026-12-21", "note": "frozen; never edited to make a run pass",
                               "cases": cases}, ensure_ascii=False) + "\n")
    print(f"{len(cases)} cases, {sum(len(c['expect']) for c in cases)} expected figures -> {OUT}")


if __name__ == "__main__":
    main()
