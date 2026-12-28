#!/usr/bin/env bash
# A virtual sound cable between a WhatsApp call in the browser and the agent. docs/DEMO_TOMORROW.md has the steps.
#   up      make the two virtual devices, and let you listen on your normal speaker or earphones
#   route   during the call: connect the browser's sound to the cable (run it again if the call was restarted)
#   watch   does "route" by itself whenever a call starts; leave it running, Ctrl-C stops it
#   status  what is connected          test   check both directions with a tone, no call needed
#   down    remove the devices again (sound settings go back to how they were)
# The laptop's default speaker and microphone are never changed.
set -euo pipefail
IDS="$(cd "$(dirname "$0")/.." && pwd)/data/run/whatsapp_cable.ids"
APPS="${CABLE_APPS:-firefox|chrome|chromium|brave|whatsapp}"
mkdir -p "$(dirname "$IDS")"

exists() { pactl list short sinks | grep -qw eko_agent; }
load() { pactl load-module "$@" >> "$IDS"; }

up() {
  if exists; then echo "The cable is already up."; return; fi
  : > "$IDS"
  local real; real="$(pactl get-default-sink)"
  load module-null-sink sink_name=eko_caller rate=48000 channels=1 sink_properties=device.description=Eko-caller-ear
  load module-null-sink sink_name=eko_agent rate=48000 channels=1 sink_properties=device.description=Eko-agent-voice
  load module-remap-source master=eko_agent.monitor source_name=eko_mic source_properties=device.description=Eko-agent-mic
  if [ "${1:-}" != "quiet" ]; then      # you hear both sides; nothing goes back into the call
    load module-loopback source=eko_caller.monitor sink="$real" latency_msec=60
    load module-loopback source=eko_agent.monitor sink="$real" latency_msec=60
  fi
  echo "Cable is up. In WhatsApp choose: microphone = Eko-agent-mic, speaker = Eko-caller-ear."
}

# ids of the browser's streams:  streams sink-inputs | streams source-outputs
streams() {
  pactl list "$1" | awk -v apps="$APPS" '
    /^(Sink Input|Source Output) #/ { id=$NF; sub("#","",id) }
    /application.name = |application.process.binary = / { if (tolower($0) ~ apps && !(id in seen)) { seen[id]=1; print id } }'
}

# A browser sound whose speaker was picked by hand in WhatsApp is locked to it and cannot be moved: its wires are changed instead.
relink() {
  local node; node="$(LC_ALL=C pactl list sink-inputs | awk -v id="#$1" '/^Sink Input/ { on=($3==id) } on && /object.id = / { gsub("\"","",$3); print $3; exit }')"
  [ -n "$node" ] && pw-dump | python3 -c '
import json, subprocess, sys
node, d = int(sys.argv[1]), json.load(sys.stdin)
info = lambda o: o.get("info") or {}
names = {o["id"]: info(o).get("props", {}).get("node.name") for o in d if o["type"].endswith(":Node")}
ports = [(o["id"], info(o)["props"].get("node.id"), info(o).get("direction")) for o in d if o["type"].endswith(":Port") and info(o).get("props")]
mine = [p for p, n, way in ports if n == node and way == "output"]
ear = [p for p, n, way in ports if names.get(n) == "eko_caller" and way == "input"]
links = [(o["id"], info(o)["output-port-id"], info(o)["input-port-id"]) for o in d if o["type"].endswith(":Link") and info(o)]
ok = bool(mine and ear)
for p in mine if ok else []:
    if not any(a == p and b in ear for _, a, b in links):
        ok &= subprocess.run(["pw-link", str(p), str(ear[0])]).returncode == 0
    for link, a, b in links:
        if ok and a == p and b not in ear:
            subprocess.run(["pw-link", "-d", str(link)])
sys.exit(not ok)' "$node"
}

route() {
  exists || { echo "Run '$0 up' first."; exit 1; }
  local n=0 i
  for i in $(streams sink-inputs); do
    if pactl move-sink-input "$i" eko_caller 2>/dev/null || relink "$i"; then n=$((n+1)); else echo "NOT connected: browser sound $i"; fi
  done
  echo "Browser sound to the agent's ear: $n stream(s)"; n=0
  for i in $(streams source-outputs); do pactl move-source-output "$i" eko_mic && n=$((n+1)); done
  echo "Agent's voice to the browser's microphone: $n stream(s)"
  [ "$n" -gt 0 ] || echo "No microphone stream yet: run this again once the WhatsApp call is connected."
}

check() {   # play a tone into sink $1, listen on source $2
  local f; f="$(mktemp --suffix=.raw)"
  timeout 2.5 parec --device="$2" --format=s16le --rate=16000 --channels=1 > "$f" & local p=$!
  sleep 0.6
  python3 -c "import math,struct,sys;sys.stdout.buffer.write(b''.join(struct.pack('<h',int(8000*math.sin(i*2*math.pi*440/16000))) for i in range(16000)))" |
    pacat --playback --device="$1" --format=s16le --rate=16000 --channels=1
  wait $p || true
  python3 - "$f" "$3" <<'P'
import array, sys
a = array.array("h", open(sys.argv[1], "rb").read()[: 2 * 10**7 // 2 * 2]); peak = max(map(abs, a), default=0)
print(("OK    " if peak > 1000 else "FAILED"), sys.argv[2], f"(level {peak})"); sys.exit(peak <= 1000)
P
  local rc=$?; rm -f "$f"; return $rc
}

case "${1:-}" in
  up) up "${2:-}";;
  route) route;;
  watch) exists || { echo "Run '$0 up' first."; exit 1; }
         echo "Watching for the call. Leave this running."; last=""
         while exists; do                                # each stream is connected once, then left alone
           ids="$(streams sink-inputs | sort | tr '\n' ' ')/ $(streams source-outputs | sort | tr '\n' ' ')"
           if [ "$ids" != "$last" ]; then
             date +%H:%M:%S; now=""
             [ "$ids" = "/ " ] && echo "No call sound." || { now="$(route 2>&1 || true)"; echo "$now"; }
             case "$now" in *"NOT connected"*) last="";; *) last="$ids";; esac      # try again
           fi
           sleep 1
         done;;
  test) exists || { echo "Run '$0 up' first."; exit 1; }
        check eko_agent eko_mic "agent's voice reaches WhatsApp's microphone"
        check eko_caller eko_caller.monitor "caller's voice reaches the agent";;
  status) exists && echo "Cable: up" || echo "Cable: down"
          echo "Browser playing: $(streams sink-inputs | wc -l), browser recording: $(streams source-outputs | wc -l)";;
  down) [ -f "$IDS" ] && tac "$IDS" | while read -r m; do pactl unload-module "$m" 2>/dev/null || true; done; rm -f "$IDS"; echo "Cable removed.";;
  *) sed -n '2,9p' "$0"; exit 1;;
esac
