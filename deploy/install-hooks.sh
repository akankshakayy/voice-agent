#!/bin/sh
# Once per clone: no commit and no push with data, personal details or secrets (deploy/check_commit.py).
set -e
cd "$(git rev-parse --show-toplevel)"
hooks="$(git rev-parse --git-common-dir)/hooks"
cp deploy/check_commit.py "$hooks/check_commit.py"
for h in pre-commit:staged pre-push:push; do
    printf '#!/bin/sh\n# From deploy/install-hooks.sh. The repo is public: code only.\nexec python3 "$(git rev-parse --git-common-dir)/hooks/check_commit.py" %s\n' "${h#*:}" > "$hooks/${h%%:*}"
    chmod +x "$hooks/${h%%:*}"
done
echo "Installed: pre-commit and pre-push checks"
