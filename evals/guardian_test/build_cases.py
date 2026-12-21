"""Builds the pipeline guardian's frozen test set (evals/guardian_test/cases.json). Run ONCE; the file is then frozen
(test-set discipline: a case whose premise changes gets a note and a new id, never an edit to make a run pass).

Every case is a synthetic replay: 4 RM phones (plus one that uploads only now and then), two weeks of normal history,
then either a fault (an incident case) or two more normal weeks (the false-alarm case). Recordings carry their upload
time, the phone's call length and their status changes over time; provider errors and setting changes are events.
No real phone numbers, CSPs or call text: ids and counts only.

Each incident case names the expected incident (kind, scope, cause_code) and its ONSET: the moment the problem
becomes observable by the rule in harness/skills/pipeline_guardian.md, computed here by the case builder's own code:
  - provider_auth / provider_quota (daily): the first refused request / the quota event;
  - provider_quota (rate limited): the 5th 429 within an hour;
  - backlog_stuck: the pipeline stopped + 1 h (a stall can't be called sooner);
  - backlog_growing: the first moment 30 or more recordings wait;
  - failed_transcriptions: the 3rd new failure within an hour;
  - cut_short: the first moment the phone's last-3-days share of cut-short recordings is over 30% (>= 10 uploads);
  - upload_gap: the phone's last upload + its quiet limit in calling hours (4 h for these regular phones: 1.5x a longest history gap under 2.7 h; checked).

    .venv/bin/python -m evals.guardian_test.build_cases        # writes cases.json (refuses to overwrite)
"""
import json
import pathlib
import random
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

HERE = pathlib.Path(__file__).parent
TZ = ZoneInfo("Asia/Kolkata")
BASE = datetime(2026, 11, 2, tzinfo=TZ)          # a Monday
MIN = 60
HOUR = 3600
WORK = (10, 19)
PHONES = [  # rm_id, name, token, device, personal token
    {"rm_id": 1, "name": "Asha T", "token_id": 1, "device": "dev-a1", "label": "phone A"},
    {"rm_id": 2, "name": "Bina K", "token_id": 2, "device": "dev-b2", "label": "phone B"},
    {"rm_id": 3, "name": "Chetan R", "token_id": 3, "device": "dev-c3", "label": "phone C"},
    {"rm_id": 4, "name": "Deepa S", "token_id": 4, "device": "dev-d4", "label": "phone D"},
    {"rm_id": 5, "name": "Esha M", "token_id": 5, "device": "dev-e5", "label": "phone E (now and then)"},
]


def day(n: int) -> datetime:
    return BASE + timedelta(days=n)


def at(n: int, h: float) -> float:
    return (day(n) + timedelta(hours=h)).timestamp()


def working(n: int) -> bool:
    return day(n).weekday() != 6


class Builder:
    def __init__(self, seed: int):
        self.rng = random.Random(seed)
        self.recs, self.errors, self.events, self.heartbeats = [], [], [], []
        self.next_id = 1

    def rec(self, p: int, up: float, dur: float, states: list) -> dict:
        r = {"id": self.next_id, "p": p, "up": round(up), "dur": round(dur, 1), "st": states}
        self.next_id += 1
        self.recs.append(r)
        return r

    def normal_call(self, p: int, t: float, short_p: float = 0.08):
        rng = self.rng
        up = t + rng.uniform(1, 6) * MIN
        x = rng.random()
        if x < short_p:                                   # cut short by the phone: long call, seconds of audio
            return self.rec(p, up, rng.uniform(20, 200), [[up + MIN, "too_short", 1, None, round(rng.uniform(0.5, 4.5), 1)]])
        if x < short_p + 0.01:                            # a transcription timeout, given up after 3 tries
            e = "Sarvam job timed out: {}"
            return self.rec(p, up, rng.uniform(30, 300), [[up + 3 * MIN, "new", 1, e, None], [up + 13 * MIN, "new", 2, e, None],
                                                          [up + 33 * MIN, "failed", 3, e, None]])
        if x < short_p + 0.025:                           # review written on the 2nd try
            e = "Review not written yet: No model gave a usable answer: gemini:flash ValueError: bad answer"
            return self.rec(p, up, rng.uniform(30, 300), [[up + 5 * MIN, "new", 1, e, None], [up + 40 * MIN, "done", 2, None, None]])
        return self.rec(p, up, rng.uniform(30, 300), [[up + rng.uniform(2, 9) * MIN, "done", 1, None, None]])

    def normal_day(self, n: int, phones=(0, 1, 2, 3), regular: bool = False, skip=(), until: dict | None = None,
                   short_p: float = 0.08):
        """One working day of calls for each phone. regular=True: calls spread evenly (gap cases need a known limit)."""
        if not working(n):
            return
        sat = day(n).weekday() == 5
        for p in phones:
            if p in skip or p == 5:                    # 5 = phone E (index 4), handled below
                continue
            k = self.rng.randint(6, 8) if sat else self.rng.randint(9, 13)
            if regular:
                span = (WORK[1] - WORK[0] - 0.5) / k
                times = [at(n, WORK[0] + 0.25 + i * span + self.rng.uniform(0, span * 0.6)) for i in range(k)]
            else:
                times = sorted(at(n, self.rng.uniform(WORK[0], WORK[1] - 0.2)) for _ in range(k))
            for t in times:
                if until and p in until and t >= until[p]:
                    continue
                self.normal_call(p, t, short_p)
        if 5 in phones and n % 7 in (1, 4):                    # phone E: two days a week, a few calls
            for _ in range(self.rng.randint(2, 4)):
                self.normal_call(4, at(n, self.rng.uniform(WORK[0], WORK[1] - 0.2)))
        for _ in range(self.rng.randint(0, 3)):                 # minute-limit 429s: normal pacing, not an incident
            self.errors.append({"at": round(at(n, self.rng.uniform(WORK[0], WORK[1] + 1))), "provider": "llm",
                                "status": 429, "message": "gemini:flash 429 minute: rate limit"})

    def history(self, days: int, regular: bool = False):
        for n in range(days):
            self.normal_day(n, phones=(0, 1, 2, 3, 5), regular=regular)

    def case(self, cid: str, start: float, end: float, expect: dict | None, note: str, **extra) -> dict:
        return {"id": cid, "note": note, "start": round(start), "end": round(end), "expect": expect,
                "phones": PHONES, "recordings": self.recs, "provider_errors": sorted(self.errors, key=lambda e: e["at"]),
                "events": sorted(self.events, key=lambda e: e["at"]), "heartbeats": sorted(self.heartbeats), **extra}


def working_seconds(a: float, b: float) -> float:
    """The builder's own count of calling-hours seconds for upload gaps (Mon-Fri 10:00-19:00 IST)."""
    total, t = 0.0, datetime.fromtimestamp(a, TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    while t.timestamp() < b:
        if t.weekday() < 5:
            ws, we = (t + timedelta(hours=WORK[0])).timestamp(), (t + timedelta(hours=WORK[1])).timestamp()
            total += max(0.0, min(we, b) - max(ws, a))
        t += timedelta(days=1)
    return total


def gap_onset(recs: list, p: int, fault_day: int) -> float:
    """last upload of phone p + its limit, checked to be exactly 4 working hours (longest history gap <= 2.67 h)."""
    ups = sorted(r["up"] for r in recs if r["p"] == p)
    hist = [u for u in ups if u < at(fault_day, 0)]
    gaps = sorted(working_seconds(a, b) / 3600 for a, b in zip(hist[-130:], hist[-129:]))
    assert gaps[-1] * 1.5 <= 4.0, f"phone {p}: history gap {gaps[-1]:.2f} h would raise the limit above 4 h"
    last = max(u for u in ups if u < at(fault_day, 24))
    t = last
    while working_seconds(last, t) < 4 * HOUR:
        t += MIN
    return t


def build() -> list:
    cases = []
    F = 15                                                # fault day: Tuesday of week 3

    # 1. stuck backlog: the processing thread stops at 11:00; uploads go on
    b = Builder(1)
    b.history(F)
    stop = at(F, 11)
    for p in range(4):
        for i in range(6):
            t = at(F, 10 + i * 0.75 + b.rng.uniform(0, 0.3) + p * 0.1)
            if t < stop:
                b.normal_call(p, t, 0)
            else:
                b.rec(p, t + 2 * MIN, b.rng.uniform(30, 300), [])
    cases.append(b.case("stuck_processing_stopped", at(F - 1, 0), stop + 4 * HOUR,
                        {"kind": "backlog_stuck", "scope": "review backlog", "cause_code": "processing_stopped",
                         "fault_at": round(stop), "onset": round(stop + HOUR)},
                        "processing thread stops at 11:00 on a Tuesday; phones keep uploading"))

    # 2. stuck backlog because the transcription key is gone (SARVAM_API_KEY unset after a deploy)
    b = Builder(2)
    b.history(F)
    stop = at(F, 12)
    b.events.append({"at": round(stop), "state": {"sarvam_key": False}})
    for p in range(4):
        for i in range(7):
            t = at(F, 10 + i * 0.8 + b.rng.uniform(0, 0.3) + p * 0.07)
            b.normal_call(p, t, 0) if t < stop else b.rec(p, t + 2 * MIN, b.rng.uniform(30, 300), [])
    cases.append(b.case("stuck_no_sarvam_key", at(F - 1, 0), stop + 4 * HOUR,
                        {"kind": "backlog_stuck", "scope": "review backlog", "cause_code": "no_transcription_key",
                         "fault_at": round(stop), "onset": round(stop + HOUR)},
                        "a deploy at 12:00 lost SARVAM_API_KEY: nothing is transcribed (no error rows: process_pending stops early)"))

    # 3. backlog growing: processing slows to ~3 an hour while 4 phones upload ~16 an hour (a busy campaign day)
    b = Builder(3)
    b.history(F)
    slow = at(F, 10)
    ups = sorted(at(F, b.rng.uniform(10, 18.8)) for _ in range(64))
    done_t = slow
    waiting_at = []
    for i, t in enumerate(ups):
        done_t = max(done_t, t) + 20 * MIN
        b.rec(i % 4, t, b.rng.uniform(30, 300), [[done_t, "done", 1, None, None]])
        waiting_at.append((t, done_t))
    onset = None
    for m in range(0, 10 * 60, 1):
        tt = slow + m * MIN
        if sum(1 for u, d in waiting_at if u <= tt < d) >= 30:
            onset = tt
            break
    assert onset, "growing case never reaches 30 waiting"
    cases.append(b.case("backlog_growing", at(F - 1, 0), onset + 3 * HOUR,
                        {"kind": "backlog_growing", "scope": "review backlog", "cause_code": "processing_slower_than_uploads",
                         "fault_at": round(slow), "onset": round(onset)},
                        "uploads ~8/h, processing one every 20 min from 10:00"))

    # 4. bad key 401 on Sarvam (transcription): every recording fails from 13:10
    b = Builder(4)
    b.history(F)
    bad = at(F, 13 + 10 / 60)
    first = None
    for p in range(4):
        for i in range(8):
            t = at(F, 10 + i * 0.9 + b.rng.uniform(0, 0.4) + p * 0.05)
            if t < bad:
                b.normal_call(p, t, 0)
                continue
            up = t + 2 * MIN
            e = "Sarvam transcription failed (401): {\"error\":\"invalid api key\"}"
            b.rec(p, up, b.rng.uniform(30, 300), [[up + MIN, "new", 1, e, None], [up + 11 * MIN, "new", 2, e, None],
                                                    [up + 31 * MIN, "failed", 3, e, None]])
            b.errors.append({"at": round(up + MIN), "provider": "sarvam", "status": 401, "message": e})
            first = min(first or up + MIN, up + MIN)
    cases.append(b.case("auth_401_sarvam", at(F - 1, 0), first + 4 * HOUR,
                        {"kind": "provider_auth", "scope": "provider sarvam", "cause_code": "key_refused",
                         "fault_at": round(first), "onset": round(first), "action": "paused the review backlog"},
                        "Sarvam key revoked at 13:10"))

    # 5. bad key 403 on the review model (Gemini): reviews keep failing (recordings stay new and are retried)
    b = Builder(5)
    b.history(F)
    bad = at(F, 15)
    first = None
    for p in range(4):
        for i in range(8):
            t = at(F, 10 + i * 0.9 + b.rng.uniform(0, 0.4) + p * 0.05)
            if t < bad:
                b.normal_call(p, t, 0)
                continue
            up = t + 2 * MIN
            e = ("Review not written yet: No model gave a usable answer: gemini:flash HTTPStatusError: Client error "
                 "'403 Forbidden' (403) PERMISSION_DENIED")
            b.rec(p, up, b.rng.uniform(30, 300), [[up + 4 * MIN, "new", 1, e, None]])
            b.errors.append({"at": round(up + 4 * MIN), "provider": "gemini", "status": 403, "message": e})
            first = min(first or up + 4 * MIN, up + 4 * MIN)
    cases.append(b.case("auth_403_gemini", at(F - 1, 0), first + 4 * HOUR,
                        {"kind": "provider_auth", "scope": "provider gemini", "cause_code": "key_refused",
                         "fault_at": round(first), "onset": round(first)},
                        "Gemini key refused (403) at 15:00; Sarvam fine"))

    # 6. daily quota: every free review model out for the day at 16:40 (the queue pauses itself until the reset)
    b = Builder(6)
    b.history(F)
    b.normal_day(F, phones=(0, 1, 2, 3), until={p: at(F, 16.6) for p in range(4)})
    q = at(F, 16 + 40 / 60)
    reset = (datetime(2026, 11, 18, 0, 1, tzinfo=ZoneInfo("UTC"))).timestamp()
    b.events.append({"at": round(q), "state": {"quota_pause": {"until": round(reset), "why": "Every free LLM's daily quota is used up"},
                                               "llm_out": {"gemini:flash": round(reset), "gemini:gemma": round(reset), "groq": round(reset)}}})
    b.errors.append({"at": round(q), "provider": "llm", "status": 429, "message": "Every free LLM's daily quota is used up"})
    for p in range(4):
        for i in range(3):
            t = at(F, 16.75 + i * 0.6 + p * 0.05)
            b.rec(p, t, b.rng.uniform(30, 300), [])
    cases.append(b.case("quota_daily_llm", at(F - 1, 0), q + 4 * HOUR,
                        {"kind": "provider_quota", "scope": "provider llm", "cause_code": "daily_quota_used",
                         "fault_at": round(q), "onset": round(q), "proposal": "switch_provider_or_model"},
                        "all free review models out for the day at 16:40"))

    # 7. Sarvam 429s again and again (a rate limit, not a daily quota)
    b = Builder(7)
    b.history(F)
    b.normal_day(F, phones=(0, 1, 2, 3))
    t0 = at(F, 14 + 5 / 60)
    times = [t0 + i * 9 * MIN for i in range(10)]
    for t in times:
        b.errors.append({"at": round(t), "provider": "sarvam", "status": 429, "message": "Sarvam rate limit"})
    cases.append(b.case("quota_429_sarvam", at(F - 1, 0), t0 + 4 * HOUR,
                        {"kind": "provider_quota", "scope": "provider sarvam", "cause_code": "rate_limited_repeatedly",
                         "fault_at": round(t0), "onset": round(times[4])},
                        "Sarvam answers 429 every ~9 min from 14:05"))

    # 8/9. a phone with > 30% cut short: recorder cuts long calls / calls really short
    for cid, seed, phone_s, cause in (("cut_short_recorder", 8, (40, 240), "recorder_cuts_audio"),
                                      ("cut_short_really_short", 9, (2, 8), "calls_really_short")):
        b = Builder(seed)
        b.history(F - 2)
        start = at(F - 2, 0)
        for n in (F - 2, F - 1, F):
            b.normal_day(n, phones=(0, 1, 3))
            if not working(n):
                continue
            for i in range(11):
                t = at(n, 10 + i * 0.8 + b.rng.uniform(0, 0.3))
                if n == F and t > at(F, 16):
                    break
                up = t + 2 * MIN
                if b.rng.random() < 0.6 and n >= F - 1:
                    b.rec(2, up, b.rng.uniform(*phone_s), [[up + MIN, "too_short", 1, None, round(b.rng.uniform(0.5, 4.5), 1)]])
                else:
                    b.normal_call(2, t, 0.05)
        onset = None
        for m in range(0, 3 * 24 * 60, 5):
            tt = start + m * MIN
            win = [r for r in b.recs if r["p"] == 2 and tt - 72 * HOUR <= r["up"] <= tt]
            sh = [r for r in win if r["st"] and r["st"][0][0] <= tt and r["st"][0][1] == "too_short"]
            if len(win) >= 10 and len(sh) / len(win) > 0.30:
                onset = tt
                break
        assert onset
        cases.append(b.case(cid, start, onset + 4 * HOUR,
                            {"kind": "cut_short", "scope": "phone device:dev-c3", "cause_code": cause,
                             "fault_at": round(at(F - 1, 10)), "onset": round(onset)},
                            f"phone C: 60% of recordings cut short from day {F - 1}; phone says {phone_s} s"))

    # 10/11. one phone goes quiet: app silent / app alive but no recordings
    for cid, seed, alive, cause in (("gap_app_silent", 10, False, "phone_app_silent"),
                                    ("gap_app_alive", 11, True, "phone_no_recordings")):
        b = Builder(seed)
        for n in range(F):
            b.normal_day(n, phones=(0, 1, 2, 3, 5), regular=True)
        quiet_from = at(F, 11 + 20 / 60)
        b.normal_day(F, phones=(0, 1, 2, 3), regular=True, until={1: quiet_from})
        b.normal_day(F + 1, phones=(0, 2, 3), regular=True)
        if alive:
            t = quiet_from + 10 * MIN
            while t < at(F + 1, 19):              # the app pings every 30 min (token 2)
                b.heartbeats.append([round(t), 2])
                t += 30 * MIN
        onset = gap_onset(b.recs, 1, F)
        cases.append(b.case(cid, at(F - 1, 0), onset + 3 * HOUR,
                            {"kind": "upload_gap", "scope": "phone device:dev-b2", "cause_code": cause,
                             "fault_at": round(quiet_from), "onset": round(onset)},
                            "phone B stops uploading at 11:20" + (" but its app keeps pinging" if alive else "")))

    # 12. every phone stops at 12:00 (the upload route is down)
    b = Builder(12)
    for n in range(F):
        b.normal_day(n, phones=(0, 1, 2, 3, 5), regular=True)
    down = at(F, 12)
    b.normal_day(F, phones=(0, 1, 2, 3), regular=True, until={p: down for p in range(4)})
    onset = max(gap_onset(b.recs, p, F) for p in range(4))
    cases.append(b.case("gap_all_phones", at(F - 1, 0), onset + 3 * HOUR,
                        {"kind": "upload_gap", "scope": "all phones", "cause_code": "upload_route_down",
                         "fault_at": round(down), "onset": round(onset)},
                        "the upload route fails for every phone from 12:00"))

    # 13/14. failed-transcription bursts: audio missing after a deploy / provider outage (5xx, timeouts)
    for cid, seed, err, cause, h in (
            ("failed_audio_missing", 13, "Audio file is missing on the server", "audio_missing", 11.5),
            ("failed_provider_outage", 14, "Sarvam job failed (503): Service Unavailable", "provider_outage", 15.25)):
        b = Builder(seed)
        b.history(F)
        b.normal_day(F, phones=(0, 1, 2, 3), until={p: at(F, h) for p in range(4)})
        t0 = at(F, h)
        fails = []
        for i in range(6):
            up = t0 + i * 7 * MIN
            if cause == "audio_missing":
                st = [[up + 2 * MIN, "failed", 1, err, None]]
            else:
                st = [[up + 2 * MIN, "new", 1, err, None], [up + 12 * MIN, "new", 2, err, None], [up + 32 * MIN, "failed", 3, err, None]]
                b.errors.append({"at": round(up + 2 * MIN), "provider": "sarvam", "status": 503, "message": err})
            b.rec(i % 4, up, b.rng.uniform(30, 300), st)
            fails.append(st[0][0])
        onset = sorted(fails)[2]
        extra = {"pipeline_down": [[round(t0), round(t0 + 2 * HOUR)]]} if cause == "provider_outage" else {}
        cases.append(b.case(cid, at(F - 1, 0), onset + 4 * HOUR,
                            {"kind": "failed_transcriptions", "scope": "transcription", "cause_code": cause,
                             "fault_at": round(t0), "onset": round(onset)},
                            f"6 recordings fail from {h}: {err}", **extra))

    # 15. normal weeks: two weeks of ordinary days for false alarms (one RM on leave on one day)
    cases.append(normal_weeks(15))
    return cases


def normal_weeks(seed: int) -> dict:
    """Two ordinary weeks after two weeks of history. Seed 15 is the frozen test case; other seeds are a DEV replay
    for tuning rules (run.py --dev), so the test case is never tuned on."""
    b = Builder(seed)
    b.history(14)
    leave = 23                                                    # a Wednesday
    for n in range(14, 28):
        b.normal_day(n, phones=(0, 1, 2, 3, 5), skip=(1,) if n == leave else ())
    c = b.case("normal_two_weeks", at(14, 0), at(28, 0), None,
                        "14 ordinary days after 14 days of history: lunch dips, Saturdays lighter, Sundays off, "
                        "sporadic timeouts and minute 429s, phone E uploads two days a week, phone B's RM on leave "
                        "on day 23 (expected to raise one upload-gap alert: it can't be told from a stopped app)",
                        weeks=2)
    if seed != 15:
        c["id"] = f"dev_normal_seed{seed}"
    return c


def main():
    out = HERE / "cases.json"
    if out.exists() and "--force" not in sys.argv:
        raise SystemExit(f"{out} exists and is frozen; a changed premise gets a new case id (--force only before the first round)")
    cases = build()
    out.write_text(json.dumps({"built": "2026-12-20", "cases": cases}, separators=(",", ":")) + "\n")
    print(f"{len(cases)} cases, {sum(len(c['recordings']) for c in cases)} recordings -> {out} ({out.stat().st_size // 1024} KB)")
    for c in cases:
        e = c["expect"]
        print(f"  {c['id']:28s} {(e or {}).get('kind', 'normal'):22s} onset "
              f"{datetime.fromtimestamp(e['onset'], TZ).strftime('%a %d %H:%M') if e else '-'}")


if __name__ == "__main__":
    main()
