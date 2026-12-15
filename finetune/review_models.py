"""Review-model comparison: the same review prompt on one model at a time, over compare_review's 30 calls, with
reliability recorded per request (errors such as "high demand", retries, quota hits), time and tokens.

    .venv/bin/python -m finetune.review_models gemini:gemini-3.8-flash flash38
    .venv/bin/python -m finetune.review_models sarvam:sarvam-105b sarvam105b
    .venv/bin/python -m finetune.review_models gemini:gemma-4-31b-it gemma4
    .venv/bin/python -m finetune.compare_review --variant <name>        # then the Opus judge, as before

Writes data/finetune/review_compare/<name>/<id>.json (what the judge reads) and <name>/_meta.json (per call: attempts,
each error, seconds, tokens in/out). A call is given up after 5 attempts; 5xx / "high demand" waits 20, 40, 80, 160 s,
a per-minute 429 waits what the API asks; a daily-quota 429 stops the run (the rest stay unrun, not failed).
"""
import json
import sys
import time

from dotenv import load_dotenv

load_dotenv()
from app import llm_chain, recordings  # noqa: E402

from .compare_review import DIR, RAW, sample  # noqa: E402

BACKOFF = [20, 40, 80, 160]


def one(model: str, rec_id: int) -> tuple[dict | None, dict]:
    segs = json.loads((RAW / f"{rec_id}.json").read_text())["transcript"]
    system = recordings._review_prompt() + recordings.report.SUMMARY_RULES
    user = recordings._review_input(segs, None, llm_chain.MAX_TRANSCRIPT_CHARS)
    provider, mid = model.split(":", 1)
    call = llm_chain.sarvam_call if provider == "sarvam" else llm_chain.gemini_call
    if mid.startswith("gemma"):
        # Gemma 4 on the Gemini API: function calling gets 503/403, plain requests work -> schema in the prompt
        llm_chain._TOOLS_UNSUPPORTED.add(mid)
    meta = {"id": rec_id, "attempts": [], "ok": False}
    t_all = time.time()
    for i in range(len(BACKOFF) + 1):
        t0 = time.time()
        try:
            res, usage = call(mid, system, user, recordings.COMBINED_TOOL, 16000)
        except llm_chain._ModelLimit as e:
            meta["attempts"].append({"s": round(time.time() - t0, 1), "error": f"429 {'daily' if e.daily else 'minute'}"})
            if e.daily:
                meta["quota_stop"] = True
                break
            time.sleep(max(e.wait, 5))
            continue
        except Exception as e:                       # noqa: BLE001 - recorded per attempt
            meta["attempts"].append({"s": round(time.time() - t0, 1), "error": f"{type(e).__name__}: {str(e)[:160]}"})
            if "(403)" in str(e) or "(400)" in str(e):
                break                                    # a client error does not get better with retries
            if i < len(BACKOFF):
                time.sleep(BACKOFF[i])
            continue
        meta["attempts"].append({"s": round(time.time() - t0, 1), "error": None})
        meta.update(ok=True, tokens_in=usage.get("in"), tokens_out=usage.get("out"))
        res.pop("detailed_summary", None)
        try:
            rv = recordings.clean_review(res, segs)
        except Exception as e:                       # noqa: BLE001 - a malformed answer counts as a failure
            meta.update(ok=False, bad_output=f"{type(e).__name__}: {str(e)[:160]}")
            break
        meta["s_total"] = round(time.time() - t_all, 1)
        return ({"summary": rv.get("summary"), "is_csp_call": bool(rv.get("is_csp_call")), "intent": None,
                 "use_cases": [" > ".join(u["path"]) + (" (proposed)" if u["proposed"] else "")
                               for u in rv["use_cases"]],
                 "quality_note": rv.get("quality_note"), "rm_handling": rv.get("rm_handling"), "model": model}, meta)
    meta["s_total"] = round(time.time() - t_all, 1)
    return None, meta


def main(model: str, name: str):
    out = DIR / name
    out.mkdir(parents=True, exist_ok=True)
    mpath = out / "_meta.json"
    metas = {m["id"]: m for m in (json.loads(mpath.read_text()) if mpath.exists() else [])}
    for rec_id in sample():
        if (out / f"{rec_id}.json").exists():
            continue
        rv, meta = one(model, rec_id)
        metas[rec_id] = meta
        mpath.write_text(json.dumps(list(metas.values()), indent=1))
        if rv:
            (out / f"{rec_id}.json").write_text(json.dumps(rv, ensure_ascii=False, indent=1))
        errs = [a["error"] for a in meta["attempts"] if a["error"]]
        print(rec_id, "ok" if rv else "FAILED", f"attempts={len(meta['attempts'])}", errs[:2], flush=True)
        if meta.get("quota_stop"):
            print("daily quota reached: stopping", flush=True)
            break


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
