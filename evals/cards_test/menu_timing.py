"""Side-by-side turn timing: the same openings, the same brain, only the use-case menu differs.

Variants run interleaved (A B A B ...) in one process so CLI load hits both alike. Turn 1 only (no simulated
CSP), on the main recognition set's real openings. Writes data/cards_tests/menu_timing.json.

    python -m evals.cards_test.menu_timing --n 16
"""
import argparse
import json
import pathlib
import shutil
import statistics
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "cards_tests" / "menu_timing.json"


def r8_menu() -> str:
    """The menu as in r8: id | title | e.g. the card's own CSP words, no recognition overlay, no split rules."""
    from app import cards
    rows = []
    for cid, c in sorted(cards.load().items(), key=lambda x: (x[1].get("use_case") or "", x[0])):
        if c.get("not_for_agent"):
            continue
        says = " / ".join((c.get("csp_says") or [])[:2])
        rows.append(f"- {cid}: {c.get('title') or c.get('label')}" + (f" | e.g. \"{says}\"" if says else ""))
    return "USE CASES (id: title | what CSPs typically say):\n" + "\n".join(rows) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=16)
    ap.add_argument("--brain", default="claude-code")
    ap.add_argument("--variants", default="now,r8")
    a = ap.parse_args()
    import os
    dbp = ROOT / "data" / "cards_tests" / "scratch_timing.db"
    shutil.copy(ROOT / "data" / "eko_agent.db", dbp)
    os.environ.update(EKO_DB_PATH=str(dbp), CALL_NOTES_LLM="0", TTS_WARM="0")
    from dotenv import load_dotenv
    load_dotenv()
    from app import llm_engine
    from . import inbound_ident as ii
    now_menu = llm_engine._cards_menu
    menus = {"now": now_menu, "r8": r8_menu}
    cases = [c for c in json.loads(ii._cases_file("main").read_text())["cases"] if c["source"] == "real"][:a.n]
    rows = []
    for i, c in enumerate(cases):
        for v in (a.variants.split(",") if i % 2 == 0 else a.variants.split(",")[::-1]):
            llm_engine._cards_menu = menus[v]
            menu_chars = len(menus[v]())
            from app import agent, db
            csp = db.q("SELECT id FROM csps WHERE csp_code='TST01004'", one=True)
            r = agent.start_call("inbound", purpose="support", lang="hi", csp_id=csp["id"], brain=a.brain)
            cid = r["call_id"]
            import threading
            for t in [t for t in threading.enumerate() if t.name == f"prewarm-{cid}"]:
                t.join(timeout=30)
            t0 = time.perf_counter()
            res = agent.handle_turn(cid, c["opening"])
            ms = round((time.perf_counter() - t0) * 1000)
            got = db.q("SELECT card_id FROM calls WHERE id=?", (cid,), one=True)["card_id"]
            agent.hangup(cid)
            rows.append({"case": c["id"], "variant": v, "ms": ms, "menu_chars": menu_chars, "card": got,
                         "want": c["card"], "reply_chars": len(res.get("reply") or "")})
            print(f"{c['id']} {v:4s} {ms:5d} ms  menu {menu_chars}  {got} (want {c['card']})", flush=True)
            OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    for v in a.variants.split(","):
        ms = [r["ms"] for r in rows if r["variant"] == v]
        print(f"{v}: median {statistics.median(ms)} ms, mean {statistics.mean(ms):.0f}, n {len(ms)}")


if __name__ == "__main__":
    main()
