"""Post sample cards through a locally running bot, to see the layout in Discord.

    uv run --env-file .env python scripts/dev/sample_cards.py [http://127.0.0.1:8000]

Posts as the callers named belt and homelab-gate in config.example.toml, using
their tokens from .env. Nothing real happens whichever button is tapped; run
scripts/dev/fake_caller.py as well to see the cards change.
"""

import os
import sys

import httpx2

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
HASH = "9c1e" + "0" * 60
BELT = {"Authorization": f"Bearer {os.environ['RTFC_TOKEN_BELT']}"}
GATE = {"Authorization": f"Bearer {os.environ['RTFC_TOKEN_GATE']}"}


def post(label: str, headers: dict, path: str, body: dict) -> dict:
    response = httpx2.post(BASE + path, headers=headers, json=body, timeout=30)
    print(label, response.status_code, response.text[:140])
    return response.json() if response.is_success else {}


# The gate's drain request. Buttons are sent out of order; the bot reorders them.
post("gate ask", GATE, "/v1/asks", {
    "request_id": "sample-gate", "content_hash": HASH, "title": "🔐 homelab",
    "requester": [
        {"label": "via", "value": "homelab-ops (Duet)", "trust": "client"},
        {"label": "says", "value": "re: your msg 15:40", "trust": "claimed"},
    ],
    "sections": [
        {"provenance": "computed", "title": "drain_node",
         "text": "node: kabandha\nflags: --ignore-daemonsets --delete-emptydir-data\ntimeout: 300s"},
        {"provenance": "ratified", "title": "What the flags mean",
         "text": "- `--ignore-daemonsets`: leave per-node agents running\n"
                 "- `--delete-emptydir-data`: pods lose scratch data; **nothing on a volume is touched**"},
    ],
    "why": [{"provenance": "fresh",
             "text": "Moving Kabandha to wired ethernet. The node needs to be empty before the "
                     "interface changes.\n\nPods will reschedule onto Babbage, which has room."}],
    "buttons": [
        {"action": "freeze", "label": "Deny + freeze", "style": "danger"},
        {"action": "approve_once", "label": "Approve once", "style": "success"},
        {"action": "deny", "label": "Deny"},
    ],
})  # fmt: skip

# belt's paused-run card: a why in two parts, ratified and agent-written.
post("belt ask", BELT, "/v1/asks", {
    "request_id": "sample-paused", "content_hash": HASH, "title": "⏸ belt · run paused",
    "requester": [{"label": "run", "value": "ve-qwen7b-morality (main)", "trust": "verified"}],
    "sections": [{"provenance": "computed", "title": "What happened",
                  "text": "provider:   openrouter\nfailures:   14 of last 20 requests (HTTP 429)\n"
                          "spent:      $3.12 of $8.00 approved"}],
    "why": [
        {"provenance": "ratified",
         "text": "Circuit breaker: pause a run when more than half of the last 20 requests fail."},
        {"provenance": "fresh",
         "text": "The provider's status page shows *degraded* since 15:00. Resuming now would "
                 "likely burn retries."},
    ],
    "buttons": [
        {"action": "keep", "label": "Keep paused"},
        {"action": "pause_all", "label": "Pause all", "style": "primary"},
        {"action": "resume", "label": "Resume", "style": "success"},
    ],
})  # fmt: skip

# A notice: no buttons, nobody pinged, footer colour chosen by the caller.
post("belt notice", BELT, "/v1/notices", {
    "request_id": "sample-cancel", "content_hash": HASH, "title": "🚫 belt · plan cancelled",
    "status": "cancelled", "tone": "bad",
    "requester": [{"label": "by", "value": "analysis-agent", "trust": "client"}],
    "sections": [{"provenance": "computed", "title": "Plan",
                  "text": "pilot · 200 requests · est. $1.40 · never started"}],
    "why": [{"provenance": "fresh", "text": "The prompt template had a typo; I'll ask again."}],
})  # fmt: skip

# A protocol: terms and a summary on the card, full text in the thread, then a
# later post in the same thread and a status update, as a grant would make.
protocol = post("belt protocol", BELT, "/v1/asks", {
    "request_id": "sample-protocol", "content_hash": HASH, "title": "📋 belt · register protocol",
    "requester": [{"label": "by", "value": "design-agent", "trust": "client"}],
    "sections": [
        {"provenance": "computed", "title": "scratch-v2",
         "text": "lots:    up to $0.50 each\ntotal:   up to $5.00\nexpires: 7 days after approval"},
        {"provenance": "computed", "title": "Full text", "place": "thread",
         "text": "1. A lot is at most $0.50 and at most 100 requests.\n\n"
                 "2. Lots are drawn one at a time.\n\n3. The total across all lots is at most $5.00."},
    ],
    "why": [{"provenance": "fresh",
             "text": "Lets me draw **small lots without asking each time**, inside a fixed total."}],
    "buttons": [{"action": "approve_once", "label": "Approve", "style": "success"},
                {"action": "deny", "label": "Deny", "style": "danger"}],
})  # fmt: skip
if protocol:
    post("thread post", BELT, f"/v1/messages/{protocol['message_id']}/thread", {
        "channel_id": protocol["channel_id"],
        "sections": [{"provenance": "computed", "title": "Lot 1 drawn",
                      "text": "$0.31 · 64 requests\ntotal so far: $0.31 of $5.00"}],
    })  # fmt: skip
