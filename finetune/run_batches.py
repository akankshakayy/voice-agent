"""Use-case extraction in batches, in the background, with progress committed after every batch.

Queue: every downloaded RM recording (data/finetune/raw) with at least 5 s of speech (all_ids_5s.json), Sarvam
transcripts first, newest call first. Per batch: extract (cached per call), place new instances into the existing
tree, rewrite docs/USE_CASE_TREE.md, commit and push that file only.

It never competes with the call console: while a console Claude CLI session runs (`--input-format stream-json`)
or data/finetune/PAUSE exists, it waits.

    nohup .venv/bin/python -m finetune.run_batches > data/logs/run_batches.log 2>&1 &
"""
import argparse
import concurrent.futures as cf
import json
import pathlib
import subprocess
import time

from . import build_dataset, place_into_tree, tree_doc
from .extract_calls import OUT, RAW, _safe

IDS_5S = pathlib.Path("data/finetune/all_ids_5s.json")
PAUSE = pathlib.Path("data/finetune/PAUSE")
FAILED = pathlib.Path("data/finetune/extract_failed.json")


def console_busy() -> bool:
    return PAUSE.exists() or subprocess.run(["pgrep", "-f", "input-format stream-json"],
                                            capture_output=True).returncode == 0


def queue() -> tuple[list[int], int]:
    ok = set(json.loads(IDS_5S.read_text()))
    meta = []
    for p in RAW.glob("*.json"):
        d = json.loads(p.read_text())
        meta.append((int(p.stem), bool((d.get("metrics") or {}).get("by_sarvam")), d.get("started_at") or 0))
    short = sum(1 for i, _, _ in meta if i not in ok)
    meta = [m for m in meta if m[0] in ok]
    meta.sort(key=lambda m: (not m[1], -m[2]))
    return [m[0] for m in meta], short


def commit(msg: str):
    docs = [str(tree_doc.DOC), str(build_dataset.DOC)]
    subprocess.run(["git", "add", *docs], check=True)
    if subprocess.run(["git", "diff", "--cached", "--quiet", "--", *docs]).returncode == 0:
        return
    subprocess.run(["git", "commit", "-q", "--only", *docs, "-m",
                    msg + "\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"], check=True)
    subprocess.run(["git", "push", "-q"], check=False)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", type=int, default=30)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--no-commit", action="store_true")
    args = ap.parse_args()
    ids, short = queue()
    failed = json.loads(FAILED.read_text()) if FAILED.exists() else {}
    while True:
        todo = [i for i in ids if not (OUT / f"{i}.json").exists() and failed.get(str(i), {}).get("tries", 0) < 2]
        if not todo:
            break
        while console_busy():
            print(time.strftime("%H:%M:%S"), "console busy or PAUSE set: waiting", flush=True)
            time.sleep(60)
        batch = todo[:args.batch]
        t0 = time.time()
        with cf.ThreadPoolExecutor(args.workers) as ex:
            results = dict(zip(batch, ex.map(_safe, batch)))
        for i, r in results.items():
            if r not in ("ok", "cached"):
                f = failed.setdefault(str(i), {"tries": 0})
                f["tries"] += 1
                f["last"] = r[:300]
                if "limit" in r.lower():
                    print(time.strftime("%H:%M:%S"), "CLI usage limit: waiting 30 min", flush=True)
                    time.sleep(1800)
        FAILED.write_text(json.dumps(failed, indent=1))
        placed = place_into_tree.main()
        done = sum(1 for i in ids if (OUT / f"{i}.json").exists())
        n_failed = sum(1 for v in failed.values() if v["tries"] >= 2)
        tree_doc.STATE.write_text(json.dumps({"done": done, "left": len(ids) - done - n_failed, "failed": n_failed,
                                              "short": short, "at": time.time()}))
        tree_doc.main()
        extracted = sorted(int(p.stem) for p in OUT.glob("*.json"))
        ds = build_dataset.run(extracted, args.workers)
        stats = build_dataset.assemble()
        build_dataset.write_doc(stats, len(extracted))
        print(time.strftime("%H:%M:%S"), f"dataset: {ds}; {stats['train_examples']} train examples, "
              f"{stats['scorecard_cases']} scorecard cases", flush=True)
        ok = sum(1 for r in results.values() if r == "ok")
        print(time.strftime("%H:%M:%S"), f"batch: {ok}/{len(batch)} extracted in {time.time() - t0:.0f} s; "
              f"placed {placed}; total {done}/{len(ids)}", flush=True)
        if not args.no_commit:
            commit(f"DOCS: Use-case tree and training dataset after {done} of {len(ids)} calls extracted")
    print("queue finished", flush=True)


if __name__ == "__main__":
    main()
