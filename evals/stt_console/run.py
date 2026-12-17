"""Console speech-to-text comparison: Groq Whisper (what the console uses, app/stt.transcribe) vs Sarvam
(app/sarvam.transcribe_clip) on the same 20 recorded console lines (evals/stt_console/lines.json).

Record each line as evals/stt_console/audio/NN.<any audio format> (01..20), read naturally like a CSP on the phone.
Audio is git-ignored. Then:

    .venv/bin/python -m evals.stt_console.run            # transcribe with both, score, write docs/STT_CONSOLE_AB.md

Scored per engine: word error rate against the line as written (after the app's own normalisation, numbers as
digits), latency per line, and the facts the agent needs, captured exactly: amounts, dates/times, ticket/transaction
IDs, bank names, Hindi numbers. A fact counts only when the normalised transcript contains it exactly (digits as one
run, IDs ignoring spaces and dashes, banks by canonical name).
"""
import json
import pathlib
import re
import statistics
import time

from dotenv import load_dotenv

ROOT = pathlib.Path(__file__).resolve().parents[2]
HERE = pathlib.Path(__file__).parent
AUDIO = HERE / "audio"
OUT = ROOT / "data" / "stt_console" / "results.json"
DOC = ROOT / "docs" / "STT_CONSOLE_AB.md"
FACT_GROUPS = {"amount": "amounts", "time": "dates/times", "date": "dates/times", "days": "Hindi numbers",
               "pmsby": "Hindi numbers", "apy": "Hindi numbers", "month": "dates/times", "txn_id": "IDs", "utr": "IDs",
               "rrn": "IDs", "ticket": "IDs", "csp_code": "IDs", "serial": "IDs", "user_code": "IDs", "bank": "bank names",
               "mode": "bank names"}


def _flat(s: str) -> str:
    return re.sub(r"[\s\-–.,:/]", "", s).upper()


MONTHS = {"जनवरी": "January", "फरवरी": "February", "मार्च": "March", "अप्रैल": "April", "मई": "May", "जून": "June",
          "जुलाई": "July", "अगस्त": "August", "सितंबर": "September", "अक्टूबर": "October", "नवंबर": "November",
          "नवम्बर": "November", "दिसंबर": "December", "दिसम्बर": "December"}
BANK_ALIASES = {"State Bank of India": ["SBI", "State Bank"], "Punjab National Bank": ["PNB"],
                "Bank of Baroda": ["BOB", "Baroda"], "India Post Payments Bank": ["IPPB", "India Post", "Post Payment"],
                "Uttar Bihar Gramin Bank": ["Uttar Bihar Gramin"], "UCO Bank": ["UCO"], "Canara Bank": ["Canara"],
                "Bandhan Bank": ["Bandhan"]}


def score_text(heard_norm: str) -> str:
    """For scoring only: every number word to digits (the app keeps lone ones as words on purpose), Hindi months
    to English."""
    from app import spoken
    out = []
    for w in heard_norm.split():
        core = w.strip(".,।?!")
        if core in spoken.WORDS:
            w = w.replace(core, str(spoken.WORDS[core]))
        elif core in MONTHS:
            w = w.replace(core, MONTHS[core])
        out.append(w)
    return " ".join(out)


def fact_ok(key: str, want: str, heard_norm: str) -> bool:
    from app import spoken
    heard_norm = score_text(heard_norm)
    if key == "bank":
        names = [want] + BANK_ALIASES.get(want, [])
        return any(re.search(rf"(?<![A-Za-z]){re.escape(x)}(?![A-Za-z])", heard_norm, re.I) for x in names) or \
            spoken.canonical_bank(want) in {spoken.canonical_bank(x) for x in re.findall(r"[A-Za-z]+(?: [A-Za-z]+)*", heard_norm)}
    if key in ("mode", "month"):
        return want.lower() in heard_norm.lower()
    if key == "time":                       # 5:10 = "5:10", "5.10", "5 बजकर 10", "पांच बजकर दस" -> digits
        h, _, m = want.partition(":")
        m = f"(?:{m}|{m.lstrip('0')})" if m.startswith("0") else m
        pat = (rf"(?<!\d){h}\s*(?:[:.]\s*{m}|बजकर\s*{m}|बज\s*कर\s*{m}|baj(?:kar)?\s*{m})" if m
               else rf"(?<!\d){h}\s*(?:बजे|baje|:00)")
        if h == "2" and m == "30":
            pat += r"|ढाई\s*बजे|2\.5"
        return bool(re.search(pat, heard_norm))
    if key in ("ticket", "csp_code", "serial", "txn_id", "utr", "rrn", "user_code"):
        return _flat(want) in _flat(heard_norm)
    return bool(re.search(rf"(?<![\d,]){re.escape(want)}(?![\d,])", heard_norm.replace(",", "")))  # amounts, dates, counts


def wer(ref: str, hyp: str) -> float:
    from app.misheard import _distance, tokens
    r, h = tokens(ref.lower()), tokens(hyp.lower())
    return _distance(r, h) / max(1, len(r))


def engines():
    from app import sarvam, stt
    def groq(audio, name):
        return stt.transcribe(audio, name, "hi-IN")
    def sarv(audio, name):
        wav, _ = stt.to_supported(audio, name) if not name.endswith(".wav") else (audio, name)
        return sarvam.transcribe_clip(wav, "hi-IN")
    return {"groq-whisper": groq, "sarvam": sarv}


def main():
    load_dotenv(ROOT / ".env", override=True)
    from app import spoken
    lines = json.loads((HERE / "lines.json").read_text())
    files = {int(p.stem): p for p in AUDIO.glob("*") if p.stem.isdigit()}
    missing = [l["n"] for l in lines if l["n"] not in files]
    if missing:
        print("missing recordings:", missing)
    res = {}
    for name, fn in engines().items():
        res[name] = []
        for l in lines:
            if l["n"] not in files:
                continue
            p = files[l["n"]]
            t0 = time.perf_counter()
            try:
                text, err = fn(p.read_bytes(), p.name), None
            except Exception as e:
                text, err = "", f"{type(e).__name__}: {e}"[:200]
            ms = (time.perf_counter() - t0) * 1000
            norm = spoken.normalize(text)
            facts = {k: fact_ok(k, v, norm) for k, v in l["facts"].items()}
            res[name].append({"n": l["n"], "text": text, "normalized": norm, "ms": round(ms), "error": err,
                              "wer": round(wer(spoken.normalize(l["text"]), norm), 3), "facts": facts})
            print(name, l["n"], f"{ms:.0f} ms", sum(facts.values()), "/", len(facts), err or "")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1))
    write_doc(res, lines)


def write_doc(res, lines):
    names = list(res)
    rows = ["# Console speech-to-text: Groq Whisper vs Sarvam", "",
            f"{len(next(iter(res.values())))} console mic lines read like a CSP (`evals/stt_console/lines.json`), "
            "both engines called exactly as the app does. Facts count only when captured exactly after the app's "
            "normalisation (`app/spoken.normalize`). Transcripts: `data/stt_console/results.json` (local).", "",
            "| | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    def per(name, f):
        return f(res[name])
    rows.append("| Word error rate (mean) | " + " | ".join(f"{statistics.mean(r['wer'] for r in res[n]):.0%}" for n in names) + " |")
    rows.append("| Latency, median | " + " | ".join(f"{statistics.median(r['ms'] for r in res[n]) / 1000:.2f} s" for n in names) + " |")
    rows.append("| Latency, worst | " + " | ".join(f"{max(r['ms'] for r in res[n]) / 1000:.2f} s" for n in names) + " |")
    rows.append("| Errors | " + " | ".join(str(sum(bool(r['error']) for r in res[n])) for n in names) + " |")
    groups = sorted(set(FACT_GROUPS.values()))
    for g in groups:
        cells = []
        for n in names:
            ok = [v for r in res[n] for k, v in r["facts"].items() if FACT_GROUPS.get(k) == g]
            cells.append(f"{sum(ok)}/{len(ok)}" if ok else "-")
        rows.append(f"| Exact: {g} | " + " | ".join(cells) + " |")
    rows.append("| **All facts exact** | " + " | ".join(
        f"**{sum(v for r in res[n] for v in r['facts'].values())}/{sum(len(r['facts']) for r in res[n])}**" for n in names) + " |")
    rows.append("| Lines with every fact right | " + " | ".join(
        f"{sum(all(r['facts'].values()) for r in res[n])}/{len(res[n])}" for n in names) + " |")
    rows += ["", "## Facts missed, per line", "", "| Line | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    for l in lines:
        cells = []
        for n in names:
            r = next((x for x in res[n] if x["n"] == l["n"]), None)
            cells.append("-" if not r else ", ".join(k for k, v in r["facts"].items() if not v) or "all ok")
        rows.append(f"| {l['n']} | " + " | ".join(cells) + " |")
    DOC.write_text("\n".join(rows) + "\n")
    print(DOC.read_text())


if __name__ == "__main__":
    main()
