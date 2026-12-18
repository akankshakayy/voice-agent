"""app/cards/recognition.json: split questions work by voice (at most 2 options per step, every option ends in a real
card or a real next step) and the open-ticket-first rule reaches the agent's menu."""
from app import cards


def _rec():
    import json
    return json.loads((cards.DIR / "recognition.json").read_text(encoding="utf-8"))


def test_splits_two_options_and_valid_targets():
    known = cards.load()
    for sp in _rec()["splits"]:
        steps = sp["steps"]
        assert "1" in steps, sp["id"]
        for k, st in steps.items():
            assert 1 <= len(st["options"]) <= 2, (sp["id"], k)
            assert st["ask_hi"] and st["ask_en"]
            for o in st["options"].values():
                assert ("card" in o) != ("next" in o), (sp["id"], k)
                if "card" in o:
                    assert o["card"] in known, o["card"]
                else:
                    assert o["next"] in steps and o["next"] != k


def test_recognition_cards_exist_and_phrasings_cite_calls():
    known = cards.load()
    for cid, r in _rec()["cards"].items():
        assert cid in known, cid
        assert len(r.get("says_from") or []) == len(r.get("says") or []), cid


def test_menu_has_open_ticket_rule_and_splits():
    m = cards.menu()
    assert "OPEN TICKET FIRST" in m and "आपका {category} वाला ticket?" in m
    assert "आपका पैसा अटका है या customer का?" in m
    assert "pending_followup" in m.split("OPEN TICKET FIRST", 1)[1]
