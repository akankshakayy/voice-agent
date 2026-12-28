#!/usr/bin/env bash
# Plan B: the call is on your phone, on loudspeaker, next to the laptop. This takes the agent's own voice out of the microphone.
#   up      echo cancellation on, built-in microphone on, both become the laptop's default (reload the call page afterwards)
#   down    everything back to how it was
#   status  what is on now
set -euo pipefail
F="$(cd "$(dirname "$0")/.." && pwd)/data/run/plan_b.state"
mkdir -p "$(dirname "$F")"
case "${1:-}" in
  up)
    if pactl list short sources | grep -qw eko_room_mic; then echo "Plan B is already on."; exit 0; fi
    SRC="$(pactl list short sources | awk '{print $2}' | grep -m1 -E '^alsa_input.*(_6__source|DMIC|digital)' || pactl get-default-source)"
    OLDSRC="$(pactl get-default-source)"; SNK="$(pactl get-default-sink)"
    MUTED="$(LC_ALL=C pactl get-source-mute "$SRC" | grep -c yes || true)"
    M="$(pactl load-module module-echo-cancel aec_method=webrtc source_name=eko_room_mic sink_name=eko_room_speaker source_master="$SRC" sink_master="$SNK")"
    printf '%s\n' "$M" "$SRC" "$OLDSRC" "$SNK" "$MUTED" > "$F"
    pactl set-source-mute "$SRC" 0
    pactl set-default-source eko_room_mic; pactl set-default-sink eko_room_speaker
    echo "Plan B is on: microphone on, echo removed. Reload the call page. Afterwards: $0 down";;
  down)
    [ -f "$F" ] || { echo "Plan B is not on."; exit 0; }
    { read -r M; read -r SRC; read -r OLDSRC; read -r SNK; read -r MUTED; } < "$F"
    pactl set-default-source "$OLDSRC"; pactl set-default-sink "$SNK"
    pactl unload-module "$M" 2>/dev/null || true
    [ "$MUTED" = 0 ] || pactl set-source-mute "$SRC" 1
    rm -f "$F"; echo "Plan B is off; sound settings are back as they were.";;
  status) pactl list short sources | grep -qw eko_room_mic && echo "Plan B: on" || echo "Plan B: off"; echo "microphone: $(pactl get-default-source)";;
  *) sed -n '2,5p' "$0"; exit 1;;
esac
