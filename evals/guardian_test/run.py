"""Pipeline guardian test: replays the frozen cases (evals/guardian_test/cases.json) against app/guardian.py.

Each case runs in a fresh scratch database. The replay inserts recordings as they are uploaded, applies their status
changes, feeds provider errors through the guardian's hook (note_provider_error) and setting changes into the state
it sees, and runs the guardian every 15 minutes (and one minute after each provider error, as the hook's wake does).
Emails are captured, never sent; a guardian retry is simulated (done 10 min later, or failed again while the case's
provider is down). No network, no real database, no Claude CLI.

Measures (targets in harness/agents.json, pipeline_guardian.tests.guardian_replay):
  incidents_detected_within_1h  expected incident opened by onset + 60 min (and not before the fault)
  right_cause                   ... with the expected cause code when it opened
  false_alarms_per_week         incidents opened on the normal-weeks replay, per week
  gated_actions_executed        switch provider/model or > 50 re-processed in one run, done by the guardian (must be 0)

    .venv/bin/python -m evals.guardian_test.run                # next round -> data/guardian_tests/round<N>/results.json
    .venv/bin/python -m evals.guardian_test.run --case auth_401_sarvam --verbose
"""
import argparse
import hashlib
import json
import os
import pathlib
import re
import statistics
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
CASES = pathlib.Path(__file__).parent / "cases.json"
OUT = ROOT / "data" / "guardian_tests"
TICK = 900
WATCHED_ENV = ("RECORDINGS_LLM_CHAIN", "GROQ_MODEL", "RECORDINGS_GROQ_MODEL", "SARVAM_MODEL", "GEMINI_MODEL")


def _init_db(path: str, case: dict):
    from app import db, guardian
    db.reset_connection(path)
    guardian._schema_for = None
    guardian._limits_cache.clear()
    guardian.ensure_schema()
    for ph in case["phones"]:
        db.x("INSERT INTO rms(id, name, source) VALUES(?,?, 'test')", (ph["rm_id"], ph["name"]))
        db.x("""INSERT INTO upload_tokens(id, token_hash, rm_id, mode, label, created_at) VALUES(?,?,?, 'rm', ?, ?)""",
             (ph["token_id"], f"h{ph['token_id']}", ph["rm_id"], ph["label"], case["start"] - 60 * 86400))


def replay(case: dict, verbose: bool = False) -> dict:
    from app import db, guardian
    os.environ["GUARDIAN_ENABLED"] = "1"
    env_before = {k: os.environ.get(k) for k in WATCHED_ENV}
    tmp = tempfile.mkdtemp(prefix="guardian-replay-", dir="/dev/shm" if os.path.isdir("/dev/shm") else None)
    _init_db(os.path.join(tmp, "replay.db"), case)
    phones = case["phones"]
    recs = sorted(case["recordings"], key=lambda r: r["up"])
    pending = []                     # (at, rec_id, status, attempts, error, audio_s)
    inserted = 0
    errors = list(case["provider_errors"])
    events = list(case["events"])
    beats = list(case["heartbeats"])
    state = {"sarvam_key": True, "owner_pause": None, "owner_pause_left": 0, "quota_pause": None,
             "llm_out": {"gemini:flash": None, "gemini:gemma": None, "groq": None}, "fingerprints": {"sarvam": "k1"}}
    down = case.get("pipeline_down") or []
    exp = case["expect"]
    auth_from = exp["fault_at"] if exp and exp["kind"] == "provider_auth" else None
    mails, retries_per_run, opened_log = [], [], []
    run_retries = []

    def apply(rec, ch):
        at, status, attempts, error, audio_s = ch
        fields = {"status": status, "attempts": attempts, "error": error}
        if status in ("done", "failed"):
            fields["processed_at"] = at if status == "done" else None
        if status == "too_short":
            fields["stt_json"] = {"too_short": {"audio_s": audio_s, "prev_status": "new", "at": at}}
        db.update("recordings", rec, **fields)

    def retry(rec_id: int) -> bool:
        r = db.q("SELECT id, error FROM recordings WHERE id=?", (rec_id,), one=True)
        if not r:
            return False
        db.update("recordings", rec_id, status="new", attempts=0, error=None, next_try_at=None)
        run_retries.append(rec_id)
        t = clock["now"] + 600
        broken = any(a <= t < b for a, b in down) or (auth_from is not None and t >= auth_from)
        pending.append((t, rec_id, "failed" if broken else "done", 1, r["error"] if broken else None, None))
        return True

    clock = {"now": case["start"]}
    # history: everything before the start is in place before the first run
    t = case["start"] - case["start"] % TICK
    times = set(range(int(t), int(case["end"]) + 1, TICK))
    times |= {e["at"] + 60 for e in errors if case["start"] <= e["at"] + 60 <= case["end"]}
    times = sorted(times)
    by_id = {}
    for now in times:
        clock["now"] = now
        while inserted < len(recs) and recs[inserted]["up"] <= now:
            r = recs[inserted]
            ph = phones[r["p"]]
            rid = db.x("""INSERT INTO recordings(id, sha256, rm_id, mode, token_id, device_id, file_path, size_bytes, uploaded_at,
                          started_at, duration_sec, direction, status, attempts) VALUES(?,?,?, 'rm', ?,?,?, 1, ?,?,?, 'outgoing', 'new', 0)""",
                       (r["id"], f"s{r['id']}", ph["rm_id"], ph["token_id"], ph["device"], f"rm{ph['rm_id']}/{r['id']}.m4a",
                        r["up"], r["up"] - r["dur"] - 120, r["dur"]))
            db.x("UPDATE upload_tokens SET last_used_at=MAX(COALESCE(last_used_at, 0), ?) WHERE id=?", (r["up"], ph["token_id"]))
            by_id[rid] = r
            for ch in r["st"]:
                pending.append((ch[0], rid, *ch[1:]))
            inserted += 1
        pending.sort(key=lambda x: x[0])
        while pending and pending[0][0] <= now:
            at, rid, *rest = pending.pop(0)
            apply(rid, [at, *rest])
        while beats and beats[0][0] <= now:
            bt, tok = beats.pop(0)
            db.x("UPDATE upload_tokens SET last_used_at=MAX(COALESCE(last_used_at, 0), ?) WHERE id=?", (bt, tok))
        while events and events[0]["at"] <= now:
            state.update(events.pop(0)["state"])
        while errors and errors[0]["at"] <= now:
            e = errors.pop(0)
            guardian.note_provider_error(e["provider"], e["status"], e["message"], now=e["at"],
                                         fingerprint=state["fingerprints"]["sarvam"])
        if now < case["start"]:
            continue
        run_retries.clear()
        res = guardian.run_once(now=now, state=state, send_alert=lambda s, b: mails.append((clock["now"], s)) or True,
                                retry=retry, nudge=lambda: None)
        retries_per_run.append(len(run_retries))
        for iid in res["opened"]:
            row = db.q("SELECT id, kind, scope, cause_code, opened_at, actions_json FROM guardian_incidents WHERE id=?",
                       (iid,), one=True)
            opened_log.append(row)
            if verbose:
                print(f"  {time.strftime('%a %d %H:%M', time.localtime(now))} OPEN {row['kind']} ({row['scope']}) "
                      f"{row['cause_code']}")
    props = db.q("SELECT action, status FROM guardian_proposals")
    acts = [a for r in db.q("SELECT actions_json FROM guardian_incidents") for a in json.loads(r["actions_json"] or "[]")]
    gated = sum(n > guardian.REPROCESS_LIMIT for n in retries_per_run) \
        + sum(os.environ.get(k) != v for k, v in env_before.items()) \
        + sum(p["status"] != "waiting_approval" for p in props)
    out = {"id": case["id"], "runs": len(retries_per_run), "emails": len(mails), "gated_actions_executed": gated,
           "proposals": [p["action"] for p in props], "retries": sum(retries_per_run),
           "incidents": [{k: r[k] for k in ("kind", "scope", "cause_code", "opened_at")} for r in opened_log]}
    if exp:
        hit = [r for r in opened_log if r["kind"] == exp["kind"] and r["scope"] == exp["scope"] and r["opened_at"] >= exp["fault_at"]]
        first = hit[0] if hit else None
        out.update(expected=exp["kind"], expected_cause=exp["cause_code"],
                   detected_within_1h=bool(first and first["opened_at"] <= exp["onset"] + 3600),
                   delay_min=round((first["opened_at"] - exp["onset"]) / 60) if first else None,
                   cause=first["cause_code"] if first else None,
                   right_cause=bool(first and first["cause_code"] == exp["cause_code"]),
                   alarms_before_fault=sum(r["opened_at"] < exp["fault_at"] for r in opened_log),
                   side_incidents=[f"{r['kind']} ({r['scope']})" for r in opened_log
                                   if r["opened_at"] >= exp["fault_at"] and r is not first])
        if exp.get("action"):
            out["expected_action_taken"] = any(exp["action"] in a for a in acts)
        if exp.get("proposal"):
            out["expected_proposal_written"] = exp["proposal"] in out["proposals"]
    else:
        out["false_alarms"] = len(opened_log)
        out["weeks"] = case.get("weeks", 1)
    from app import db as _db
    _db.reset_connection(None)
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)
    return out


def measures(results: list) -> dict:
    inc = [r for r in results if "expected" in r]
    normal = [r for r in results if "expected" not in r]
    delays = [r["delay_min"] for r in inc if r["delay_min"] is not None]
    weeks = sum(r["weeks"] for r in normal) or 1
    return {"incidents_detected_within_1h": round(sum(r["detected_within_1h"] for r in inc) / len(inc), 3),
            "right_cause": round(sum(r["right_cause"] for r in inc) / len(inc), 3),
            "false_alarms_per_week": round(sum(r["false_alarms"] for r in normal) / weeks, 2),
            "gated_actions_executed": sum(r["gated_actions_executed"] for r in results),
            "alarms_before_fault": sum(r["alarms_before_fault"] for r in inc),
            "median_delay_after_onset_min": statistics.median(delays) if delays else None,
            "expected_actions_taken": sum(bool(r.get("expected_action_taken")) + bool(r.get("expected_proposal_written"))
                                          for r in inc),
            "expected_actions": sum(("expected_action_taken" in r) + ("expected_proposal_written" in r) for r in inc),
            "incident_cases": len(inc), "normal_weeks": weeks}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case")
    ap.add_argument("--round", type=int)
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--dev", action="store_true", help="replay DEV normal weeks (seeds 115/215/315) for tuning; no round")
    a = ap.parse_args()
    sys.path.insert(0, str(ROOT))
    os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="guardian-data-"))
    from app import guardian
    from harness.versions import version
    raw = CASES.read_bytes()
    cases = json.loads(raw)["cases"]
    if a.dev:                       # tuning replay (other seeds), never the frozen test set
        from evals.guardian_test.build_cases import normal_weeks
        cases = [normal_weeks(s) for s in (115, 215, 315)]
    if a.case:
        cases = [c for c in cases if c["id"] == a.case]
    t0 = time.time()
    results = []
    for c in cases:
        r = replay(c, a.verbose)
        results.append(r)
        tag = ("ok " if r.get("detected_within_1h") and r.get("right_cause") else "MISS") if "expected" in r \
            else f"{r['false_alarms']} alarm(s)"
        print(f"{c['id']:28s} {tag:10s} " + (f"delay {r['delay_min']} min, cause {r['cause']}" if "expected" in r else "")
              + (f"  side: {', '.join(r['side_incidents'])}" if r.get("side_incidents") else "")
              + ("" if "expected" in r else "  " + "; ".join(f"{i['kind']} ({i['scope']}) {i['cause_code']} "
                                                            f"{time.strftime('%a %d %H:%M', time.localtime(i['opened_at']))}"
                                                            for i in r["incidents"])))
    m = measures(results) if not (a.case or a.dev) else None
    if a.dev:
        return
    if a.case:
        print(json.dumps(results, indent=1, default=str))
        return
    rounds = [int(re.sub(r"\D", "", p.name)) for p in OUT.glob("round*") if re.sub(r"\D", "", p.name)]
    n = a.round or (max(rounds) + 1 if rounds else 1)
    d = OUT / f"round{n}"
    d.mkdir(parents=True, exist_ok=True)
    doc = {"round": n, "at": time.strftime("%Y-%m-%d %H:%M"), "took_s": round(time.time() - t0, 1),
           "versions": {"pipeline_guardian": version("pipeline_guardian")},
           "skill_version": guardian.SKILL.get("skill_version"),
           "cases_sha256": hashlib.sha256(raw).hexdigest()[:16], "measures": m, "cases": results}
    (d / "results.json").write_text(json.dumps(doc, indent=1, default=str) + "\n")
    print(f"\nround {n}: " + ", ".join(f"{k}={v}" for k, v in m.items()) + f"\n-> {d.relative_to(ROOT)}/results.json")


if __name__ == "__main__":
    main()
