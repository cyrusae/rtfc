# rtfc

The Discord approval bot: the shared piece that asks you. A calling service (belt today, the homelab approval gate next) sends it a card; it posts the card in that caller's channel, checks who tapped, tells the caller, and keeps the message's status current. It never times out into yes.

The design lives in Notion under Homelab: "Approval bot (the asker)", "Homelab approval gate (design sketch)" and belt's "Approval layer". Those pages mark which lines are decisions and which are proposals. This README covers what the code does and where it had to pick an answer the pages leave open.

## Status

A skeleton. The HTTP contract, config, card layout, button routing and tap handling are written and tested. `src/rtfc/gateway.py`, the only file that talks to Discord, has not been run against Discord yet: there is no bot application or token wired up. Nothing calls the bot yet either; belt's side of the contract is not written.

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
| bot → caller | `POST {tap_url}` | A `Tap`: request ID, hash prefix, action, who, when. The caller answers with an `Outcome` (status text, optional detail, which buttons remain). |

Callers authenticate with `Authorization: Bearer <token>`; the bot presents a separate token to the caller with each tap. The caller must compare the tap's hash prefix with the request's current hash, so a tap on a stale card does nothing, and must treat repeat taps as harmless.

A card has a title, requester lines (each marked verified, client-asserted or claimed), sections tagged `computed`, `ratified` or `fresh`, and for an ask, a why of one or more parts and up to five buttons.

## Layout

```
src/rtfc/
  contract.py   request and response models
  config.py     callers, channels, approvers; tokens from environment variables
  custom_id.py  encode and decode a button's routing label
  render.py     card body and footer; provenance ordering; overflow to a thread
  taps.py       is this tap allowed, forward it, turn the answer into a footer
  messenger.py  the interface the API uses to reach Discord
  gateway.py    discord.py implementation of that interface, and the tap listener
  app.py        FastAPI app; starts the gateway alongside it
config.example.toml
k8s/            dev manifests for the rtfc-dev namespace
```

## Choices the design pages leave open

These are mine and cheap to change now. The first two are listed as open in Notion.

- **Auth on the HTTP side:** one bearer token per caller each way, read from environment variables, with a ClusterIP Service and no Ingress. No NetworkPolicy yet.
- **Card overflow:** agent-written text moves to a thread first, then ratified text. If the computed content alone is over Discord's 2,000 characters, the bot refuses the card with a 422. It does not continue computed content in the thread.
- **Taps reach the caller by HTTP callback** to a `tap_url` in the bot's config. The alternative is the caller polling the bot, which would need the bot to hold state.
- **The card body is message content; the footer is an embed.** Status changes replace only the embed, so the bot can update a card without knowing what was on it. The embed's small print holds `caller · request_id`, which is how the bot refuses to let one caller edit another's card.
- **Statuses are free text from the caller**, not an enum. belt and the gate have different ones.
- **Hash prefix:** 12 characters travel in the button, 8 are shown on the card (the sketches show 4).
- **Unknown credentials:** rejected with a 401, and the notice in the fallback channel is limited to one a minute.
- **A channel with no approvers listed has none.** A caller with no `tap_url` can post notices and cannot ask.
- **Not built:** bundling a burst of requests into one message (belt's fatigue mitigation), and the grant card that updates a running total. Both can be done by the caller with the calls above; whether the bot should help is undecided.

## Development

```sh
uv run pytest
uv run ruff check .
uv run ruff format .
```

To run it locally against Discord:

1. Create an application and bot in the Discord developer portal and invite it to the server. In each linked channel it needs View Channel, Send Messages, Embed Links, Read Message History, Create Public Threads and Send Messages in Threads. It needs no privileged intents.
2. Copy `config.example.toml`, fill in real channel and user IDs, and export the token variables it names.
3. Start it:

```sh
export DISCORD_TOKEN=... RTFC_CONFIG=./config.toml
uv run uvicorn rtfc.app:create_app --factory --port 8000
curl localhost:8000/readyz   # ok once the gateway is connected
```

On the cluster, `skaffold dev` works as in belt (same builder and registry; see belt's README for the one-time setup). Before the first run, put real IDs in `k8s/config.yaml` and create the `rtfc-secrets` Secret as shown in `k8s/secret.example.yaml`. Run one replica only: two gateway connections would each handle every tap.

## Next

1. Run `gateway.py` against a test channel: post an ask, tap it with an echo server as the caller, restart the bot and tap an old card.
2. The gate page's second experiment, `request_noop(note)`, exercises this whole contract with nothing at stake and would be the first real caller.
3. belt's side: the `/approvals/taps` endpoint and a small client for the three calls.
