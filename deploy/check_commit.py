#!/usr/bin/env python3
"""This repo is PUBLIC and holds code only. Stops a commit or push that carries data, personal details or secrets.

Installed by deploy/install-hooks.sh as the pre-commit and pre-push hook. By hand:
    python3 deploy/check_commit.py staged          what is about to be committed
    python3 deploy/check_commit.py all             every file as it is now
    python3 deploy/check_commit.py range A..B      every line added by these commits, and their messages
Values found are never printed in full.
"""
import re
import subprocess
import sys

DATA_FILE = re.compile(
    r"\.(db|db-\w+|sqlite\w*|xlsx?|xlsm|ods|csv|tsv|jsonl|parquet|docx?|pdf|m4a|mp3|wav|amr|ogg|opus|aac|3gp|webm|pcm|flac|mp4|log|"
    r"zip|gz|tgz|7z|rar|bak|dump|sql|bundle|pem|key|p12|pfx|jks|keystore)$|^data(/|$)|^evals/(audio|results)/|(^|/)\.env($|\.(?!example$))|"
    r"(^|/)(transcripts?|recordings?|exports?)/", re.I)
FILE_OK = {"evals/cases.csv", "harness/releases.jsonl", "harness/deploys.jsonl", "evals/audio/.gitkeep"}   # made-up cases; release notes
SKIP_TEXT = {"evals/insights_test/cases.json", "deploy/check_commit.py"}       # generated people and numbers, checked 27 Dec 2026

PHONE = re.compile(r"(?<![\d.])(?:\+?91[\s-]?|0)?([6-9]\d{4})[\s-]?(\d{5})(?![\d.]*\d)")
# numbers nobody owns: 9876543210 and its like, 90000001xx (test CSPs), long runs of one digit
MADE_UP = re.compile(r"(\d)\1{4}|0?12345|23456|34567|45678|56789|98765|87654|76543|65432|54321|43210")
NUMBERS_OK = {"7731904452", "8991000900", "9123400001", "9123400002", "9123400003", "9123400100", "9123400777", "9988776655"}      # made up, used in tests
AADHAAR = re.compile(r"(?<![\d.])[2-9]\d{3}([\s-])\d{4}\1\d{4}(?!\d)")
AADHAAR_OK = {"456789123456", "412398765432"}                                  # used in the tests
PAN = re.compile(r"(?<![A-Za-z0-9])[A-Z]{3}[ABCFGHJLPT][A-Z]\d{4}[A-Z](?![A-Za-z0-9])")
PAN_OK = {"ABCPD1234E", "ABCDE1234F"}
KEY = re.compile(
    r"gsk_[A-Za-z0-9]{20,}|sk-ant-[\w-]{20,}|sk-[A-Za-z0-9]{32,}|sk_[a-z0-9]{6,}_[A-Za-z0-9]{16,}|AIza[\w-]{30,}|gh[pousr]_[A-Za-z0-9]{30,}|"
    r"github_pat_\w{30,}|AKIA[0-9A-Z]{16}|GOCSPX-[\w-]{20,}|xox[abpr]-[\w-]{10,}|eko(?:up|sk)_[\w-]{20,}|AC[0-9a-f]{32}|"
    r"eyJ[\w-]{20,}\.eyJ[\w-]{20,}|BEGIN [A-Z ]*PRIVATE KEY")
PASSWORD = re.compile(
    r"""(?ix)(?:^|[^\w])[\w-]*(?:password|passwd|pwd|sshpass|secret|api[_-]?key|auth[_-]?token|access[_-]?token)[\w-]*["']?\s*[:=]\s*["']?
    (?P<v>[^\s"'`,;)}<>|]{8,})|sshpass\s+-p\s*["']?(?P<w>[^\s"'$]{6,})|://[^/\s:@"']+:(?P<u>[^/\s@"'${}]{4,})@""")
# a value read from somewhere, or an obvious stand-in, is not a password
NOT_A_VALUE = re.compile(r"[$({\[\\]|^(os|os\.environ|env|getenv|request|self|cfg|config|settings|process|str|none|null|true|false|bool|optional)\b|\.\w+$|"
                         r"^\w+\.\w|example|changeme|change-me|your|placeholder|xxxx|\*\*\*|\.\.\.|removed|temp-password|test|dummy|fake|correct-|"
                         r"^[a-z_]+$|^\d+$|^(new|cur|rest_)\w*[-_.]|^read-only", re.I)


def git(*a) -> str:
    return subprocess.run(["git", *a], capture_output=True, check=True).stdout.decode(errors="ignore")


def look(where: str, line: str) -> list[str]:
    out = []
    for m in PHONE.finditer(line):
        n = m[1] + m[2]
        if not MADE_UP.search(n) and n not in NUMBERS_OK:
            out.append(f"{where}: phone number {n[:2]}xxxxxx{n[-2:]}")
    for m in AADHAAR.finditer(line):
        if re.sub(r"\D", "", m[0]) not in AADHAAR_OK:
            out.append(f"{where}: looks like an Aadhaar number")
    for m in PAN.finditer(line):
        if m[0] not in PAN_OK:
            out.append(f"{where}: looks like a PAN ({m[0][:2]}...)")
    if m := KEY.search(line):
        out.append(f"{where}: looks like a key ({m[0][:6]}...)")
    for m in PASSWORD.finditer(line):
        v = m["v"] or m["w"] or m["u"]
        if not NOT_A_VALUE.search(v):
            out.append(f"{where}: looks like a password or secret ({v[:2]}...)")
    return out


def diff_lines(text: str):
    path, n = "", 0
    for line in text.split("\n"):
        if line.startswith("+++ "):
            path = line[6:].split("\t")[0]
        elif m := re.match(r"@@ -\S+ \+(\d+)", line):
            n = int(m[1]) - 1
        elif line.startswith("+"):
            n += 1
            yield path, n, line[1:]


def check(mode: str, arg: str = "") -> list[str]:
    bad = []
    if mode == "all":
        files = git("ls-files").split("\n")
        lines = ((f, i, t) for f in files if f and f not in SKIP_TEXT for i, t in enumerate(git("show", f":{f}").split("\n"), 1))
    elif mode == "staged":
        files = git("diff", "--cached", "--name-only", "--diff-filter=ACMR").split("\n")
        lines = diff_lines(git("diff", "--cached", "-U0", "--no-color", "--diff-filter=ACMR"))
    else:
        revs = arg.split()
        files = git("log", "--format=", "--name-only", "--diff-filter=ACMR", *revs).split("\n")
        lines = list(diff_lines(git("log", "-p", "-U0", "--no-color", "--format=", "--diff-filter=ACMR", *revs)))
        lines += [("commit message", i, t) for i, t in enumerate(git("log", "--format=%B", *revs).split("\n"), 1)]
    bad += [f"{f}: data files never go to GitHub" for f in sorted(set(files)) if f and DATA_FILE.search(f) and f not in FILE_OK]
    for f, n, t in lines:
        if f not in SKIP_TEXT:
            bad += look(f"{f}:{n}", t)
    return list(dict.fromkeys(bad))


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "staged"
    if mode == "push":                                   # git hands over: local ref, local sha, remote ref, remote sha
        bad = []
        for line in sys.stdin:
            _, new, _, _ = line.split()
            if set(new) != {"0"}:
                bad += check("range", f"{new} --not --remotes=origin")
    else:
        bad = check(mode, " ".join(sys.argv[2:]))
    if bad:
        print("STOPPED: this repo is public, code only (CLAUDE.md).", *["  " + b for b in bad[:40]], sep="\n", file=sys.stderr)
        if len(bad) > 40:
            print(f"  and {len(bad) - 40} more", file=sys.stderr)
        print("Take it out of the commit. Data belongs outside the project folder.", file=sys.stderr)
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
