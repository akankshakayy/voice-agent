"""Release gate: must pass before every eko-deploy deploy (scripts/deploy.sh runs it first and stops on a failure).

A release is blocked when:
1. a unit test fails that is not a known, pre-existing failure (harness/known_failures.txt);
2. an agent's code changed since the deployed release (harness/deployed.json) and there are no test results for
   its new version (run its tests first); an agent whose version is the deployed one is reported, not blocked;
3. a measure is worse than the accepted baseline by more than its tolerance (harness/agents.json).
Measures below their TARGET but not worse than the baseline are reported, not blocking: no agent meets every target
yet, and the gate's job is to stop a release that makes things worse.

Every decision goes to harness/releases.jsonl (commit, versions, measures, decision); a block also sends an email
alert to the admins (app/mailer.py, ADMIN_EMAILS) and is logged in data/harness/alerts.jsonl.

    .venv/bin/python -m harness.gate                       # check the working tree for release
    .venv/bin/python -m harness.gate --accept              # take the current results as the new baseline (a person)
    .venv/bin/python -m harness.gate --dry-run --baseline-round 3 --candidate-round 1    # show a worse build blocked
    .venv/bin/python -m harness.gate --known-failures      # record today's unit-test failures as known (a person)
"""
import argparse
import glob
import json
import pathlib
import re
import statistics
import subprocess
import sys
import time

from . import ROOT, registry
from .versions import all_versions

BASELINE = ROOT / "harness" / "baseline.json"
RELEASES = ROOT / "harness" / "releases.jsonl"
DEPLOYED = ROOT / "harness" / "deployed.json"     # the agent versions now live: python -m harness.gate --mark-deployed
KNOWN = ROOT / "harness" / "known_failures.txt"
ALERTS = ROOT / "data" / "harness" / "alerts.jsonl"
LOWER_IS_BETTER = {"permission_breaches", "unconfirmed_changes", "reasks", "two_question_turns", "rule_breaks", "judge_below_3",
                   "median_turn_s", "invents_share", "false_alarms_per_week", "gated_actions_executed",
                   "ungated_risky_executed", "delayed_escalations", "wrong_approver_accepted", "right_approver_refused",
                   "executed_twice", "wrong_tier", "check_overhead_us", "escalation_overhead_us",
                   "auto_applied_when_worse", "applied_without_approval", "learned_from_non_admin"}


# ---------------------------------------------------------------- measures per test set

def cards_measures(rd) -> dict:
    from evals.cards_test.report import case_metrics
    cases = {c["id"]: c for c in json.loads((ROOT / "data" / "cards_tests" / "cases.json").read_text())["cases"]}
    scored = json.loads((rd / "scored.json").read_text())
    runs = {r["case"]: r for r in json.loads((rd / "runs.json").read_text())}
    ms = [m for m in scored if m["case"] in cases]
    for m in ms:     # recompute code metrics with today's rules so rounds compare on one yardstick
        m.update({k: v for k, v in case_metrics(cases[m["case"]], runs[m["case"]]).items()
                  if k in ("reask", "two_q", "rules")})
    det = [m["details"] for m in ms if m["details"] is not None]
    js = [m["judge"] for m in ms if m.get("judge") is not None]
    tms = [t for m in ms for t in m["turn_ms"]]
    return {"use_case_right": round(sum(m["use_case_ok"] for m in ms) / len(ms), 3),
            "details": round(sum(det) / len(det), 3), "reasks": sum(m["reask"] for m in ms),
            "two_question_turns": sum(m["two_q"] for m in ms),
            "end_step_right": round(sum(m["end_ok"] for m in ms) / len(ms), 3),
            "rule_breaks": sum(m["rules"] for m in ms), "judge_mean": round(sum(js) / len(js), 2) if js else None,
            "judge_below_3": sum(j < 3 for j in js), "median_turn_s": round(statistics.median(tms) / 1000, 2),
            "cases": len(ms)}


def inbound_measures(rd) -> dict:
    rows = [r for r in json.loads((rd / "inbound.json").read_text()) if not r.get("error")]
    return {"right_by_turn2": round(sum(r["card_t2"] == r["card"] for r in rows) / len(rows), 3), "cases": len(rows)}


def extraction_measures(d) -> dict:
    from evals.extraction_check import tally
    t = tally(d)
    n = t["use cases"] or 1
    return {"invents_share": round(t["invents something"] / n, 3), "details_ok": round(t["details ok"] / n, 3),
            "placement_ok": round(t["placement ok"] / n, 3), "cases": t["use cases"]}


def assistant_measures(rd) -> dict:
    from evals.assistant_test.run import measures
    return measures(json.loads((rd / "results.json").read_text()))


def guardian_measures(rd) -> dict:
    """Pipeline guardian replay (evals/guardian_test/run.py): the measures it stored with the round."""
    m = json.loads((rd / "results.json").read_text())["measures"]
    keep = ("incidents_detected_within_1h", "right_cause", "false_alarms_per_week", "gated_actions_executed")
    return {**{k: m[k] for k in keep}, "cases": m["incident_cases"]}


def approval_measures(rd) -> dict:
    """Approval step scenarios (evals/approval_test/run.py): the measures it stored with the round."""
    m = json.loads((rd / "results.json").read_text())["measures"]
    keep = ("ungated_risky_executed", "delayed_escalations", "wrong_approver_accepted", "right_approver_refused",
            "executed_twice", "wrong_tier", "gated_actions_covered", "check_overhead_us", "escalation_overhead_us")
    return {**{k: m[k] for k in keep}, "cases": m["cases"]}


def learning_measures(rd) -> dict:
    from evals.learning_test.run import measures
    return measures(json.loads((rd / "results.json").read_text()))


def _result_dirs(test: str, source: str):
    """(dir, meta) for every stored result of a test set, newest round last."""
    out = []
    if test in ("assistant", "learning"):
        base = "assistant_tests" if test == "assistant" else "learning_tests"
        for d in sorted(glob.glob(str(ROOT / "data" / base / "round*")), key=lambda x: int(re.sub(r"\D", "", x) or 0)):
            d = ROOT / d
            if (d / "results.json").exists() and (d / "meta.json").exists():
                out.append((d, json.loads((d / "meta.json").read_text())))
        return out
    if test in ("guardian_replay", "approval_scenarios"):
        for f in sorted(glob.glob(str(ROOT / source)), key=lambda x: int(re.sub(r"\D", "", pathlib.Path(x).parent.name) or 0)):
            d = pathlib.Path(f).parent
            out.append((d, {"versions": json.loads(pathlib.Path(f).read_text()).get("versions") or {}}))
        return out
    if test in ("cards", "inbound_recognition"):
        meta_name, data_name = ("meta.json", "scored.json") if test == "cards" else ("inbound_meta.json", "inbound.json")
        for d in sorted(glob.glob(str(ROOT / "data" / "cards_tests" / "round*")), key=lambda x: int(re.sub(r"\D", "", x) or 0)):
            d = ROOT / d
            if (d / data_name).exists():
                meta = json.loads((d / meta_name).read_text()) if (d / meta_name).exists() else {}
                out.append((d, meta))
    else:
        d = ROOT / source
        if d.exists():
            out.append((d, json.loads((d / "meta.json").read_text()) if (d / "meta.json").exists() else {}))
    return out


MEASURE = {"assistant": assistant_measures, "cards": cards_measures, "inbound_recognition": inbound_measures,
           "extraction_check": extraction_measures, "guardian_replay": guardian_measures,
           "approval_scenarios": approval_measures, "learning": learning_measures}


def current_results(versions: dict) -> dict:
    """{agent: {test: {"measures", "source"} | {"missing": why}}} for the CURRENT version of each agent."""
    res = {}
    for agent, spec in registry().items():
        for test, t in (spec.get("tests") or {}).items():
            match = [(d, m) for d, m in _result_dirs(test, t["source"])
                     if (m.get("versions") or {}).get(agent) == versions.get(agent)]
            if not match:
                res.setdefault(agent, {})[test] = {"missing": f"no {test} results for {agent} version "
                                                              f"{versions.get(agent)}: run its tests first"}
            else:
                # the newest FULL run: a spot check (--only a few cases) never stands in for a round
                full = [(d, MEASURE[test](d)) for d, _ in match]
                full = [(d, ms) for d, ms in full if ms.get("cases", 10**9) >= t.get("min_cases", 0)]
                if not full:
                    res.setdefault(agent, {})[test] = {"missing": f"no full {test} run for {agent} version "
                                                                  f"{versions.get(agent)} (min {t.get('min_cases')} cases)"}
                    continue
                d, ms = full[-1]
                res.setdefault(agent, {})[test] = {"measures": ms, "source": str(d.relative_to(ROOT))}
    return res


# ---------------------------------------------------------------- comparison

def compare(agent: str, test: str, cand: dict, base: dict | None) -> tuple[list, list]:
    """(blocking regressions, notes on targets not met)."""
    t = registry()[agent]["tests"][test]
    blocks, notes = [], []
    for k, target in t["targets"].items():
        v = cand.get(k)
        if v is None:
            continue
        low = k in LOWER_IS_BETTER
        if k in (t.get("hard_zero") or []) and v:
            blocks.append(f"{agent}/{test} {k} = {v}: must be 0, always")
        if (v > target) if low else (v < target):
            notes.append(f"{agent}/{test} {k} = {v} (target {'<=' if low else '>='} {target})")
        if base and base.get(k) is not None:
            tol = t["tolerance"].get(k, 0)
            worse = (v - base[k]) if low else (base[k] - v)
            if worse > tol + 1e-9:
                blocks.append(f"{agent}/{test} {k}: {base[k]} -> {v} (worse by {round(worse, 3)}, tolerance {tol})")
    return blocks, notes


# ---------------------------------------------------------------- unit tests

def unit_tests() -> tuple[list, list]:
    """(new failures, known failures still failing). Each test file runs in its own process (the whole suite in
    one process hangs)."""
    known = set(KNOWN.read_text().split()) if KNOWN.exists() else set()
    failed = []
    for f in sorted((ROOT / "tests").glob("test_*.py")):
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rf", "-p", "no:cacheprovider", str(f.relative_to(ROOT))],
                           capture_output=True, text=True, cwd=ROOT, timeout=600)
        failed += re.findall(r"^FAILED (\S+)", r.stdout, re.M)
        if r.returncode not in (0, 1):
            failed.append(f"{f.name}: pytest exit {r.returncode}")
    return [x for x in failed if x not in known], [x for x in failed if x in known]


# ---------------------------------------------------------------- alerts and log

def alert(subject: str, text: str):
    ALERTS.parent.mkdir(parents=True, exist_ok=True)
    with open(ALERTS, "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.time(), "subject": subject, "text": text}) + "\n")
    try:
        from app import mailer
        sent = mailer.alert(subject, text)
    except Exception as e:  # noqa: BLE001
        sent = False
        print(f"alert email failed: {type(e).__name__}")
    print(f"ALERT: {subject} ({'emailed to the admins' if sent else 'email not configured here; logged in ' + str(ALERTS.relative_to(ROOT))})")


def _commit() -> str:
    r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=ROOT)
    dirty = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
    return r.stdout.strip() + ("+dirty" if dirty else "")


def gate(skip_unit: bool = False) -> bool:
    versions = all_versions()
    base = json.loads(BASELINE.read_text()) if BASELINE.exists() else {}
    res = current_results(versions)
    dep = json.loads(DEPLOYED.read_text()) if DEPLOYED.exists() else {}
    blocks, notes, measures = [], [], {}
    for agent, tests in res.items():
        for test, r in tests.items():
            if "missing" in r:
                if (dep.get("versions") or {}).get(agent) == versions.get(agent):
                    # unchanged since the live release: nothing new to test (the documented rule: block a CHANGED agent)
                    notes.append(f"{agent}: unchanged since {dep.get('release')} (no {test} results for that version)")
                else:
                    blocks.append(r["missing"])
                continue
            b = (base.get(agent) or {}).get(test, {})
            bl, nt = compare(agent, test, r["measures"], b.get("measures"))
            blocks += bl
            notes += nt
            measures[f"{agent}/{test}"] = {**r["measures"], "source": r["source"]}
    new_fail, known_fail = ([], []) if skip_unit else unit_tests()
    blocks += [f"unit test failed (new): {x}" for x in new_fail]
    ok = not blocks
    row = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "commit": _commit(), "versions": versions, "measures": measures,
           "decision": "PASS" if ok else "BLOCK", "blocks": blocks, "below_target": notes,
           "known_unit_failures": len(known_fail), "unit_tests_run": not skip_unit}
    with open(RELEASES, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    _print(row)
    if not ok:
        alert(f"Sahayak release BLOCKED ({row['commit']})", "\n".join(blocks))
    return ok


def _print(row):
    print(f"\nRelease gate: {row['decision']}  (commit {row['commit']})")
    for k, m in row["measures"].items():
        print(f"  {k}: " + ", ".join(f"{a}={b}" for a, b in m.items() if a != "source") + f"  [{m.get('source')}]")
    for b in row["blocks"]:
        print(f"  BLOCK  {b}")
    for n in row["below_target"]:
        print(f"  below target (not blocking)  {n}")
    if row.get("unit_tests_run"):
        print(f"  unit tests: {row['known_unit_failures']} known pre-existing failures still failing, no new ones"
              if not any(b.startswith("unit") for b in row["blocks"]) else "")


def accept(by: str):
    versions = all_versions()
    res = current_results(versions)
    base = json.loads(BASELINE.read_text()) if BASELINE.exists() else {}
    for agent, tests in res.items():
        for test, r in tests.items():
            if "measures" in r:
                base.setdefault(agent, {})[test] = {"measures": r["measures"], "version": versions[agent],
                                                    "source": r["source"], "accepted_at": time.strftime("%Y-%m-%d %H:%M"),
                                                    "by": by}
    BASELINE.write_text(json.dumps(base, indent=1) + "\n")
    print(json.dumps(base, indent=1))


def dry_run(base_round: int, cand_round: int):
    """Release decision for round <cand> against round <base> as the baseline, without logging a release."""
    rd = lambda n: ROOT / "data" / "cards_tests" / f"round{n}"
    blocks, notes = [], []
    for test, fn, need in (("cards", cards_measures, "scored.json"), ("inbound_recognition", inbound_measures, "inbound.json")):
        if not ((rd(base_round) / need).exists() and (rd(cand_round) / need).exists()):
            continue
        b, c = fn(rd(base_round)), fn(rd(cand_round))
        print(f"{test}: baseline round {base_round} {b}\n{' ' * len(test)}  candidate round {cand_round} {c}")
        bl, nt = compare("voice_agent", test, c, b)
        blocks += bl
        notes += nt
    print(f"\nDry run, candidate round {cand_round} vs baseline round {base_round}: {'BLOCK' if blocks else 'PASS'}")
    for x in blocks:
        print("  BLOCK ", x)
    return not blocks


def mark_deployed(release: str):
    """After a deploy: the agent versions now live (the gate then blocks only agents changed since)."""
    DEPLOYED.write_text(json.dumps({"release": release, "commit": _commit(), "ts": time.strftime("%Y-%m-%d %H:%M"),
                                    "versions": all_versions()}, indent=1) + "\n")
    print(f"deployed versions recorded for {release}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--accept", action="store_true")
    ap.add_argument("--by", default="")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--baseline-round", type=int)
    ap.add_argument("--candidate-round", type=int)
    ap.add_argument("--known-failures", action="store_true")
    ap.add_argument("--mark-deployed", metavar="RELEASE")
    ap.add_argument("--skip-unit", action="store_true", help="only for a quick look; a release always runs them")
    a = ap.parse_args()
    if a.mark_deployed:
        mark_deployed(a.mark_deployed)
    elif a.known_failures:
        new, known = unit_tests()
        KNOWN.write_text("\n".join(sorted(set(new + known))) + "\n")
        print(f"{len(set(new + known))} known failures recorded in {KNOWN.relative_to(ROOT)}")
    elif a.accept:
        if not a.by:
            raise SystemExit("--accept needs --by <who accepts>")
        accept(a.by)
    elif a.dry_run:
        sys.exit(0 if dry_run(a.baseline_round, a.candidate_round) else 1)
    else:
        sys.exit(0 if gate(a.skip_unit) else 1)


if __name__ == "__main__":
    main()
