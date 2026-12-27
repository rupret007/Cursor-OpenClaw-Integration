"""Loopback-only CLI fixture for hosts without the external grokbot-send."""
import datetime
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit


def hold(reason):
    print(json.dumps({"status": "held", "reason": reason}))
    sys.exit(3)


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "--test-mode":
        hold("fixture requires --test-mode")
    hook = Path(os.environ["GROKBOT_HOOK_FILE"])
    if hook.stat().st_mode & 0o777 != 0o600:
        hold("hook must be mode 600")
    url = urlsplit(dict(line.split("=", 1) for line in hook.read_text().splitlines())["URL"])
    if url.scheme != "http" or url.hostname != "127.0.0.1" or not url.port:
        hold("loopback only")

    # Model refusal responses so CI can check that the wrapper passes them through.
    state = Path(os.environ["JARVIS_STATE_DIR"]) / f"grokbot-sends-{datetime.date.today()}.json"
    if state.exists() and len(json.loads(state.read_text())) >= 4:
        hold("daily cap reached (4/4)")
    if subprocess.run([os.environ["SHARED_WEEK_BIN"]], capture_output=True).returncode:
        hold("shared-week refused")

    body = Path(sys.argv[2]).read_bytes()
    plan_id = json.loads(body)["id"]
    client = http.client.HTTPConnection("127.0.0.1", url.port, timeout=5)
    client.request("POST", "/hook", body, {"X-Jarvis-Plan-Id": plan_id})
    if client.getresponse().status != 200:
        hold("loopback failed")
    print(json.dumps({"status": "sent", "id": plan_id}))
