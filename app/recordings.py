"""Pilot: real RM-CSP call recordings, uploaded every day from the RMs' phones (Eko-issued SIMs).

The uploader app (uploader/) sends the dialer's own recording of every call on the Eko SIM to
POST /api/uploader/recordings a few minutes after each call. Every new file is processed as soon as it
arrives (or once a day, if RECORDINGS_DAILY_AT is set, e.g. 21:00 IST):
  1. transcribed by Sarvam (saaras, Hindi-English codemix), already split by speaker (SARVAM_API_KEY)
  2. masked: Aadhaar, PAN, card, account, phone and OTP/PIN numbers are cut from the text before it is
     stored or sent to the LLM (regex only: numbers spoken as Hindi words get through)
  3. reviewed by the LLM: who said each line (RM or CSP), issue type, details, CSP mood, how it ended,
     how the RM handled it, and a summary
Audio and results stay in data/ (git-ignored). `export` cuts the CSP's opening complaint from each finished
call into draft scorecard cases, for a person to check before they go into evals/cases.csv.

    python -m app.recordings token --rm 4 --label "Shiwani's phone"  # upload token for one RM's phone
    python -m app.recordings token --label "pilot phones"            # shared: each RM picks their name in the app
    python -m app.recordings tokens | revoke 3
    python -m app.recordings process                                # process everything new right now
    python -m app.recordings list
    python -m app.recordings export                                 # draft cases -> evals/candidates.csv
"""
import argparse
import csv
import hashlib
import hmac
import json
import math
import logging
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import call_metrics, db, integrations, llm_chain, llm_engine, misheard, report, sarvam, stt, telemetry, use_cases, voiceprint
from .taxonomy import CATEGORIES, SLOT_LABELS

log = logging.getLogger("eko.recordings")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAX_BYTES = 60 * 1024 * 1024  # Mansi's requirement: max 60 MB per recording
MAX_ATTEMPTS = 3                 # a recording that fails this many runs is marked failed
MAX_PROMPT_CHARS = 9000          # ~3k tokens: fits a Groq free-tier minute with room for the answer
RATE_LIMIT_RETRIES = 3
DAILY_AT = os.environ.get("RECORDINGS_DAILY_AT", "").strip()   # "" = process each recording as it arrives
REVIEW_RETRY_S = 1800            # no usable review: try again in 30 min, then 1 h, 2 h ... at most 6 h apart
REVIEW_MAX_TRIES = 12            # about 2.5 days of tries before it shows as failed (never as done without a review)
RETRY_AFTER_S = 600              # a failed recording waits 10 min, then 20, before its next try
TZ = ZoneInfo(os.environ.get("RECORDINGS_TZ", "Asia/Kolkata"))
AUDIO_EXTS = {"m4a", "mp3", "aac", "amr", "3gp", "ogg", "opus", "wav", "flac", "mp4", "webm"}
DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
SPEAKERS = ["rm", "csp", "other", "unknown"]
RESOLUTIONS = ["resolved_on_call", "follow_up_promised", "escalated", "no_issue", "unclear"]


# A free-tier limit was hit: the recording stays new and is tried again later (quota=True: every free LLM is out
# for the day, so the queue pauses until the first reset). Never counted as a failed try.
RateLimited = llm_chain.RateLimited


def storage_dir() -> str:
    return os.environ.get("RECORDINGS_DIR") or os.path.join(os.path.dirname(os.path.abspath(db.DB_PATH)), "recordings")


# ---------------------------------------------------------------- upload tokens (one per RM phone)
def _h(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


TOKEN_COLS = """t.id, t.rm_id, r.name AS rm_name, t.dc_id, d.name AS dc_name,
                t.employee_id, e.name AS employee_name, t.mode, t.label, t.created_by, t.created_at,
                t.last_used_at, t.revoked_at,
                (SELECT COUNT(*) FROM recordings WHERE token_id=t.id) AS uploads,
                (SELECT MAX(uploaded_at) FROM recordings WHERE token_id=t.id) AS last_upload_at"""


def create_token(rm_id: int | None = None, dc_id: int | None = None, employee_id: int | None = None,
                 label: str = "", created_by: str = "") -> dict:
    """The token itself is returned only here; the database keeps just its hash.
    Exactly one of rm_id, dc_id, or employee_id must be provided. For rm_id, None makes a shared token where
    each RM picks their own name in the app."""

    # Validate that exactly one ID is provided (or rm_id is None for shared RM token)
    ids_provided = sum(1 for id_ in [rm_id, dc_id, employee_id] if id_ is not None)
    if ids_provided > 1:
        raise ValueError("Provide only one of rm_id, dc_id, or employee_id")

    # Determine mode and validate entity exists
    if ids_provided == 0:
        mode = "rm"     # shared RM token
    elif rm_id is not None:
        if not db.q("SELECT id FROM rms WHERE id=?", (rm_id,), one=True):
            raise ValueError("No such RM")
        mode = "rm"
    elif dc_id is not None:
        if not db.q("SELECT id FROM dcs WHERE id=?", (dc_id,), one=True):
            raise ValueError("No such DC")
        mode = "dc"
    else:  # employee_id is not None
        if not db.q("SELECT id FROM employees WHERE id=?", (employee_id,), one=True):
            raise ValueError("No such Employee")
        mode = "employee"

    token = "ekoup_" + secrets.token_urlsafe(24)
    tid = db.x("INSERT INTO upload_tokens(token_hash,rm_id,dc_id,employee_id,mode,label,created_by,created_at) VALUES(?,?,?,?,?,?,?,?)",
               (_h(token), rm_id, dc_id, employee_id, mode, (label or "").strip()[:80], created_by, time.time()))
    sql = f"SELECT {TOKEN_COLS} FROM upload_tokens t LEFT JOIN rms r ON r.id=t.rm_id LEFT JOIN dcs d ON d.id=t.dc_id LEFT JOIN employees e ON e.id=t.employee_id WHERE t.id=?"
    return {**db.q(sql, (tid,), one=True), "token": token}


def list_tokens() -> list[dict]:
    sql = f"SELECT {TOKEN_COLS} FROM upload_tokens t LEFT JOIN rms r ON r.id=t.rm_id LEFT JOIN dcs d ON d.id=t.dc_id LEFT JOIN employees e ON e.id=t.employee_id ORDER BY t.id DESC"
    return db.q(sql)


def revoke_token(token_id: int) -> bool:
    if not db.q("SELECT id FROM upload_tokens WHERE id=? AND revoked_at IS NULL", (token_id,), one=True):
        return False
    db.update("upload_tokens", token_id, revoked_at=time.time())
    return True


def device_for_token(token: str | None) -> dict | None:
    """Get device info from token, including mode-specific fields (DC/Employee)."""
    if not token:
        return None
    dev = db.q("""SELECT t.*, r.name AS rm_name, d.name AS dc_name, e.name AS employee_name
                  FROM upload_tokens t
                  LEFT JOIN rms r ON r.id=t.rm_id
                  LEFT JOIN dcs d ON d.id=t.dc_id
                  LEFT JOIN employees e ON e.id=t.employee_id
                  WHERE t.token_hash=? AND t.revoked_at IS NULL""", (_h(token),), one=True)
    if dev:
        db.update("upload_tokens", dev["id"], last_used_at=time.time())
    return dev


def rms_for_app() -> list[dict]:
    """The RMs the app offers to choose from: id and first name only (no contact details)."""
    return [{"id": r["id"], "name": r["name"]} for r in db.q("SELECT id, name FROM rms ORDER BY name")]


def uploader_rm(device: dict, chosen: int | None) -> int:
    """Which RM an upload belongs to. A personal token decides it (and refuses another RM's name); a shared token
    takes the RM chosen in the app."""
    if device.get("rm_id"):
        if chosen and int(chosen) != device["rm_id"]:
            raise ValueError(f"This phone's upload token belongs to {device['rm_name']}. Ask the admin for your own.")
        return device["rm_id"]
    if not chosen or not db.q("SELECT id FROM rms WHERE id=?", (int(chosen),), one=True):
        raise ValueError("Choose your name (RM) in the app's setup, then try again")
    return int(chosen)


def get_allowed_numbers(dc_id: int) -> list[str]:
    """Allowed numbers for a DC as 10-digit numbers: its own rows plus the shared rows (dc_id NULL)."""
    rows = db.q("""SELECT phone_number FROM allowed_numbers
                   WHERE (dc_id=? OR dc_id IS NULL) AND COALESCE(active, 1)=1""", (dc_id,))
    return sorted({t for t in (_phone_tail(r["phone_number"]) for r in rows) if t})


def _phone_tail(number: str | None) -> str:
    """Last 10 digits: '+91 98765 43210', '09876543210' and '9876543210' are the same number."""
    number = re.sub(r"\.0+$", "", (number or "").strip())  # Excel imports store '9876543210.0'
    return "".join(ch for ch in number if ch.isdigit())[-10:]


def is_allowed_number(dc_id: int, phone_number: str) -> bool:
    """Check if a phone number is in the DC's allowed list (its own rows or the shared ones)."""
    tail = _phone_tail(phone_number)
    if not tail:
        return False
    return any(_phone_tail(n) == tail for n in get_allowed_numbers(dc_id))


def give_dc_consent(dc_id: int) -> str:
    """The DC agreed in the app to share their call recordings. The app sends this token with every upload."""
    token = "ekoct_" + secrets.token_urlsafe(24)
    db.x("INSERT INTO dc_consents(dc_id, consented_at, consent_token) VALUES(?,?,?)", (dc_id, time.time(), token))
    return token


def validate_dc_consent(dc_id: int, consent_token: str) -> bool:
    """Check if DC consent token is valid and not expired."""
    if not consent_token:
        return False
    row = db.q("""SELECT expires_at FROM dc_consents WHERE dc_id=? AND consent_token=? AND used_at IS NULL
                  AND (expires_at IS NULL OR expires_at > ?)""",
               (dc_id, consent_token, time.time()), one=True)
    return bool(row)


# ---------------------------------------------------------------- hand-off to Prachi's CRM
# Every new RM and DC recording goes to Prachi's webhook as soon as it is uploaded (details only, no transcript).
# The feed is off until PRACHI_SEND_FROM is a date (e.g. 2026-11-25; "off" keeps it off); nothing uploaded before it is sent.
PRACHI_URL = os.environ.get("PRACHI_RECORDINGS_URL",
                            "https://indev.eko.in/sbi-relationship-crm/api/v1/webhooks/recordings")
PRACHI_BATCH = 50
PRACHI_LINK_S = 3600          # Prachi downloads the audio as soon as a record arrives
PRACHI_GIVE_UP_S = 86400      # retry timeouts and 5xx for a day, then stop
_prachi = {"paused": ""}      # set on a 401: a wrong secret is not retried until the app restarts with a new one
_prachi_arrived = threading.Event()


def _prachi_secret() -> str:
    return os.environ.get("PRACHI_RECORDING_SECRET", "")


def prachi_send_from() -> float | None:
    raw = os.environ.get("PRACHI_SEND_FROM", "").strip()
    if raw.lower() in ("", "off"):
        return None
    dt = datetime.fromisoformat(raw)
    return (dt if dt.tzinfo else dt.replace(tzinfo=TZ)).timestamp()


def _prachi_sig(rec_id: int, exp: int) -> str:
    return hmac.new(_prachi_secret().encode(), f"{rec_id}.{exp}".encode(), hashlib.sha256).hexdigest()


def prachi_audio_url(rec_id: int, now: float | None = None) -> str:
    """A full https link Prachi can GET without signing in. It stops working after an hour."""
    exp = int((now or time.time()) + PRACHI_LINK_S)
    base = os.environ.get("APP_BASE_URL", "").rstrip("/")
    return f"{base}/api/prachi/recordings/{rec_id}/audio?exp={exp}&sig={_prachi_sig(rec_id, exp)}"


def prachi_audio_ok(rec_id: int, exp: int, sig: str, now: float | None = None) -> bool:
    return bool(_prachi_secret()) and exp >= (now or time.time()) and hmac.compare_digest(sig, _prachi_sig(rec_id, exp))


def _prachi_direction(d: str | None) -> str | None:
    d = (d or "").lower()
    if d in ("in", "incoming", "inbound"):
        return "inbound"
    if d in ("out", "outgoing", "outbound"):
        return "outbound"
    return None


def prachi_record(rec: dict, now: float | None = None, test: bool = False) -> dict | None:
    """One recording in Prachi's format: an RM call carries rm_number, a DC call dc_number.
    None when the staff member's own number is not known (Prachi would reject it)."""
    if rec.get("mode") == "dc":
        field, row = "dc_number", db.q("SELECT phone FROM dcs WHERE id=?", (rec.get("dc_id"),), one=True)
    else:
        field, row = "rm_number", db.q("SELECT phone FROM rms WHERE id=?", (rec.get("rm_id"),), one=True)
    staff = (row or {}).get("phone") or ""
    if not staff.strip():
        return None
    out = {
        "id": ("test_" if test else "") + str(rec["id"]),
        field: staff,
        "other_number": rec.get("other_number") or "",
        "started_at": datetime.fromtimestamp(rec.get("started_at") or rec["uploaded_at"], TZ).isoformat(),
        "duration": int(rec.get("duration_sec") or 0),
        "audio_url": prachi_audio_url(rec["id"], now),
    }
    direction = _prachi_direction(rec.get("direction"))
    if direction:
        out["direction"] = direction
    return out


def post_to_prachi(records: list[dict]):
    import requests
    return requests.post(PRACHI_URL, json=records, headers={"X-Recording-Secret": _prachi_secret()}, timeout=30)


def send_to_prachi(now: float | None = None) -> dict:
    """Send the next batch of RM/DC recordings Prachi hasn't had. Each one ends with Prachi's status for it
    (queued | duplicate | skipped | invalid), or no_staff_number / gave_up from our side."""
    now = now or time.time()
    since = prachi_send_from()
    if not _prachi_secret() or since is None or not os.environ.get("APP_BASE_URL"):
        return {"off": "PRACHI_RECORDING_SECRET, PRACHI_SEND_FROM or APP_BASE_URL is not set"}
    if _prachi["paused"]:
        return {"off": _prachi["paused"]}
    db.x("""UPDATE recordings SET prachi_status='gave_up', prachi_reason='not accepted within a day'
            WHERE mode IN ('rm','dc') AND prachi_status IS NULL AND uploaded_at >= ? AND uploaded_at < ?""",
         (since, now - PRACHI_GIVE_UP_S))
    rows = db.q("""SELECT * FROM recordings WHERE mode IN ('rm','dc') AND prachi_status IS NULL AND uploaded_at >= ?
                   ORDER BY uploaded_at LIMIT ?""", (since, PRACHI_BATCH))
    records, batch = [], {}
    for r in rows:
        rec = prachi_record(r, now)
        if rec:
            records.append(rec)
            batch[rec["id"]] = r["id"]
        else:
            db.update("recordings", r["id"], prachi_status="no_staff_number", prachi_api_sent_at=now,
                      prachi_reason=f"no phone number for this {r['mode'].upper()} in our records")
    if not records:
        return {"sent": 0}
    try:
        resp = post_to_prachi(records)
    except Exception as e:
        log.warning("Prachi hand-off failed (%s); will retry", e)
        return {"retry": str(e)}
    if resp.status_code == 401:
        _prachi["paused"] = "Prachi refused our secret (401); fix PRACHI_RECORDING_SECRET and restart"
        log.error(_prachi["paused"])
        return {"off": _prachi["paused"]}
    if resp.status_code != 202:
        log.warning("Prachi hand-off got %s: %s; will retry", resp.status_code, resp.text[:300])
        return {"retry": resp.status_code}
    counts = Counter()
    for res in resp.json().get("results", []):
        rid = batch.get(str(res.get("id")))
        if rid:
            db.update("recordings", rid, prachi_status=res.get("status") or "unknown",
                      prachi_reason=(res.get("reason") or "")[:300], prachi_api_sent_at=now)
            counts[res.get("status")] += 1
    log.info("Prachi hand-off: %d sent, %s", len(records), dict(counts))
    return {"sent": len(records), **counts}


def prachi_loop(stop: threading.Event):
    """Background thread (started by app.main): sends within seconds of an upload; every 5 minutes it retries."""
    while not stop.is_set():
        try:
            while send_to_prachi().get("sent", 0) >= PRACHI_BATCH:
                pass
        except Exception:
            log.exception("Prachi hand-off failed")
        _prachi_arrived.wait(300)
        _prachi_arrived.clear()


def queue_autogmap_upload(rec_id: int, file_path: str, phone: str, direction: str, duration_sec: int,
                          started_at: float | None = None) -> None:
    """Queue a recording for AutoGMap upload. Non-blocking; uses rate-limited queue (max 2 req/sec).

    Args:
        rec_id: Recording ID
        file_path: Path to audio file
        phone: Phone number
        direction: 'incoming' or 'outgoing'
        duration_sec: Call duration in seconds
    """
    try:
        from . import autogmap

        # Not switched on, or the applicant list hasn't been fetched yet: wait; sent after the next sync
        if not autogmap.AUTOGMAP_ENABLED or not autogmap.numbers_loaded():
            db.update("recordings", rec_id, autogmap_status="waiting")
            return

        # Only calls with Mansi's applicants are sent (her API rejects the rest with 422)
        applicant_phone = autogmap.match_number(phone)
        if not applicant_phone:
            log.info(f"Recording {rec_id}: other number is not an AutoGMap applicant; not sent")
            db.update("recordings", rec_id, autogmap_status="not_in_applicants")
            return

        # Get full path
        full_path = os.path.join(storage_dir(), file_path)

        # Define database update function
        def db_update_fn(success: bool, status: str, data: dict) -> None:
            """Update recording status in database."""
            if success:
                db.update("recordings", rec_id,
                         autogmap_status="uploaded",
                         autogmap_sent_at=time.time(),
                         autogmap_attempts=data.get("attempts", 1))
                log.info(f"Recording {rec_id} successfully uploaded to AutoGMap")
            else:
                db.update("recordings", rec_id,
                         autogmap_status="failed",
                         autogmap_error=data.get("error", f"Upload failed: {status}"),
                         autogmap_attempts=data.get("attempts", 1))
                log.warning(f"Recording {rec_id} failed to upload to AutoGMap: {status}")

        # Queue for rate-limited background upload
        db.update("recordings", rec_id, autogmap_status="pending")
        queued = autogmap.queue_upload(rec_id, full_path, applicant_phone, direction, duration_sec, db_update_fn,
                                       started_at=started_at)

        if queued:
            log.info(f"Recording {rec_id} queued for AutoGMap upload")
        else:
            log.error(f"Failed to queue recording {rec_id} for AutoGMap upload; queue may be full")
            db.update("recordings", rec_id, autogmap_status="failed",
                     autogmap_error="Upload queue full; retry later")

    except Exception as e:
        log.error(f"Error queuing AutoGMap upload for recording {rec_id}: {e}")
        db.update("recordings", rec_id, autogmap_status="failed", autogmap_error=str(e)[:500])


def queue_waiting_autogmap(include_pending: bool = False) -> int:
    """Queue employee recordings that are waiting for AutoGMap (sent before it was on / before the first sync).
    include_pending: also re-send 'pending' ones; only right after start-up, when the in-memory queue is empty."""
    states = ("waiting", "pending") if include_pending else ("waiting",)
    rows = db.q(f"""SELECT id, file_path, other_number, direction, duration_sec, started_at FROM recordings
                    WHERE mode='employee' AND status='done'
                      AND (autogmap_status IS NULL OR autogmap_status IN ({','.join('?' * len(states))}))
                    ORDER BY id""", states)
    for r in rows:
        queue_autogmap_upload(r["id"], r["file_path"], r["other_number"] or "", r["direction"] or "",
                              int(r["duration_sec"] or 0), started_at=r["started_at"])
    if rows:
        log.info(f"AutoGMap: re-checked {len(rows)} waiting employee recording(s)")
    return len(rows)


# ---------------------------------------------------------------- receiving files
def save_upload(device: dict, data: bytes, filename: str, started_at_ms: int | None = None,
                duration_sec: float | None = None, direction: str = "unknown", other_number: str = "",
                device_id: str = "") -> dict:
    """Store one recording from a phone. The same file sent twice is stored once (matched by SHA-256).
    Mode-aware: stores in rmX/, dcX/, or employeeX/ directories based on device mode."""
    if not data:
        raise ValueError("Empty file")

    # Validate mode and IDs match
    mode = device.get("mode", "rm")
    if mode == "dc":
        if not device.get("dc_id"):
            raise ValueError("DC mode requires dc_id")
        if device.get("consent_token") and not validate_dc_consent(device["dc_id"], device["consent_token"]):
            raise ValueError("DC consent token is invalid or expired")
        if not is_allowed_number(device["dc_id"], other_number):
            raise ValueError(f"Phone number {other_number} not in DC allowed list")
    elif mode == "employee":
        if not device.get("employee_id"):
            raise ValueError("Employee mode requires employee_id")
    elif mode == "rm":
        if not device.get("rm_id"):
            raise ValueError("RM mode requires rm_id")

    ext = os.path.splitext(filename or "")[1].lower().lstrip(".")
    if ext not in AUDIO_EXTS:
        raise ValueError(f"Not a call recording: .{ext or '?'}")
    sha = hashlib.sha256(data).hexdigest()
    old = db.q("SELECT id FROM recordings WHERE sha256=?", (sha,), one=True)
    if old:
        return {"id": old["id"], "duplicate": True}
    started = started_at_ms / 1000 if started_at_ms else None
    day = datetime.fromtimestamp(started or time.time(), TZ).strftime("%Y-%m-%d")

    # Path organization by mode (all modes validated above, but be defensive)
    if mode == "rm":
        rm_id = device.get("rm_id", -1)
        dir_prefix = f"rm{rm_id}" if rm_id > 0 else "no-rm"
    elif mode == "dc":
        dc_id = device.get("dc_id", -1)
        dir_prefix = f"dc{dc_id}"
    elif mode == "employee":
        emp_id = device.get("employee_id", -1)
        dir_prefix = f"employee{emp_id}"
    else:
        dir_prefix = "unknown"

    rel = os.path.join(dir_prefix, day, f"{sha[:16]}.{ext}")
    path = os.path.join(storage_dir(), rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    if duration_sec is None:
        duration_sec = _probe_duration(path)
    digits = re.sub(r"\D", "", other_number or "")[-10:]
    csp = db.q("SELECT id FROM csps WHERE phone=?", (digits,), one=True) if digits else None
    try:
        rid = db.x("""INSERT INTO recordings(sha256,rm_id,dc_id,employee_id,mode,token_id,device_id,file_path,orig_name,
                      size_bytes,started_at,duration_sec,direction,other_number,csp_id,uploaded_at,status)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'new')""",
                   (sha, device.get("rm_id"), device.get("dc_id"), device.get("employee_id"), mode,
                    device.get("id"), (device_id or "")[:64], rel, (filename or "")[:200], len(data),
                    started, duration_sec, direction if direction in ("incoming", "outgoing") else "unknown",
                    digits or None, csp["id"] if csp else None, time.time()))
    except sqlite3.IntegrityError:          # the same file arrived twice at once
        return {"id": db.q("SELECT id FROM recordings WHERE sha256=?", (sha,), one=True)["id"], "duplicate": True}
    wake()
    return {"id": rid, "duplicate": False, "mode": mode}


def _probe_duration(path: str) -> float | None:
    """Length in seconds, for files added by hand (phones send it with the upload)."""
    # Try ffprobe first (system or imageio-ffmpeg)
    ffprobe_cmd = shutil.which("ffprobe")
    if not ffprobe_cmd:
        try:
            import imageio_ffmpeg
            ffprobe_cmd = imageio_ffmpeg.get_ffprobe_exe()
        except (ImportError, RuntimeError):
            pass

    if ffprobe_cmd:
        try:
            out = subprocess.run([ffprobe_cmd, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                                 capture_output=True, text=True, timeout=60)
            if out.stdout.strip():
                return round(float(out.stdout.strip()), 1)
        except (ValueError, subprocess.TimeoutExpired):
            pass

    # Fallback: try using ffmpeg to read duration
    ffmpeg_cmd = stt.ffmpeg()
    if ffmpeg_cmd:
        try:
            out = subprocess.run([ffmpeg_cmd, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                                 capture_output=True, text=True, timeout=60)
            if out.stdout.strip():
                return round(float(out.stdout.strip()), 1)
        except (ValueError, subprocess.TimeoutExpired):
            pass
    return None


def audio_file(rec: dict) -> str:
    return os.path.join(storage_dir(), rec["file_path"])


def reprocess(rec_id: int) -> bool:
    """Run a recording through transcription and review again (after a failure, or a better model or prompt)."""
    if not db.q("SELECT id FROM recordings WHERE id=?", (rec_id,), one=True):
        return False
    db.update("recordings", rec_id, status="new", attempts=0, error=None, next_try_at=None)
    wake()
    return True


def delete_recording(rec_id: int) -> bool:
    """Remove a recording and its audio file for good."""
    r = db.q("SELECT id, file_path FROM recordings WHERE id=?", (rec_id,), one=True)
    if not r:
        return False
    try:
        os.remove(audio_file(r))
    except FileNotFoundError:
        pass
    db.x("DELETE FROM recordings WHERE id=?", (rec_id,))
    return True


# ---------------------------------------------------------------- a person's corrections
CHECKS = ("transcript", "issue")


def transcript_version(r: dict) -> float | None:
    """Changes whenever the transcript's lines do: a person saves corrections, or it is transcribed again."""
    return r.get("transcript_edited_at") or r.get("processed_at")


def transcription_accuracy(r: dict) -> float | None:
    """Calculate transcription accuracy as (1 - WER) * 100 if checked, else None."""
    if not r.get("checked_at"):  # Only for manually checked transcripts
        return None
    words = r.get("stt_words")
    errors = r.get("stt_errors")
    if not words or errors is None:
        return None
    accuracy = max(0, (1 - (errors / words)) * 100) if words > 0 else None
    return round(accuracy, 1) if accuracy is not None else None


def add_transcription_accuracy(recording: dict) -> dict:
    """Add transcription_accuracy field to recording dict."""
    recording["transcription_accuracy"] = transcription_accuracy(recording)
    return recording


def save_edits(rec_id: int, actor: str, lines: list[dict] | None = None, summary: str | None = None,
               report_md: str | None = None, intent: str | None = None, slots: dict | None = None,
               checked=(), based_on: float | None = None) -> dict:
    """A person fixes what speech-to-text or the LLM got wrong.

    lines: every line in the transcript, in order, as {"i": original index or null for new lines, "text", "speaker",
           "voice", "start", "end"}. New lines have "i": null. Lines can be reordered, edited, or removed.
    A line whose text changes keeps the machine's first version in "heard", so a corrected line pairs what
    was heard with what was said: a scorecard reference (export_candidates) and a misheard-word example
    (app/misheard.py). intent and slots fix the issue type and details; the machine's are kept in agent_*.
    Every change is logged in corrections (source 'recording'). Fixed text is masked again, so a personal number
    can't be typed back in.

    Saving lines means the whole transcript was checked, and so does checked=["transcript"] ("checked, no
    changes"): a checked transcript gets its word error rate and can serve as a scorecard reference. Saving the
    issue, or checked=["issue"], marks the issue type and details as checked.

    based_on: the transcript's version (transcript_version) when the person's page was opened. Lines are matched
    by index, so a save made on a transcript that changed since would land on the wrong lines: it is refused."""
    r = db.q("""SELECT status, transcript_json, transcript_edited_at, processed_at, removed_json, issue_segment, summary, report_md, intent, slots_json,
                agent_summary, agent_report_md, agent_intent FROM recordings WHERE id=?""", (rec_id,), one=True)
    if not r:
        raise LookupError("Recording not found")
    if r["status"] != "done":
        raise ValueError("Wait until the recording is processed before correcting it")
    if set(checked) - set(CHECKS):
        raise ValueError("Only the transcript or the issue can be marked as checked")
    now, checked = time.time(), set(checked)
    fields, log_ = {}, []
    transcript, removed = json.loads(r["transcript_json"] or "[]"), json.loads(r["removed_json"] or "[]")
    if lines is not None:
        if based_on != transcript_version(r):
            raise ValueError("Someone else saved changes to this transcript while you were editing. "
                             "Open it again and redo your corrections")
        old = transcript
        new = []
        used_indices = set()

        for new_idx, l in enumerate(lines):
            orig_idx = l.get("i")
            text = mask(" ".join(str(l.get("text") or "").split()))

            if not text:
                raise ValueError(f"Line {new_idx} is empty: remove it instead")

            # Handle existing line (orig_idx is not None)
            if orig_idx is not None:
                if not isinstance(orig_idx, int) or not 0 <= orig_idx < len(old):
                    raise ValueError(f"Line index {orig_idx} is out of bounds")
                if orig_idx in used_indices:
                    raise ValueError(f"Line {orig_idx} appears multiple times")
                used_indices.add(orig_idx)
                o = old[orig_idx]
                line = {**o, "text": text}

                # Allow editing timestamps
                if "start" in l and isinstance(l["start"], (int, float)):
                    line["start"] = round(float(l["start"]), 2)
                if "end" in l and isinstance(l["end"], (int, float)):
                    line["end"] = round(float(l["end"]), 2)

                if l.get("speaker") in SPEAKERS:
                    line["speaker"] = l["speaker"]
                if o.get("voice") and re.fullmatch(r"[A-Z]", str(l.get("voice") or "")):
                    line["voice"] = l["voice"]
                if text != o["text"]:
                    line.setdefault("heard", o["text"])
                    line["fixed_by"] = actor
                    log_.append(("transcript", o["text"], text))
                if line.get("speaker") != o.get("speaker") or line.get("voice") != o.get("voice"):
                    log_.append(("speaker", f"{o.get('voice') or ''} {o.get('speaker')}".strip(),
                                 f"{line.get('voice') or ''} {line.get('speaker')}".strip()))
                if line.get("start") != o.get("start") or line.get("end") != o.get("end"):
                    log_.append(("timing", f"{o.get('start')}-{o.get('end')}",
                                f"{line.get('start')}-{line.get('end')}"))
            else:
                # New line (i is None)
                if "start" not in l or "end" not in l:
                    raise ValueError(f"New line {new_idx} must have 'start' and 'end' timestamps")
                start, end = float(l["start"]), float(l["end"])
                if start >= end:
                    raise ValueError(f"Line {new_idx}: start time must be before end time")

                line = {
                    "text": text,
                    "start": round(start, 2),
                    "end": round(end, 2),
                    "speaker": l.get("speaker") if l.get("speaker") in SPEAKERS else "rm",
                }
                if "voice" in l and re.fullmatch(r"[A-Z]", str(l["voice"] or "")):
                    line["voice"] = l["voice"]
                line["fixed_by"] = actor
                log_.append(("transcript", "", text))

            new.append(line)

        # Mark removed lines
        gone = [old[i] for i in sorted(set(range(len(old))) - used_indices)]
        log_ += [("transcript", l["text"], "") for l in gone]

        if new != old:
            issue = r["issue_segment"]
            transcript, removed = new, removed + gone
            fields.update(transcript_json=new, transcript_edited_at=now,
                          issue_segment=None if issue is None else (issue if issue < len(new) else -1))
            if gone:
                fields["removed_json"] = removed
        checked.add("transcript")
    for col, agent_col, value in (("summary", "agent_summary", summary), ("report_md", "agent_report_md", report_md)):
        if value is None:
            continue
        value = mask(value.strip()) if col == "summary" else "\n".join(mask(l) for l in value.strip().splitlines())
        if value != (r[col] or ""):
            fields[col] = value
            if r[agent_col] is None:
                fields[agent_col] = r[col] or ""      # the machine's version, kept once
            log_.append(("summary" if col == "summary" else "report", r[col], value))
    if intent is not None or slots is not None:
        old_slots = json.loads(r["slots_json"] or "{}")
        new_intent = r["intent"] if intent is None else intent
        if new_intent not in llm_engine.INTENTS:
            raise ValueError("Unknown issue type")
        new_slots = old_slots if slots is None else {
            k: llm_engine.normalize_id(v) if k in llm_engine.ID_SLOTS else v
            for k, v in ((k, mask(" ".join(str(v or "").split()))) for k, v in slots.items() if k in SLOT_LABELS) if v}
        if new_intent != r["intent"]:
            log_.append(("category", r["intent"], new_intent))
        log_ += [(f"detail:{k}", old_slots.get(k), new_slots.get(k)) for k in sorted({*old_slots, *new_slots})
                 if old_slots.get(k) != new_slots.get(k)]
        if new_intent != r["intent"] or new_slots != old_slots:
            fields.update(intent=new_intent, slots_json=new_slots)
            if r["agent_intent"] is None:
                fields.update(agent_intent=r["intent"] or "unknown", agent_slots_json=old_slots)
        checked.add("issue")
    if "transcript" in checked:
        errors, words = misheard.word_errors(transcript, removed)
        fields.update(checked_at=now, checked_by=actor, stt_errors=errors, stt_words=words)
    if "issue" in checked:
        fields.update(issue_checked_at=now, issue_checked_by=actor)
    if not fields:
        return {"changed": 0}
    if log_:
        fields.update(edited_at=now, edited_by=actor)
    db.update("recordings", rec_id, **fields)
    for field, before, after in log_:
        telemetry.record_correction("recording", rec_id, field, before, after, actor)
    if "transcript_json" in fields:
        misheard.forget()
        # Auto-regenerate summary when transcript is edited
        threading.Thread(target=_write_summary, args=(rec_id,), daemon=True, name=f"auto-summary-{rec_id}").start()
    return {"changed": len(log_)}


# ---------------------------------------------------------------- masking personal numbers
_ID_WORDS = re.compile(r"(?i)txn|transaction|utr|\bref|\bid\b|आईडी|ट्रांजैक्शन")
_MASKS = [
    (re.compile(r"\b\d{4}[ -]\d{4}[ -]\d{4}[ -]\d{4}\b|\b\d{16}\b"), "[CARD]"),
    (re.compile(r"\b\d{4}[ -]\d{4}[ -]\d{4}\b"), "[AADHAAR]"),      # Aadhaar is read out in fours; UTRs aren't
    (re.compile(r"(?i)((?:aadha?a?r|adhar|आधार)\D{0,25})\d{12}\b"), r"\1[AADHAAR]"),
    (re.compile(r"(?i)\b[A-Z]{5}\d{4}[A-Z]\b"), "[PAN]"),
    (re.compile(r"(?i)((?:otp|m?pin|password|ओटीपी|पिन|पासवर्ड)\D{0,20})\d{4,8}\b"), r"\1[OTP]"),
    (re.compile(r"(?i)((?:account|a/c|khata|खाता|अकाउंट)\D{0,25})\d{9,18}\b"), r"\1[ACCOUNT]"),
]
_PHONE = re.compile(r"(?<!\d)(?:\+?91[ -]?|0)?[6-9]\d{9}(?!\d)")


def mask(text: str) -> str:
    """Cut personal numbers from a transcript line. Transaction IDs, UTRs and amounts are kept:
    they are what the agent has to learn to catch."""
    text = (text or "").translate(DEVANAGARI_DIGITS)
    for rx, repl in _MASKS:
        text = rx.sub(repl, text)
    return _PHONE.sub(lambda m: m.group(0) if _ID_WORDS.search(m.string[max(0, m.start() - 25):m.start()])
                      else "[PHONE]", text)


# ---------------------------------------------------------------- reviewing a call with the LLM
REVIEW_TOOL = {
    "name": "call_review",
    "description": "Return who spoke each transcript line and what the call was about.",
    "parameters": {
        "type": "object",
        "properties": {
            "speakers": {"type": "array", "items": {"type": "string", "enum": SPEAKERS},
                         "description": "One entry per numbered line, in order: who said it."},
            "voice_roles": {"type": "object",
                            "properties": {v: {"type": "string", "enum": SPEAKERS} for v in "ABCD"},
                            "description": "When lines carry voice labels: who each voice is, e.g. {\"A\": \"rm\", "
                                           "\"B\": \"csp\"}."},
            "is_csp_call": {"type": "boolean",
                            "description": "False ONLY for a wrong number, voicemail/IVR, a personal call or no real "
                                           "conversation. A hard-to-read transcript is no reason for false. "
                                           "When unsure, true."},
            "quality_note": {"type": "string",
                             "description": "Transcript problems that limit what can be said (garbled, cut off, "
                                            "one side missing); empty if none."},
            "use_cases": {"type": "array", "description": "Every matter of the call, in the order they come up.",
                          "items": {"type": "object", "required": ["node", "summary"], "properties": {
                              "node": {"type": "string",
                                       "description": "Code of the deepest fitting node in the tree, e.g. "
                                                      "\"2.1.3\", or \"proposed\"."},
                              "proposed_under": {"type": "string",
                                                 "description": "For a proposed one: code of the closest existing "
                                                                "node, or empty."},
                              "proposed_label": {"type": "string",
                                                 "description": "For a proposed one: short general English label."},
                              "summary": {"type": "string",
                                          "description": "One English sentence: this matter, as said in the call."}}}},
            "language": {"type": "string", "enum": ["hi", "hinglish", "en", "other"]},
            "issue_segment": {"type": "integer",
                              "description": "Line number where the CSP first describes their main issue; -1 if none."},
            "slots": {"type": "object", "properties": {k: {"type": "string", "description": v}
                                                       for k, v in SLOT_LABELS.items()},
                      "description": "Issue details stated anywhere in the call. Leave out what wasn't said."},
            "sentiment": {"type": "string", "enum": ["positive", "neutral", "frustrated", "angry"],
                          "description": "The CSP's mood over the call."},
            "resolution": {"type": "string", "enum": RESOLUTIONS},
            "rm_handling": {"type": "string",
                            "description": "1-3 short English sentences: what the RM checked, explained or "
                                           "promised, only as said in the call; \"RM's response unclear\" if unclear."},
            "summary": {"type": "string", "description": "1-2 English sentences: what the call was about, only as "
                                                         "said in the call."},
        },
        "required": ["speakers", "is_csp_call", "quality_note", "language", "issue_segment", "use_cases",
                     "sentiment", "resolution", "rm_handling", "summary"],
    },
}


def _review_prompt() -> str:
    return f"""You review recorded phone calls of Eko Relationship Managers (RMs). The RM supports CSPs: shopkeepers
who run a bank's customer service point and offer Eko's services at their shop. Real calls are mostly about:
monthly slab targets for social security schemes (PMJJBY "JBY", PMSBY "SBY", APY) and account opening, often with a
warning that the service will be stopped; the CSP's wallet, settlement to the bank and limits; ID, login and service
access; failed customer transactions (customer debited, money not received); devices and terminals (biometric
scanner, mapping); onboarding and compliance documents. The RM also talks to distributors, bank staff and colleagues
about CSP work. The transcript comes from speech-to-text: it has mistakes and does not say who spoke. Personal
numbers are already masked, e.g. [PHONE], [AADHAAR].

For every numbered line decide who said it: "rm" (the Eko RM: greets the CSP by name, asks for details,
checks, explains, promises a follow-up), "csp" (the retailer: reports problems, asks about money, commission,
their ID), "other" (anyone else, e.g. a customer at the shop or bank staff) or "unknown". Speakers usually
alternate, but one person often speaks several lines in a row.
When lines carry a voice label, e.g. "(voice A)", the voices were separated from the sound itself, so every line
with the same voice is the same person. Then fill voice_roles (which person each voice is), judging from
everything that voice says, and give each line its voice's role in speakers.

USE CASES: list every matter the call is about, in the order they come up; a call can have several. Put each at the
deepest node of this tree that fits, by its code (use case "2", sub-case "2.1", sub-sub-case "2.1.3"). If nothing
fits, set node to "proposed", proposed_under to the code of the closest existing node (or empty) and proposed_label
to a short general English label (no names, amounts or dates). Never force a matter into a node that does not fit.
{use_cases.outline()}

SUMMARY and rm_handling: say only what is in the transcript. Never invent an RM action, promise or follow-up. If
what the RM did is unclear, write "RM's response unclear". If a product or matter cannot be made out, say so
instead of guessing one.

is_csp_call: false ONLY for a wrong number, voicemail or IVR, a personal call, or no real conversation (a single
line, nobody answering). Any real work conversation of the RM, also with a distributor, bank staff or a colleague,
is true. A hard-to-read transcript is NOT a reason for false: mark it true and describe the problem in quality_note.
When unsure, true.

Use the call_review tool. Write summary, rm_handling, quality_note and the use case summaries in English."""


def _review_input(segs: list[dict], rm_voice: str | None = None, max_chars: int = MAX_PROMPT_CHARS) -> str:
    lines, size = [], 0
    for i, s in enumerate(segs):
        voice = f" (voice {s['voice']})" if s.get("voice") else ""
        line = f"[{i}] {int(s['start'] // 60):02d}:{int(s['start'] % 60):02d}{voice} {s['text']}"
        if size + len(line) > max_chars:
            lines.append(f"(transcript cut here: lines {i}-{len(segs) - 1} not shown, mark them unknown)")
            break
        lines.append(line)
        size += len(line) + 1
    known = (f"Voice {rm_voice} is the RM: it matches the RM's recorded voice sample. Every other voice is not the RM.\n"
             if rm_voice else "")
    return known + f"Transcript ({len(segs)} lines):\n" + "\n".join(lines)


# Reviews run on Groq models the live agent doesn't use: Groq's daily token limits are per model and shared by
# every key in the organization, and the review backlog used to spend the agent's whole day by morning.
REVIEW_GROQ_MODEL = os.environ.get("REVIEW_GROQ_MODEL", "openai/gpt-oss-20b")


def _ask(system: str, user: str, tool: dict) -> tuple[dict, str]:
    """One forced tool call on the configured LLM. Free-tier limits become RateLimited."""
    p = llm_engine.provider()
    if p == "claude":
        import anthropic
        try:
            resp = anthropic.Anthropic().messages.create(
                model=llm_engine.MODEL, max_tokens=4000, system=system, messages=[{"role": "user", "content": user}],
                tools=[{"name": tool["name"], "description": tool["description"], "input_schema": tool["parameters"]}],
                tool_choice={"type": "tool", "name": tool["name"]})
        except anthropic.RateLimitError as e:
            raise RateLimited("Claude rate limit") from e
        llm_engine.record_usage(llm_engine.MODEL, resp.usage.input_tokens, resp.usage.output_tokens)
        return dict(next(b for b in resp.content if b.type == "tool_use").input), llm_engine.MODEL
    from openai import APIStatusError, OpenAI, RateLimitError
    cfg = llm_engine.PROVIDERS[p]
    client = OpenAI(api_key=os.environ.get(cfg["key_env"]), base_url=cfg["base_url"], timeout=120, max_retries=0)
    chain = REVIEW_GROQ_MODEL if p == "groq" else cfg["model"]
    models = [m.strip() for m in chain.split(",") if m.strip()]
    for i, model in enumerate(models):
        last = i == len(models) - 1
        try:
            resp = client.chat.completions.create(
                model=model, max_tokens=4000, temperature=0,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                tools=[{"type": "function", "function": tool}],
                tool_choice={"type": "function", "function": {"name": tool["name"]}})
        except RateLimitError as e:           # each model in the chain has its own free limit
            if last:
                wait = float(e.response.headers.get("retry-after", 60)) if e.response is not None else 60
                raise RateLimited(f"{cfg['label']} rate limit", wait) from e
            continue
        except APIStatusError as e:           # tool-call slips (400) or a call too long for this model (413)
            if last or e.status_code not in (400, 413):
                raise
            continue
        if resp.usage:
            llm_engine.record_usage(model, resp.usage.prompt_tokens, resp.usage.completion_tokens)
        calls = resp.choices[0].message.tool_calls
        if calls:
            return json.loads(calls[0].function.arguments), model
        if last:
            raise ValueError("The model returned no call_review")
    raise ValueError("No model returned a call_review")


def review_call(segs: list[dict], rm_voice: str | None = None) -> tuple[dict, str]:
    """rm_voice: the voice the RM's voiceprint picked. It overrides the AI's guess of which voice is the RM."""
    hint = misheard.hint()
    out, model = _ask(_review_prompt() + (f"\n\n{hint}" if hint else ""), _review_input(segs, rm_voice), REVIEW_TOOL)
    return clean_review(out, segs, rm_voice), model


# One request on the Gemini chain: the review plus the detailed summary (free quota is counted in requests)


COMBINED_TOOL = {**REVIEW_TOOL, "description": "Return who spoke each line, what the call was about and its detailed "
                                               "summary.",
                 "parameters": {**REVIEW_TOOL["parameters"],
                                "properties": {**REVIEW_TOOL["parameters"]["properties"],
                                               "detailed_summary": {"type": "string",
                                                                    "description": "The detailed Markdown summary."}},
                                "required": REVIEW_TOOL["parameters"]["required"] + ["detailed_summary"]}}


def review_and_summary(segs: list[dict], rm_voice: str | None = None) -> tuple[dict, str, str | None]:
    """Review (and, on Gemini, the detailed summary) through the free chain. Returns (review, model, summary or None:
    None when the chain fell through to Groq, whose summary is written the old way afterwards)."""
    hint = misheard.hint()
    system = _review_prompt() + report.SUMMARY_RULES + (f"\n\n{hint}" if hint else "")
    out, model, usage = llm_chain.structured(system, _review_input(segs, rm_voice, llm_chain.MAX_TRANSCRIPT_CHARS),
                                             COMBINED_TOOL, groq_fallback=lambda: review_call(segs, rm_voice),
                                             validate=_review_problem)
    if model.split(":", 1)[0] not in ("gemini", "sarvam", "openai"):
        out["_tries"] = usage.get("tries")
        return out, model, None                       # review_call already cleaned it; summary written the old way
    summary = (out.pop("detailed_summary", None) or "").strip() or None
    review = clean_review(out, segs, rm_voice)
    review["_tries"] = usage.get("tries")
    return review, model, summary


def _review_problem(out: dict) -> str | None:
    """Why a model's review can't be stored (it is retried or handed to the next model), or None if it is usable."""
    if not str(out.get("summary") or "").strip():
        return "empty summary"
    if out.get("is_csp_call") is None:
        return "no is_csp_call"
    return None


def clean_review(out: dict, segs: list[dict], rm_voice: str | None = None) -> dict:
    """Make a model's review safe to store: one known speaker per line, voices decided as a whole, known values."""
    speakers = [s if s in SPEAKERS else "unknown" for s in (out.get("speakers") or [])]
    speakers = (speakers + ["unknown"] * len(segs))[:len(segs)]
    roles = {v: r for v, r in (out.get("voice_roles") or {}).items() if r in SPEAKERS}
    if rm_voice:
        out["ai_voice_roles"] = dict(roles)
        roles = {v: ("csp" if r == "rm" else r) for v, r in roles.items()}
        roles[rm_voice] = "rm"
        out["voice_roles"] = roles
    # Voices come from the sound, so one voice is one person: its role decides every line it speaks
    out["speakers"] = [roles.get(s.get("voice"), sp) for s, sp in zip(segs, speakers)]
    out["slots"] = {k: llm_engine.normalize_id(v) if k in llm_engine.ID_SLOTS else str(v).strip()
                    for k, v in (out.get("slots") or {}).items() if k in SLOT_LABELS and str(v or "").strip()}
    try:
        i = int(out.get("issue_segment", -1))
    except (TypeError, ValueError):
        i = -1
    out["issue_segment"] = i if 0 <= i < len(segs) else -1
    out["use_cases"] = use_cases.clean(out.get("use_cases"))
    out["quality_note"] = str(out.get("quality_note") or "").strip()[:300] or None
    out["intent"] = out["intent_confidence"] = None     # the tree's use cases replace the fixed issue type
    if out.get("resolution") not in RESOLUTIONS:
        out["resolution"] = "unclear"
    return out


# ---------------------------------------------------------------- processing
_SENTENCE_END = re.compile(r"(?<=[।?!])\s+|(?<=[A-Za-z\u0900-\u097F]{3}\.)\s+")   # not after "Rs." or "2.5"


def split_sentences(segs: list[dict]) -> list[dict]:
    """A speech-to-text stretch can hold more than one sentence (and, when the voices weren't told apart, both the
    RM's question and the CSP's answer). Split each into sentences (times shared out by length) so each can get its own speaker."""
    out = []
    for s in segs:
        parts = [p.strip() for p in _SENTENCE_END.split(s["text"]) if p.strip()]
        if len(parts) < 2:
            out.append(s)
            continue
        total, t = sum(len(p) for p in parts), s["start"]
        for p in parts:
            end = round(t + (s["end"] - s["start"]) * len(p) / total, 2)
            out.append({**s, "start": round(t, 2), "end": end, "text": p})
            t = end
    return out


def _lines(cache: dict) -> list[dict]:
    """Transcript lines, one speaker each, from Sarvam's own speaker split."""
    return split_sentences(cache["lines"])


def _transcribe(r: dict, path: str) -> dict:
    """Sarvam's transcript, already split by speaker. Reused from an earlier run with the same Sarvam settings, so
    "Process again" doesn't pay twice; a transcript made with other settings (or by Whisper, before) is redone."""
    if not sarvam.available():
        raise ValueError("SARVAM_API_KEY is not set: recordings are transcribed by Sarvam only")
    cache = json.loads(r.get("stt_json") or "null") or {}
    if cache.get("provider") == sarvam.settings() and "lines" in cache:
        return cache
    t0 = time.perf_counter()
    try:
        lines = sarvam.transcribe(path)
    except sarvam.SarvamError as e:
        if e.status_code == 429:
            raise RateLimited("Sarvam rate limit", 120) from e
        raise
    cache = {"provider": sarvam.settings(), "stt": sarvam.label(), "lines": lines,
             "audio_s": call_metrics.audio_seconds(r, lines),
             "transcribe_s": round(time.perf_counter() - t0, 1), "transcribe_at": time.time()}
    db.update("recordings", r["id"], stt_json=cache)
    return cache


def _voiceprint(r: dict, path: str, cache: dict) -> dict | None:
    """Which voice is the RM, from the RM's voiceprint; kept in stt_json so "Process again" reuses it. A failure
    here never fails the recording: the AI's guess is used instead."""
    if r.get("mode", "rm") != "rm" or not voiceprint.get(r.get("rm_id")):
        return None
    vp = cache.get("voiceprint")
    if vp and vp.get("model") == voiceprint.MODEL_FILE and vp.get("min_margin") == voiceprint.MIN_MARGIN \
            and vp.get("rm_id") == r.get("rm_id") and (vp.get("at") or 0) >= (_voiceprint_saved_at(r["rm_id"]) or 0):
        return vp
    try:
        vp = voiceprint.match(path, cache.get("lines") or [], r["rm_id"])
    except Exception:
        log.exception("Voiceprint match failed for recording %d", r["id"])
        return None
    if vp:
        vp.update(rm_id=r["rm_id"], at=time.time())
        cache["voiceprint"] = vp
        db.update("recordings", r["id"], stt_json=cache)
    return vp


def _voiceprint_saved_at(rm_id: int) -> float | None:
    row = db.q("SELECT voiceprint_at FROM rms WHERE id=?", (rm_id,), one=True)
    return row and row.get("voiceprint_at")


def stt_confidence(cache: dict) -> float | None:
    """How sure Whisper was of the whole call: its per-segment probability, weighted by length (0-1). None when
    the transcript came without one (Sarvam, or transcribed before this was kept). Used to put the least sure
    calls first in the queue of calls to check."""
    segs = [s for s in cache.get("segments") or [] if s.get("avg_logprob") is not None]
    weight = [max(s["end"] - s["start"], 0.1) for s in segs]
    return round(sum(math.exp(s["avg_logprob"]) * w for s, w in zip(segs, weight)) / sum(weight), 3) if segs else None


def process_one(r: dict, backfill: bool = False):
    """Transcribe, mask and review one recording. backfill=True: an old recording redone with Sarvam, so the
    Prachi hand-off and the recording.processed webhook are skipped (they already had this call once)."""
    started, t0 = time.time(), time.perf_counter()
    path = os.path.join(storage_dir(), r["file_path"])
    mode = r.get("mode", "rm")

    # Employee mode: skip transcription, send to Mansi's API + available via PULL endpoint
    if mode == "employee":
        db.update("recordings", r["id"], status="done", processed_at=time.time(), attempts=r["attempts"] + 1,
                  summary="Employee recording - no transcription", transcript_json=[], is_csp_call=0)
        log.info(f"Employee recording {r['id']} marked done (no transcription)")
        # PUSH the audio to Mansi's AutoGMap (rate-limited queue; skipped if the number isn't an applicant)
        queue_autogmap_upload(r["id"], r["file_path"], r.get("other_number") or "", r.get("direction") or "",
                              int(r.get("duration_sec") or 0), started_at=r.get("started_at"))
        return

    # Legacy DC call type support (backward compat)
    if r.get("call_type") == "dc":
        db.update("recordings", r["id"], status="done", processed_at=time.time(), attempts=r["attempts"] + 1,
                  summary="DC call - no transcription", transcript_json=[], is_csp_call=0)
        integrations.recording_processed(r["id"])
        log.info(f"DC call {r['id']} marked done (no transcription)")
        return

    # DC mode keeps the CSP-list rule; every RM call with audio is transcribed
    if mode != "rm" and not r.get("csp_id"):
        db.update("recordings", r["id"], status="done", processed_at=time.time(), attempts=r["attempts"] + 1,
                  summary="Calling number not in CSP list", is_csp_call=0, transcript_json=[])
        return

    # A transcript a person corrected or checked is reviewed as it stands: transcribing again would undo their work
    corrected = json.loads(r["transcript_json"] or "[]") if r.get("transcript_edited_at") or r.get("checked_at") else None
    # An RM recording with only a few seconds of real audio (the phone cut it short) isn't transcribed or reviewed
    if mode == "rm" and corrected is None and MIN_AUDIO_S > 0 and os.path.exists(path):
        secs = stt.real_audio_seconds(path)["audio_s"]
        if secs is not None and secs < MIN_AUDIO_S:
            mark_too_short(r, secs)
            return
    if corrected is None and not os.path.exists(path):
        db.update("recordings", r["id"], status="failed", attempts=r["attempts"] + 1,
                  error="Audio file is missing on the server")
        return
    cache = _transcribe(r, path) if corrected is None else json.loads(r.get("stt_json") or "null") or {}
    fresh_stt = cache.get("transcribe_at", 0) >= started
    t1 = time.perf_counter()
    segs = corrected if corrected is not None else [{**s, "text": mask(s["text"])} for s in _lines(cache)]
    fresh_voices = cache.get("voices_at", 0) >= started
    t2 = time.perf_counter()

    def timing(review_s: float = 0.0) -> dict:
        """How long each step took. A step reused from an earlier run shows its original time, marked reused."""
        return {"transcribe_s": cache.get("transcribe_s") if not fresh_stt else round(t1 - t0, 1),
                "transcribe_reused": not fresh_stt, "voices_s": cache.get("voices_s"), "voices_reused": not fresh_voices,
                "lines_s": round(t2 - t1, 1), "review_s": round(review_s, 1), "total_s": round(time.perf_counter() - t0, 1),
                "stt": cache.get("stt"), "stt_confidence": stt_confidence(cache)}

    # A new review replaces what a person fixed in the old one (their fixes stay in corrections)
    fields = {"status": "done", "processed_at": time.time(), "attempts": r["attempts"] + 1, "error": None,
              "agent_summary": None, "agent_intent": None, "agent_slots_json": None, "issue_checked_at": None,
              "issue_checked_by": None, "stt_confidence": stt_confidence(cache)}
    if not segs:
        db.update("recordings", r["id"], **fields, is_csp_call=0, transcript_json=[], timing_json=timing(),
                  summary="No speech in the recording")
        integrations.recording_processed(r["id"])
        return
    vp = _voiceprint(r, path, cache) if corrected is None else None
    rm_voice = (vp or {}).get("rm_voice")
    t3 = time.perf_counter()
    summary_md = None
    with llm_engine.count_usage() as review_usage:
        if llm_chain.enabled():
            review, model, summary_md = review_and_summary(segs, rm_voice)
        elif llm_engine.provider():
            review, model = review_call(segs, rm_voice) if rm_voice else review_call(segs)
            if _review_problem(review):
                raise llm_chain.NoReview(f"{model}: {_review_problem(review)}")
        else:
            raise llm_chain.NoReview("No review model is configured")
    review_s = time.perf_counter() - t3
    review_tries = review.pop("_tries", None)
    speakers = ([s.get("speaker") or "unknown" for s in corrected] if corrected is not None
                else review.get("speakers") or ["unknown"] * len(segs))
    t = timing(review_s)
    if review_tries:
        t["review_tries"] = review_tries          # every model tried for this review and why it failed, if it did
    if vp:
        ai_rm = [v for v, role in (review.get("ai_voice_roles") or review.get("voice_roles") or {}).items() if role == "rm"]
        t["voiceprint"] = {"rm_voice": rm_voice, "margin": vp.get("margin"), "scores": vp.get("scores"),
                           "ai_agreed": (ai_rm == [rm_voice]) if rm_voice and review else None}
    db.update("recordings", r["id"], **fields, timing_json=t, review_usage_json=review_usage,
              transcript_json=[{**s, "speaker": sp} for s, sp in zip(segs, speakers)],
              is_csp_call=None if not review else int(bool(review.get("is_csp_call"))),
              language=review.get("language"), issue_segment=review.get("issue_segment"),
              intent=review.get("intent"), intent_confidence=review.get("intent_confidence"),
              use_cases_json=review.get("use_cases") if review else None, quality_note=review.get("quality_note"),
              slots_json=review.get("slots") or {}, sentiment=review.get("sentiment"),
              resolution=review.get("resolution"), rm_handling=review.get("rm_handling"),
              summary=review.get("summary"), model=model)
    if summary_md:          # written in the same request as the review
        db.update("recordings", r["id"], report_md=summary_md, agent_report_md=None, report_error=None,
                  report_at=time.time(), report_s=round(review_s, 1), report_model=model, summary_usage_json={})
    else:
        _write_summary(r["id"])
    if backfill:
        return
    integrations.recording_processed(r["id"])


def _write_summary(rec_id: int):
    """The full summary (app/report.py). A failure here never fails the recording: the page offers a retry."""
    if not llm_engine.provider() and not llm_chain.enabled():
        return
    if (db.q("SELECT status FROM recordings WHERE id=?", (rec_id,), one=True) or {}).get("status") == "too_short":
        return
    try:
        report.make_summary(rec_id)
    except Exception:
        log.exception("Summary failed for recording %d", rec_id)


_busy = threading.Lock()


def process_pending(limit: int | None = None, sleep=time.sleep, now: float | None = None) -> dict:
    """Transcribe and review every new recording that is due, newest call first. When a free-tier limit is hit the
    batch waits and retries a few times, then stops; whatever is left stays new for the next run."""
    if not _busy.acquire(blocking=False):
        return {"busy": True}
    try:
        if not sarvam.available():
            return {"processed": 0, "failed": 0, "left": _count_new(), "stopped": "SARVAM_API_KEY is not set"}
        rows = db.q("SELECT * FROM recordings WHERE status='new' AND COALESCE(next_try_at, 0) <= ?"
                    " ORDER BY COALESCE(started_at, uploaded_at) DESC"
                    + (f" LIMIT {int(limit)}" if limit else ""), (now or time.time(),))
        done = failed = 0
        stopped = None
        for r in rows:
            for attempt in range(RATE_LIMIT_RETRIES + 1):
                try:
                    process_one(r)
                    done += 1
                except RateLimited as e:
                    if e.quota:                       # every free LLM is out for the day: pause until the reset
                        pause_until(time.time() + e.wait, str(e))
                        stopped = str(e)
                        break
                    if attempt < RATE_LIMIT_RETRIES:
                        log.warning("%s; waiting %.0fs before recording %d", e, min(e.wait, 120), r["id"])
                        sleep(min(e.wait, 120))
                        continue
                    stopped = str(e)
                except llm_chain.NoReview as e:      # transcribed, but no model gave a usable review: try again later
                    attempts = r["attempts"] + 1
                    gave_up = attempts >= REVIEW_MAX_TRIES
                    log.warning("Recording %d: no review (try %d): %s", r["id"], attempts, str(e)[:300])
                    db.update("recordings", r["id"], attempts=attempts, error=f"Review not written yet: {e}"[:500],
                              status="failed" if gave_up else "new",
                              next_try_at=None if gave_up else (now or time.time())
                              + min(REVIEW_RETRY_S * 2 ** (attempts - 1), 6 * 3600))
                    failed += gave_up
                except Exception as e:
                    log.exception("Recording %d failed", r["id"])
                    attempts = r["attempts"] + 1
                    gave_up = attempts >= MAX_ATTEMPTS
                    db.update("recordings", r["id"], attempts=attempts, error=str(e)[:500],
                              status="failed" if gave_up else "new",
                              next_try_at=None if gave_up else (now or time.time()) + RETRY_AFTER_S * attempts)
                    failed += gave_up
                break
            if stopped:
                break
        return {"processed": done, "failed": failed, "left": _count_new(), "stopped": stopped}
    finally:
        _busy.release()


# ---------------------------------------------------------------- redoing old recordings with Sarvam
# Recordings transcribed before Sarvam (by Whisper), or never transcribed, are redone a few at a time so neither
# Sarvam's limits nor the LLM's free tier run out. New uploads always go first.
BACKFILL = os.environ.get("SARVAM_BACKFILL", "1") != "0"
BACKFILL_BATCH = int(os.environ.get("SARVAM_BACKFILL_BATCH", "10"))        # recordings per batch
BACKFILL_PAUSE_S = int(os.environ.get("SARVAM_BACKFILL_PAUSE_S", "600"))   # rest between batches
BACKFILL_MAX_TRIES = 3
SARVAM_ACCOUNT_ERRORS = (401, 402, 403)    # Sarvam's account, not the call: the batch stops and no try is counted
_ACCOUNT_ERROR = re.compile(r"\((?:401|402|403)\)")


def backfill_candidates(limit: int | None = None) -> list[dict]:
    """Old RM/DC recordings not yet transcribed by Sarvam with today's settings, newest calls first. Calls a person
    corrected or checked in any way are left alone (redoing them would throw away their work), and so are calls
    whose audio is gone or that failed Sarvam BACKFILL_MAX_TRIES times. Only small columns are read: sorting whole
    rows (transcripts and all) overflowed the container's temp space ("database or disk is full")."""
    mark = json.dumps({"provider": sarvam.settings()}, ensure_ascii=False)[1:-1]     # '"provider": "sarvam|…"'
    rows = db.q("""SELECT id, file_path, duration_sec, json_extract(stt_json, '$.backfill_tries') AS tries,
                          json_extract(stt_json, '$.backfill_error') AS error
                   FROM recordings WHERE status IN ('done', 'failed') AND COALESCE(mode, 'rm') IN ('rm', 'dc')
                   AND COALESCE(call_type, 'rm') != 'dc' AND (COALESCE(mode, 'rm') = 'rm' OR csp_id IS NOT NULL)
                   AND transcript_edited_at IS NULL AND checked_at IS NULL AND issue_checked_at IS NULL
                   AND edited_at IS NULL AND instr(COALESCE(stt_json, ''), ?) = 0
                   ORDER BY COALESCE(started_at, uploaded_at) DESC""", (mark,))
    out = []
    for r in rows:
        tries = 0 if _ACCOUNT_ERROR.search(r["error"] or "") else (r["tries"] or 0)   # tries lost to no credits
        if tries < BACKFILL_MAX_TRIES and os.path.exists(os.path.join(storage_dir(), r["file_path"])):
            out.append(r)
            if limit and len(out) >= limit:
                break
    return out


def backfill_status() -> dict:
    left = backfill_candidates()
    return {"enabled": BACKFILL and sarvam.available(), "left": len(left),
            "left_audio_min": round(sum(r.get("duration_sec") or 0 for r in left) / 60, 1),
            "batch": BACKFILL_BATCH, "pause_min": round(BACKFILL_PAUSE_S / 60, 1)}


def backfill_batch(limit: int | None = None, sleep=time.sleep) -> dict:
    """Redo up to `limit` old recordings with Sarvam. Stops early when a new upload is waiting or a limit is hit.
    A failure never changes the recording: it keeps its old transcript and is tried again in a later batch."""
    if not (BACKFILL and sarvam.available()):
        return {"redone": 0, "stopped": "off"}
    if not _busy.acquire(blocking=False):
        return {"busy": True}
    redone, failed, stopped = 0, 0, None
    try:
        for c in backfill_candidates(limit or BACKFILL_BATCH):
            if _count_new():
                stopped = "new uploads waiting"
                break
            r = db.q("SELECT * FROM recordings WHERE id=?", (c["id"],), one=True)
            try:
                process_one(r, backfill=True)
                redone += 1
            except RateLimited as e:
                stopped = str(e)
                if e.quota:
                    pause_until(time.time() + e.wait, str(e))
                else:
                    sleep(min(e.wait, 300))
                break
            except Exception as e:
                if getattr(e, "status_code", None) in SARVAM_ACCOUNT_ERRORS:   # out of credits or a bad key
                    stopped = str(e)[:300]
                    break
                log.exception("Sarvam redo failed for recording %d", r["id"])
                cache = json.loads(r.get("stt_json") or "null") or {}
                cache.update(backfill_tries=cache.get("backfill_tries", 0) + 1, backfill_error=str(e)[:300])
                db.update("recordings", r["id"], stt_json=cache)
                failed += 1
        return {"redone": redone, "failed": failed, "stopped": stopped}
    finally:
        _busy.release()


def _count_new() -> int:
    return db.q("SELECT COUNT(*) AS n FROM recordings WHERE status='new'", one=True)["n"]


_arrived = threading.Event()


def wake():
    """A recording arrived (or the app is stopping): let the processing thread look now."""
    _arrived.set()
    _prachi_arrived.set()


def due(now: datetime, last_day: str | None, daily_at: str | None = None) -> bool:
    """Daily mode: true once a day, at or after RECORDINGS_DAILY_AT."""
    hh, mm = (int(p) for p in (daily_at or DAILY_AT).split(":"))
    return now.strftime("%Y-%m-%d") != last_day and (now.hour, now.minute) >= (hh, mm)


_paused = {"until": 0.0, "why": ""}


def pause_until(when: float, why: str):
    """Stop sending recordings to the LLMs until `when` (their free daily quota resets then). Nothing is failed."""
    _paused.update(until=when, why=why)
    log.warning("Recordings paused until %s: %s", datetime.fromtimestamp(when, TZ).strftime("%Y-%m-%d %H:%M"), why)


# Test windows: RECORDINGS_PAUSE=1 stops the review backlog; "10:00-19:00" (RECORDINGS_TZ) stops it in that
# window every day, so live test calls keep the shared Groq budget. Uploads are still stored; nothing is failed.
PAUSE = os.environ.get("RECORDINGS_PAUSE", "").strip()


def _window_left(spec: str, now: datetime) -> float:
    """Seconds until the pause window ends (0 = outside it). spec 'HH:MM-HH:MM', may cross midnight."""
    try:
        a, b = ((int(x.split(":")[0]), int(x.split(":")[1])) for x in spec.split("-"))
    except (ValueError, IndexError):
        return 0.0
    start = now.replace(hour=a[0], minute=a[1], second=0, microsecond=0)
    end = now.replace(hour=b[0], minute=b[1], second=0, microsecond=0)
    if end <= start:                       # crosses midnight
        if now >= start:
            end += timedelta(days=1)
        elif now < end:
            start -= timedelta(days=1)
    return (end - now).total_seconds() if start <= now < end else 0.0


def paused() -> float:
    """Seconds left in a quota pause or a test-window pause (0 = not paused)."""
    left = max(0.0, _paused["until"] - time.time())
    if PAUSE in ("1", "on", "true"):
        return max(left, 3600.0)
    if PAUSE:
        left = max(left, _window_left(PAUSE, datetime.now(TZ)))
    return left


def processing_loop(stop: threading.Event):
    """Background thread (started by app.main). By default every recording is processed within seconds of
    its upload; a check every 5 minutes also picks up retries. With RECORDINGS_DAILY_AT set, it runs once a day
    instead. If a free-tier limit stops a run, it tries again 30 minutes later."""
    last_day, next_try, next_backfill = None, 0.0, time.time() + 60
    while not stop.is_set():
        if not DAILY_AT:
            if time.time() >= next_try and _count_new() and not paused():
                try:
                    res = process_pending()
                    if res.get("processed") or res.get("stopped"):
                        log.warning("Recordings run: %s", res)
                    next_try = time.time() + 1800 if res.get("stopped") else 0.0
                except Exception:
                    log.exception("Recordings run failed")
                    next_try = time.time() + 1800
            if BACKFILL and time.time() >= next_backfill and not _count_new() and not paused():
                try:
                    res = backfill_batch()
                    if res.get("redone") or res.get("failed"):
                        log.warning("Sarvam redo batch: %s; %s", res, backfill_status())
                except Exception:
                    log.exception("Sarvam redo batch failed")
                next_backfill = time.time() + BACKFILL_PAUSE_S
            _arrived.wait(max(5, min(300, next_backfill - time.time(), paused() or 300)) if BACKFILL else 300)
            _arrived.clear()
            continue
        now = datetime.now(TZ)
        if due(now, last_day) and time.time() >= next_try:
            try:
                res = process_pending()
                log.warning("Daily recordings run: %s", res)
                if res.get("stopped") and res.get("left") and sarvam.available():
                    next_try = time.time() + 1800
                elif not res.get("busy"):
                    last_day = now.strftime("%Y-%m-%d")
            except Exception:
                log.exception("Daily recordings run failed")
                next_try = time.time() + 1800
        stop.wait(300)


# ---------------------------------------------------------------- reading results
LIST_COLS = """r.id, r.rm_id, m.name AS rm_name, r.csp_id, c.name AS csp_name, c.csp_code, r.other_number, r.started_at,
               r.duration_sec, r.direction, r.uploaded_at, r.status, r.error, r.attempts, r.is_csp_call, r.language,
               r.intent, r.sentiment, r.resolution, r.summary, r.orig_name, r.intent_confidence, r.stt_confidence,
               r.checked_at, r.issue_checked_at, r.stt_words, r.call_type, r.mode, r.dc_id, r.employee_id,
               r.use_cases_json, r.quality_note, r.extraction_json,
               CASE WHEN r.status='too_short' THEN json_extract(r.stt_json, '$.too_short.audio_s') END AS short_audio_s,
               CASE WHEN r.transcript_json IS NOT NULL AND r.transcript_json NOT IN ('', '[]') THEN 1 ELSE 0 END AS has_transcript,
               CASE WHEN r.stt_words > 0 THEN ROUND(1.0 * r.stt_errors / r.stt_words, 4) END AS stt_wer,
               CASE WHEN r.token_id IS NULL THEN 'manual' ELSE 'phone' END AS source"""


def import_extraction(items: dict) -> dict:
    """Store the Opus extraction (finetune/export_extraction.py) on its recordings: summary and tree use cases."""
    known = {r["id"] for r in db.q("SELECT id FROM recordings")}
    updated, missing = 0, []
    for key, it in (items or {}).items():
        try:
            rec_id = int(key)
        except ValueError:
            continue
        if rec_id not in known or not isinstance(it, dict):
            missing.append(key)
            continue
        db.update("recordings", rec_id, extraction_json={
            "summary": str(it.get("summary") or "").strip()[:600],
            "use_cases": use_cases.clean(it.get("use_cases")),
            "is_real_conversation": bool(it.get("is_real_conversation", True)),
            "quality_note": str(it.get("quality_note") or "").strip()[:300] or None,
            "model": str(it.get("model") or "")[:60], "imported_at": time.time()})
        updated += 1
    return {"updated": updated, "not_found": len(missing)}


def _with_use_cases(r: dict) -> dict:
    """The page shows the Opus extraction's summary and use cases where there is one, else the review's."""
    r["use_cases"] = json.loads(r.pop("use_cases_json", None) or "null")
    r["extraction"] = json.loads(r.pop("extraction_json", None) or "null")
    return r


def list_recordings(status: str | None = None, rm_id: int | None = None, limit: int = 200, call_type: str | None = None, mode: str | None = None, employee_id: int | None = None) -> list[dict]:
    where, args = [], []
    if status:
        where.append("r.status=?")
        args.append(status)
    if rm_id:
        where.append("r.rm_id=?")
        args.append(rm_id)
    if call_type:
        where.append("r.call_type=?")
        args.append(call_type)
    if mode:
        where.append("r.mode=?")
        args.append(mode)
    if employee_id:
        where.append("r.employee_id=?")
        args.append(employee_id)
    sql = (f"SELECT {LIST_COLS} FROM recordings r LEFT JOIN rms m ON m.id=r.rm_id LEFT JOIN csps c ON c.id=r.csp_id"
           + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY r.started_at DESC, r.id DESC LIMIT ?")

    # Debug logging
    limit_val = max(1, min(limit, 1000))
    log.debug(f"list_recordings: status={status}, rm_id={rm_id}, call_type={call_type}, mode={mode}, employee_id={employee_id}, limit={limit_val}")
    log.debug(f"  SQL: {sql}")
    log.debug(f"  Args: {args + [limit_val]}")

    result = [_with_use_cases(r) for r in db.q(sql, (*args, limit_val))]
    log.debug(f"  Returned {len(result)} recordings")
    if result and len(result) > 0:
        log.debug(f"  First result keys: {list(result[0].keys())}")

    return result


def get_recording(rec_id: int) -> dict | None:
    r = db.q(f"""SELECT {LIST_COLS}, r.transcript_json, r.slots_json, r.issue_segment, r.rm_handling, r.removed_json,
                 r.agent_intent, r.agent_slots_json, r.checked_by, r.issue_checked_by, r.stt_errors,
                 r.model, r.processed_at, r.next_try_at, r.timing_json, r.report_md, r.report_error, r.report_at,
                 r.report_s, r.report_model, r.agent_summary, r.agent_report_md, r.transcript_edited_at, r.edited_at,
                 r.edited_by, r.stt_json, r.review_usage_json, r.summary_usage_json
                 FROM recordings r LEFT JOIN rms m ON m.id=r.rm_id
                 LEFT JOIN csps c ON c.id=r.csp_id WHERE r.id=?""", (rec_id,), one=True)
    if r:
        _with_use_cases(r)
        r["timing"] = json.loads(r.pop("timing_json") or "null")
        r["transcript"] = json.loads(r.pop("transcript_json") or "[]")
        r["slots"] = json.loads(r.pop("slots_json") or "{}")
        r["removed"] = json.loads(r.pop("removed_json") or "[]")
        r["agent_slots"] = json.loads(r.pop("agent_slots_json") or "null")
        r["transcript_version"] = transcript_version(r)
        r["metrics"] = call_metrics.for_call(r) if r["status"] == "done" and r["transcript"] else None
        for k in ("stt_json", "review_usage_json", "summary_usage_json"):
            r.pop(k)
    return r


def summary_counts(rm_id: int | None = None) -> dict:
    rows = db.q("SELECT status, COUNT(*) AS n FROM recordings" + (" WHERE rm_id=?" if rm_id else "") + " GROUP BY status",
                (rm_id,) if rm_id else ())
    return {r["status"]: r["n"] for r in rows}


def learning_stats(rm_id: int | None = None) -> dict:
    """What people's checks say about the machine: speech-to-text word error rate (overall, per speech-to-text
    setup and per week processed), how often the AI's issue type and details were right, and the misheard words."""
    where = " AND rm_id=?" if rm_id else ""
    rows = db.q(f"""SELECT processed_at, timing_json, stt_errors, stt_words, checked_at, issue_checked_at, intent,
                    slots_json, agent_intent, agent_slots_json FROM recordings
                    WHERE status='done' AND (checked_at IS NOT NULL OR issue_checked_at IS NOT NULL){where}""",
                (rm_id,) if rm_id else ())
    to_check = db.q(f"""SELECT COUNT(*) AS n FROM recordings WHERE status='done' AND checked_at IS NULL
                        AND COALESCE(is_csp_call, 1)=1 AND transcript_json NOT IN ('', '[]'){where}""",
                    (rm_id,) if rm_id else (), one=True)["n"]

    def wer(group: list[dict]) -> dict:
        words = sum(g["stt_words"] or 0 for g in group)
        errors = sum(g["stt_errors"] or 0 for g in group)
        return {"calls": len(group), "words": words, "wer": round(errors / words, 4) if words else None}

    checked = [r for r in rows if r["checked_at"]]
    by_stt, by_week = defaultdict(list), defaultdict(list)
    for r in checked:
        by_stt[(json.loads(r["timing_json"] or "null") or {}).get("stt") or "Not recorded"].append(r)
        day = datetime.fromtimestamp(r["processed_at"] or r["checked_at"], TZ).date()
        by_week[(day - timedelta(days=day.weekday())).isoformat()].append(r)
    issues = [r for r in rows if r["issue_checked_at"]]
    type_right = sum(1 for r in issues if r["agent_intent"] is None or r["agent_intent"] == r["intent"])
    details_right, fixes = 0, Counter()
    for r in issues:
        before = json.loads(r["agent_slots_json"] or "null")
        after = json.loads(r["slots_json"] or "{}")
        changed = [k for k in {*after, *(before or {})} if before is not None and before.get(k) != after.get(k)]
        details_right += not changed
        fixes.update(changed)
    pct = lambda n, d: round(100 * n / d, 1) if d else None   # noqa: E731
    return {"transcripts": {**wer(checked), "to_check": to_check,
                            "by_stt": sorted(({"stt": k, **wer(v)} for k, v in by_stt.items()), key=lambda x: -x["calls"]),
                            "by_week": [{"week": k, **wer(by_week[k])} for k in sorted(by_week)]},
            "issues": {"checked": len(issues), "type_right_pct": pct(type_right, len(issues)),
                       "details_right_pct": pct(details_right, len(issues)),
                       "detail_fixes": [{"slot": k, "label": SLOT_LABELS.get(k, k), "count": n} for k, n in fixes.most_common()]},
            "misheard": misheard.pairs(1, 60, rm_id),
            "misheard_rule": {"calls": misheard.MIN_CALLS, "people": misheard.MIN_PEOPLE}}


# ---------------------------------------------------------------- feeding the scorecard
def export_candidates(out_csv: str | None = None, audio_dir: str | None = None, max_clip_s: float = 25) -> int:
    """Cut the CSP's opening complaint from every finished call into evals/audio/ and add a draft row to
    evals/candidates.csv. reference_text is left empty unless a person checked the transcript (Whisper's own text
    would score itself as perfect): someone listens, writes or checks what was really said, then moves the row to
    cases.csv. A draft exported before its call was checked is filled in once it is: only its empty fields, so
    nothing a person wrote in the file is overwritten. Returns how many drafts were added or filled in."""
    out_csv = out_csv or os.path.join(ROOT, "evals", "candidates.csv")
    audio_dir = audio_dir or os.path.join(ROOT, "evals", "audio")
    with open(os.path.join(ROOT, "evals", "cases.csv"), newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        cols, in_cases = reader.fieldnames, {row["id"] for row in reader}
    drafts = []
    if os.path.exists(out_csv):
        with open(out_csv, newline="", encoding="utf-8") as f:
            drafts = list(csv.DictReader(f))
    by_id = {row["id"]: row for row in drafts}
    if not stt.ffmpeg():
        raise RuntimeError("Cutting clips needs ffmpeg")
    os.makedirs(audio_dir, exist_ok=True)
    added = filled = 0
    for r in db.q("""SELECT * FROM recordings WHERE status='done' AND is_csp_call=1 AND issue_segment >= 0
                     ORDER BY id"""):
        case_id = f"rec{r['id']}"
        segs = json.loads(r["transcript_json"] or "[]")
        i = r["issue_segment"]
        old = by_id.get(case_id)
        if case_id in in_cases or i >= len(segs) or (old and old.get("reference_text")):
            continue
        j, end = i + 1, segs[i]["end"]
        while j < len(segs) and segs[j].get("speaker") == "csp" and segs[j]["end"] - segs[i]["start"] <= max_clip_s:
            end, j = segs[j]["end"], j + 1
        row = _draft_row(r, segs[i:j], cols, case_id)
        if old:                     # exported before: fill in what a check has added since
            if not row["reference_text"]:
                continue
            for k, v in row.items():
                if v and (not old.get(k) or (k == "notes" and old[k].startswith("DRAFT"))):
                    old[k] = v
            filled += 1
            continue
        cut = subprocess.run([stt.ffmpeg(), "-hide_banner", "-loglevel", "error", "-y",
                              "-ss", f"{max(segs[i]['start'] - 0.2, 0):.2f}", "-to", f"{end + 0.3:.2f}",
                              "-i", os.path.join(storage_dir(), r["file_path"]), "-ac", "1", "-ar", "16000",
                              "-c:a", "libopus", "-b:a", "32k", os.path.join(audio_dir, row["audio"])],
                             capture_output=True, timeout=120)
        if cut.returncode != 0:
            log.warning("Couldn't cut a clip from recording %d: %s", r["id"], cut.stderr[:200])
            continue
        drafts.append(row)
        added += 1
    if added or filled:
        with open(out_csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(drafts)
    return added + filled


def _draft_row(r: dict, lines: list[dict], cols: list[str], case_id: str) -> dict:
    heard = " ".join(s.get("heard", s["text"]) for s in lines)
    # A transcript a person checked already says what was really said: that is the reference
    said = " ".join(s["text"] for s in lines) if r["checked_at"] else ""
    slots = json.loads(r["slots_json"] or "{}") if r["issue_checked_at"] else {}
    row = dict.fromkeys(cols, "")
    row.update({k: v for k, v in slots.items() if k in cols and k not in ("id", "notes")})
    row.update(id=case_id, lang="en" if r["language"] == "en" else "hi", audio=f"{case_id}.ogg", reference_text=said,
               expected_intent=r["intent"] if r["intent"] in CATEGORIES else "",
               notes=f"DRAFT from recorded call {r['id']}: listen and "
                     + (f"check reference_text (checked by {r['checked_by']}), " if said else "fill reference_text, ")
                     + ("check the details (checked by " + r["issue_checked_by"] + "), fill expected_action. "
                        if r["issue_checked_at"] else "fill expected_action and details. ")
                     + f"Whisper heard: {heard} | AI review of the whole call: "
                     f"{r['summary']} {r['slots_json'] or ''}")
    return row


# ---------------------------------------------------------------- recordings cut short by the phone
# RM recordings with less real audio than this are set aside: status 'too_short', out of every queue (Sarvam redo,
# review, summary). Nothing is deleted or hidden; the page labels them. RECORDINGS_MIN_AUDIO_S=0 puts them all back.
MIN_AUDIO_S = float(os.environ.get("RECORDINGS_MIN_AUDIO_S", "5"))


def mark_too_short(r: dict, secs: float, quiet: bool = False):
    """Set one recording aside. Its earlier status is kept in stt_json so it can be put back exactly."""
    cache = json.loads(r.get("stt_json") or "null") or {}
    prev = (cache.get("too_short") or {}).get("prev_status") if r["status"] == "too_short" else r["status"]
    cache["too_short"] = {"audio_s": secs, "prev_status": prev, "at": time.time()}
    db.update("recordings", r["id"], status="too_short", stt_json=cache, error=None, next_try_at=None)
    (log.debug if quiet else log.info)("Recording %d has %.1f s of audio (phone says %s s): set aside as too short",
                                        r["id"], secs, r.get("duration_sec"))


def sweep_too_short() -> dict:
    """At start-up: set aside RM recordings under MIN_AUDIO_S of real audio, and put back any set aside earlier that
    no longer count as too short (the limit was lowered, or set to 0 to turn this off)."""
    back = 0
    for r in db.q("SELECT id, stt_json FROM recordings WHERE status='too_short'"):
        cache = json.loads(r["stt_json"] or "null") or {}
        info = cache.pop("too_short", None) or {}
        if MIN_AUDIO_S <= 0 or (info.get("audio_s") or 0) >= MIN_AUDIO_S:
            db.update("recordings", r["id"], status=info.get("prev_status") or "new", stt_json=cache or None)
            back += 1
    marked = 0
    if MIN_AUDIO_S > 0:
        rows = db.q("""SELECT id, file_path, status, stt_json, duration_sec FROM recordings
                       WHERE COALESCE(mode, 'rm')='rm' AND COALESCE(call_type, 'rm') != 'dc'
                         AND status IN ('new', 'done', 'failed')
                         AND transcript_edited_at IS NULL AND checked_at IS NULL""")
        for r in rows:
            path = os.path.join(storage_dir(), r["file_path"] or "")
            if not r["file_path"] or not os.path.exists(path):
                continue
            secs = stt.real_audio_seconds(path)["audio_s"]
            if secs is not None and secs < MIN_AUDIO_S:
                mark_too_short(r, secs, quiet=True)
                marked += 1
    if back or marked:
        log.warning("Too-short recordings: %d set aside, %d put back (limit %.0f s of real audio)",
                    marked, back, MIN_AUDIO_S)
    return {"set_aside": marked, "put_back": back}


def requeue_untranscribed() -> int:
    """RM recordings skipped by older rules (non-CSP number, under 2 s) or given up on, whose audio is still
    here, go back in the queue to be transcribed."""
    rows = db.q("""SELECT id, file_path FROM recordings
                   WHERE COALESCE(mode, 'rm')='rm' AND COALESCE(call_type, '')<>'dc'
                     AND (transcript_json IS NULL OR transcript_json IN ('', '[]'))
                     AND ((status='done' AND stt_json IS NULL) OR status='failed')""")
    ids = [r["id"] for r in rows if os.path.exists(os.path.join(storage_dir(), r["file_path"]))]
    for i in ids:
        db.update("recordings", i, status="new", attempts=0, error=None, next_try_at=None)
    if ids:
        log.warning("Re-queued %d recording(s) with audio but no transcript", len(ids))
        wake()
    return len(ids)


# ---------------------------------------------------------------- command line
def _cli():
    from dotenv import load_dotenv
    load_dotenv(os.path.join(ROOT, ".env"))
    p = argparse.ArgumentParser(prog="python -m app.recordings", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("token", help="make an upload token for one RM's phone")
    t.add_argument("--rm", type=int, help="the RM's id; leave out for a shared token (each RM picks their name in the app)")
    t.add_argument("--label", default="")
    sub.add_parser("tokens", help="list upload tokens")
    rv = sub.add_parser("revoke", help="revoke an upload token")
    rv.add_argument("id", type=int)
    pr = sub.add_parser("process", help="process every new recording now")
    pr.add_argument("--limit", type=int)
    sub.add_parser("list", help="list recordings")
    sub.add_parser("export", help="draft scorecard cases -> evals/candidates.csv")
    sub.add_parser("cleanup", help="re-queue every recording that has audio but no transcript")
    a = p.parse_args()
    from .logging_config import setup_logging
    setup_logging("eko.recordings")
    from .seed import seed_if_demo
    seed_if_demo()                           # as when the server starts
    if a.cmd == "token":
        tok = create_token(a.rm or None, a.label, "cli")
        who = tok["rm_name"] or "any RM (they choose their name in the app)"
        print(f"Upload token for {who} ({tok['label'] or 'no label'}). Shown only once:\n\n  {tok['token']}\n")
    elif a.cmd == "tokens":
        for t in list_tokens():
            state = "revoked" if t["revoked_at"] else "active"
            print(f"{t['id']:>3}  {state:7}  {t['rm_name']:<20} {t['label'] or '-':<24} uploads {t['uploads']}")
    elif a.cmd == "revoke":
        print("Revoked" if revoke_token(a.id) else "No active token with that id")
    elif a.cmd == "process":
        print(process_pending(a.limit))
    elif a.cmd == "list":
        for r in list_recordings():
            when = datetime.fromtimestamp(r["started_at"] or r["uploaded_at"], TZ).strftime("%d %b %H:%M")
            print(f"{r['id']:>4}  {when}  {r['rm_name'] or '-':<16} {r['status']:<6} {r['intent'] or '-':<15} "
                  f"{(r['summary'] or r['error'] or '')[:70]}")
    elif a.cmd == "export":
        print(f"Added or filled in {export_candidates()} draft case(s) in evals/candidates.csv")
    elif a.cmd == "cleanup":
        print(f"Re-queued {requeue_untranscribed()} recording(s) for transcription")


if __name__ == "__main__":
    _cli()
