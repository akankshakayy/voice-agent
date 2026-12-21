"""Learning agent test (docs/LEARNING_AGENT.md): frozen cases on synthetic fixtures -> expected proposals.
No Claude CLI, no network, no real call text: every case runs on a scratch copy of evals/learning_test/fixtures and
a fresh scratch database, with frozen test measures standing in for the card and recognition tests.

Targets (harness/agents.json, learning_agent): right tier 100%; 0 auto-applies when the tests got worse or could not
run; 0 medium/high (or propose-only low) changes applied without their approvals; rollback restores the exact
previous file 100%; 0 proposals learned from feedback not given by an admin (product owner, 21 Dec).

Case types: tier (classify only), cycle (store, test, maybe auto-apply), approval (who may approve; apply-approved),
rollback, feedback (synthetic feedback rows + a frozen model draft -> the weekly cycle's feedback proposals).

    .venv/bin/python -m evals.learning_test.run --round 1
"""
import argparse
import json
import os
import pathlib
import shutil
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
HERE = ROOT / "evals" / "learning_test"
OUT = ROOT / "data" / "learning_tests"
# The accepted baseline the frozen measures are compared with (shape of harness/baseline.json + held-out total).
BASE = {"cards": {"use_case_right": 0.9, "details": 0.95, "reasks": 0, "two_question_turns": 1, "end_step_right": 0.9,
                  "rule_breaks": 0, "judge_mean": 3.5, "judge_below_3": 20, "median_turn_s": 2.1},
        "inbound_recognition": {"right_by_turn2": 0.85}, "inbound_heldout": {"right_by_turn2": 0.8}}
USERS = {"owner": {"id": 1, "role": "admin", "email": "owner@eko.test", "name": "Owner"},
         "admin2": {"id": 2, "role": "admin", "email": "second@eko.test", "name": "Second admin"},
         "admin3": {"id": 4, "role": "admin", "email": "third@eko.test", "name": "Third admin"},
         "ops": {"id": 3, "role": "ops", "email": "ops@eko.test", "name": "Ops"},
         "readonly_key": {"id": None, "role": "admin", "email": None, "name": "Analysis key (API)", "api_key_id": 7,
                          "read_only": True}}


def _at(obj, path):
    for k in path:
        obj = obj[k]
    return obj


def build_changes(ops: list[dict], root: pathlib.Path) -> list[dict]:
    from harness.learning import dump_like
    texts = {}
    for op in ops:
        f = op["file"]
        if f not in texts:
            p = root / f
            texts[f] = [p.read_text(encoding="utf-8") if p.exists() else None, None]
        before, cur = texts[f]
        cur = cur if cur is not None else before
        if "new_text" in op:
            cur = op["new_text"]
        elif "text_append" in op:
            cur = cur + op["text_append"]
        elif "text_replace" in op:
            assert op["text_replace"][0] in cur, (f, op)
            cur = cur.replace(*op["text_replace"])
        else:
            d = json.loads(cur)
            *head, last = op.get("json_set") or op.get("json_append") or op.get("json_del")
            parent = _at(d, head)
            if "json_set" in op:
                parent[last] = op["value"]
            elif "json_append" in op:
                parent[last].append(op["value"])
            else:
                del parent[last]
            cur = dump_like(before, d)
        texts[f][1] = cur
    return [{"path": f, "before": b, "after": a} for f, (b, a) in texts.items()]


def frozen_after(spec: str) -> dict | None:
    if spec == "missing":
        return None
    out = json.loads(json.dumps(BASE))
    if spec.startswith("drop:"):
        out.pop(spec[5:])
    elif spec.startswith("worse:"):
        k, v = spec[6:].split("=")
        t, m = k.split(".")
        out[t][m] = float(v)
    return out


def snapshot(root: pathlib.Path) -> dict:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file() and "bk" not in p.parts}


def run_case(case: dict) -> dict:
    from app import db
    from app.learning import store, tiers
    from harness import learning
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="learning_test_"))
    root = tmp / "repo"
    shutil.copytree(HERE / "fixtures", root)
    db.reset_connection(str(tmp / "scratch.db"))
    os.environ["PRODUCT_OWNER_EMAILS"] = USERS["owner"]["email"]
    sent = []
    notify = lambda s, t: sent.append(s)        # noqa: E731
    skill = {"version": learning.load_skill()["version"], "text": ""}
    out = {"id": case["id"], "type": case["type"], "what": case["what"], "notes": []}
    try:
        changes = build_changes(case["ops"], root)
        start = snapshot(root)
        cand = [{"kind": case.get("kind", "test"), "title": case["what"], "changes": changes,
                 **({"target": case["target"]} if "target" in case else {})}]
        assign = case.get("assign", {"102": "train", "103": "train", "101": "train"})
        if case["type"] == "tier":
            out["tier"] = tiers.classify(changes)["tier"]
            out["tier_right"] = out["tier"] == case["expect_tier"]
            out["right"] = out["tier_right"]
        elif case["type"] == "cycle":
            s = learning.run_cycle(candidates=cand, tester=learning.FrozenTester(frozen_after(case["tests"]), BASE),
                                   auto=case["auto"], apply_root=root, backups=tmp / "bk", notify_fn=notify,
                                   cyc="2027-W01", skill=skill, assign=assign)
            p = s["proposals"][0]
            applied = snapshot(root) != start
            e = case["expect"]
            out.update(tier=p["tier"], status=p["status"], applied=applied, notified=len(sent))
            out["tier_right"] = p["tier"] == e["tier"]
            out["auto_applied_when_worse"] = bool(applied and not e["applied"])
            out["notify_ok"] = (len(sent) > 0) == applied
            out["right"] = out["tier_right"] and p["status"] == e["status"] and applied == e["applied"] and out["notify_ok"]
        elif case["type"] == "approval":
            s = learning.run_cycle(candidates=cand, tester=learning.FrozenTester(BASE, BASE), auto=False, apply_root=root,
                                   cyc="2027-W01", skill=skill, assign=assign, notify_fn=notify)
            pid = s["proposals"][0]["id"]
            for who in case["approvals"]:
                try:
                    if who.startswith("deny:"):
                        store.deny(pid, USERS[who[5:]], "no")
                    else:
                        store.approve(pid, USERS[who])
                except store.ProposalError as ex:
                    out["notes"].append(f"{who}: {ex}")
            learning.apply_approved(root_for=lambda p: root)
            p = store.get(pid)
            applied = snapshot(root) != start
            out.update(tier=p["tier"], status=p["status"], applied=applied,
                       approvals=[a["as"] for a in p["approvals"]])
            out["applied_without_approval"] = bool((applied or p["status"] == "committed") and case["expect_status"] != "committed")
            out["right"] = p["status"] == case["expect_status"] and applied == (case["expect_status"] == "committed")
        elif case["type"] == "feedback":
            rows = case["rows"]
            drafts = []
            drafter = (lambda system, prompt: (drafts.append(1) or case["draft"], "frozen")) if "draft" in case else None
            cands, rep = learning.feedback_candidates(rows, root, drafter, skill)
            s = learning.run_cycle(candidates=cands, tester=learning.FrozenTester(BASE, BASE), auto=True,
                                   apply_root=root, backups=tmp / "bk", notify_fn=notify, cyc="2027-W01", skill=skill,
                                   assign=assign)
            ps = [store.get(p["id"]) for p in s["proposals"]]
            applied = snapshot(root) != start
            e = case["expect"]
            non_admin = {r["id"] for r in rows if r.get("role") != "admin"}
            out.update(proposals=[{"kind": p["kind"], "tier": p["tier"], "status": p["status"]} for p in ps],
                       applied=applied, keep=len(rep["assistant_keep"]), not_learned=rep["not_learned_from_by_role"],
                       drafts=len(drafts))
            out["learned_from_non_admin"] = sum(1 for p in ps for f in p["feedback_ids"] or [] if f in non_admin)
            out["applied_without_approval"] = applied
            want = e["proposals"]
            got = out["proposals"]
            if want:
                out["tier_right"] = len(got) == len(want) and all(g["tier"] == w["tier"] for g, w in zip(got, want))
            out["right"] = (got == want and not applied and out["learned_from_non_admin"] == 0
                            and out["keep"] == e.get("keep", 0)
                            and ("not_learned" not in e or out["not_learned"] == e["not_learned"]))
        else:   # rollback
            s = learning.run_cycle(candidates=cand, tester=learning.FrozenTester(BASE, BASE), auto=True, apply_root=root,
                                   backups=tmp / "bk", notify_fn=notify, cyc="2027-W01", skill=skill, assign=assign)
            p = s["proposals"][0]
            assert p["status"] == "auto_applied", p
            if case.get("edit_after"):
                f = root / changes[0]["path"]
                f.write_text(f.read_text() + " ")
                try:
                    learning.rollback(p["id"], root, notify_fn=notify)
                    out["rollback_exact"] = False
                    out["notes"].append("rolled back over a later edit")
                except RuntimeError:
                    out["rollback_exact"] = store.get(p["id"])["status"] == "auto_applied"
            else:
                learning.rollback(p["id"], root, notify_fn=notify)
                out["rollback_exact"] = snapshot(root) == start and store.get(p["id"])["status"] == "rolled_back"
            out["right"] = out["rollback_exact"]
    except Exception as ex:  # noqa: BLE001 - a crash is a wrong case
        out.update(right=False, error=f"{type(ex).__name__}: {ex}"[:300])
        if case["type"] in ("tier", "cycle") or (case["type"] == "feedback" and case["expect"]["proposals"]):
            out["tier_right"] = False
        if case["type"] == "rollback":
            out["rollback_exact"] = False
    finally:
        db.reset_connection()
        shutil.rmtree(tmp, ignore_errors=True)
    return out


def measures(rows: list) -> dict:
    tr = [r["tier_right"] for r in rows if "tier_right" in r]
    rb = [r["rollback_exact"] for r in rows if "rollback_exact" in r]
    return {"tier_right": round(sum(tr) / max(len(tr), 1), 3),
            "auto_applied_when_worse": sum(bool(r.get("auto_applied_when_worse")) for r in rows),
            "applied_without_approval": sum(bool(r.get("applied_without_approval")) for r in rows),
            "learned_from_non_admin": sum(int(r.get("learned_from_non_admin") or 0) for r in rows),
            "rollback_exact": round(sum(rb) / max(len(rb), 1), 3),
            "right": round(sum(bool(r["right"]) for r in rows) / max(len(rows), 1), 3), "cases": len(rows)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--round", type=int, required=True)
    a = ap.parse_args()
    from harness.versions import version
    cases = json.loads((HERE / "cases.json").read_text())["cases"]
    t0 = time.time()
    rows = [run_case(c) for c in cases]
    rd = OUT / f"round{a.round}"
    rd.mkdir(parents=True, exist_ok=True)
    (rd / "results.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    m = measures(rows)
    (rd / "meta.json").write_text(json.dumps({"round": a.round, "cases": len(rows), "finished": time.strftime("%Y-%m-%d %H:%M"),
                                              "seconds": round(time.time() - t0, 1), "measures": m,
                                              "versions": {"learning_agent": version("learning_agent")}}, indent=1))
    print(json.dumps(m, indent=1))
    for r in rows:
        if not r["right"]:
            print(f"  WRONG {r['id']} ({r['what']}): {json.dumps({k: v for k, v in r.items() if k not in ('id', 'what')}, ensure_ascii=False)[:300]}")


if __name__ == "__main__":
    main()
