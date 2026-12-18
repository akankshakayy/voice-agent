#!/bin/sh
# Deploy Sahayak to indev.eko.in, ONLY after the release gate passes (docs/AGENTIC_ARCHITECTURE.md).
#
#   scripts/deploy.sh            # gate, then (after you type yes) pull + validate + deploy on the server
#   scripts/deploy.sh --gate     # the gate only
#
# The gate (harness/gate.py) blocks on: a new unit-test failure, an agent whose code changed without test results
# for its new version, or a measure worse than the accepted baseline beyond its tolerance. A block emails the admins.
# The server builds from its own ~/voice_agent checkout, so what is deployed is what is pushed: the working tree
# must be clean and pushed. SSH is password-only from .env (Username/Password/port/hostname), never printed.
set -e
cd "$(dirname "$0")/.."

if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    echo "Working tree has uncommitted changes: commit and push first (the server deploys what is pushed)."; exit 1
fi
git fetch -q origin
if [ "$(git rev-parse HEAD)" != "$(git rev-parse '@{u}')" ]; then
    echo "HEAD is not the pushed commit: push first."; exit 1
fi

.venv/bin/python -m harness.gate || { echo "Release gate BLOCKED: not deploying."; exit 1; }
[ "$1" = "--gate" ] && exit 0

printf "Gate passed. Deploy %s to indev.eko.in now? Type yes: " "$(git rev-parse --short HEAD)"
read answer
[ "$answer" = "yes" ] || { echo "Not deployed."; exit 1; }

val() { grep -m1 "^$1" .env | cut -d= -f2- | tr -d '"'"'"' '; }
ASK=$(mktemp) && trap 'rm -f "$ASK"' EXIT
printf '#!/bin/sh\ngrep -m1 "^Password" "%s" | cut -d= -f2- | tr -d "\\"'"'"' "\n' "$PWD/.env" > "$ASK" && chmod 700 "$ASK"
SSH_ASKPASS="$ASK" SSH_ASKPASS_REQUIRE=force DISPLAY=:0 ssh -o PubkeyAuthentication=no -o IdentityAgent=none \
    -p "$(val port)" "$(val Username)@$(val hostname)" \
    "cd ~/voice_agent && git checkout -q main && git pull -q --ff-only && eko-deploy validate rm-voice-agent && eko-deploy deploy rm-voice-agent" \
    < /dev/null
