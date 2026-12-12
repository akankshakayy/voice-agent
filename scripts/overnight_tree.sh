#!/usr/bin/env bash
# Step 11 of the 12 Dec demo plan, meant to run overnight (after the A/B test): the use-case extraction on every
# laptop transcript with at least 5 s of speech, then the tree, the learning set, the instruction examples and the
# real-call scorecard cases (DRAFT labels). It never touches the live agent: the playbook is NOT rebuilt here.
#
#   nohup scripts/overnight_tree.sh > data/logs/overnight_tree.log 2>&1 &
set -euo pipefail
cd "$(dirname "$0")/.."
D=data/finetune
KEEP=$D/v67-$(date +%Y%m%d)
mkdir -p "$KEEP" data/logs
# The 67-call tree and dataset stay as they are, to compare against
for f in tree.json tree_review.md learning_set.json instruction_examples.md use_case_guides.json real_cases.csv; do
  [ -f "$D/$f" ] && [ ! -f "$KEEP/$f" ] && cp "$D/$f" "$KEEP/$f"
done
echo "$(date) extraction: $(python3 -c "import json;print(len(json.load(open('$D/all_ids_5s.json'))))") calls"
.venv/bin/python -m finetune.extract_calls --ids $D/all_ids_5s.json --workers 3
echo "$(date) tree"
.venv/bin/python -m finetune.build_tree
.venv/bin/python -m finetune.analyze_patterns
.venv/bin/python -m finetune.build_instructions
.venv/bin/python -m finetune.build_real_cases
echo "$(date) done. Old tree and dataset: $KEEP"
