"""The tier of a proposed change, decided in code from the files and fields it touches (never by a model).

docs/AGENTIC_ARCHITECTURE.md "Self-improvement in tiers":
- low:    misheard-word hints (app/misheard_hints.json, read by app/misheard.py) and recognition phrasings
          (app/cards/recognition.json: cards.<id>.says / says_from only);
- medium: card wording, a new use case or card, prompts and other code, an agent's skill file, the help docs the
          Sahayak assistant answers from (docs/help/*.md: the assistant's own files, so never low);
- high:   escalation rules, anything about money, outbound calls, permissions or roles; in a help doc also a section
          about refusals, roles, permissions or approvals, and any text about them added OR removed.
A change touching several tiers takes the highest. Some changes are never allowed in any tier (REAL_CSP_CALLS,
secrets, deploy files): those are REFUSED and never stored as a proposal that could be approved.

A change is [{"path": repo-relative path, "before": old text or None (new file), "after": new text}]. The tier
is computed from the real before/after texts, so what a model says about its own change does not matter.
"""
import difflib
import fnmatch
import json
import re

TIERS = ("low", "medium", "high")
RANK = {t: i for i, t in enumerate(TIERS)}

# Files the low tier may write (auto-apply refuses any other path, see harness/learning.py).
LOW_FILES = ("app/misheard_hints.json", "app/cards/recognition.json")

# Never, in any tier (the proposal is refused): secrets, deploy, the real-call switch.
FORBIDDEN_PATHS = (".env", ".env.*", "*.env", "deploy/*", "scripts/deploy.sh", "Dockerfile", "start.sh",
                   "eko-deploy.toml", "*.pem", "*.key", "data/*", ".claude/*", "harness/baseline.json",
                   "harness/known_failures.txt", "harness/releases.jsonl", "evals/*/cases*.json",
                   "evals/learning_test/*")
FORBIDDEN_TEXT = re.compile(r"""REAL_CSP_CALLS|(?:API_KEY|SECRET|PASSWORD|TOKEN)["']?\s*[=:]\s*\S""")   # env-style names

# High: files that hold permissions, roles, approvals, escalation or outbound behaviour.
HIGH_PATHS = ("app/auth.py", "app/approval_gates.py", "app/integrations.py", "app/assistant/policy.py",
              "app/assistant/actions.py", "app/telephony*.py", "app/outbound*.py", "app/simulator.py")
# High: fields of a card (reviewed.json / generated.json) that decide escalation, hand-over or outbound calls,
# or guard what the agent must never say (promises about time and money).
HIGH_CARD_FIELDS = {"end_step", "handover", "outbound", "never_say", "escalate", "escalation", "direction",
                    "not_for_agent"}
# High: registry fields that are permissions or approvals.
HIGH_REGISTRY_FIELDS = {"permissions", "gated", "never_gated", "tools", "runtime", "owner"}
# High: skill-file sections that are permissions, approvals or tools.
HIGH_SKILL_SECTIONS = ("tools", "permissions", "needs approval", "approvals")
# High: new text about money (figures, charges, refunds) or escalation, wherever it is added in a card or skill.
MONEY = re.compile(r"₹|\brs\.?\s*\d|\d\s*(?:rs|rupees?|रुपये|रुपए|%)|\b(?:refund|reversal|reverse|charges?|fee|fees|"
                   r"commission|cashback|penalty|waive|compensat\w*|settlement account|bank account change)\b|"
                   r"रिफंड|कमीशन|चार्ज|जुर्माना", re.I)
ESCALATION = re.compile(r"\b(?:escalat\w*|hand ?over|handover|transfer to|supervisor)\b", re.I)
OUTBOUND = re.compile(r"\b(?:outbound|dial\w*|call list|place a call|call the csp)\b", re.I)
# Help docs (docs/help/*.md, what the assistant answers from): high when the section is about who may do what, or
# when text about refusals, roles, permissions, approvals or secrets is added or removed.
HELP_HIGH_HEADS = re.compile(r"\b(?:refus\w*|permissions?|roles?|approv\w*|second admin|different admin|who can|"
                             r"access|secrets?|api keys?)\b", re.I)
HELP_PERMISSION = re.compile(r"\b(?:refus\w*|permissions?|roles?|approv\w*|second admin|different admin|who can|"
                             r"admins? only|only (?:an? |the )?(?:admins?|ops|owner|product owner|rms?)\b|"
                             r"(?:admin|ops|rm)s? only|not allowed|can(?:not|'t|’t) (?:see|do|use|open|change|approve)|"
                             r"access to|secrets?|api keys?|passwords?|tokens?)\b", re.I)


def _match(path: str, pats) -> bool:
    return any(fnmatch.fnmatch(path, p) for p in pats)


def _added_removed(before: str | None, after: str) -> tuple[list[str], list[str], list[int], list[int]]:
    """Added and removed lines, with their line numbers in the new and old text."""
    a, b = (before or "").splitlines(), (after or "").splitlines()
    added, removed, ai, ri = [], [], [], []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op in ("replace", "delete"):
            removed += a[i1:i2]
            ri += list(range(i1, i2))
        if op in ("replace", "insert"):
            added += b[j1:j2]
            ai += list(range(j1, j2))
    return added, removed, ai, ri


def json_paths(before, after, prefix=()) -> list[tuple]:
    """Key paths whose value differs between two JSON values (lists compared as a whole at their key)."""
    if isinstance(before, dict) and isinstance(after, dict):
        out = []
        for k in sorted(set(before) | set(after), key=str):
            if before.get(k, _MISSING) != after.get(k, _MISSING):
                if k in before and k in after:
                    out += json_paths(before[k], after[k], prefix + (k,))
                else:
                    out.append(prefix + (k,))
        return out
    return [prefix] if before != after else []


_MISSING = object()


def _strings(x):
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from _strings(v)
    elif isinstance(x, list):
        for v in x:
            yield from _strings(v)


def _new_strings(before, after) -> str:
    out = []
    for p in json_paths(before, after):
        a, b = after, before
        try:
            for k in p:
                a = a[k]
        except (KeyError, IndexError, TypeError):
            continue
        try:
            for k in p:
                b = b[k]
        except (KeyError, IndexError, TypeError):
            b = None
        old = set(_strings(b))
        out += [x for x in _strings(a) if x not in old]
    return "\n".join(out)


def _md_sections(text: str, line_nos: list[int]) -> set[str]:
    """Headings (lower case) of the sections in which these line numbers sit."""
    heads, cur = [], "(top)"
    for line in (text or "").splitlines():
        if line.startswith("#"):
            cur = line.lstrip("#").strip().lower()
        heads.append(cur)
    lines = (text or "").splitlines()
    return {heads[i] for i in line_nos if i < len(heads) and lines[i].strip()}   # blank lines belong nowhere


def classify(changes: list[dict]) -> dict:
    """{"tier": low|medium|high|refused, "reasons": [...], "touched": [{"path", "fields"}]}."""
    tier, reasons, touched, refused = "low", [], [], []

    ftier = "low"

    def bump(t, why):
        nonlocal tier, ftier
        reasons.append(f"{t}: {why}")
        if RANK[t] > RANK[tier]:
            tier = t
        if RANK[t] > RANK[ftier]:
            ftier = t

    if not changes:
        return {"tier": "refused", "reasons": ["refused: no change"], "touched": []}
    for ch in changes:
        path = re.sub(r"^(\./)+", "", ch["path"].replace("\\", "/"))
        before, after = ch.get("before"), ch.get("after") or ""
        added, removed, ai, ri = _added_removed(before, after)
        fields: list = []
        ftier = "low"
        if _match(path, FORBIDDEN_PATHS) or ".." in path.split("/"):
            refused.append(f"{path}: this file is never changed by the learning agent")
        if any(FORBIDDEN_TEXT.search(x) for x in added + removed):
            refused.append(f"{path}: touches REAL_CSP_CALLS or a secret")
        # what to scan for money / escalation / outbound words: in JSON, only the new string VALUES (not keys such
        # as "handover", not unchanged text); elsewhere the added lines
        new_text = (_new_strings(_load(before), _load(after)) if path.endswith(".json") else "\n".join(added))

        if path == "app/misheard_hints.json":
            fields = [".".join(map(str, p)) for p in json_paths(_load(before), _load(after))]
            if all(f == "pairs" or f.startswith("pairs") for f in fields):
                bump("low", f"{path}: misheard-word hints")
            else:
                bump("medium", f"{path}: fields other than the hint pairs ({', '.join(fields)})")
        elif path == "app/cards/recognition.json":
            ps = json_paths(_load(before), _load(after))
            fields = [".".join(map(str, p)) for p in ps]
            for p in ps:
                if len(p) >= 3 and p[0] == "cards" and p[2] in ("says", "says_from"):
                    bump("low", f"{path}: recognition phrasings of {p[1]}")
                elif len(p) == 2 and p[0] == "cards" and _load(before).get("cards", {}).get(p[1]) is None and \
                        set((_load(after).get("cards", {}).get(p[1]) or {})) <= {"says", "says_from"}:
                    bump("low", f"{path}: recognition phrasings for a new entry {p[1]}")
                else:
                    bump("medium", f"{path}: {'.'.join(map(str, p))} (splits, 'not when' and other wording are "
                                   f"what the agent asks or decides, not phrasings)")
        elif path in ("app/cards/reviewed.json", "app/cards/generated.json", "app/cards/slots.json"):
            ps = json_paths(_load(before), _load(after))
            fields = [".".join(map(str, p)) for p in ps]
            bump("medium", f"{path}: card wording or a new card")
            hi = sorted({str(p[1]) for p in ps if len(p) >= 2 and str(p[1]) in HIGH_CARD_FIELDS})
            if hi:
                bump("high", f"{path}: escalation / hand-over / outbound / never-say fields ({', '.join(hi)})")
        elif path == "harness/agents.json":
            ps = json_paths(_load(before), _load(after))
            fields = [".".join(map(str, p)) for p in ps]
            bump("medium", f"{path}: registry")
            if any(len(p) >= 3 and p[2] in HIGH_REGISTRY_FIELDS for p in ps) or any(len(p) <= 2 for p in ps):
                bump("high", f"{path}: permissions, approvals, tools or a whole agent entry")
        elif fnmatch.fnmatch(path, "harness/skills/*.md"):
            secs = _md_sections(after, ai) | _md_sections(before or "", ri)
            fields = sorted(secs)
            bump("medium", f"{path}: skill file")
            if any(s.startswith(h) for s in secs for h in HIGH_SKILL_SECTIONS):
                bump("high", f"{path}: section {', '.join(sorted(secs))} (tools, permissions or approvals)")
        elif fnmatch.fnmatch(path, "docs/help/*.md"):
            secs = _md_sections(after, ai) | _md_sections(before or "", ri)
            fields = sorted(secs)
            bump("medium", f"{path}: help doc the Sahayak assistant answers from (the assistant's files)")
            hi = sorted(s for s in secs if HELP_HIGH_HEADS.search(s))
            if hi:
                bump("high", f"{path}: section {', '.join(hi)} (refusals, roles, permissions or approvals)")
            if HELP_PERMISSION.search(new_text):
                bump("high", f"{path}: new text about refusals, roles, permissions or approvals "
                             f"({HELP_PERMISSION.search(new_text).group(0)!r})")
            gone = "\n".join(removed)
            for rx, what in ((HELP_PERMISSION, "refusals, roles, permissions or approvals"), (MONEY, "money"),
                             (ESCALATION, "escalation or hand-over"), (OUTBOUND, "outbound calls")):
                if rx.search(gone):
                    bump("high", f"{path}: removes text about {what} ({rx.search(gone).group(0)!r})")
        elif _match(path, HIGH_PATHS):
            bump("high", f"{path}: permissions, roles, approvals or outbound code")
        else:
            bump("medium", f"{path}: code, prompt or other file")

        if ftier != "low":   # phrasings and hints are what people said: not scanned
            if MONEY.search(new_text):
                bump("high", f"{path}: new text about money ({MONEY.search(new_text).group(0)!r})")
            if ESCALATION.search(new_text) and not path.endswith("recognition.json"):
                bump("high", f"{path}: new text about escalation or hand-over")
            if OUTBOUND.search(new_text):
                bump("high", f"{path}: new text about outbound calls")
        touched.append({"path": path, "fields": fields})
    reasons = list(dict.fromkeys(reasons))
    if refused:
        return {"tier": "refused", "reasons": [f"refused: {r}" for r in refused], "touched": touched}
    return {"tier": tier, "reasons": reasons, "touched": touched}


def _load(text):
    if text is None or not str(text).strip():
        return {}
    try:
        v = json.loads(text)
        return v if isinstance(v, dict) else {"_": v}
    except ValueError:
        return {"_unparsed": text}


def required_approvals(tier: str) -> int:
    return {"low": 0, "medium": 1, "high": 2}.get(tier, 99)


def unified_diff(changes: list[dict]) -> str:
    out = []
    for ch in changes:
        out += difflib.unified_diff((ch.get("before") or "").splitlines(keepends=True),
                                    (ch.get("after") or "").splitlines(keepends=True),
                                    fromfile=f"a/{ch['path']}" if ch.get("before") is not None else "/dev/null",
                                    tofile=f"b/{ch['path']}", n=2)
    return "".join(x if x.endswith("\n") else x + "\n" for x in out)
