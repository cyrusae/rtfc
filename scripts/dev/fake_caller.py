"""A stand-in caller for trying the bot against Discord with nothing real behind it.

Receives the bot's taps and answers the way belt or the gate would. Point a
caller's tap_url at it in a local copy of the config:

    tap_url = "http://127.0.0.1:8770/taps"

    uv run --env-file .env python scripts/dev/fake_caller.py

It accepts the tap token of any caller in .env, treats HASH below as the current
content of every request (so a card posted with another hash is answered
"stale"), and prints each tap as a line of JSON.
"""

import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer

PORT = 8770
HASH = "9c1e" + "0" * 60
TOKENS = {value for name, value in os.environ.items() if name.startswith("RTFC_TAP_TOKEN_")}

ANSWERS = {
    "approve_once": {"status": "approved", "tone": "good", "detail": "Fake caller: approved once."},
    "resume": {"status": "resumed", "tone": "good", "detail": "Fake caller: resumed."},
    "keep": {"status": "paused", "tone": "neutral", "detail": "Fake caller: staying paused."},
    "pause_all": {"status": "all paused", "tone": "neutral", "detail": "Fake caller: all paused."},
    "deny": {"status": "denied", "tone": "bad", "detail": "Fake caller: denied."},
    "freeze": {"status": "denied, frozen", "tone": "bad", "detail": "Fake caller: frozen."},
}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        tap = json.loads(self.rfile.read(int(self.headers["content-length"])))
        authed = self.headers.get("authorization", "").removeprefix("Bearer ") in TOKENS
        print(json.dumps({"authed": authed, **tap}), flush=True)
        if not authed:
            self.send_response(401)
            self.end_headers()
            return
        if not HASH.startswith(tap["hash_prefix"]):
            answer = {"status": "stale", "tone": "warn", "detail": "Out of date; nothing changed."}
        elif tap["action"] == "wait":
            # No "buttons" key: the card keeps its buttons.
            answer = {"status": "still pending", "tone": "pending", "detail": "Buttons kept."}
        else:
            answer = ANSWERS.get(tap["action"], ANSWERS["deny"])
        if tap["action"] != "wait":
            answer = {**answer, "buttons": []}
        body = json.dumps(answer).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:
        pass


if __name__ == "__main__":
    print(f"fake caller on http://127.0.0.1:{PORT}/taps", flush=True)
    HTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
