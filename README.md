# rtfc

The Discord approval bot: the shared piece that asks you. A calling service (belt today, the homelab approval gate next) sends it a card; it posts the card in that caller's channel, checks who tapped, tells the caller, and keeps the message's status current. It never times out into yes.

The design lives in Notion under Homelab: "Approval bot (the asker)", "Homelab approval gate (design sketch)" and belt's "Approval layer". Those pages mark which lines are decisions and which are proposals. This README covers what the code does and where it had to pick an answer the pages leave open.

## Status

Running on the homelab under Flux since 2026-12-27 (namespace `rtfc`, from cyrusae/infra `apps/rtfc`), with belt's dev copy as its first caller there.

| | State |
| --- | --- |
| HTTP contract, config, card layout, tap handling | Written, with tests (`uv run pytest`) |
| Discord side (`src/rtfc/gateway.py`) | Run against Discord on 2026-12-18 with a stand-in caller. Posting, status updates, threads, overflow, approver pings and taps all worked, including a tap after a restart, a tap on an out-of-date card and a tap while the caller was down. Its logic also has tests against stand-in objects. |
| Not yet tried | A tap from someone who is not an approver, against Discord. A thread reopening after Discord archives it. |
| Telemetry | Checked on the cluster on 2026-12-27: metrics in Prometheus under the names listed below, a request trace in Tempo, and the log line in Loki carrying the same trace ID. Tap spans and tap metrics followed the same day, from belt's dev copy. |
| Deployment | Launched on Flux on 2026-12-27: callers reach it at `http://rtfc.rtfc.svc:8000`, and a NetworkPolicy admits only callers' namespaces. Releasing, the sealed config and tokens, and adding a caller are in cyrusae/infra `apps/rtfc/README.md`. `skaffold run` into `rtfc-dev` also works, but only with the Flux copy stopped. |
| Callers | belt's side exists (cyrusae/belt, pull request 2, written against rtfc at `c808720`): asks for plans and protocol registrations, cancel notices as replies, status updates, and a tap endpoint at `/approvals/taps`. The two were run together on a laptop on 2026-12-21: a plan ask, a cancel and a reply notice all showed up as expected. The homelab gate does not exist. taisks, a prototype third caller, was run against rtfc by its author on 2026-12-26 and then shelved; it is listed here as a prospective caller in case it is revived, and nothing in the bot is specific to it. |

**If you are writing a caller, read [docs/CONTRACT.md](docs/CONTRACT.md).**

## What the bot does and does not hold

- The caller computes the card and owns approval records, policy, hashing, history and diffs. The bot delivers.
- The bot keeps no per-request state. Each button's `custom_id` carries caller, request ID, hash prefix and action, so a tap on an old message after any number of restarts still names its request. Its only persistent state is the config file.
- A card never shows a decision until the caller confirms it. The bot acknowledges the tap to Discord, forwards it, and edits the card with whatever the caller answers. If the caller is down, the card says the tap was not delivered and keeps its buttons.
- The bot enforces layout, not truth: computed content first, ratified next, agent-written last and labelled. A caller that mislabels agent text as computed is not caught.

## The contract

[docs/CONTRACT.md](docs/CONTRACT.md) is the guide for callers: the calls, the card fields, what a tap looks like and what a caller must do with one. The shapes themselves are the models in `src/rtfc/contract.py`; a running bot serves them at `/docs`.

| Direction | Call | Purpose |
| --- | --- | --- |
| caller → bot | `POST /v1/asks` | Post a card with buttons, and ping the channel's approvers. |
| caller → bot | `POST /v1/notices` | Post a card with no buttons. |
| caller → bot | `PUT /v1/messages/{message_id}/status` | Change a card's status without a tap: superseded, cancelled, expired, a running total. |
| caller → bot | `POST /v1/messages/{message_id}/thread` | Add text to the card's thread. |
| bot → caller | `POST {tap_url}` | Deliver a tap. The caller answers with what the card should now say. |

### How a card looks

| Part | Shown as | Who controls it |
|---|---|---|
| Title and `via <caller>` | bold first line | caller writes the title; plain text only |
| Mentions | on an ask, the channel's approvers are pinged at the end of the first line; a notice pings nobody | bot; nothing a caller writes can ping anyone |
| Requester lines | one line of small print, each part marked *verified*, *client says* or *unverified* | caller supplies, bot marks |
| `computed` sections | as `text`: verbatim in a code block, under a bold title. As `facts` or `rows`: formatted lines or bullets, with money in bold and identifiers as code spans | caller supplies the parts; the bot escapes and formats them |
| `ratified` text | prose behind a quote bar, under the bot's label *approved earlier* | caller; Discord markdown allowed |
| `fresh` text | in the embed under the message, in smaller type: prose behind a quote bar, under the bot's label *agent-written* | caller; Discord markdown allowed |
| Status | the last block of the embed: status in bold, then who tapped and when, expiry, hash prefix, detail. The embed's edge is coloured | bot; the caller picks the status text and the colour |
| Buttons | green first, red second, the rest after | caller chooses labels and colours, bot orders them |

The message body is written once and never edited. A status change rewrites the embed, and the bot copies the agent-written text back from the message itself, so it still keeps no state.

Text behind a quote bar can use bold, italics, lists and code spans. It cannot leave the quote: every line gets the bar, and code fences, headings, nested quotes and masked links are neutralised. So a bar means a person or an agent wrote it, and anything without one came from code: the caller's computed content, escaped, or the bot's own labels.

The footer colour is the caller's `tone`: `pending` (amber), `good` (green), `bad` (red), `warn` (orange) or `neutral` (grey). An ask starts as `pending`. A tap the bot could not deliver is `warn`. Everything else is whatever the caller answers, because a status is free text and only the caller knows whether "resumed" is good news.

Buttons are reordered so the approving button and the refusing button are in the same place on every card, whatever order the caller sent. Within a colour the caller's order is kept.

## Layout

```
src/rtfc/
  contract.py   request and response models
  config.py     callers, channels, people and approvers; tokens from environment variables
  custom_id.py  encode and decode a button's routing label
  render.py     card body, embed text and status block; provenance ordering; overflow
  taps.py       is this tap allowed, forward it, turn the answer into a status
  messenger.py  the interface the API uses to reach Discord; button order
  telemetry.py  every OpenTelemetry call: spans, metrics, JSON logs
  gateway.py    discord.py implementation of that interface, and the tap listener
  app.py        FastAPI app; starts the gateway alongside it
docs/CONTRACT.md      the guide for callers
scripts/dev/          a stand-in caller and sample cards, for trying it against Discord
scripts/build-image.sh
config.example.toml   callers, channels, approvers
.env.example          the secrets a local run needs
k8s/                  dev manifests for the rtfc-dev namespace, and the alert rules
tests/
```

## Configuration

One TOML file, at the path in `RTFC_CONFIG`. It is the bot's only persistent state. Secrets are never written in it; each `*_env` key names an environment variable.

| Setting | Meaning |
| --- | --- |
| `fallback_channel` | Where a caller with no channel posts, and where the unknown-credential notice goes |
| `[people]` | Names for Discord user IDs, so approver lists can say who they mean |
| `[callers.<name>]` | `channel` (optional), `tap_url` (optional; without it the caller can only send notices), `token_env`, `tap_token_env` |
| `[[channels]]` | `id` and `approvers`: names from `[people]` or bare user IDs. A channel with no entry has no approvers. |

The file is read once at startup. A misspelt name, a stray top-level setting, a missing secret or two callers sharing a token stops the bot from starting.

| Environment variable | Meaning |
| --- | --- |
| `RTFC_CONFIG` | Path to the config file |
| `DISCORD_TOKEN` | The bot's token |
| whatever `token_env` and `tap_token_env` name | One pair per caller |
| `RTFC_LOG_FORMAT` | `json` for one JSON object per line (the image's default); anything else leaves logging alone |
| `RTFC_LOG_LEVEL` | Default `INFO` |
| `OTEL_*` | Standard OpenTelemetry settings; see Telemetry |

## Choices the design pages leave open

These were picked while building and are cheap to change. The Notion pages listed auth on the HTTP side and card overflow as open; the rest they do not cover.

- **Auth on the HTTP side:** one bearer token per caller each way, read from environment variables, with a ClusterIP Service and no Ingress. No NetworkPolicy yet.
- **Sections placed in the thread:** a section with `"place": "thread"` is posted under the card in the same call, and the card lists it by title. This is for long reference text, such as a protocol being registered: the card carries the computed terms and a short why, the thread the full text. A why cannot be placed in the thread. The thread stays open for later posts, so a registered protocol's card can collect each use of it.
- **Card overflow:** each part overflows on its own. Agent-written text moves to a thread when it is over 3,500 characters (the embed's room); ratified text moves when the message body is over 2,000. If the computed content alone is over Discord's 2,000 characters, the bot refuses the card with a 422. It does not continue computed content in the thread.
- **Taps reach the caller by HTTP callback** to a `tap_url` in the bot's config. The alternative is the caller polling the bot, which would need the bot to hold state.
- **The card is a message plus one embed.** The message body is never edited. A status change rewrites the embed, carrying the agent-written text over from the message itself. The embed's small print holds `caller · request_id`, which is how the bot refuses to let one caller edit another's card.
- **Statuses are free text from the caller**, not an enum. belt and the gate have different ones. The footer colour is a separate field with five fixed values.
- **Markdown in ratified and agent-written text** is allowed, contained as described above. The design pages do not say either way; the alternative is to show it all as literal text.
- **Hash prefix:** 12 characters travel in the button, 8 are shown on the card (the sketches show 4). Settled at 8 on 2026-12-26.
- **Retries:** posting the same card again within a few minutes returns the first card and posts nothing. The bot gives Discord a nonce derived from everything the person would see, and Discord does the remembering, so the bot still keeps no state. Checked against Discord on 2026-12-21, with and without a thread.
- **Replies:** a card can be posted as a reply to one of the caller's own cards (`reply_to`).
- **One Discord application** for development and production, by choice. The cost is that only one copy of the bot may be connected at a time: Discord sends every tap to every connected copy, so a laptop copy running alongside the cluster's would each forward the tap, and the card would show whichever answered last. Stop one before starting the other.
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

So Loki holds what you were shown and what you tapped, for as long as Loki keeps logs. It is a debugging record, not the approval record; that stays with the caller. In Grafana: `{namespace="rtfc-dev"} | json | event="card_posted"` (the namespace is whichever one the bot runs in).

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

Four, in cyrusae/infra `apps/rtfc/prometheusrule.yaml`: the gateway disconnected for 5 minutes, nothing reported for 15 minutes, a tap that did not reach its caller, and a request with an unknown credential. They filter on `deployment.environment.name=prod`, so a Skaffold run in `rtfc-dev` pages nobody.

### What has been checked

On the cluster, 2026-12-27, from the `rtfc-dev` pod: one notice, one thread post and one status update.

- Prometheus has `rtfc_gateway_connected`, `rtfc_cards_posted_total`, `rtfc_status_updates_total`, `rtfc_thread_posts_total` and the `http_server_*` family, all with `job="rtfc"`, `deployment_environment_name` and the `k8s_*` labels the alert rules filter on.
- Tempo has the request's trace: `POST /v1/notices` with the call to Discord under it, and the `k8s.*` attributes Alloy adds.
- Loki has the `card_posted` line with the same trace ID.

Later the same day belt's dev copy (`belt-dev`) posted two asks through it and both were approved from Discord: `rtfc_taps_total` and `rtfc_tap_forward_duration_seconds` appeared with `outcome="delivered"`, and Tempo has the `rtfc.tap` trace with `rtfc.tap.forward` and the calls to Discord under it. belt's own spans were not in that trace, so the join through `traceparent` is unconfirmed.

After the Flux launch the same evening, the alert rules loaded and evaluate cleanly, and belt's dev copy posted an ask through the production bot that was approved from Discord and delivered.

Not seen yet: `rtfc_auth_rejected_total`, because nothing has sent a bad credential, and any of the alerts firing.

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

On the cluster, `skaffold dev` works as in belt (same builder and registry; see belt's README for the one-time setup). Skaffold does not apply the config or the secret, because one holds your server's IDs and the other holds tokens. Before the first run, make both by hand:

```sh
kubectl apply -f k8s/namespace.yaml
# k8s/config.local.toml is git-ignored: the config.toml inside k8s/config.example.yaml with real IDs
kubectl -n rtfc-dev create configmap rtfc-config --from-file=config.toml=k8s/config.local.toml
# as in k8s/secret.example.yaml; values must not carry the quotes a .env file may have
kubectl -n rtfc-dev create secret generic rtfc-secrets --from-literal=DISCORD_TOKEN=... ...
```

The service is forwarded to `localhost:8000` by `skaffold dev`; after `skaffold run`, use `kubectl -n rtfc-dev port-forward svc/rtfc 8000`. Neither restarts the pod when the config or secret changes: `kubectl -n rtfc-dev rollout restart deploy/rtfc`.

Run one replica only, and stop any laptop copy first: two gateway connections would each handle every tap.

### Trying it against Discord without a real caller

`scripts/dev/fake_caller.py` listens on `127.0.0.1:8770` and answers taps the way a caller would. `scripts/dev/sample_cards.py` posts one card of each kind. With a local config whose `tap_url`s point at the fake caller:

```sh
uv run --env-file .env python scripts/dev/fake_caller.py          # terminal 1
uv run --env-file .env uvicorn rtfc.app:create_app --factory --port 8000   # terminal 2
uv run --env-file .env python scripts/dev/sample_cards.py         # terminal 3
```

Each ask pings the channel's approvers. On macOS the bot verifies Discord's certificate against the system trust store, so no extra certificate setup is needed.

## Next

1. The gate page's `request_noop(note)` experiment as a second caller. (The first trial with belt is done: both on a laptop, rtfc on port 8100 and belt on 8010.)
2. Add the gate as a caller when it exists: cyrusae/infra `apps/rtfc/README.md`, "Adding a caller". (Production belt became a caller on 2026-12-28, with its own channel; belt's dev copy keeps the older one.)
3. Decide whether callers and the bot need more than bearer tokens and the NetworkPolicy between them.

## Licence

MIT; see [LICENSE](LICENSE).
