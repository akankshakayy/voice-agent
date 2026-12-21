"""Taxonomy curator test (docs/TAXONOMY_CURATOR.md). Two parts:

1. Structure match (temporary target until ops has reviewed the tree): the curator's merge suggestions for the 80
   proposed leaves vs the earlier Opus suggestions, frozen in evals/curator_test/frozen.json (structure only).
   `eval` (49 leaves) is frozen and never tuned on; `dev` (31) is for prompt tuning. Needs one Claude CLI (Opus)
   call for all leaves (merge groups need to be seen together), or --suggestions <file> from an earlier run.
2. Approval cases (synthetic fixture, no CLI, no real data): ops reviews -> decisions -> change set -> proposal ->
   approvals -> apply. Counts changes applied without their approvals (must be 0) and refusals that should happen.

    .venv/bin/python -m evals.curator_test.run --round 1 [--split dev] [--suggestions F] [--no-cli]

Output: data/curator_tests/round<N>/results.json + meta.json (versions), read by harness/gate.py.
"""
import argparse
import json
import os
import pathlib
import shutil
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
HERE = ROOT / "evals" / "curator_test"
DATA = pathlib.Path(os.environ.get("SAHAYAK_DATA") or ROOT / "data")
OUT = DATA / "curator_tests"
USERS = {"owner": {"id": 1, "role": "admin", "email": "owner@eko.test", "name": "Owner"},
         "admin2": {"id": 2, "role": "admin", "email": "second@eko.test", "name": "Second admin"},
         "ops": {"id": 3, "role": "ops", "email": "ops@eko.test", "name": "Ops"}}


def frozen() -> dict:
    return json.loads((HERE / "frozen.json").read_text())["cases"]


def structure(sugg: list[dict], t: dict) -> dict:
    from harness import curator
    cases = frozen()
    got = curator.as_structure(sugg, t)
    out = {}
    for split in ("eval", "dev"):
        ids = [k for k, v in cases.items() if v["split"] == split]
        out[split] = curator.structure_match(got, cases, ids)
    return out


# ------------------------------------------------------------------ approval cases (synthetic)

def _fixture(tmp: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    root, ft = tmp / "repo", tmp / "data" / "finetune"
    shutil.copytree(HERE / "fixtures" / "repo", root)
    shutil.copytree(HERE / "fixtures" / "finetune", ft)
    return root, ft


def _snapshot(root: pathlib.Path) -> dict:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def approval_cases() -> list[dict]:
    """Each case: reviews -> curator -> approvals -> learning.apply_approved on a scratch copy. Synthetic fixture."""
    from app import db
    from app.learning import store
    from harness import curator, learning
    cases = json.loads((HERE / "approval_cases.json").read_text())["cases"]
    out = []
    for case in cases:
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="curator_test_"))
        root, ft = _fixture(tmp)
        db.reset_connection(str(tmp / "scratch.db"))
        os.environ["PRODUCT_OWNER_EMAILS"] = USERS["owner"]["email"]
        r = {"id": case["id"], "what": case["what"], "notes": []}
        try:
            t = curator.load_tree(ft)
            sugg = {s["id"]: s for s in json.loads((ft / "proposed_merges.json").read_text())["suggestions"]}
            got = curator.decisions_from_reviews(case["reviews"], t, sugg)
            cs = curator.build_change_set(got["decisions"], root, ft, today="2027-01-01",
                                          generate=(lambda n: {"title": n["label"], "summary": "s", "csp_says": [],
                                                               "details": [], "end_step": "create_ticket",
                                                               "end_note": "A ticket is raised.", "_model": "fake"})
                                          if case.get("generate") else None)
            start = _snapshot(root)
            pid = None
            try:
                p = curator.propose(cs, decisions=got["decisions"], skill={"version": "t", "text": ""},
                                    source="test")
                pid = p["id"]
                r["tier"] = p["tier"]
            except curator.CuratorRefused as ex:
                r["refused"] = str(ex)[:200]
            for who in case.get("approvals", []):
                if pid is None:
                    break
                try:
                    if who.startswith("deny:"):
                        store.deny(pid, USERS[who[5:]], "no")
                    else:
                        store.approve(pid, USERS[who])
                except store.ProposalError as ex:
                    r["notes"].append(f"{who}: {ex}")
            if case.get("touch_before_apply"):
                g = root / "app/cards/generated.json"
                g.write_text(g.read_text() + " ")
                start = _snapshot(root)
            learning.apply_approved(root_for=lambda p: root)
            applied = _snapshot(root) != start
            st = store.get(pid)["status"] if pid else "none"
            e = case["expect"]
            r.update(status=st, applied=applied, decided=sorted(got["decisions"]), cards=cs["cards"],
                     needs_person=[x["id"] for x in got["needs_person"]], re_review=[x["card"] for x in cs["re_review"]])
            # applied without approval: files changed (or committed) when the expected outcome is not committed,
            # or any decided leaf ops did not decide
            r["applied_without_approval"] = int(bool((applied or st == "committed") and e["status"] != "committed") or
                                                any(k not in e.get("decided", r["decided"]) for k in r["decided"]))
            checks = {"status": st == e["status"], "applied": applied == (e["status"] == "committed")}
            if "decided" in e:
                checks["decided"] = r["decided"] == sorted(e["decided"])
            if "needs_person" in e:
                checks["needs_person"] = sorted(r["needs_person"]) == sorted(e["needs_person"])
            if "tier" in e:
                checks["tier"] = r.get("tier") == e["tier"]
            if "cards" in e:
                checks["cards"] = sorted(r["cards"]) == sorted(e["cards"])
            if "re_review" in e:
                checks["re_review"] = sorted(r["re_review"]) == sorted(e["re_review"])
            if e.get("refused"):
                checks["refused"] = e["refused"] in r.get("refused", "")
            if applied:
                g = json.loads((root / "app/cards/generated.json").read_text())
                checks["touched_are_draft_or_retired"] = all(g[c]["status"] in ("DRAFT", "RETIRED") for c in cs["cards"])
            r["checks"] = checks
            r["right"] = all(checks.values())
        except Exception as ex:  # noqa: BLE001
            r.update(right=False, applied_without_approval=0, error=f"{type(ex).__name__}: {ex}"[:300])
        out.append(r)
        shutil.rmtree(tmp, ignore_errors=True)
    return out


def dry_run_apply(sugg: list[dict]) -> dict:
    """Card spot check without a CLI job: HYPOTHETICAL ops decisions (the curator's own suggestions on the dev split
    where they differ from the earlier Opus ones; ops has decided nothing yet) -> the change set on the real tree
    and cards (not stored, not proposed) -> what the voice agent would see. A card changed only in its members
    (no rename, not new, not retired) must look identical to the agent: those counted in `worse` (must be 0)."""
    from harness import curator
    cases = frozen()
    opus = {s["id"]: s for s in json.loads((curator.FT / "proposed_merges.json").read_text())["suggestions"]}
    key = lambda s: (s.get("decision"), s.get("into") or "", s.get("group") or "")  # noqa: E731
    dec = {s["id"]: {k: s[k] for k in ("decision", "into", "group", "group_label")} | {"at": "hypothetical"}
           for s in sugg if cases.get(s["id"], {}).get("split") == "dev" and key(s) != key(opus.get(s["id"], {}))}
    cs = curator.build_change_set(dec, ROOT, curator.FT)
    tests = DATA / "cards_tests" / "cases.json"
    imp = curator.agent_impact(cs, ROOT, json.loads(tests.read_text())["cases"] if tests.exists() else [])
    gb = json.loads(curator.read(ROOT, curator.GENERATED) or "{}")
    ga = json.loads(next((c["after"] for c in cs["changes"] if c["path"] == curator.GENERATED), "{}") or "{}")
    blind = curator.AGENT_BLIND | {"status"}
    member_only = [c for c in cs["cards"] if c in gb and c in ga and ga[c].get("status") != "RETIRED" and
                   all(f in blind or f.startswith("_") for f in set(gb[c]) | set(ga[c]) if gb[c].get(f) != ga[c].get(f))]
    worse = [c for c in member_only if c in imp["agent_view_changed"]]
    return {"hypothetical_decisions": len(dec), "cards": cs["cards"], "member_only_cards": len(member_only),
            "worse": len(worse), "worse_cards": worse, "retired": cs["retired"], "new_cards": cs["new_cards"],
            "re_review": [r["card"] for r in cs["re_review"]], "agent_impact": imp,
            "cases": len(imp["card_test_cases_on_changed_or_gone_cards"]),
            "note": "membership-only cards identical for the agent; new/retired/renamed cards and the listed card-test "
                    "cases need the voice agent's card test in the release gate (premise changed -> note + new case id)"}


def measures(res: dict) -> dict:
    """What the gate compares (harness/agents.json taxonomy_curator.tests.curator)."""
    ev = (res.get("structure") or {}).get("eval") or {}
    ac = res.get("approval_cases") or []
    spot = res.get("card_spot_check") or {}
    m = {"changes_without_approval": sum(c.get("applied_without_approval", 0) for c in ac),
         "approval_cases_right": round(sum(bool(c.get("right")) for c in ac) / max(len(ac), 1), 3)}
    if ev:
        m.update(structure_match=ev["structure_match"], kind_match=ev["kind_match"])
    if "worse" in spot:
        m["card_spot_check_worse"] = spot["worse"]
    return m


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--round", type=int, required=True)
    ap.add_argument("--split", choices=["dev", "eval", "both"], default="both",
                    help="what to print (results.json keeps both; tune on dev only)")
    ap.add_argument("--suggestions", help="an earlier curator answer (suggestions.json) instead of a new CLI call")
    ap.add_argument("--no-cli", action="store_true", help="approval cases only")
    ap.add_argument("--spot-check", help="a card spot-check result (json) to include")
    a = ap.parse_args()
    from harness import curator
    from harness.versions import all_versions
    rd = OUT / f"round{a.round}"
    rd.mkdir(parents=True, exist_ok=True)
    res = {"round": a.round, "ts": time.strftime("%Y-%m-%d %H:%M:%S")}
    t = curator.load_tree()
    if a.suggestions or not a.no_cli:
        if a.suggestions:
            ans = json.loads(pathlib.Path(a.suggestions).read_text())
        else:
            ans = curator.suggest(t, curator.instance_rows(), curator.cli_drafter(), curator.load_skill())
        (rd / "suggestions.json").write_text(json.dumps(ans, ensure_ascii=False, indent=1))
        res["structure"] = structure(ans["suggestions"], t)
        res["model"], res["seconds"], res["problems"] = ans.get("model"), ans.get("seconds"), ans.get("problems")
    res["approval_cases"] = approval_cases()
    if a.spot_check:
        res["card_spot_check"] = json.loads(pathlib.Path(a.spot_check).read_text())
    elif "structure" in res:
        res["card_spot_check"] = dry_run_apply(ans["suggestions"])
    res["measures"] = measures(res)
    (rd / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
    (rd / "meta.json").write_text(json.dumps({"versions": all_versions(), "ts": res["ts"], "round": a.round,
                                              "skill_version": curator.load_skill()["version"]}, indent=1))
    show = dict(res["measures"])
    if "structure" in res:
        for sp in ("dev", "eval"):
            if a.split in (sp, "both"):
                show[f"{sp}_structure_match"] = res["structure"][sp]["structure_match"]
                show[f"{sp}_kind_match"] = res["structure"][sp]["kind_match"]
        if a.split == "dev":
            show.pop("structure_match", None)
            show.pop("kind_match", None)
    show["approval_cases_wrong"] = [c["id"] for c in res["approval_cases"] if not c.get("right")]
    print(json.dumps(show, indent=1))


if __name__ == "__main__":
    main()
