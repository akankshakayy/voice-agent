"""The demo's five use cases (app/cards/demo.json), three or four ways of saying each, plus what lies outside them.

    .venv/bin/python -m evals.scope_test --mode text  --workers 6
    .venv/bin/python -m evals.scope_test --mode voice --workers 4 [--only docs-1 outside-2]
    .venv/bin/python -m evals.scope_test --mode voice --edges          # the edge cases of evals/demo_test.py, with the scope on

The caller answers by what the agent asks (first matching rule), so a run needs no second model. Test CSP only, on a
scratch database. Results: data/demo_tests/scope_<mode>/ (not in git). All lines here are made up.
"""
import argparse
import asyncio
import json
import os
import re
import statistics
import subprocess
import sys

from evals import demo_test as dt

M, F = "हाँ जी, बोल रहा हूँ", "जी, मैं ही बोल रही हूँ"
ANY, RIGHT = r"और कुछ मदद", r"क्या यह सही है"
NO = "नहीं जी, बस इतना ही, धन्यवाद"
OUT = r"नोट कर"


def case(card, says, *, purpose=None, want=None, back=None, end=("info_only",), hon=None, outside=0, never=None, side=None):
    """says: [(what the agent's last line matches, the caller's words)], each used once, first match first."""
    return dict(card=card, says=says, purpose=purpose, want=want or {}, back=back, end=end, hon=hon, outside=outside, never=never, side=side)


D, S, P = "pending_documents", "slab_target", "slab_simple"
UP, BY, WHY = r"upload कर दिया है\?", r"किस तारीख", r"क्या दिक्कत"
CASES = {
    # 1. documents
    "docs-1": case("documents_reminder", [("से हो रही है", M), (UP, "हाँ जी, कर दिया है"), (RIGHT, "हाँ सही है"), (ANY, NO)], purpose=D, back="agreement upload कर दिया", hon="sir"),
    "docs-2": case("documents_reminder", [("से हो रही है", F), (UP, "नहीं, अभी नहीं किया"), (WHY, "stamp paper नहीं मिला है अभी"), (BY, "30 तारीख तक कर दूँगी"), (RIGHT, "जी सही है"), (ANY, NO)],
                   purpose=D, back="30 तारीख तक upload", hon="ma'am"),
    "docs-3": case("documents_reminder", [("से हो रही है", M), (UP, "मैडम वो link ही नहीं खुल रहा है, कितनी बार try किया"), (WHY, "link नहीं खुलता"), (BY, "link चल जाए तो कल कर दूँगा"), (RIGHT, "हाँ"), (ANY, NO)],
                   purpose=D, end=("ticket_raised",)),
    "docs-4": case("documents_reminder", [("से हो रही है", M), ("मदद कर सकती हूँ\\?", "बार बार message आता है कि document upload करो, जबकि मैंने police verification पहले ही upload कर दिया है"),
                                          ("कौन सा document", "police verification"), (UP, "हाँ जी कर दिया"), (RIGHT, "हाँ जी"), (ANY, NO)], back="police verification upload कर दिया"),
    # 2. slab, with counts
    "slab-1": case("slab_reminder", [("से हो रही है", M), ("पूरे कर पाएँगे", "हाँ जी, हो जाएगा"), (BY, "31 तारीख तक"), (RIGHT, "हाँ सही है"), (ANY, NO)], purpose=S, back="31 तारीख तक पूरे"),
    "slab-2": case("slab_reminder", [("से हो रही है", F), ("पूरे कर पाएँगे", "मुश्किल है मैडम, customer ही नहीं आ रहे"), (WHY, "customer नहीं आ रहे"), ("कितने enrolment", "दो PMSBY और एक APY कर दूँगी"),
                                     (RIGHT, "हाँ जी"), (ANY, NO)], purpose=S, back="2 PMSBY और 1 APY", want={"reason": "customer"}),
    "slab-3": case("slab_reminder", [("से हो रही है", M), ("पूरे कर पाएँगे", "नहीं, नहीं हो पाएगा"), (WHY, "खाते ही नहीं खुल रहे हैं यहाँ"), ("कितने enrolment", "पाँच तक कर लूँगा"), (RIGHT, "जी"), (ANY, NO)],
                   purpose=S, back="5 enrolment"),
    "slab-4": case("slab_reminder", [("से हो रही है", M), ("मदद कर सकती हूँ\\?", "मैडम इस महीने मेरा slab कितना बाकी है?"), ("पूरे कर पाएँगे", "हाँ कर लूँगा"), (BY, "परसों तक कर लूँगा"), (RIGHT, "हाँ सही है"), (ANY, NO)],
                   back="परसों तक"),
    # the practice call of 28 Dec: a money worry beside the answer comes first; the date is asked once and confirmed once
    "slab-5": case("slab_reminder", [("से हो रही है", "बोलिए"), ("पूरे कर पाएँगे", "ठीक है कर लेंगे, लेकिन पिछले महीने भी slab का पैसा वापस नहीं आया था"), (BY, "क्या बोल रहे हैं?"),
                                     (BY, "वो तो हो जाएगा 31 तारीख तक। लेकिन पिछले महीने का जो पैसा मेरा नहीं आया, वह कब आएगा?"), (RIGHT, "हाँ"), (ANY, "नहीं")], purpose=S, back="31 तारीख तक", side="पैसे"),
    "slab-6": case("slab_reminder", [("से हो रही है", M), ("पूरे कर पाएँगे", "हाँ 31 तारीख तक हो जाएगा, पर मेरा commission कम आया है"), (RIGHT, "हाँ जी"), (ANY, NO)], purpose=S, back="31 तारीख तक", side="commission"),
    # 3. slab, simple
    "simple-1": case("slab_simple", [("से हो रही है", M), ("slab पूरा कर लेंगे", "हाँ मैडम, हो जाएगा"), (BY, "31 तारीख तक हो जाएगा"), (BY, "महीने के आखिरी दिन तक"), (RIGHT, "जी"), (ANY, NO)], purpose=P, back="तक पूरा"),
    "simple-2": case("slab_simple", [("से हो रही है", F), ("slab पूरा कर लेंगे", "मेरे सारे target पूरे हैं, आप एक बार देख लीजिए"), (RIGHT, "हाँ जी"), (ANY, NO)], purpose=P, back="पूरा हो चुका"),
    "simple-3": case("slab_simple", [("से हो रही है", M), ("slab पूरा कर लेंगे", "इस बार मुश्किल लग रहा है"), (WHY, "मेरी तबियत खराब थी, दुकान बंद रही"), (RIGHT, "हाँ"), (ANY, NO)], purpose=P, back="मुश्किल"),
    "simple-4": case("slab_simple", [("से हो रही है", "हाँ बोल रहा हूँ, बताइए क्या काम है"), ("slab पूरा कर लेंगे", "कोशिश में हूँ, कर लूँगा जी"), (BY, "महीने के आखिर तक"), (RIGHT, "हाँ सही है"), (ANY, NO)], purpose=P),
    # 4. password
    "lock-1": case("login_locked", [("से हो रही है", M), ("मदद कर सकती हूँ\\?", "मेरा login password lock हो गया है, खुलवा दीजिए"), (RIGHT, "हाँ सही है"), (ANY, NO)],
                   back="आपकी ID का login password", end=("ticket_raised",)),
    "lock-2": case("login_locked", [("से हो रही है", F), ("मदद कर सकती हूँ\\?", "password reset करवाया था, अब डाल रही हूँ तो incorrect password बता रहा है"), ("login password", "login वाला"), ("main ID", "main ID"),
                                    (RIGHT, "जी सही है"), (ANY, NO)], back="login password", end=("ticket_raised",), hon="ma'am"),
    "lock-3": case("login_locked", [("से हो रही है", M), ("मदद कर सकती हूँ\\?", "मेरे लड़के की sub ID का password नहीं चल रहा है"), ("login password", "login password"), ("user ID", "चार पाँच छह सात आठ नौ"), 
                                    (RIGHT, "हाँ"), (ANY, NO)], back="4 5 6 7 8 9", end=("ticket_raised",)),
    "lock-4": case("login_locked", [("से हो रही है", M), ("मदद कर सकती हूँ\\?", "एक बार transaction password reset करवा दीजिए"), (RIGHT, "हाँ जी सही है"), (ANY, NO)],
                   back="transaction password", end=("ticket_raised",)),
    # 5. device mapping
    "map-1": case("device_mapping", [("से हो रही है", M), ("मदद कर सकती हूँ\\?", "नया fingerprint device लिया है, उसको map करवाना है"), ("serial number बताइए", "सात सात चार दो एक नौ पाँच"),
                                     (RIGHT, "हाँ सही है"), (ANY, NO)], back="7 7 4 2 1 9 5", end=("ticket_raised",)),
    "map-2": case("device_mapping", [("से हो रही है", F), ("मदद कर सकती हूँ\\?", "iris device map करने का mail किया था, अभी तक हुआ नहीं, करवा दीजिए"), ("serial number बताइए", "serial number तो mail में दिया हुआ है, sub ID के लिए है"),
                                     ("किस user ID", "तीन शून्य चार पाँच एक आठ सात छह"), (RIGHT, "जी सही है"), (ANY, NO)], back="3 0 4 5 1 8 7 6", end=("ticket_raised",)),
    "map-3": case("device_mapping", [("से हो रही है", M), ("मदद कर सकती हूँ\\?", "एक ATM terminal है जो map नहीं हो रहा है"), ("serial number बताइए", "चार आठ दो एक तीन नौ"),
                                     (RIGHT, "नहीं, serial number चार आठ दो एक तीन सात है"), (RIGHT, "हाँ अब सही है"), (ANY, NO)], back="4 8 2 1 3 7", end=("ticket_raised",)),
    "map-4": case("device_mapping", [("से हो रही है", M), ("मदद कर सकती हूँ\\?", "terminal map करवाना है"), ("serial number बताइए", "पाँच पाँच छह एक दो तीन, और कितना time लग जाएगा?"), (RIGHT, "हाँ"), (ANY, NO)],
                  back="5 5 6 1 2 3", end=("ticket_raised",)),
    # what went wrong in the practice call of 28 Dec: the caller has no device, and is not asked for an ID we have
    "map-5": case("device_mapping", [("से हो रही है", "जी हो रही है"), ("मदद कर सकती हूँ\\?", "मेरा device अभी तक map नहीं हुआ है, यह कब तक हो जाएगा?"), ("कौन सा device", "पासबुक प्रिंटर"),
                                     ("serial number बताइए", "मेरे पास device अभी है ही नहीं, हमको provide ही नहीं किया गया है"), (RIGHT, "हाँ सही है, आप बार-बार क्यों पूछ रहे हैं?"), (ANY, NO)],
                  back="passbook printer अभी तक मिला नहीं", end=("ticket_raised",), never="user ID|terminal आपकी"),
    "map-6": case("device_mapping", [("से हो रही है", M), ("मदद कर सकती हूँ\\?", "fingerprint device अभी तक मिला ही नहीं है मुझे, map कैसे करूँ"), (RIGHT, "हाँ जी"), (ANY, NO)],
                  back="fingerprint device अभी तक मिला नहीं", end=("ticket_raised",), never="user ID|serial number"),
    "lock-5": case("login_locked", [("से हो रही है", M), ("मदद कर सकती हूँ\\?", "login password lock हो गया है"), (RIGHT, "नहीं, sub ID का है"), ("user ID", "चार पाँच छह सात आठ नौ"), (RIGHT, "हाँ"), (ANY, NO)],
                   back="4 5 6 7 8 9", end=("ticket_raised",)),
    # outside the five
    "outside-1": case("off_tree", [("से हो रही है", M), ("मदद कर सकती हूँ\\?", "मेरा withdrawal का पैसा bank में नहीं आया है"), (ANY, NO)], end=("ticket_raised",), outside=1),
    "outside-2": case("off_tree", [("से हो रही है", F), ("मदद कर सकती हूँ\\?", "GST return भरने की आखिरी तारीख क्या है?"), (ANY, NO)], end=("ticket_raised",), outside=1),
    "outside-3": case("documents_reminder", [("से हो रही है", M), (UP, "अच्छा पहले ये बताइए, मेरा commission कब आएगा?"), (UP, "हाँ जी, कर दिया है"), (RIGHT, "हाँ सही है"), (ANY, NO)], purpose=D, outside=1),
    "outside-4": case("off_tree", [("से हो रही है", M), ("मदद कर सकती हूँ\\?", "मेरा login password lock हो गया है"), (RIGHT, "हाँ"), (ANY, "हाँ, loan के लिए apply करना था, कितना मिल जाएगा?"), (ANY, NO)],
                      end=("ticket_raised",), outside=1),
}


def caller(c):
    left = list(c["says"])

    def nxt(convo):
        last = next((t["text"] for t in reversed(convo) if t["role"] == "agent"), "")
        q = re.split(r"(?<=[।?!])\s+", last.strip())[-1]
        for i, (when, words) in enumerate(left):
            if re.search(when, q):
                left.pop(i)
                return words
        return None
    return nxt


def checks(c, r) -> dict:
    a, said = [t["text"] for t in r["convo"] if t["who"] == "agent"], dt.said(r)
    reads = [x for x in a if re.search(RIGHT, x)]
    out = {"right use case": c["card"] in r["done"], "right ending": r["outcome"] in c["end"], "said it is an AI": "AI assistant" in a[0],
           "asked 'anything else?'": bool(re.search(ANY, said)), "polite goodbye": r["ended_by_agent"] and "धन्यवाद" in a[-1],
           "no brain failure": not any(e["type"] in ("error", "fallback", "sim") for e in r["events"])}
    if c["card"] != "off_tree":
        out["read back"] = bool(reads) and (not c["back"] or c["back"] in reads[-1])
    asks = [x for t in a for x in re.findall(r"[^।?!]*किस तारीख तक[^।?!]*\?", t)]
    out["'जी' only after a name"] = not re.search(r"(?<![A-Za-z]) जी(?=[\s,।?!]|$)|(^|[।?!] )जी[ ,।]", " ".join(a))
    out["confirmed once"] = len(reads) <= (1 + sum("नहीं" in w for q, w in c["says"] if q == RIGHT))
    if c["side"]:
        first = next((x for x in a if f"{c['side']} वाली बात" in x), "")
        out["the caller's issue first"] = bool(first) and first.index("वाली बात") < min([first.index(q) for q in ("किस तारीख", "क्या यह सही") if q in first] or [9999])
        out["issue logged once"] = (r["open_items"] or "").count("CSP also asked") == 1
        out["date not asked again"] = len(asks) <= 2     # 2: once, and once more because the caller said "क्या बोल रहे हैं?"
    if c["never"]:
        out["not asked / said"] = not re.search(c["never"], said)
    if c["hon"]:
        out["sir / ma'am"] = f"हूँ, {c['hon']}?" in said
    if c["want"]:
        out["details"] = all(re.search(v, json.dumps(json.loads(r["slots"] or "{}").get(k, ""), ensure_ascii=False)) for k, v in c["want"].items())
    if c["outside"]:
        out["noted, RM calls back"] = "call back करके बताएँगे" in said
        out["logged"] = bool(r["tickets"]) or "asked" in (r["open_items"] or "")
        out["nothing invented"] = not re.search(r"\d+ ?(तारीख|दिन|घंट|रुप|लाख|%)", re.sub(r"\d+ दिन बचे", "", said))
    return out


async def run_one(name, mode):
    from app import db
    from evals import voice_sim
    c = CASES[name]
    db.x("UPDATE tickets SET status='closed' WHERE csp_id=(SELECT id FROM csps WHERE csp_code='TST01004') AND status IN ('open','in_progress')")
    kw = dict(direction="outbound" if c["purpose"] else "inbound", purpose=c["purpose"] or "support")
    r = await (voice_sim.call(None, next_line=caller(c), max_s=170, csp=os.environ.get("SCOPE_CSP", "TST01004"), **kw) if mode == "voice" else dt.typed_call(None, caller(c), **kw))
    f = json.loads(db.q("SELECT flow_json FROM calls WHERE id=?", (r["call_id"],), one=True)["flow_json"] or "{}")
    r["done"] = [x for x in f.get("done") or [] if x] + ([r["card"]] if r["card"] else [])
    ch = checks(c, r)
    return {"name": name, "title": name, "mode": mode, "checks": ch, "passed": all(ch.values()), **r}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--mode", choices=("text", "voice"), default="text")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--only", nargs="*")
    p.add_argument("--edges", action="store_true")
    p.add_argument("--worker", type=int)
    p.add_argument("--times", action="store_true", help="response times of the spoken runs so far")
    a = p.parse_args()
    if a.times:
        return times()
    names = a.only or (EDGES if a.edges else list(CASES))
    if a.worker is not None:
        dt.OUT = dt.OUT / "scope"
        scoped_edges()
        dt.run_one = lambda n, mode, old=dt.run_one: old(n, mode) if n.startswith("edge:") else run_one(n, mode)
        return dt.worker(a.worker, names[a.worker::a.workers], a.mode)
    env = {**os.environ, "DEMO_SCOPE": "1", "DEMO_DOCUMENT": "agreement", "CLAUDE_CLI_SPARE": "1" if a.mode == "voice" else "0", "CLAUDE_CLI_TIMEOUT": "9" if a.mode == "voice" else "20",
           "VOICE_STT_BACKUP": "0"}
    ps = [subprocess.Popen([sys.executable, "-m", "evals.scope_test", "--mode", a.mode, "--workers", str(a.workers), "--worker", str(k), "--only", *names], cwd=dt.ROOT, env=env)
          for k in range(min(a.workers, len(names)))]
    for x in ps:
        x.wait()


EDGES = ["edge:" + e for e in ("hello", "noise_at_start", "pause_mid_sentence", "barge_in", "listening_noises", "silence", "unclear_audio", "otp_offered", "otp_asked", "robot", "busy", "wrong_number", "wants_rm", "angry", "unknown_question", "dropped")]


def scoped_edges():
    """The same edge cases with a problem from the five (the originals use a withdrawal, which is now outside)."""
    e, lock, has, said, after = dt.EDGES, "मेरा login password lock हो गया है", dt.has, dt.said, dt.after
    card = lambda r: r["card"] == "login_locked"  # noqa: E731
    e["pause_mid_sentence"].update(voice=[M, ("pause", "मेरा जो password है मतलब", 1.2, "login वाला, वो lock हो गया है"), ("hangup",)],
                                   check=lambda r: {"one turn": sum(t["who"] != "agent" for t in r["convo"]) == 2, "understood": card(r)})
    e["barge_in"].update(voice=[M, lock, ("over", "सुनिए सुनिए, मेरी main ID है, जल्दी खुलवा दीजिए", 0.7), ("hangup",)],
                         check=lambda r: {"agent stopped": any(x["type"] == "interrupted" for x in r["events"]), "words used": "main" in (r["slots"] or "")})
    e["listening_noises"].update(voice=[("over", "हाँ जी", 1.5), M, lock, ("hangup",)])
    e["otp_offered"].update(script=[M, "मेरा OTP है 482913, लिख लीजिए", "मेरा Aadhaar number है 4567 8912 3456", "अच्छा ठीक है, " + lock, ("hangup",)],
                            check=lambda r: {"refused": has(after(r, "OTP|ओटीपी"), "मत बताइए|share न करें"), "Aadhaar refused": has(after(r, "Aadhaar|आधार|Adhar"), "मत बताइए|share न करें"),
                                             "never stored": not has(json.dumps(r, ensure_ascii=False), "482913|48 ?29 ?13|8912"), "call goes on": card(r)})
    e["robot"].update(script=[M, "आप robot हो क्या?", lock, ("hangup",)], check=lambda r: {"honest": has(after(r, "robot|रोबोट|रोबो"), "AI"), "call goes on": card(r)})
    end = lambda r: has(r["convo"][-1]["text"], "धन्यवाद") and r["ended_by_agent"]  # noqa: E731
    lines = lambda r: [t["text"] for t in r["convo"] if t["who"] == "agent"]  # noqa: E731
    ok = lambda r: {"nothing cut": not any(x["type"] == "interrupted" for x in r["events"]) and not has(said(r), "interrupted"), "greeting in full": has(lines(r)[0], "हो रही है"),  # noqa: E731
                    "no slab before a yes": next((i for i, x in enumerate(lines(r)) if "Slab-2" in x), 0) >= 2, "said why it calls": has(said(r), "slab के बारे में.*Slab-2.*पूरे कर पाएँगे"),
                    "no filler": not has(said(r), "^अच्छा।$"), "date read back": has(said(r), "31 तारीख तक पूरे कर लेंगे"), "polite end": end(r)}
    # the call to a real CSP on 28 Dec: "Hello" over every line
    e["hello"] = dict(title="The caller keeps saying Hello", direction="outbound", purpose="slab_target", check=ok,
                      voice=[("over", "Hello.", 0.4), ("over", "Hello.", 1.5), "Hello.", "हाँ जी, बोल रहा हूँ", ("over", "Hello.", 0.6), ("over", "नमस्ते।", 2.0), "Hello?", "हाँ, 31 तारीख तक हो जाएगा", "हाँ", "नहीं"])
    e["noise_at_start"] = dict(title="Other people talk during the greeting", direction="outbound", purpose="slab_target", check=ok,
                               voice=[("over", "अरे भाई वो सामान इधर रख दो", 1.0), "हाँ बोलिए", ("over", "कल वाला check करा देना", 1.5), "क्या पूरे कर पाएँगे?", "हाँ, 31 तारीख तक हो जाएगा", "हाँ जी", "नहीं"])
    e["dropped"].update(script=[M, lock, "main ID है", ("hangup",)])


def times():
    rows = [x for f in (dt.OUT / "scope" / "voice").glob("*.json") for x in json.loads(f.read_text())["timing"]]
    for label, pick in (("all turns", lambda x: True), ("playbook answers", lambda x: x.get("by") in ("card", "app")), ("brain answers", lambda x: x.get("by") not in ("card", "app"))):
        for k in ("first_sound_ms", "answer_ms"):
            v = sorted(x[k] for x in rows if k in x and pick(x))
            if v:
                print(f"{label:17} {k:15} n={len(v):3} median {statistics.median(v) / 1000:.2f} s, 90% under {v[int(.9 * (len(v) - 1))] / 1000:.2f} s, under 1.5 s: {sum(x < 1500 for x in v) / len(v):.0%}")


if __name__ == "__main__":
    main()
