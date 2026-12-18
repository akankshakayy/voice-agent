"""Traces for agent runs outside the live call path (reviews, grounding, judges, offline jobs): one JSON line per
LLM request with agent, version, model, time and whether it worked. Inputs are kept by reference (a call id), never
as call text, so traces can leave the laptop. data/harness/traces/<agent>.jsonl (the voice agent keeps its per-turn
traces in the database: app/telemetry.py).
"""
import json
import os
import time

from . import ROOT

DIR = ROOT / "data" / "harness" / "traces"


def record(agent: str, model: str, ms: float, ok: bool, ref: str = "", note: str = "", **extra):
    try:
        from .versions import version
        ver = version(agent)
    except Exception:  # noqa: BLE001 - an agent not in the registry still gets traced
        ver = ""
    DIR.mkdir(parents=True, exist_ok=True)
    row = {"ts": round(time.time(), 1), "agent": agent, "version": ver, "model": model, "ms": round(ms),
           "ok": ok, "ref": ref, "note": note[:200], "pid": os.getpid(), **extra}
    with open(DIR / f"{agent}.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
