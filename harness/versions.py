"""An agent's version: a short hash of the files that make its behaviour (code, prompts, cards), from the registry.
Every test result and trace carries it, so the gate knows which results belong to the code being released.

    .venv/bin/python -m harness.versions          # current version of every agent
"""
import hashlib
import json

from . import ROOT, registry


def version(agent: str) -> str:
    h = hashlib.sha256()
    for f in sorted(registry()[agent].get("files") or []):
        p = ROOT / f
        h.update(f.encode())
        h.update(p.read_bytes() if p.exists() else b"<missing>")
    return h.hexdigest()[:12]


def all_versions() -> dict:
    return {a: version(a) for a, v in registry().items() if v.get("files")}


if __name__ == "__main__":
    print(json.dumps(all_versions(), indent=1))
