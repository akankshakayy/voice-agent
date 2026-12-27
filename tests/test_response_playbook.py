"""Every extracted use case is handled, and lookups are spoken by the app, never by the model."""
import json
import pathlib

from app import agent, cards, control, lookups

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_every_card_is_handled_and_has_the_four_parts():
    allc = cards.load()
    assert len(allc) == 50 and not [c for c in allc if allc[c].get("not_for_agent")]
    for cid, c in allc.items():
        assert cards.details(c), f"{cid}: nothing to ask"
        assert c.get("end_step") and (c.get("end_note") or c.get("how")), f"{cid}: nothing to say at the end"
        assert c.get("look_up"), f"{cid}: nothing to look up"
        assert all(n in lookups.LOOKUPS for n in c["look_up"])


def test_held_facts_never_reach_the_prompt():
    pb = json.loads((ROOT / "app/cards/playbook.json").read_text())["cards"]
    for cid, p in pb.items():
        c = cards.get(cid)
        text = control.instructions(c, {}, {}, control.plan(c, {}, {}), "hi")
        for f in p["held_facts"]:
            assert f not in text
        for line in p["say"]:
            assert line in text


def test_tokens_are_filled_by_the_app():
    found = {"SLAB_STATUS": "इस महीने अभी कोई slab नहीं बना है।"}
    assert lookups.fill("ठीक है जी। {{SLAB_STATUS}}। और कुछ?", found) == "ठीक है जी। इस महीने अभी कोई slab नहीं बना है। और कुछ?"
    assert "{{" not in lookups.fill("जी। {{TICKET_STATUS}}.", {})


def test_ticket_reference_is_told_from_amounts_and_transaction_ids():
    r = agent._ticket_ref
    assert r("मेरा ticket number 782341 है, क्या हुआ") == "782341"
    assert r("complaint TKT-458213 का क्या हुआ") == "TKT-458213"
    assert r("transaction ID 482913577 है") is None
    assert r("25000 रुपये की request डाली थी") is None
    assert r("request डाली थी 25000 रुपये की") is None
