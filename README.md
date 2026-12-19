# rtfc

The Discord approval bot: the shared piece that asks you. A calling service (belt today, the homelab approval gate next) sends it a card; it posts the card in that caller's channel, checks who tapped, tells the caller, and keeps the message's status current. It never times out into yes.

The design lives in Notion under Homelab: "Approval bot (the asker)", "Homelab approval gate (design sketch)" and belt's "Approval layer". Those pages mark which lines are decisions and which are proposals. This README covers what the code does and where it had to pick an answer the pages leave open.

## Status

A skeleton. The HTTP contract, config, card layout, button routing and tap handling are written and tested. `src/rtfc/gateway.py`, the only file that talks to Discord, has no unit tests; it was run against Discord on 2026-12-18 from a laptop, with a small local server standing in for a caller. Posting asks and notices, status updates, thread posts, overflow into a thread, the unknown-credential notice and one caller being refused another's card all worked there. Taps were checked the same day: a tap that keeps the buttons and one that removes them, a tap on a card posted before a restart, a tap on an out-of-date card (shown as stale, never approved), and a tap while the caller was unreachable (shown as not delivered, buttons kept, repeat harmless). A tap from a non-approver has not been tried. Nothing real calls the bot either; belt's side of the contract is not written.

## What the bot does and does not hold

- The caller computes the card and owns approval records, policy, hashing, history and diffs. The bot delivers.
- The bot keeps no per-request state. Each button's `custom_id` carries caller, request ID, hash prefix and action, so a tap on an old message after any number of restarts still names its request. Its only persistent state is the config file.
- A card never shows a decision until the caller confirms it. The bot acknowledges the tap to Discord, forwards it, and edits the card with whatever the caller answers. If the caller is down, the card says the tap was not delivered and keeps its buttons.
- The bot enforces layout, not truth: computed content first, ratified next, agent-written last and labelled. A caller that mislabels agent text as computed is not caught.

## The contract

Request and response bodies are the models in `src/rtfc/contract.py`. With the service running, `/docs` shows them.

| Direction | Call | Purpose |
| --- | --- | --- |
| caller → bot | `POST /v1/asks` | Post a card with buttons. Returns `channel_id`, `message_id`, `thread_id`; the caller stores them. |
| caller → bot | `POST /v1/notices` | Post a card with no buttons (belt's cancels). |
| caller → bot | `PUT /v1/messages/{message_id}/status` | Change a card's footer without a tap: superseded, cancelled, expired. |
| caller → bot | `POST /v1/messages/{message_id}/thread` | Add labelled text to the card's thread, creating it if needed: agent commentary, the lots drawn on a grant, a protocol's full text. |
| bot → caller | `POST {tap_url}` | A `Tap`: request ID, hash prefix, action, who, when. The caller answers with an `Outcome` (status text, optional detail, which buttons remain). |

Callers authenticate with `Authorization: Bearer <token>`; the bot presents a separate token to the caller with each tap. The caller must compare the tap's hash prefix with the request's current hash, so a tap on a stale card does nothing, and must treat repeat taps as harmless.

A card has a title, requester lines (each marked verified, client-asserted or claimed), sections tagged `computed`, `ratified` or `fresh`, and for an ask, a why of one or more parts and up to five buttons.

### How a card looks

| Part | Shown as | Who controls it |
|---|---|---|
| Title and `via <caller>` | bold first line | caller writes the title; plain text only |
| Mentions | on an ask, the channel's approvers are pinged at the end of the first line; a notice pings nobody | bot; nothing a caller writes can ping anyone |
| Requester lines | one line of small print, each part marked *verified*, *client says* or *unverified* | caller supplies, bot marks |
| `computed` sections | verbatim in a code block, under a bold title | caller, character for character |
| `ratified` text | prose behind a quote bar, under the bot's label *approved earlier* | caller; Discord markdown allowed |
| `fresh` text | in the embed under the message, in smaller type: prose behind a quote bar, under the bot's label *agent-written* | caller; Discord markdown allowed |
| Status | the last block of the embed: status in bold, then who tapped and when, expiry, hash prefix, detail. The embed's edge is coloured | bot; the caller picks the status text and the colour |
| Buttons | green first, red second, the rest after | caller chooses labels and colours, bot orders them |

The message body is written once and never edited. A status change rewrites the embed, and the bot copies the agent-written text back from the message itself, so it still keeps no state.

Text behind a quote bar can use bold, italics, lists and code spans. It cannot leave the quote: every line gets the bar, and code fences, headings, nested quotes and masked links are neutralised. So anything on a card that is neither in a code block nor behind a bar was written by the bot.

The footer colour is the caller's `tone`: `pending` (amber), `good` (green), `bad` (red), `warn` (orange) or `neutral` (grey). An ask starts as `pending`. A tap the bot could not deliver is `warn`. Everything else is whatever the caller answers, because a status is free text and only the caller knows whether "resumed" is good news.

Buttons are reordered so the approving button and the refusing button are in the same place on every card, whatever order the caller sent. Within a colour the caller's order is kept.

## Layout

```
src/rtfc/
  contract.py   request and response models
  config.py     callers, channels, approvers; tokens from environment variables
  custom_id.py  encode and decode a button's routing label
  render.py     card body and footer; provenance ordering; overflow to a thread
  taps.py       is this tap allowed, forward it, turn the answer into a footer
  messenger.py  the interface the API uses to reach Discord
  telemetry.py  every OpenTelemetry call: spans, metrics, JSON logs
  gateway.py    discord.py implementation of that interface, and the tap listener
  app.py        FastAPI app; starts the gateway alongside it
config.example.toml
k8s/            dev manifests for the rtfc-dev namespace
```

## Choices the design pages leave open

These are mine and cheap to change now. The first two are listed as open in Notion.

- **Auth on the HTTP side:** one bearer token per caller each way, read from environment variables, with a ClusterIP Service and no Ingress. No NetworkPolicy yet.
- **Sections placed in the thread:** a section with `"place": "thread"` is posted under the card in the same call, and the card lists it by title. This is for long reference text, such as a protocol being registered: the card carries the computed terms and a short why, the thread the full text. A why cannot be placed in the thread. The thread stays open for later posts, so a registered protocol's card can collect each use of it.
- **Card overflow:** each part overflows on its own. Agent-written text moves to a thread when it is over 3,500 characters (the embed's room); ratified text moves when the message body is over 2,000. If the computed content alone is over Discord's 2,000 characters, the bot refuses the card with a 422. It does not continue computed content in the thread.
- **Taps reach the caller by HTTP callback** to a `tap_url` in the bot's config. The alternative is the caller polling the bot, which would need the bot to hold state.
- **The card body is message content; the footer is an embed.** Status changes replace only the embed, so the bot can update a card without knowing what was on it. The embed's small print holds `caller · request_id`, which is how the bot refuses to let one caller edit another's card.
- **Statuses are free text from the caller**, not an enum. belt and the gate have different ones. The footer colour is a separate field with five fixed values.
- **Markdown in ratified and agent-written text** is allowed, contained as described above. The design pages do not say either way; the alternative is to show it all as literal text.
- **Hash prefix:** 12 characters travel in the button, 8 are shown on the card (the sketches show 4).
- **Unknown credentials:** rejected with a 401, and the notice in the fallback channel is limited to one a minute.
- **A channel with no approvers listed has none.** A caller with no `tap_url` can post notices and cannot ask.
- **The bot does not know about grants or bundles.** A grant card is composed by the caller: the running total is a status update, each lot is a thread post, and a standing button stays because the caller keeps returning it. Bundling a burst into one ask is the caller's job too: holding asks back would mean per-request state and a delay on every ask, a button names one request and one hash, and only the caller can write the summary line and hash the bundle as a whole. A caller updating a total often should coalesce to one edit every few seconds, because Discord rate-limits edits.

## Telemetry

rtfc follows the cluster's telemetry contract (Notion, "Telemetry plan: OTel from day one on Flux"; cyrusae/infra `apps/xteiro` is the worked example). The image starts under `opentelemetry-instrument`, so traces and metrics go by OTLP to Alloy and on to Tempo and Prometheus. Logs are JSON on stdout with `level`, `trace_id` and `span_id`, which Alloy already tails into Loki; they are not sent over OTLP as well. All OTel calls live in `src/rtfc/telemetry.py`. Outside the container only `opentelemetry-api` is installed and every call is a no-op.

Card text never goes on a span or a metric. Spans carry the caller, request ID, hash prefix, action and Discord user ID. Metrics carry only the caller name, the card kind and an outcome.

Card text does go in the log, in full. Each thing the bot shows or is told is one `rtfc.record` line with an `event` field and the free text beside it, joined to its trace by `trace_id`:

| `event` | Free text in the line |
| --- | --- |
| `card_posted` | `content` (the card exactly as rendered), `overflow` (what went to the thread), `buttons` |
| `thread_posted` | `content` (the messages as rendered) |
| `status_updated` | `status`, `detail`, `buttons` |
| `tap` | `action`, `user_name`, `outcome`, and the caller's answer: `status`, `detail` |

So Loki holds what you were shown and what you tapped, for as long as Loki keeps logs. It is a debugging record, not the approval record; that stays with the caller. In Grafana: `{namespace="rtfc"} | json | event="card_posted"`.

### What it emits

- **Request spans** for callers' requests, named by route (`POST /v1/asks`), with `rtfc.caller`, `rtfc.kind`, `rtfc.request_id`, `rtfc.hash_prefix` and `rtfc.message_id`. A `traceparent` header from the caller is continued, so belt's "ask for approval" span is the parent. `/healthz` and `/readyz` get no spans.
- **`rtfc.tap`**, one trace per button press, from the tap to the card's edit, with the action and what became of it. Its child **`rtfc.tap.forward`** is the POST to the caller's `tap_url`; it sends `traceparent`, so the caller's handling of the tap nests under it. This one is written by hand because there is no instrumentation for httpx2.
- **Zero-code spans** for discord.py's calls to Discord's REST API (aiohttp).
- **Metrics** (names as Prometheus shows them; `job="rtfc"`):
  - `rtfc_gateway_connected`, 1 or 0
  - `rtfc_cards_posted_total` by caller, kind (ask, notice) and outcome (posted, too_long, discord_error)
  - `rtfc_taps_total` by caller and outcome (delivered, not_delivered, refused_not_approver, refused_wrong_channel, refused_unknown_caller, refused_foreign)
  - `rtfc_tap_forward_duration_seconds` by caller and outcome
  - `rtfc_status_updates_total` and `rtfc_thread_posts_total` by caller and outcome
  - `rtfc_auth_rejected_total`
  - `http_server_request_duration_seconds` by method, route and status, from the FastAPI instrumentation

A tap's trace and the ask's trace are separate, because the bot keeps no per-request state to join them with. Both carry `rtfc.request_id`, and the caller, which does keep state, can link them.

### Alerts

`k8s/prometheusrule.yaml` has four: the gateway disconnected for 5 minutes, nothing reported for 15 minutes, a tap that did not reach its caller, and a request with an unknown credential. They filter on `deployment.environment.name=prod`, and Skaffold does not apply the file; it moves to cyrusae/infra with the Flux launch.

### Not checked yet

Verified locally: the app run under `opentelemetry-instrument` with console exporters and a fake Discord layer, and the image built and started with Docker on the laptop. With the homelab offline, nothing has been sent to Alloy, and the Prometheus names above are the expected translation, not names read back from Prometheus. The only Discord span seen so far is the login call, made with a deliberately bad token.

If the gateway stops for a reason a retry will not fix (a bad token, say), rtfc logs the error and exits, so the pod restarts visibly instead of sitting there not ready.

## Development

```sh
uv run pytest
uv run ruff check .
uv run ruff format .
```

To run it locally against Discord:

1. Create an application and bot in the Discord developer portal and invite it to the server. In each linked channel it needs View Channel, Send Messages, Embed Links, Read Message History, Create Public Threads and Send Messages in Threads. It needs no privileged intents.
2. Copy `config.example.toml` to `config.toml` and fill in real channel IDs, and your user ID under `[people]` (in Discord, turn on Developer Mode, then right-click a channel or user and Copy ID).
3. Copy `.env.example` to `.env` and fill in the bot token and one pair of tokens per caller. Both copies are git-ignored.
4. Start it:

```sh
uv run --env-file .env uvicorn rtfc.app:create_app --factory --port 8000
curl localhost:8000/readyz   # ok once the gateway is connected
```

That run emits no telemetry. To see spans and metrics on the terminal, install the extra and start it the way the image does:

```sh
OTEL_SERVICE_NAME=rtfc OTEL_TRACES_EXPORTER=console OTEL_METRICS_EXPORTER=console OTEL_LOGS_EXPORTER=none \
  uv run --env-file .env --extra otel opentelemetry-instrument uvicorn rtfc.app:create_app --factory --port 8000
```

On the cluster, `skaffold dev` works as in belt (same builder and registry; see belt's README for the one-time setup). Before the first run, put real IDs in `k8s/config.yaml` and create the `rtfc-secrets` Secret as shown in `k8s/secret.example.yaml`. Run one replica only: two gateway connections would each handle every tap.

## Next

1. Run `gateway.py` against a test channel: post an ask, tap it with an echo server as the caller, restart the bot and tap an old card. With the homelab back, look at one of those traces in Grafana, which is the last item of the telemetry plan's definition of done.
2. The gate page's second experiment, `request_noop(note)`, exercises this whole contract with nothing at stake and would be the first real caller.
3. belt's side: the `/approvals/taps` endpoint and a small client for the three calls.
