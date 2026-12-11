# RM recordings cut short: what the data says about the phone

Read-only diagnosis, 11 Dec 2026. Data: every RM recording on the live server (release r0180). The real audio
length of each file was measured with ffmpeg (see docs/DATA_LOCATIONS.md § 4). A recording is "short" when it holds
**under 5 s of real audio**. The per-recording export behind this is in the server log of r0180 and on the laptop only
(real data, not in git).

## The one fact that frames everything

**1,852 of the 1,854 RM recordings come from one phone: Vandana's.** The other two were added by hand. Tokens were also made for two other RMs, but no
recording ever arrived from them. So "all 746 short ones are from Vandana's phone" means **40 % of her calls
are cut short**. It isn't that her phone is the only one doing it: hers is the only phone we have.

Every file from it has the same format: MP3, 48 kHz, mono, 32 kb/s, named `<contact or number>(<number>)_<YYYYMMDDhhmmss>.mp3`.
That is the naming of the phone's **built-in dialer recorder**, not a separate recorder app.

## What the data shows

### 1. The recorder stops; the upload doesn't truncate

For all 746 short files the length in the file header equals the real audio length (median file 3.9 KB vs 181 KB for
normal ones). The files are complete, properly closed MP3s that are simply 1–2 s long. The uploader also waits until a file
has not changed for 2 minutes before sending it. So **the phone's recorder stopped recording after a second or two**.
The file was not cut in transit or on our server. Typical length: 0.5–1.2 s (390 of the 746 are under 1 s).

### 2. It got much better on 4 Nov, then settled at about a quarter of daytime calls

| Week starting | Recordings | Short | Share |
|---|---|---|---|
| 19 Oct | 155 | 129 | 83 % |
| 26 Oct | 175 | 134 | 77 % |
| 2 Nov | 187 | 35 | **19 %** |
| 9 Nov | 139 | 50 | 36 % |
| 16 Nov | 281 | 121 | 43 % |
| 23 Nov | 339 | 112 | 33 % |
| 30 Nov | 364 | 111 | 30 % |
| 7 Dec (to 10 Dec) | 212 | 54 | 25 % |

The drop lines up with the uploader being **set up again on 4 Nov** (old token revoked at 13:06, new one made at 15:20).
Daytime calls (08:00–18:00):

| Uploader setup | Daytime short share | Evening/night short share |
|---|---|---|
| First setup (26 Oct – 4 Nov; includes older calls uploaded after setup) | 79 % (312 calls) | 83 % (18) |
| Second setup (4 Nov onwards) | **26 %** (1,352) | **81 %** (170) |

Something changed on the phone that day, and it fixed most daytime calls. Find out what was done during that re-setup
(reinstall, permissions, battery setting, recorder setting). Doing the same again may fix the rest.

### 3. Time of day is the strongest signal

Since the 4 Nov setup, short share by hour of the call:

| Hour | 9 | 10 | 11 | 12 | 13 | 14 | 15 | 16 | 17 | 18 | 19 | 20 | 21–23 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Calls | 49 | 180 | 209 | 207 | 192 | 56 | 222 | 168 | 63 | 39 | 48 | 23 | 41 |
| Short | 57 % | 31 % | 18 % | 16 % | 18 % | 46 % | 19 % | 27 % | 56 % | 74 % | 81 % | 87 % | 85–100 % |

Core office hours (11–13, 15) are at 16–19 %. The share rises at the edges of the day, at lunch (14:00) and after
office hours. That suggests **the recorder fails when Vandana is away from her desk**: commuting, at lunch, at home.
Likely causes are Bluetooth/wired earphones or a car kit, battery saver turning on (by schedule or low battery), or the
phone being locked/in the pocket with aggressive power management.

### 4. Calls to saved contacts are cut short more often

When the file name carries a contact name (the number is saved in the phone book), the short share is 58 % against 22 %
when it carries only a number (second setup). That holds in the daytime too (52 % vs 31 %). Saved contacts may be the
calls she takes away from her desk, or the dialer may handle them differently (e.g. a per-contact recording rule).

### 5. What does *not* matter

- **Direction:** incoming 39 %, outgoing 42 %. No difference.
- **Call length:** 37–46 % for calls of 10 s to 10 min. Very short calls (<10 s, 58 %) and very long ones (>10 min, 68 %)
  are a little worse, but there are few of them.
- **Gap since the previous call:** no effect (36–48 %).
- **Upload delay:** longer delays are worse (44 % for >6 h), but that follows from time of day: evening calls upload next morning.

### 6. Some short files are fragments of a call that also has a full recording

In 18 cases two files were matched to the same call, with the same call length in the phone's call log: a 1–2 s file
and a full one (e.g. 0.9 s + 9.7 s for a 10 s call, 2.5 s + 48.7 s for a 52 s call). There the recorder made a false
start and then recorded the call properly, so nothing was lost. This explains only a small part (18 of 746).

### 7. Partial cuts on longer files

55 recordings that are over 5 s still hold under half the call (46 of them in the daytime). The same problem is probably
happening later in the call. These are not set aside (they are over 5 s), but their transcripts miss part of the call.

### Not available

The uploader sends **no app version, phone model or Android version**. The app is still at version 0.1 with no
version reporting, so the data can't be split by those. Worth adding to the uploader's ping (a small change, later).

## What to check on the phone itself

In rough order of likelihood, based on the patterns above:

1. **What changed on 4 Nov.** Ask whoever re-set up the uploader that day what else they did: battery settings for the
   dialer, the recorder setting, permissions, an update. Whatever fixed daytime calls is the best lead for the rest.
2. **Earphones, Bluetooth, car.** Does she use earphones or a Bluetooth headset outside the office? Make a test call
   with a Bluetooth headset connected and one without, then compare the two recordings' lengths. Many built-in recorders
   lose the audio source when audio is routed to Bluetooth.
3. **Battery saver / power management.** Settings → Battery: is battery saver scheduled (e.g. on from 18:00 or below
   20 %)? Turn off battery optimisation ("No restrictions"/"Don't optimise") for the **Phone/Dialer app** and for the
   **Sahayak uploader**. On Xiaomi/Redmi/POCO also set Autostart on and "No restrictions" in App battery saver.
4. **Dialer call-recording settings.** Phone app → Settings → Call recording: is it "Record all calls"? Is there a
   per-contact rule ("Record selected numbers", "Record unknown numbers only")? The saved-contacts pattern points here.
   Is a second recorder app installed that could compete for the microphone?
5. **Storage.** Free space on the phone, and whether the recordings folder is on an SD card. Low storage can stop a
   recording, though the time-of-day pattern makes this less likely.
6. **Android / dialer updates.** Note the Android version, the phone model, and whether the dialer was updated around
   21 Oct – 4 Nov.

A simple test that would settle most of this: 4 test calls between two colleagues, not CSPs. Make them at the desk
and away from it, with and without earphones, and to a saved and an unsaved number. Then look at the file lengths in
the recordings folder.

## What was changed on our side

RM recordings with under 5 s of real audio are set aside as **"Too short"** (release r0180). This covers the 746
existing ones and every new upload. They are out of every queue (Sarvam redo, review, summary) and stay visible on
the recordings page with their real audio length. Nothing is deleted. Setting `RECORDINGS_MIN_AUDIO_S=0` and
restarting puts them all back to their earlier status. The earlier status is kept in `stt_json.too_short.prev_status`.
