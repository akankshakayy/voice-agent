"""The Sahayak assistant's Ollama relay: runs on the server HOST (not in the container), as a user systemd service.

It long-polls the app over HTTPS for an assistant step that needs the server's own model, runs it on the host's
loopback-only Ollama (127.0.0.1:11434, the owner's ollama-ci.service) and posts the answer back. No port is opened:
the container never connects to the host. Standard library only. Settings (a 0600 file, never printed):

    ~/.config/sahayak-relay.env:  RELAY_TOKEN=...   APP_URL=https://indev.eko.in/rm-voice-agent
                                  OLLAMA_URL=http://127.0.0.1:11434   (optional)

See docs/ASSISTANT_BRAIN.md.
"""
import json
import os
import time
import urllib.error
import urllib.request

ENV = os.path.expanduser("~/.config/sahayak-relay.env")


def settings() -> dict:
    out = {}
    with open(ENV) as f:
        for line in f:
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.strip().split("=", 1)
                out[k] = v
    return out


def http(method: str, url: str, token: str | None = None, body: dict | None = None, timeout: float = 60):
    h = {"Content-Type": "application/json", "User-Agent": "sahayak-relay"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, json.dumps(body).encode() if body is not None else None, h, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        return r.status, (json.loads(raw) if raw else None)


def main():
    s = settings()
    app, token = s["APP_URL"].rstrip("/"), s["RELAY_TOKEN"]
    ollama = s.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
    print("sahayak relay: polling", app, flush=True)
    while True:
        try:
            status, job = http("GET", f"{app}/api/assistant/relay/next", token, timeout=40)
        except Exception as e:  # noqa: BLE001 - the app restarts on deploys; keep trying
            print("poll failed:", type(e).__name__, str(e)[:120], flush=True)
            time.sleep(10)
            continue
        if status != 200 or not job:
            continue
        t0 = time.time()
        try:
            _, result = http("POST", f"{ollama}/v1/chat/completions", body=job["body"], timeout=900)
        except urllib.error.HTTPError as e:
            result = {"error": f"ollama {e.code}: {e.read()[:200].decode(errors='replace')}"}
        except Exception as e:  # noqa: BLE001
            result = {"error": f"ollama: {type(e).__name__}: {str(e)[:150]}"}
        try:
            http("POST", f"{app}/api/assistant/relay/{job['id']}", token, result, timeout=30)
        except Exception as e:  # noqa: BLE001
            print("post failed:", type(e).__name__, str(e)[:120], flush=True)
        print(f"job {job['id']}: {'error' if 'error' in result else 'ok'} in {time.time() - t0:.1f} s", flush=True)


if __name__ == "__main__":
    main()
