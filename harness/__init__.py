"""Shared harness for Sahayak's agents (docs/AGENTIC_ARCHITECTURE.md): registry, versions, traces, release gate."""
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "harness" / "agents.json"


def registry() -> dict:
    return json.loads(REGISTRY.read_text())["agents"]
