"""Help-doc retrieval for the assistant: docs/help/<page>.md split into sections, ranked by word overlap (no
embeddings, no extra service). Every passage carries its citation: 'docs/help/recordings.md#correct-a-summary'."""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[2]
HELP = ROOT / "docs" / "help"
PAGE_DOC = {"/": "home", "/call": "call", "/rm": "rm", "/recordings": "recordings", "/ops": "ops",
            "/harness": "harness", "/metrics-trends": "metrics-trends", "/monitor": "monitor", "/admin": "admin",
            "/users": "users", "/account": "account", "/pending": "account"}
_cache: dict = {}
STOP = set("a an the of to in on for and or is are be it this that what how do does can i my me we you with page "
           "which where when who why from by at as".split())


def _slug(h: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", h.lower()).strip("-")


def sections() -> list[dict]:
    mt = max((p.stat().st_mtime for p in HELP.glob("*.md")), default=0)
    if _cache.get("mt") == mt:
        return _cache["s"]
    out = []
    for p in sorted(HELP.glob("*.md")):
        title = p.stem
        cur = {"doc": p.name, "page": p.stem, "head": "", "text": []}
        for line in p.read_text().splitlines():
            if line.startswith("# "):
                title = line[2:].strip()
                continue
            if line.startswith("## ") or line.startswith("### "):
                if "".join(cur["text"]).strip():
                    out.append(cur)
                cur = {"doc": p.name, "page": p.stem, "head": line.lstrip("#").strip(), "text": []}
                continue
            cur["text"].append(line)
        if "".join(cur["text"]).strip():
            out.append(cur)
        for s in out:
            s.setdefault("title", title)
    for s in out:
        s["body"] = "\n".join(s["text"]).strip()
        s["cite"] = f"docs/help/{s['doc']}" + (f"#{_slug(s['head'])}" if s["head"] else "")
        s["words"] = _words(s["head"] + " " + s["body"] + " " + s["title"])
    _cache.update(mt=mt, s=out)
    return out


# Hinglish question words -> the English the help docs use (round 1: "password bhool gaya" never found "Forgot
# password"); only for the question, never the docs
HINGLISH = {"bhool": "forgot", "bhul": "forgot", "bhula": "forgot", "kyun": "why", "kyon": "why", "kaise": "how",
            "dikhao": "show", "kholo": "open", "badlo": "change", "badalna": "change", "hatao": "delete",
            "jodo": "add", "galat": "wrong", "kab": "when", "kaha": "where", "kahan": "where", "naya": "new",
            "bhejo": "send", "milega": "get", "nahi": "not"}


def _words(t: str, hinglish: bool = False) -> set:
    w = {x for x in re.findall(r"[a-z0-9]+", t.lower()) if x not in STOP and len(x) > 1}
    return w | {HINGLISH[x] for x in w if x in HINGLISH} if hinglish else w


def search(query: str, page_path: str = "", k: int = 5, budget: int = 7000) -> list[dict]:
    """Top sections for the question; the current page's doc gets a small boost. budget is characters."""
    q = _words(query, hinglish=True)
    here = PAGE_DOC.get(page_path)
    scored = []
    for s in sections():
        score = len(q & s["words"]) + (0.5 if s["page"] == here else 0) + 0.8 * len(q & _words(s["head"]))
        if score > 0.5:
            scored.append((score, s))
    out, used = [], 0
    for _, s in sorted(scored, key=lambda x: -x[0])[:k]:
        body = s["body"][:1800]
        if used + len(body) > budget:
            break
        used += len(body)
        out.append({"cite": s["cite"], "page": s["title"], "section": s["head"], "text": body})
    return out


def page_overview(page_path: str) -> str:
    d = PAGE_DOC.get(page_path)
    p = HELP / f"{d}.md" if d else None
    return p.read_text()[:1500] if p and p.exists() else ""
