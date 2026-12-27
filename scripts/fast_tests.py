"""The whole unit-test suite in parallel (one process per shard, each with its own database).

    .venv/bin/python scripts/fast_tests.py [tests/test_x.py ...]     # default: every file; test_agent.py is split
"""
import collections
import glob
import re
import subprocess
import sys

N_AGENT, WORKERS = 8, 9
files = sys.argv[1:] or sorted(glob.glob("tests/test_*.py"))
jobs = []
for f in files:
    if f.endswith("test_agent.py"):
        out = subprocess.run([sys.executable, "-m", "pytest", "-q", "--collect-only", f], capture_output=True, text=True).stdout
        ids = [x for x in out.splitlines() if "::" in x]
        jobs += [ids[i::N_AGENT] for i in range(N_AGENT)]
    else:
        jobs.append([f])
running, results, queue = [], collections.Counter(), jobs[::-1]
failed = []
while queue or running:
    while queue and len(running) < WORKERS:
        running.append(subprocess.Popen([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                                         *queue.pop()], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True))
    p = running.pop(0)
    out = p.communicate()[0]
    failed += re.findall(r"^(?:FAILED|ERROR) (\S+)", out, re.M)
    for n, k in re.findall(r"(\d+) (passed|failed|errors?|skipped)", out.splitlines()[-1] if out else ""):
        results[k] += int(n)
print(dict(results))
print("\n".join(sorted(failed)))
