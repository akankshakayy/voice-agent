"""One cleared real CSP: only that one, only that kind of call, only that day. All made-up data."""
import json
from datetime import datetime

import pytest

from app import agent, one_real, outbound

CSP = {"id": 1, "csp_code": "TST09999", "source": "kb"}


@pytest.fixture
def clear(tmp_path, monkeypatch):
    def do(day=None):
        f = tmp_path / "one.json"
        f.write_text(json.dumps({"csp_code": "TST09999", "name": "Test", "rm": "Asha", "purpose": "slab_target",
                                 "only_on": day or datetime.now(one_real.IST).strftime("%Y-%m-%d"),
                                 "slab": {"last_month": "No Slab", "next": "Slab-2", "done": ["apy", "pmjdy"], "needed": {"pmjjby": 6}}}))
        monkeypatch.setenv("ONE_REAL_CSP", str(f))
    monkeypatch.delenv("REAL_CSP_CALLS", raising=False)
    return do


def blocked(csp, direction="outbound", purpose="slab_target"):
    try:
        agent._check_testable(csp, direction, purpose)
        return False
    except agent.RealCspBlocked:
        return True


def test_only_that_csp_that_call_that_day(clear):
    assert blocked(CSP)
    clear()
    assert not blocked(CSP)
    assert blocked({**CSP, "csp_code": "TST09998"}) and blocked(CSP, "inbound") and blocked(CSP, purpose="support") and blocked(CSP, "", "")
    clear("2020-01-01")
    assert blocked(CSP)


def test_the_app_says_the_given_figures(clear):
    clear()
    line = outbound.opening("slab_target", CSP, "hi")
    assert "Slab-2 के लिए सिर्फ़ 6 PMJJBY और चाहिए" in line and "APY और PMJDY आपके पूरे" in line and line.endswith("पूरे कर पाएँगे?")
    assert one_real.slab_line({**CSP, "csp_code": "TST09998"}) == ""
