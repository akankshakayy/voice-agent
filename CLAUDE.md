# Eko Sahayak: rules for anyone (person or agent) working in this repo

## GitHub gets code only
This repo is **public**. Treat every commit as public, forever: a later delete does not remove it.

Never commit:
- databases (`*.db`, `*.sqlite`), exports, spreadsheets, CSVs of real data
- recordings, transcripts, call summaries, or lines copied from real calls
- logs with personal data
- secrets: `.env`, API keys, tokens, passwords, SSH details with a password
- real names or phone numbers of CSPs, DCs, RMs, employees or customers, also in docs, tests and commit messages

In examples and tests use `9876543210`, the test CSPs (`TST01004`, `90000001xx`) and made-up names.
Data lives outside the project folder. Docs say *where* a secret is kept, never what it is.

**Guards.** Run `deploy/install-hooks.sh` once per clone: every commit and push is checked (`deploy/check_commit.py`).
Never go around it with `--no-verify`. A false alarm is fixed in the script's own list, with a reason.
Before a push: `python3 deploy/check_commit.py all`.

**If something slipped through:** change the password or key first, then tell the owner. History is rewritten only with
the owner's explicit yes, after a full backup.
