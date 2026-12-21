"""Taxonomy curator (docs/TAXONOMY_CURATOR.md): ops reviews -> decisions, change set to the tree and cards, proposals
through the learning agent's store, 0 changes without approval. Synthetic fixture (evals/curator_test/fixtures),
scratch copies and a scratch database; no Claude CLI, no network, no real data."""
import json
import pathlib
import shutil

import pytest

from app import db
from app.learning import store
from harness import curator, learning

ROOT = pathlib.Path(__file__).resolve().parents[1]
FIX = ROOT / "evals" / "curator_test" / "fixtures"
OWNER = {"id": 1, "role": "admin", "email": "owner@eko.test", "name": "Owner"}
ADMIN2 = {"id": 2, "role": "admin", "email": "second@eko.test", "name": "Second"}
OPS = {"id": 3, "role": "ops", "email": "ops@eko.test", "name": "Ops"}
P1, P2, P3, P4, P5 = ("wallet_wallet_debit_query_general", "device_printer_order_general",
                      "device_scanner_order_general", "training_app_demo_general", "misc_chat_general")


def merge(into):
    return {"status": "merge", "merge_into": into, "rename": "", "note": "", "at": 1}


APPROVE = {"status": "approve", "rename": "", "note": "", "merge_into": "", "at": 1}


@pytest.fixture
def fx(tmp_path, monkeypatch):
    monkeypatch.setenv("PRODUCT_OWNER_EMAILS", "owner@eko.test")
    root, ft = tmp_path / "repo", tmp_path / "data" / "finetune"
    shutil.copytree(FIX / "repo", root)
    shutil.copytree(FIX / "finetune", ft)
    db.reset_connection(str(tmp_path / "t.db"))
    t = curator.load_tree(ft)
    sugg = {s["id"]: s for s in json.loads((ft / "proposed_merges.json").read_text())["suggestions"]}
    return {"root": root, "ft": ft, "t": t, "sugg": sugg}


def _cs(fx, reviews, **kw):
    got = curator.decisions_from_reviews(reviews, fx["t"], fx["sugg"])
    return got, curator.build_change_set(got["decisions"], fx["root"], fx["ft"], today="2027-01-01", **kw)


def _files(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


# ------------------------------------------------------------------ decisions

def test_only_clear_decisions_become_decisions(fx):
    got = curator.decisions_from_reviews({
        P4: merge("device_mapping_x_general"),         # clear: merge into an accepted leaf
        P1: APPROVE,                                   # suggestion was a merge: ambiguous
        P2: merge(P3),                                 # target not decided
        P5: {"status": "change", "rename": "", "note": "split it", "merge_into": ""},
        "device_mapping_x_general": merge("wallet_withdrawal_general"),   # accepted leaf
    }, fx["t"], fx["sugg"])
    assert set(got["decisions"]) == {P4}
    assert got["decisions"][P4]["decision"] == "merge_existing"
    assert {x["id"] for x in got["needs_person"]} == {P1, P2, P5, "device_mapping_x_general"}


def test_merge_chain_into_a_kept_branch_keeps_the_suggested_group_id(fx):
    got = curator.decisions_from_reviews({P3: {"status": "change", "rename": "Device orders (all)", "note": ""},
                                          P2: merge(P3)}, fx["t"], fx["sugg"])
    d = got["decisions"]
    assert d[P2]["decision"] == d[P3]["decision"] == "merge_proposed"
    assert d[P2]["group"] == d[P3]["group"] == "device_orders"          # stable card id
    assert d[P2]["group_label"] == "Device orders (all)"


def test_circular_merges_are_for_a_person(fx):
    got = curator.decisions_from_reviews({P2: merge(P3), P3: merge(P2)}, fx["t"], fx["sugg"])
    assert not got["decisions"] and len(got["needs_person"]) == 2


def test_reviews_export_shapes():
    assert curator._reviews([{"id": "a", "data": {"status": "approve"}}]) == {"a": {"status": "approve"}}
    assert curator._reviews({"docs": [{"node": "b", "status": "merge"}]})["b"]["status"] == "merge"
    assert curator._reviews({"c": {"status": "change"}})["c"]["status"] == "change"


# ------------------------------------------------------------------ change set

def test_no_decision_no_change(fx):
    got, cs = _cs(fx, {})
    assert cs["changes"] == [] and cs["cards"] == {}
    with pytest.raises(curator.CuratorRefused):
        curator.propose(cs, decisions=got["decisions"], skill={"version": "t", "text": ""})


def test_decisions_equal_to_the_suggestions_change_no_card(fx):
    dec = {k: {**v, "at": 1} for k, v in fx["sugg"].items()}
    cs = curator.build_change_set(dec, fx["root"], fx["ft"])
    assert cs["cards"] == {} and [c["path"] for c in cs["changes"]] == [curator.DECISIONS_GIT]


def test_touched_cards_go_back_to_draft_and_merged_away_retire(fx):
    got, cs = _cs(fx, {P4: merge("device_mapping_x_general")})
    after = json.loads(next(c["after"] for c in cs["changes"] if c["path"] == curator.GENERATED))
    assert after["device_mapping_x"]["status"] == "DRAFT"
    assert P4 in after["device_mapping_x"]["proposed_leaves"]
    assert after["training_app_demo"]["status"] == "RETIRED"
    assert set(cs["cards"]) == {"device_mapping_x", "training_app_demo"}
    # nothing else in the file changed
    before = json.loads((fx["root"] / curator.GENERATED).read_text())
    assert {k for k in before if before[k] != after[k]} == {"device_mapping_x", "training_app_demo"}


def test_reviewed_cards_are_listed_never_rewritten(fx):
    got, cs = _cs(fx, {P1: merge("device_mapping_x_general")})
    assert [r["card"] for r in cs["re_review"]] == ["withdrawal"]
    assert all(c["path"] != curator.REVIEWED_CARDS for c in cs["changes"])


def test_new_card_without_content_is_never_proposed(fx):
    got, cs = _cs(fx, {P1: {"status": "change", "rename": "Wallet debit query", "note": ""}})
    assert cs["stubs"] == ["wallet_wallet_debit_query"]
    with pytest.raises(curator.CuratorRefused, match="without content"):
        curator.propose(cs, decisions=got["decisions"], skill={"version": "t", "text": ""})


def test_untraced_card_change_is_refused(fx):
    got, cs = _cs(fx, {P4: merge("device_mapping_x_general")})
    cs["untraced"] = ["device_orders"]
    with pytest.raises(curator.CuratorRefused, match="without an ops decision"):
        curator.propose(cs, decisions=got["decisions"], skill={"version": "t", "text": ""})


def test_leaf_without_ops_decision_is_refused(fx):
    got, cs = _cs(fx, {P4: merge("device_mapping_x_general")})
    with pytest.raises(curator.CuratorRefused, match="without an ops decision"):
        curator.propose(cs, decisions={}, skill={"version": "t", "text": ""})


# ------------------------------------------------------------------ proposals and approvals

def test_proposal_is_at_least_medium_and_applies_only_after_the_owner(fx):
    got, cs = _cs(fx, {P4: merge("device_mapping_x_general")})
    p = curator.propose(cs, decisions=got["decisions"], skill={"version": "t", "text": ""})
    assert p["tier"] == "medium" and p["kind"] == "taxonomy_change" and p["proposer"] == "taxonomy_curator"
    start = _files(fx["root"])
    learning.apply_approved(root_for=lambda p: fx["root"])                 # nothing approved: nothing applied
    assert _files(fx["root"]) == start
    for who in (OPS, ADMIN2):
        with pytest.raises(store.ProposalError):
            store.approve(p["id"], who)
    learning.apply_approved(root_for=lambda p: fx["root"])
    assert _files(fx["root"]) == start
    store.approve(p["id"], OWNER)
    learning.apply_approved(root_for=lambda p: fx["root"])
    assert store.get(p["id"])["status"] == "committed"
    g = json.loads((fx["root"] / curator.GENERATED).read_text())
    assert g["device_mapping_x"]["status"] == "DRAFT" and g["training_app_demo"]["status"] == "RETIRED"
    assert json.loads((fx["root"] / curator.DECISIONS_GIT).read_text())["decisions"][P4]["decision"] == "merge_existing"


def test_money_in_a_rename_needs_two_approvals(fx):
    got, cs = _cs(fx, {P4: {"status": "change", "rename": "Refund of charges", "note": ""}})
    p = curator.propose(cs, decisions=got["decisions"], skill={"version": "t", "text": ""})
    assert p["tier"] == "high"
    store.approve(p["id"], OWNER)
    learning.apply_approved(root_for=lambda p: fx["root"])
    assert store.get(p["id"])["status"] == "proposed"
    store.approve(p["id"], ADMIN2)
    learning.apply_approved(root_for=lambda p: fx["root"])
    assert store.get(p["id"])["status"] == "committed"


def test_same_change_set_is_not_proposed_twice(fx):
    got, cs = _cs(fx, {P4: merge("device_mapping_x_general")})
    a = curator.propose(cs, decisions=got["decisions"], skill={"version": "t", "text": ""})
    b = curator.propose(cs, decisions=got["decisions"], skill={"version": "t", "text": ""})
    assert a["id"] == b["id"]


def test_committed_decisions_are_the_base_of_the_next_change_set(fx):
    got, cs = _cs(fx, {P4: merge("device_mapping_x_general")})
    p = curator.propose(cs, decisions=got["decisions"], skill={"version": "t", "text": ""})
    store.approve(p["id"], OWNER)
    learning.apply_approved(root_for=lambda p: fx["root"])
    got2, cs2 = _cs(fx, {P4: merge("device_mapping_x_general")})           # the same save again
    assert cs2["changes"] == [] and cs2["decided"] == []


# ------------------------------------------------------------------ suggestions and measures

def test_normalise_fixes_what_the_model_got_wrong(fx):
    raw = [{"id": P1, "decision": "merge_existing", "into": "nope"},
           {"id": P2, "decision": "merge_proposed", "group": "solo"},
           {"id": P3, "decision": "weird"},
           {"id": "unknown_leaf", "decision": "new"}]
    out, problems = curator.normalise(raw, fx["t"])
    by = {s["id"]: s for s in out}
    assert by[P1]["decision"] == "new" and by[P2]["decision"] == "new" and by[P3]["decision"] == "new"
    assert any("no suggestion" in p for p in problems) and any("unknown_leaf" in p for p in problems)


def test_structure_match_same_card_and_same_group():
    exp = {"a": {"decision": "merge_existing", "into": "x_general", "into_card": "x"},
           "b": {"decision": "merge_proposed", "group_members": ["b", "c", "d"]},
           "c": {"decision": "new"}, "d": {"decision": "drop"}}
    got = {"a": {"decision": "merge_existing", "into": "x_other", "into_card": "x"},     # same card: match
           "b": {"decision": "merge_proposed", "group_members": ["b", "c"]},            # 2/3 overlap: match
           "c": {"decision": "merge_proposed", "group_members": ["c", "z"]},            # wrong kind
           "d": {"decision": "drop"}}
    m = curator.structure_match(got, exp)
    assert m["structure_match"] == 0.75 and m["kind_match"] == 0.75


def test_suggest_uses_the_drafter_and_adds_evidence(fx):
    def drafter(system, prompt):
        assert "PROPOSED leaves" in prompt and "skill v" in system
        return {"suggestions": [{"id": P2, "decision": "merge_proposed", "group": "orders", "group_label": "Orders"},
                                {"id": P3, "decision": "merge_proposed", "group": "orders", "group_label": "Orders"},
                                {"id": P1, "decision": "merge_existing", "into": "wallet_withdrawal_general"},
                                {"id": P4, "decision": "new"}, {"id": P5, "decision": "drop"}],
                "summary": "ok"}, "fake"
    out = curator.suggest(fx["t"], {}, drafter, {"version": "9", "text": ""})
    by = {s["id"]: s for s in out["suggestions"]}
    assert by[P2]["evidence"]["group_members"] == [P2, P3]
    assert by[P1]["evidence"]["target_card"] == "wallet_withdrawal"
    assert out["problems"] == []


def test_curator_never_writes_cards_itself():
    src = (ROOT / "harness" / "curator.py").read_text()
    assert "write_text" not in "".join(l for l in src.splitlines() if "app/cards" in l)
    assert "GENERATED).write" not in src and "REVIEWED_CARDS).write" not in src


def test_member_only_change_looks_the_same_to_the_agent(fx):
    got, cs = _cs(fx, {P4: merge("device_mapping_x_general")})
    imp = curator.agent_impact(cs, fx["root"], [{"id": "t#1", "card": "training_app_demo"},
                                                {"id": "d#1", "card": "device_mapping_x"}])
    assert imp["agent_view_changed"] == []                       # device_mapping_x: only members changed
    assert imp["gone_for_agent"] == ["training_app_demo"]        # retired: its card-test case is listed
    assert imp["card_test_cases_on_changed_or_gone_cards"] == ["t#1"]
