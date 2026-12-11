# Where the data is (live server)

Measured on the LIVE app (indev.eko.in/rm-voice-agent, release r0179) on **11 Dec 2026, 16:03 IST** by
`app/data_report.py`. That module only reads: it never changes a recording, the database or an audio file. It runs
once a minute after each start-up, saves `inventory-<time>.json` and `rm_audio_lengths-<time>.csv` in
`/app/data/reports/`, and logs a compact copy (there is no shell into the container). Admins can fetch the newest
inventory at `GET /api/admin/data-report`.

The laptop database (`data/eko_agent.db`) is an old test copy (367 rows with fake paths). It is **not** the live data.

## 1. Where things are kept

Everything live sits in one persistent volume mounted at `/app/data` inside the container (eko-deploy volume
`data`; the host folder `~/voice_agent/data` is *not* mounted). The volume is 192 MB on the shared disk
(1.15 TB free).

| What | Where | Size |
|---|---|---|
| Database (SQLite, WAL) | `/app/data/eko_agent.db` | 9.3 MB |
| Audio files | `/app/data/recordings/<rmN \| dcN \| employeeN \| no-rm>/<YYYY-MM-DD>/<sha256[:16]>.<ext>` | 336 MB, 1,856 files |
| App logs (rotating, 10 MB × 5) | `/app/data/logs/` | 17.7 MB |
| Database backups (admin restore page) | `/app/data/backups/` | 4.2 MB, 7 files |
| Pre-restore copy from 26 Oct | `/app/data/eko_agent.db.before-restore-20261026-102626` | 0.2 MB |
| Data reports (this doc) | `/app/data/reports/` | 0.4 MB |

The rest lives in **columns of the `recordings` table** (one row per uploaded call):

| What | Column(s) | Written by |
|---|---|---|
| Audio path, size, phone's call length | `file_path`, `size_bytes`, `duration_sec` | upload (`save_upload`) |
| Speech-to-text result, cached | `stt_json` (Sarvam ones have `"provider": "sarvam|saaras:v4|codemix|hi-IN|2"`) | `process_one` |
| Transcript shown on the page (masked, with speakers) | `transcript_json` | `process_one` |
| Review (LLM): intent, details, issue line, sentiment, resolution, RM handling, short summary | `intent`, `slots_json`, `issue_segment`, `sentiment`, `resolution`, `rm_handling`, `summary`; model in `model`; tokens in `review_usage_json` | review step |
| Detailed summary (LLM) | `report_md`; model in `report_model`; errors in `report_error`; tokens in `summary_usage_json` | `report.py` |
| A person's corrections | `transcript_edited_at`, `checked_at`/`checked_by`, `issue_checked_at`, `edited_at`/`edited_by`, `removed_json`; the machine's own version kept in `agent_summary`, `agent_report_md`, `agent_intent`, `agent_slots_json` | recordings page |
| Word-level corrections log (recordings and tickets) | table `corrections` (63 rows) | `telemetry.py` |
| Hand-offs | `prachi_api_sent_at`/`prachi_status`, `mansi_api_sent_at`, `autogmap_status` | `prachi_loop`, AutoGMap queue |
| RM voiceprints | `rms.voiceprint_json` | admin page |

Size of the text columns: transcripts 1.1 MB, STT cache 1.4 MB, detailed summaries 1.1 MB.

### Phase 12 use-case files: laptop only

Nothing from Phase 12 is on the server, and `data/` is gitignored, so these exist **only on the laptop**
(`~/eko-rm-voice-agent/data/finetune/`, 6.1 MB):

| File | What |
|---|---|
| `raw/*.json` (941) | recordings downloaded from the live app for analysis (transcript + metadata) |
| `extracted/*.json` (67) | per-call use cases from `finetune/extract_calls.py` (66 calls + trial) |
| `tree.json`, `tree_review.md` | the 3-level use-case tree from `finetune/build_tree.py` |
| `learning_set.json` | 86 use-case instances |
| `instruction_examples.md`, `use_case_guides.json`, `best_rm_actions.json`, `playbook.json`, `real_cases.csv` | teaching material built from the above |
| `terminology*.json`, `id_formats.json`, `usable_ids.json`, `trial_ids.json`, `PHASE_12_STATUS.md` | helpers and status |

The code that made them (`finetune/*.py`) and the summaries `USE_CASES.md`, `docs/USE_CASES_REVIEW.md` are in git.

## 2. Counts (11 Dec 2026, 16:03 IST)

### Per mode

| Mode | Recordings | Audio | First call | Last call |
|---|---|---|---|---|
| RM | 1,854 | 336 MB (2 RM folders 305 MB + one `no-rm` file 31 MB) | 14 Oct 2026 | 10 Dec 2026 |
| Employee | 2 | 0.4 MB | 19 Nov 2026 | 19 Nov 2026 |
| DC | 0 | – | – | – |

All 1,856 have `call_type` = rm (no legacy DC-official calls).

### By status

| Mode | done | new (waiting) | failed |
|---|---|---|---|
| RM | 1,125 | 729 | 0 |
| Employee | 2 | 0 | 0 |

The 729 waiting are the Sarvam backlog (re-queued at start-up, newest first). They are held up by the Groq free
tier's review limit, not by Sarvam.

### Transcripts: Sarvam vs older (RM)

| Source (`stt_json`) | Recordings | With a transcript |
|---|---|---|
| Sarvam saaras:v4 codemix | 369 | 332 |
| Older: Groq Whisper (model name masked in the log; it is the `RECORDINGS_STT_MODEL` secret) | 729 | 724 |
| Older: whisper-large-v3 | 31 | 29 |
| Older: unknown | 1 | 0 |
| Never transcribed (no `stt_json`) | 724 | 0 |

3 recordings have a Sarvam transcript cached but are not yet `done` (their review is waiting).

### Reviews and summaries (RM)

| Review model | Recordings |
|---|---|
| qwen/qwen3.8-27b (Groq) | 542 |
| openai/gpt-oss-20b (Groq) | 374 |
| openai/gpt-oss-120b (Groq) | 186 |
| none | 752 |

| Detailed summary model | Recordings |
|---|---|
| openai/gpt-oss-120b | 726 |
| openai/gpt-oss-20b | 353 |
| none | 775 (23 with an error) |

### Corrections by a person (RM)

Only **2** recordings have a person-corrected and checked transcript, and 2 have an edited review. No issue lines
were checked and no lines were removed. (This matters for the LLM switch test, which asks for 20 checked recordings.)

### Hand-offs

- Prachi: **0** recordings sent (the feed is off until `PRACHI_SEND_FROM`).
- Mansi pull API: 0 marked as sent.
- AutoGMap: both Employee recordings `uploaded`.

## 3. What happens to Employee recordings today

Confirmed in the code (`app/recordings.py`, `process_one`) and in the live data. An Employee recording is **not
transcribed and not summarised**. On processing it is set straight to `done`, with
`summary = "Employee recording - no transcription"`, an empty transcript and `is_csp_call = 0`. The audio is then
queued for AutoGMap (Mansi), which uploads it only if the other number is an applicant. Both live Employee
recordings went this way: no transcript, no detailed summary, `autogmap_status = uploaded`. Not changed.

## 4. RM recordings with under 5 seconds of audio

The full list (id, RM, device, date, real audio seconds vs
`duration_sec`, status, sent to Prachi, corrected/checked) is **not in git** (real data). It is kept in
`/app/data/reports/rm_audio_lengths-20261211-160321.csv` on the server and in
`~/Downloads/RM_recordings_under_5s_2026-12-11.csv` on the laptop.

How it was measured: ffmpeg copies the audio stream to nowhere (no decoding) and reads the timestamp of the last
audio packet. That is the real audio length. `duration_sec` comes from the phone's call log and shows the whole
call even when the file holds a second or two. ffprobe isn't in the container image, so this uses the ffmpeg
that ships with `imageio-ffmpeg`. The header length that ffprobe would show was recorded too (`header_s`).

| | Count |
|---|---|
| RM recordings measured | 1,854 of 1,854 (no missing or unreadable files) |
| **Under 5 s of real audio** | **746 (40 %)** |
| … of which under 1 s | 390 |
| … 1–2 s / 2–3 s / 3–5 s | 229 / 67 / 60 |
| … where `duration_sec` says 5 s or more | 733 (median `duration_sec` 48 s, longest 2,527 s) |
| … status done / new (in the Sarvam backlog) | 534 / 212 |
| … sent to Prachi | 0 |
| … corrected or checked by a person | 0 |
| … by RM / phone | all 746 from one RM (Vandana), one phone |
| … by month | Oct 263, Nov 344, Dec 139 (21 Oct – 10 Dec) |

Nothing was deleted, moved or hidden, and upload handling is unchanged.
