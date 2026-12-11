"""Read-only inventory of the live data: where recordings, audio, transcripts, reviews, summaries and corrections
are kept, with counts and sizes, plus the real audio length of every RM recording (to find calls cut short).

Nothing here writes to the database or touches a recording. Results go to DATA_DIR/reports/ (JSON + CSV) and a
compact copy to the log, because the container has no shell access. See docs/DATA_LOCATIONS.md.
"""
import csv
import json
import logging
import os
import re
import shutil
import subprocess
import time
from datetime import datetime

from . import db, recordings, stt

log = logging.getLogger("eko.data_report")
SHORT_S = 5.0          # an RM recording with less real audio than this is "under 5 seconds"


def reports_dir() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(db.DB_PATH)), "reports")


def _dir_size(path: str) -> tuple[int, int]:
    """(files, bytes) under path."""
    n = size = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                size += os.path.getsize(os.path.join(root, f))
                n += 1
            except OSError:
                pass
    return n, size


def _mb(b) -> float:
    return round((b or 0) / 1e6, 1)


def inventory() -> dict:
    data_dir = os.path.dirname(os.path.abspath(db.DB_PATH))
    store = recordings.storage_dir()
    out: dict = {"generated_at": datetime.now(recordings.TZ).isoformat(timespec="seconds"),
                 "paths": {"data_dir": data_dir, "database": db.DB_PATH, "audio": store}}

    # Everything in the data volume, folder by folder
    folders = {}
    for name in sorted(os.listdir(data_dir)):
        p = os.path.join(data_dir, name)
        n, size = _dir_size(p) if os.path.isdir(p) else (1, os.path.getsize(p))
        folders[name] = {"files": n, "mb": _mb(size)}
    out["data_volume"] = folders
    du = shutil.disk_usage(data_dir)
    out["disk"] = {"total_gb": round(du.total / 1e9, 1), "free_gb": round(du.free / 1e9, 1)}

    # Audio folders by mode (rm<id>/, dc<id>/, employee<id>/, no-rm/, unknown/)
    audio = {}
    if os.path.isdir(store):
        for name in os.listdir(store):
            kind = re.sub(r"\d+$", "", name) or name
            n, size = _dir_size(os.path.join(store, name))
            a = audio.setdefault(kind, {"folders": 0, "files": 0, "mb": 0.0})
            a["folders"] += 1
            a["files"] += n
            a["mb"] = round(a["mb"] + _mb(size), 1)
    out["audio_on_disk"] = audio

    mode = "COALESCE(mode, 'rm')"
    out["by_mode"] = db.q(f"""SELECT {mode} AS mode, COUNT(*) AS recordings, ROUND(SUM(size_bytes) / 1e6, 1) AS mb,
                                ROUND(SUM(duration_sec) / 3600.0, 1) AS hours_per_phone,
                                datetime(MIN(COALESCE(started_at, uploaded_at)), 'unixepoch') AS first_call_utc,
                                datetime(MAX(COALESCE(started_at, uploaded_at)), 'unixepoch') AS last_call_utc
                             FROM recordings GROUP BY 1 ORDER BY 1""")
    out["by_status"] = db.q(f"SELECT {mode} AS mode, status, COUNT(*) AS n FROM recordings GROUP BY 1, 2 ORDER BY 1, 2")
    out["by_call_type"] = db.q(f"""SELECT {mode} AS mode, COALESCE(call_type, 'rm') AS call_type, COUNT(*) AS n
                                  FROM recordings GROUP BY 1, 2 ORDER BY 1, 2""")

    # Where the transcript came from. stt_json holds the speech-to-text result; Sarvam ones carry provider "sarvam|…"
    out["transcript_source"] = db.q(f"""
        SELECT {mode} AS mode,
               CASE WHEN json_extract(stt_json, '$.provider') LIKE 'sarvam|%' THEN 'sarvam'
                    WHEN stt_json IS NULL OR stt_json = '' THEN 'no stt_json'
                    ELSE 'older (' || COALESCE(json_extract(stt_json, '$.model'), json_extract(stt_json, '$.stt'),
                                               json_extract(stt_json, '$.provider'), '?') || ')' END AS source,
               SUM(COALESCE(json_array_length(transcript_json), 0) > 0) AS with_transcript,
               COUNT(*) AS n
        FROM recordings GROUP BY 1, 2 ORDER BY 1, 2""")
    out["sarvam_cached_but_not_shown"] = db.q(f"""
        SELECT {mode} AS mode, COUNT(*) AS n FROM recordings
        WHERE instr(COALESCE(stt_json, ''), '"provider": "sarvam|') > 0 AND status != 'done' GROUP BY 1""")

    # The LLM steps: review (intent, slots, issue line, short summary) and the detailed summary (report_md)
    out["review"] = db.q(f"""SELECT {mode} AS mode, COALESCE(model, '(none)') AS review_model, COUNT(*) AS n,
                               SUM(intent IS NOT NULL AND intent != '') AS with_intent,
                               SUM(summary IS NOT NULL AND summary != '') AS with_summary
                            FROM recordings GROUP BY 1, 2 ORDER BY 1, 3 DESC""")
    out["detailed_summary"] = db.q(f"""SELECT {mode} AS mode, COALESCE(report_model, '(none)') AS summary_model,
                                         COUNT(*) AS n, SUM(report_md IS NOT NULL AND report_md != '') AS with_text,
                                         SUM(report_error IS NOT NULL) AS with_error
                                      FROM recordings GROUP BY 1, 2 ORDER BY 1, 3 DESC""")
    out["corrections"] = db.q(f"""SELECT {mode} AS mode,
                                    SUM(transcript_edited_at IS NOT NULL) AS transcript_corrected,
                                    SUM(checked_at IS NOT NULL) AS transcript_checked,
                                    SUM(issue_checked_at IS NOT NULL) AS issue_checked,
                                    SUM(edited_at IS NOT NULL) AS review_edited,
                                    SUM(removed_json IS NOT NULL AND removed_json NOT IN ('', '[]')) AS lines_removed
                                 FROM recordings GROUP BY 1 ORDER BY 1""")
    out["handoffs"] = db.q(f"""SELECT {mode} AS mode, SUM(prachi_api_sent_at IS NOT NULL) AS sent_to_prachi,
                                 SUM(mansi_api_sent_at IS NOT NULL) AS sent_to_mansi_api,
                                 COUNT(*) AS n FROM recordings GROUP BY 1 ORDER BY 1""")
    try:
        out["employee_autogmap"] = db.q("""SELECT COALESCE(autogmap_status, '(none)') AS autogmap_status, COUNT(*) AS n
                                           FROM recordings WHERE mode='employee' GROUP BY 1""")
    except Exception as e:                       # older databases without the column
        out["employee_autogmap"] = str(e)
    out["employee_processing"] = db.q("""SELECT status, summary, SUM(COALESCE(json_array_length(transcript_json), 0) > 0)
                                           AS with_transcript, SUM(report_md IS NOT NULL) AS with_detailed_summary,
                                           COUNT(*) AS n
                                        FROM recordings WHERE mode='employee' GROUP BY 1, 2""")
    out["column_sizes_mb"] = db.q("""SELECT ROUND(SUM(LENGTH(transcript_json)) / 1e6, 1) AS transcript_json,
                                       ROUND(SUM(LENGTH(stt_json)) / 1e6, 1) AS stt_json,
                                       ROUND(SUM(LENGTH(report_md)) / 1e6, 1) AS report_md,
                                       ROUND(SUM(LENGTH(slots_json)) / 1e6, 1) AS slots_json
                                    FROM recordings""", one=True)
    tables = [r["name"] for r in db.q("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    out["table_rows"] = {t: db.q(f'SELECT COUNT(*) AS n FROM "{t}"', one=True)["n"] for t in tables}
    return out


_TIME = re.compile(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)")
_DUR = re.compile(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)")


def _secs(hms) -> float | None:
    return round(int(hms[0]) * 3600 + int(hms[1]) * 60 + float(hms[2]), 2) if hms else None


def audio_seconds(path: str, ffmpeg: str) -> tuple[float | None, float | None, str]:
    """(real audio seconds, seconds the file header claims, error). Real = the timestamp of the last audio packet,
    found by copying the stream to nowhere (no decoding, fast). The header can claim the full call even when the
    phone saved only a second or two, so it isn't trusted."""
    try:
        p = subprocess.run([ffmpeg, "-nostdin", "-hide_banner", "-i", path, "-map", "0:a:0", "-c", "copy",
                            "-f", "null", "-"], capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return None, None, "timeout"
    err = p.stderr or ""
    times = _TIME.findall(err)
    real = _secs(times[-1]) if times else None
    dur = _DUR.search(err)
    header = _secs(dur.groups()) if dur else None
    if real is None and p.returncode:
        return None, header, (err.strip().splitlines() or ["ffmpeg failed"])[-1][:200]
    return real, header, ""


def rm_audio_lengths() -> tuple[list[dict], dict]:
    """Every RM-mode recording with its measured audio length. Returns (rows, counts)."""
    ffmpeg = stt.ffmpeg()
    store = recordings.storage_dir()
    rows = db.q("""SELECT r.id, r.rm_id, m.name AS rm, r.device_id, r.started_at, r.uploaded_at, r.duration_sec,
                          r.size_bytes, r.status, r.file_path, r.prachi_api_sent_at, r.prachi_status,
                          r.transcript_edited_at, r.checked_at, r.issue_checked_at, r.edited_at
                   FROM recordings r LEFT JOIN rms m ON m.id = r.rm_id
                   WHERE COALESCE(r.mode, 'rm') = 'rm' ORDER BY r.id""")
    out = []
    for r in rows:
        path = os.path.join(store, r["file_path"] or "")
        if not r["file_path"] or not os.path.exists(path):
            real, header, err = None, None, "file missing"
        elif not ffmpeg:
            real, header, err = None, None, "no ffmpeg"
        else:
            real, header, err = audio_seconds(path, ffmpeg)
        when = r["started_at"] or r["uploaded_at"]
        out.append({"id": r["id"], "rm_id": r["rm_id"], "rm": r["rm"] or "", "device": r["device_id"] or "",
                    "date": datetime.fromtimestamp(when, recordings.TZ).strftime("%Y-%m-%d %H:%M") if when else "",
                    "audio_s": real, "header_s": header, "duration_sec": r["duration_sec"],
                    "size_kb": round((r["size_bytes"] or 0) / 1000, 1), "status": r["status"],
                    "sent_to_prachi": "yes" if r["prachi_api_sent_at"] else "no",
                    "prachi_status": r["prachi_status"] or "",
                    "person_corrected_or_checked": "yes" if any(r[k] for k in ("transcript_edited_at", "checked_at",
                                                                              "issue_checked_at", "edited_at")) else "no",
                    "error": err})
    short = [x for x in out if x["audio_s"] is not None and x["audio_s"] < SHORT_S]
    counts = {"rm_recordings": len(out), "measured": sum(x["audio_s"] is not None for x in out),
              "not_measured": sum(x["audio_s"] is None for x in out),
              "under_5s": len(short),
              "under_5s_but_duration_sec_5s_or_more": sum((x["duration_sec"] or 0) >= SHORT_S for x in short),
              "under_5s_sent_to_prachi": sum(x["sent_to_prachi"] == "yes" for x in short),
              "under_5s_person_corrected_or_checked": sum(x["person_corrected_or_checked"] == "yes" for x in short),
              "under_5s_by_status": {s: sum(x["status"] == s for x in short) for s in sorted({x["status"] for x in short})},
              "under_5s_by_rm": {k: sum(x["rm"] == k for x in short) for k in sorted({x["rm"] for x in short})},
              "under_1s": sum(x["audio_s"] < 1 for x in short)}
    return out, counts


def run() -> dict:
    """Build both reports, save them under DATA_DIR/reports/ and log them (the only window into the container)."""
    t0 = time.time()
    os.makedirs(reports_dir(), exist_ok=True)
    stamp = datetime.now(recordings.TZ).strftime("%Y%m%d-%H%M%S")
    inv = inventory()
    rows, counts = rm_audio_lengths()
    inv["rm_audio"] = counts
    with open(os.path.join(reports_dir(), f"inventory-{stamp}.json"), "w", encoding="utf-8") as f:
        json.dump(inv, f, ensure_ascii=False, indent=1)
    with open(os.path.join(reports_dir(), f"rm_audio_lengths-{stamp}.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]) if rows else ["id"])
        w.writeheader()
        w.writerows(rows)
    log.info("DATA_REPORT inventory %s", json.dumps(inv, ensure_ascii=False, default=str))
    # `eko-deploy logs` shows only the first 256 KB of a release's log, so the list goes out compact, 40 per line
    devices = {d: i for i, d in enumerate(sorted({x["device"] for x in rows}), 1)}
    log.info("DATA_REPORT rm_short_devices %s", json.dumps({i: d for d, i in devices.items()}))
    log.info("DATA_REPORT rm_short_fields id|rm_id|device_no|date|audio_s|duration_sec|status|sent_to_prachi|"
             "person_corrected_or_checked|error")
    short = [x for x in rows if x["audio_s"] is not None and x["audio_s"] < SHORT_S or x["error"]]
    for i in range(0, len(short), 40):
        log.info("DATA_REPORT rm_short %s", ";".join(
            f"{x['id']}|{x['rm_id']}|{devices[x['device']]}|{x['date']}|{x['audio_s']}|{x['duration_sec']}|"
            f"{x['status']}|{x['sent_to_prachi'][0]}|{x['person_corrected_or_checked'][0]}|{x['error'][:40]}"
            for x in short[i:i + 40]))
    log.info("DATA_REPORT done in %.0fs, saved in %s (%s)", time.time() - t0, reports_dir(), stamp)
    return inv


def run_safely():
    try:
        run()
    except Exception:
        log.exception("DATA_REPORT failed")
