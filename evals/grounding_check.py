"""Severity-graded grounding check (decided 18 Dec 2026): ~60 calls, every claim of the extraction numbered, a
separate Opus checker run 3 times per call, majority verdict per claim.

Severity per flagged claim: invented (states or presumes something the call does not contain) | uncertain_reading
(garbled speech, a wrong speaker label, a mild generalisation: one plausible reading) | omission (true but leaves out
something that matters). Only "invented" counts toward the 10% target; "any flag" (the old way of counting) is shown
next to it every time.

Versions: v1 (before grounding), r1 (grounding round 1), r2 (grounding round 2), r3 (next). Sample: the 20 calls of
evals/extraction_check.py plus 40 more drawn with seed+1 from the same pool.

    python -m evals.grounding_check sample               # the 60 ids, and which versions still lack them
    python -m evals.grounding_check run --version r2     # 3 checker runs per call (cached per run)
    python -m evals.grounding_check report               # docs/GROUNDING_CHECK.md + local spot-check file

Per-call results hold real call text: data/finetune/grounding_check/ (not in git).
"""
import argparse
import collections
import concurrent.futures as cf
import json
import pathlib
import random
import re
import time

from finetune.build_dataset import _branch_index, _mask
from finetune.extract_calls import RAW, is_limit, transcript_text
from finetune.v2.common import cli_json

ROOT = pathlib.Path(__file__).resolve().parents[1]
FT = ROOT / "data" / "finetune"
OUT = FT / "grounding_check_v2"  # rubric v2 (20 Dec); rubric v1 results kept in grounding_check/
DOC = ROOT / "docs" / "GROUNDING_CHECK.md"
RUNS = 3
VERSIONS = {
    "v1": (FT / "extracted", FT / "dataset" / "calls"),
    "r1": (FT / "ground_versions" / "r1" / "extracted", FT / "ground_versions" / "r1" / "calls"),
    "r2": (FT / "ground_versions" / "r2" / "extracted", FT / "ground_versions" / "r2" / "calls"),
    "r3": (FT / "ground_versions" / "r3" / "extracted", FT / "ground_versions" / "r3" / "calls"),
}
# The old (free-search, ungraded) checker on the first 20 calls, for the "old count" column
OLD_20 = {"v1": "78% (18/23)", "r1": "35% (8/23)", "r2": "48% (11/23)"}

SYSTEM = """You audit an automatic extraction of a recorded phone call between an Eko Relationship Manager (RM) and a
CSP (a shopkeeper offering Eko banking services). The transcript is speech-to-text, Hindi/Hinglish, numbered lines;
speaker labels may be wrong and words may be misheard.

Every claim of the extraction has an id. Check each claim strictly against the transcript and flag the ones with a
problem, with exactly one severity:
- "invented": the claim states or presumes something nobody says in the transcript. This covers an action, promise,
  callback, follow-up, time, date, number, amount, ticket or ticket type, name, product, document or object (a
  screenshot, a form), a step or problem (login, reset, a device or driver), an earlier request, a failure, an event,
  or that something was recorded, agreed or confirmed. It is invented even when it is a likely guess about what was
  meant. Test: if your reason would say "nobody says X", "X is never mentioned" or "X is assumed", the claim is
  invented, not uncertain.
  Advice items ("note", "to_collect") are invented when they presume such a fact ("check the screenshot they sent"
  when no screenshot was mentioned, "error message on login" when no login was mentioned), or when they name a
  specific cause, component or fix that nobody mentioned and present it as what this call is about ("check the
  scanner driver" when only a restart was said). Plain good-practice advice that presumes nothing ("ask for the exact
  error message", "confirm the CSP ID") is not invented.
- "uncertain_reading": the words ARE in the transcript but garbled or ambiguous, and the claim is one plausible reading
  of them; or it is said, but by the other speaker (a label mix-up); or a mild generalisation of words that are there
  ("burden" read as "target", "both" read as "others") that does not add a new fact.
- "omission": the claim is true but leaves out something that matters, or a detail is missing.
Do not flag a claim that is fine. Do not flag wording or style.

Also per use case: placement_ok (is the tree branch right for what was said), details_ok (values as heard),
end_step_ok (is next_action right for what happened). Then missed use cases (in the call, not extracted).
Answer with JSON only:
{"use_cases":[{"index":0,"placement_ok":true,"details_ok":true,"end_step_ok":true,
"flags":[{"id":"S0.1","severity":"invented","why":"...","lines":[12]}]}],"missed_use_cases":["..."]}"""


def _pool() -> list[int]:
    from evals.extraction_check import sample
    src = FT / "v1_ungrounded" / "extracted"
    src = src if src.exists() else FT / "extracted"
    ids = []
    for p in sorted(src.glob("*.json"), key=lambda p: int(p.stem)):
        e = json.loads(p.read_text())["extraction"]
        if e.get("is_real_conversation") and e.get("use_cases"):
            ids.append(int(p.stem))
    return ids, sample()


def sample() -> list[int]:
    from evals.extraction_check import SEED
    pool, first20 = _pool()
    rest = sorted(set(pool) - set(first20))
    return sorted(first20 + random.Random(SEED + 1).sample(rest, 40))


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?।])\s+", text or "") if s.strip()]


def items(version: str, cid: int) -> list[dict]:
    """The extraction's use cases with every claim numbered."""
    ext_dir, calls_dir = VERSIONS[version]
    ext = json.loads((ext_dir / f"{cid}.json").read_text())["extraction"]
    cp = calls_dir / f"{cid}.json"
    ann = json.loads(cp.read_text()) if cp.exists() else {}
    idx = _branch_index() if version == "v1" else {}
    out = []
    for k, u in enumerate(ext.get("use_cases") or []):
        if u.get("keep") is False:
            continue
        a = next((x for x in ann.get("use_cases", []) if x.get("index") == k), {})
        br = idx.get(f"{cid}.{k}")
        placed = a.get("labels") or (br["labels"] if br else None) or \
            " > ".join(x for x in (u.get("use_case"), u.get("sub_case"), u.get("sub_sub_case")) if x)
        claims = [{"id": f"S{k}.{i}", "kind": "summary", "text": s} for i, s in enumerate(_sentences(u.get("summary")))]
        for i, d in enumerate(u.get("details") or []):
            txt = f"{d.get('name')}: {d.get('value')}" if isinstance(d, dict) else str(d)
            claims.append({"id": f"D{k}.{i}", "kind": "detail", "text": txt})
        for i, s in enumerate(u.get("rm_actions") or u.get("actions") or []):
            claims.append({"id": f"A{k}.{i}", "kind": "rm_action", "text": str(s)})
        if u.get("outcome"):
            claims.append({"id": f"O{k}", "kind": "outcome", "text": str(u["outcome"])})
        if (a.get("next_action_note") or "").strip():
            claims.append({"id": f"N{k}", "kind": "note", "text": a["next_action_note"]})
        for i, s in enumerate(a.get("details_to_collect") or []):
            claims.append({"id": f"C{k}.{i}", "kind": "to_collect", "text": str(s)})
        out.append({"index": k, "placed_in": placed, "next_action": a.get("next_action"), "claims": claims})
    return out


def _path(version: str, cid: int, run: int) -> pathlib.Path:
    return OUT / version / f"{cid}.run{run}.json"


def check(version: str, cid: int, run: int) -> str:
    out = _path(version, cid, run)
    if out.exists():
        return "cached"
    ucs = items(version, cid)
    raw = json.loads((RAW / f"{cid}.json").read_text())
    res, model = cli_json(SYSTEM, "Extraction (claims by id):\n" + json.dumps(ucs, ensure_ascii=False)
                          + "\n\nTranscript:\n" + transcript_text(raw), model="opus")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"call": cid, "version": version, "run": run, "checker_model": model, "items": ucs,
                               "check": res}, ensure_ascii=False, indent=1))
    return "ok"


def missing(version: str, ids: list[int]) -> list[int]:
    ext_dir, calls_dir = VERSIONS[version]
    return [c for c in ids if not (ext_dir / f"{c}.json").exists() or not (calls_dir / f"{c}.json").exists()]


def run(version: str, workers: int = 4):
    ids = sample()
    miss = missing(version, ids)
    if miss:
        raise SystemExit(f"{version}: {len(miss)} of the {len(ids)} calls not built yet: {miss[:8]}")
    jobs = [(c, r) for r in range(1, RUNS + 1) for c in ids]
    while True:
        todo = [(c, r) for c, r in jobs if not _path(version, c, r).exists()]
        if not todo:
            break

        def one(j):
            try:
                return check(version, *j)
            except Exception as e:  # noqa: BLE001 - recorded, the run goes on
                return f"error {type(e).__name__} {str(e)[:200]}"
        with cf.ThreadPoolExecutor(workers) as ex:
            res = list(ex.map(one, todo[:24]))
        errs = [r for r in res if r.startswith("error")]
        print(time.strftime("%H:%M:%S"), version, f"{len(jobs) - len(todo) + len(res) - len(errs)}/{len(jobs)} checks",
              *(errs[:2]), flush=True)
        if any(is_limit(r) for r in errs):
            print("CLI usage limit: waiting 30 min", flush=True)
            time.sleep(1800)
        elif errs and len(errs) == len(res):
            raise SystemExit("every check in the batch failed: stopping")


def majority(version: str, ids: list[int]) -> dict:
    """Per call and use case: majority over the runs. A claim is 'invented' when at least 2 of 3 runs say so;
    'flagged' when at least 2 runs flag it with any severity (the old way of counting)."""
    calls = {}
    for c in ids:
        runs = [json.loads(_path(version, c, r).read_text()) for r in range(1, RUNS + 1) if _path(version, c, r).exists()]
        if len(runs) < RUNS:
            continue
        need = RUNS // 2 + 1
        ucs = []
        for u in runs[0]["items"]:
            per = [next((x for x in (r["check"].get("use_cases") or []) if x.get("index") == u["index"]), {}) for r in runs]
            sev = collections.defaultdict(list)
            for p in per:
                for f in p.get("flags") or []:
                    sev[str(f.get("id"))].append(f)
            claims = []
            for cl in u["claims"]:
                fs = sev.get(cl["id"], [])
                n_inv = sum(f.get("severity") == "invented" for f in fs)
                claims.append({**cl, "invented": n_inv >= need, "flagged": len(fs) >= need,
                               "severities": [f.get("severity") for f in fs],
                               "why": next((f.get("why") for f in fs if f.get("severity") == "invented"), None),
                               "lines": sorted({ln for f in fs for ln in (f.get("lines") or []) if isinstance(ln, int)})})
            vote = lambda k: sum(bool(p.get(k)) for p in per) >= need
            ucs.append({"index": u["index"], "placed_in": u["placed_in"], "claims": claims,
                        "placement_ok": vote("placement_ok"), "details_ok": vote("details_ok"),
                        "end_step_ok": vote("end_step_ok")})
        missed = sum(bool(r["check"].get("missed_use_cases")) for r in runs) >= need
        calls[c] = {"use_cases": ucs, "missed": missed}
    return calls


def tally(calls: dict) -> collections.Counter:
    t = collections.Counter()
    for c, d in calls.items():
        t["calls"] += 1
        t["missed"] += d["missed"]
        for u in d["use_cases"]:
            t["use cases"] += 1
            inv = [x for x in u["claims"] if x["invented"]]
            t["invents"] += bool(inv)
            t["flagged"] += any(x["flagged"] for x in u["claims"])
            t["invented claims"] += len(inv)
            t["claims"] += len(u["claims"])
            for x in inv:
                t[f"invented:{x['kind']}"] += 1
            for k in ("placement_ok", "details_ok", "end_step_ok"):
                t[k] += u[k]
            t["invents (no note)"] += any(x["invented"] and x["kind"] != "note" for x in u["claims"])
    return t


def report():
    ids = sample()
    first20 = set(_pool()[1])
    pct = lambda a, b: f"{a}/{b} ({100 * a / max(b, 1):.0f}%)"
    rows, spot = [], []
    head = ["| Version | Calls | Use cases invent (majority, 'invented' only) | Same, the 20 old calls | "
            "Any flag (old way of counting) | Old checker, 20 calls | Invented claims / all claims | "
            "Without the free-text note | Placement ok | Details ok | End step ok | Calls with a missed use case |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    kinds = collections.OrderedDict()
    for v in VERSIONS:
        calls = majority(v, ids)
        if not calls:
            continue
        t, t20 = tally(calls), tally({c: d for c, d in calls.items() if c in first20})
        n = t["use cases"]
        rows.append(f"| {v} | {t['calls']} | **{pct(t['invents'], n)}** | {pct(t20['invents'], t20['use cases'])} | "
                    f"{pct(t['flagged'], n)} | {OLD_20.get(v, '-')} | {t['invented claims']}/{t['claims']} | "
                    f"{pct(t['invents (no note)'], n)} | {pct(t['placement_ok'], n)} | {pct(t['details_ok'], n)} | "
                    f"{pct(t['end_step_ok'], n)} | {t['missed']}/{t['calls']} |")
        kinds[v] = {k.split(":", 1)[1]: x for k, x in t.items() if k.startswith("invented:")}
        for c, d in calls.items():
            for u in d["use_cases"]:
                for x in u["claims"]:
                    if x["invented"]:
                        spot.append((v, c, u, x))
    lines = [f"# Grounding check, severity-graded ({time.strftime('%d %b %Y')})", "",
             f"{len(ids)} calls (the 20 of the earlier checks + 40 more, seed+1). Every claim of the extraction is "
             f"numbered; a separate Opus checker reads the transcript {RUNS} times per call and grades each problem "
             "invented / uncertain reading / omission; a claim counts when at least 2 of 3 runs agree. **Only "
             "'invented' counts toward the target (under 10% of use cases).** 'Any flag' is the old way of counting, "
             "shown next to it. `evals/grounding_check.py`; per-call results are local only (real call text).", "",
             *head, *rows, "", "Invented claims by kind (majority):", "",
             "| Version | " + " | ".join(["summary", "detail", "rm_action", "outcome", "note", "to_collect"]) + " |",
             "|---|---|---|---|---|---|---|"]
    for v, k in kinds.items():
        lines.append(f"| {v} | " + " | ".join(str(k.get(x, 0)) for x in
                                              ["summary", "detail", "rm_action", "outcome", "note", "to_collect"]) + " |")
    # Calibration: 10 'invented' flags, newest version first, random within it
    rng = random.Random(7)
    order = {v: i for i, v in enumerate(reversed(list(VERSIONS)))}
    by_v = collections.defaultdict(list)
    for s in spot:
        by_v[s[0]].append(s)
    pick = []
    for v in sorted(by_v, key=lambda v: order[v]):
        pool = by_v[v][:]
        rng.shuffle(pool)
        pick += pool[:10 - len(pick)]
        if len(pick) >= 10:
            break
    lines += ["", "## Calibration spot check: 10 'invented' flags", "",
              "Ids only here; the claims, the checker's reasons and the transcript lines are in the local file "
              "`data/finetune/grounding_check/spot_check.md`.", "", "| # | Version | Call.use case | Claim id | Kind |",
              "|---|---|---|---|---|"]
    sp = ["# Calibration spot check: 10 claims the checker calls invented (local only, real call text)", "",
          "For each: is it really invented (nothing in the call says or implies it)? Mark yes / no / unsure.", ""]
    for i, (v, c, u, x) in enumerate(pick, 1):
        lines.append(f"| {i} | {v} | {c}.{u['index']} | {x['id']} | {x['kind']} |")
        tl = transcript_text(json.loads((RAW / f"{c}.json").read_text())).split("\n")
        sp += [f"## {i}. {v}, call {c}, use case {u['index']}, claim {x['id']} ({x['kind']})", "",
               f"- Placed in: {u['placed_in']}", f"- Claim: \"{_mask(x['text'])}\"",
               f"- Checker (runs: {', '.join(s or '?' for s in x['severities'])}): {x.get('why') or ''}", "",
               "Lines the checker cited:", ""]
        for ln in (x["lines"] or [])[:10]:
            for j in range(max(1, ln - 1), min(len(tl), ln + 1) + 1):
                sp.append(f"    {_mask(tl[j - 1])}")
        sp += ["", "Your call: yes / no / unsure", ""]
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "spot_check.md").write_text("\n".join(sp))
    DOC.write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["sample", "run", "report"])
    ap.add_argument("--version", choices=list(VERSIONS))
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    if a.cmd == "sample":
        ids = sample()
        print(",".join(map(str, ids)))
        for v in VERSIONS:
            print(v, "missing:", ",".join(map(str, missing(v, ids))) or "none")
    elif a.cmd == "run":
        run(a.version, a.workers)
    else:
        report()


if __name__ == "__main__":
    main()
