"""Side by side: the current Groq review/summary vs the new free chain (Gemini Flash -> Gemma) on recent RM calls.

    .venv/bin/python -m evals.llm_switch_compare fetch      # 20 recent RM calls, >= 60 s of speech, Sarvam transcript
    .venv/bin/python -m evals.llm_switch_compare run        # the new chain on each (laptop, GEMINI_* in .env)
    .venv/bin/python -m evals.llm_switch_compare groq       # the current Groq review again, for its valid-call rate
    .venv/bin/python -m evals.llm_switch_compare sheet      # judge + ~/Downloads/LLM_switch_disagreements.xlsx

Access to the live app: SAHAYAK_ANALYSIS_KEY (an Ops API key, Bearer) or SAHAYAK_SESSION (a signed-in cookie) in .env.
Recordings are real data: everything is written to data/llm_switch/ (gitignored) and ~/Downloads, never to git.
The judge for free-text fields is the Claude Code CLI (`claude -p`), so no LLM quota is spent on judging.
"""
import json
import os
import pathlib
import subprocess
import sys
import time

import httpx
from dotenv import load_dotenv

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "llm_switch"
BASE = os.environ.get("SAHAYAK_URL", "https://indev.eko.in/rm-voice-agent")
N = 20
MIN_SPEECH_S = 60
FIELDS = ["is_csp_call", "language", "sentiment", "resolution"]


def _client() -> httpx.Client:
    load_dotenv(ROOT / ".env")
    key, cookie = os.environ.get("SAHAYAK_ANALYSIS_KEY"), os.environ.get("SAHAYAK_SESSION")
    if key:
        return httpx.Client(base_url=BASE, headers={"Authorization": f"Bearer {key}"}, timeout=60)
    if cookie:
        return httpx.Client(base_url=BASE, cookies={"eko_session": cookie}, timeout=60)
    sys.exit("Set SAHAYAK_ANALYSIS_KEY or SAHAYAK_SESSION in .env")


def fetch():
    """The 20 newest RM calls that were reviewed by Groq on a Sarvam transcript with at least a minute of speech."""
    OUT.mkdir(parents=True, exist_ok=True)
    with _client() as c:
        rows = c.get("/api/recordings", params={"status": "done", "mode": "rm", "limit": 1000})
        rows.raise_for_status()
        picked = []
        for r in rows.json()["recordings"]:
            if len(picked) == N:
                break
            if not r.get("has_transcript") or not r.get("is_csp_call"):
                continue
            d = c.get(f"/api/recordings/{r['id']}").json()
            stt = d.get("stt_json") or {}
            stt = json.loads(stt) if isinstance(stt, str) else stt
            lines = d.get("transcript") or []
            speech = max((l.get("end") or 0 for l in lines), default=0)
            if (not str(stt.get("provider", "")).startswith("sarvam|") or speech < MIN_SPEECH_S
                    or not d.get("model") or str(d.get("model")).startswith("gemini") or not d.get("report_md")):
                continue
            d.pop("stt_json", None)
            picked.append(d)
    (OUT / "recordings.json").write_text(json.dumps(picked, ensure_ascii=False, indent=1))
    print(f"{len(picked)} recordings saved in {OUT / 'recordings.json'}")


def run():
    """Each recording through the new chain (Gemini models only, no Groq), timed; errors kept as invalid calls."""
    load_dotenv(ROOT / ".env", override=True)
    os.environ["RECORDINGS_LLM_CHAIN"] = ",".join(
        f"gemini:{m}" for m in (os.environ.get("GEMINI_FLASH_MODEL"), os.environ.get("GEMMA_MODEL")) if m)
    from app import recordings
    recs = json.loads((OUT / "recordings.json").read_text())
    path = OUT / "new_chain.json"
    done = json.loads(path.read_text()) if path.exists() else {}
    for d in recs:
        if str(d["id"]) in done and not done[str(d["id"])].get("error"):
            continue                                          # never pay twice for the same call
        segs = [{k: l[k] for k in ("start", "end", "text", "voice") if k in l} for l in d["transcript"]]
        rm_voice = ((d.get("timing") or {}).get("voiceprint") or {}).get("rm_voice")
        t0 = time.perf_counter()
        try:
            review, model, summary = recordings.review_and_summary(segs, rm_voice)
            done[str(d["id"])] = {"review": review, "model": model, "summary_md": summary,
                                  "seconds": round(time.perf_counter() - t0, 1), "valid": bool(summary)}
        except Exception as e:
            done[str(d["id"])] = {"error": f"{type(e).__name__}: {e}"[:400], "valid": False,
                                  "seconds": round(time.perf_counter() - t0, 1)}
        path.write_text(json.dumps(done, ensure_ascii=False, indent=1))
        print(d["id"], done[str(d["id"])].get("model") or done[str(d["id"])].get("error"),
              done[str(d["id"])]["seconds"], "s")


def groq():
    """The current Groq review on the same calls, to count valid tool calls and time it (old outputs can't show
    the failed attempts). Review only: the summary is many requests on Groq and isn't what fails."""
    load_dotenv(ROOT / ".env", override=True)
    from openai import APIStatusError
    from app import llm_engine, recordings
    os.environ["LLM_PROVIDER"] = "groq"
    recs = json.loads((OUT / "recordings.json").read_text())
    path = OUT / "groq_rerun.json"
    done = json.loads(path.read_text()) if path.exists() else {}
    first = llm_engine.PROVIDERS["groq"]["model"].split(",")[0]
    for d in recs:
        if str(d["id"]) in done:
            continue
        segs = [{k: l[k] for k in ("start", "end", "text", "voice") if k in l} for l in d["transcript"]]
        t0 = time.perf_counter()
        try:
            _, model = recordings.review_call(segs, ((d.get("timing") or {}).get("voiceprint") or {}).get("rm_voice"))
            done[str(d["id"])] = {"model": model, "valid": True, "first_model_valid": model == first,
                                  "seconds": round(time.perf_counter() - t0, 1)}
        except (APIStatusError, ValueError, recordings.RateLimited) as e:
            done[str(d["id"])] = {"error": f"{type(e).__name__}: {e}"[:300], "valid": False,
                                  "seconds": round(time.perf_counter() - t0, 1)}
        path.write_text(json.dumps(done, ensure_ascii=False, indent=1))
        print(d["id"], done[str(d["id"])].get("model") or done[str(d["id"])]["error"])


def _judge(old: str, new: str, what: str) -> tuple[bool, str]:
    """Claude Code CLI: do these two say materially different things? (wording and length don't count)."""
    prompt = (f"Two {what} of the same recorded phone call, written by different AI models. Do they disagree on "
              "facts that matter (what the CSP needed, what was done, the outcome, amounts/IDs/dates, who promised "
              "what)? Different wording, order, length or detail level is NOT a disagreement; a fact present in one "
              "and absent in the other is a disagreement only if it matters. Answer with one line of JSON: "
              '{"disagree": true|false, "why": "<one short sentence>"}\n\n'
              f"A (current):\n{old}\n\nB (new):\n{new}")
    out = subprocess.run(["claude", "-p", prompt], capture_output=True, text=True, timeout=300).stdout
    try:
        j = json.loads(out[out.index("{"):out.rindex("}") + 1])
        return bool(j.get("disagree")), str(j.get("why", ""))
    except ValueError:
        return True, "judge gave no answer: check by hand"


def _slots(s) -> dict:
    s = json.loads(s) if isinstance(s, str) else (s or {})
    return {k: " ".join(str(v).lower().split()) for k, v in s.items() if str(v or "").strip()}


def _groq_totals() -> list:
    p = OUT / "groq_rerun.json"
    if not p.exists():
        return []
    g = list(json.loads(p.read_text()).values())
    return [["Groq re-run: valid answers", f"{sum(x['valid'] for x in g)} of {len(g)}"],
            ["Groq re-run: valid from its first model (no fallback)", sum(bool(x.get("first_model_valid")) for x in g)],
            ["Groq re-run: review seconds per call (avg)", round(sum(x["seconds"] for x in g) / len(g), 1)]]


def sheet():
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    recs = {str(d["id"]): d for d in json.loads((OUT / "recordings.json").read_text())}
    new = json.loads((OUT / "new_chain.json").read_text())
    judged_path = OUT / "judged.json"
    judged = json.loads(judged_path.read_text()) if judged_path.exists() else {}
    rows, stats = [], {"calls": 0, "valid": 0, "new_s": [], "old_s": []}
    for rid, d in recs.items():
        n = new.get(rid) or {}
        stats["calls"] += 1
        stats["valid"] += bool(n.get("valid"))
        stats["new_s"].append(n.get("seconds") or 0)
        t = d.get("timing") or {}
        old_s = (t.get("review_s") or 0) + (d.get("report_s") or 0)
        stats["old_s"].append(old_s)
        diffs = []
        if not n.get("valid"):
            diffs.append(("new chain failed", "", n.get("error", "no detailed summary")))
        else:
            rv = n["review"]
            for f in FIELDS:
                if str(d.get(f)) != str(rv.get(f)) and not (f == "is_csp_call" and bool(d.get(f)) == bool(rv.get(f))):
                    diffs.append((f, d.get(f), rv.get(f)))
            a, b = _slots(d.get("slots")), _slots(rv.get("slots"))
            if a != b:
                diffs.append(("details", json.dumps(a, ensure_ascii=False), json.dumps(b, ensure_ascii=False)))
            for key, what, old, newv in (("summary", "short summaries", d.get("summary"), rv.get("summary")),
                                         ("detailed", "detailed summaries", d.get("report_md"), n.get("summary_md"))):
                jk = f"{rid}:{key}"
                if jk not in judged:
                    judged[jk] = _judge(old or "", newv or "", what)
                    judged_path.write_text(json.dumps(judged, ensure_ascii=False, indent=1))
                if judged[jk][0]:
                    diffs.append((f"{key} summary ({judged[jk][1]})", old, newv))
        for field, old, newv in diffs:
            rows.append([int(rid), d.get("started_at") and time.strftime("%Y-%m-%d %H:%M", time.localtime(d["started_at"])),
                         field, str(old if old is not None else ""), str(newv if newv is not None else ""),
                         d.get("model"), n.get("model", ""), f"{BASE}/recordings?id={rid}", ""])
    wb = Workbook()
    ws = wb.active
    ws.title = "Disagreements"
    ws.append(["Recording", "Call time", "Field", "Current (Groq)", "New (Gemini chain)", "Groq model", "New model",
               "Open", "Your verdict (old better / new better / same)"])
    for r in rows:
        ws.append(r)
    for col, w in zip("ABCDEFGHI", (10, 16, 30, 70, 70, 18, 22, 30, 22)):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    for c in ws[1]:
        c.font = Font(bold=True)
    s = wb.create_sheet("Totals")
    avg = lambda xs: round(sum(xs) / len(xs), 1) if xs else None
    for r in (["Calls compared", stats["calls"]],
              ["New chain: valid answers", f"{stats['valid']} of {stats['calls']}"],
              ["New chain: seconds per call (avg)", avg(stats["new_s"])],
              ["Groq: seconds per call, review + summary (avg, from the live run)", avg(stats["old_s"])],
              *_groq_totals(),
              ["Calls with at least one disagreement", len({r[0] for r in rows})]):
        s.append(r)
    dest = pathlib.Path.home() / "Downloads" / "LLM_switch_disagreements.xlsx"
    wb.save(dest)
    print(f"{len(rows)} disagreements in {len({r[0] for r in rows})} calls -> {dest}")


if __name__ == "__main__":
    {"fetch": fetch, "run": run, "groq": groq, "sheet": sheet}[sys.argv[1] if len(sys.argv) > 1 else "fetch"]()
