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
Data lives outside the project folder: `~/eko-sahayak-private/data` (`data` in the project is a link to it) and `~/eko-sahayak-private/data-from-other-folders`. Docs say *where* a secret is kept, never what it is.

## Which database is the real one
**The live database on the server is the only source of truth**: `EKO_DB_PATH` in the app's container (`/app/data`, the persistent
`data` volume of `rm-voice-agent` on indev.eko.in). Counted there on 27 Dec 2026: **595 CSPs = 535 real (`source='kb'`) + 60 test
(`source='synthetic'`), 9 DCs, 3 RMs, 874 allowed numbers** (`allowed_numbers`: who DCs may call. Not a count of CSPs).

- Ask it read-only through the live app: `GET /api/csps`, `/api/dcs`, `/api/allowed-numbers` with the laptop's analysis key.
- `data/eko_agent.db` on a laptop is a **test copy**: 60 synthetic and 15 demo CSPs, no real ones. Never quote its counts as Sahayak's.
- `data/backup*` and `data/backups/*` are old snapshots; `data/**/scratch*.db` are throw-away test copies.
- Any count given to someone names the database, the table and column, and says whether it is rows or distinct values.

**Guards.** Run `deploy/install-hooks.sh` once per clone: every commit and push is checked (`deploy/check_commit.py`).
Never go around it with `--no-verify`. A false alarm is fixed in the script's own list, with a reason.
Before a push: `python3 deploy/check_commit.py all`.

**If something slipped through:** change the password or key first, then tell the owner. History is rewritten only with
the owner's explicit yes, after a full backup.
