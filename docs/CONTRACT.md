# Calling rtfc

What a service needs to know to ask a person for approval through rtfc. belt and the homelab gate are the intended callers, and taisks is a shelved prototype that may come back as a third; anything else that can make and receive HTTP requests can be one.

The exact request and response shapes are the pydantic models in `src/rtfc/contract.py`. A running bot serves them as OpenAPI at `/docs` and `/openapi.json`. This page explains what they mean and what the bot expects of you.

## Who does what

| | The caller | rtfc |
|---|---|---|
| Approval records, policy, history | owns them | keeps none |
| What a request is, and its hash | computes | carries a prefix of the hash in each button |
| What the card says | writes every word of the content | lays it out, labels it, orders it, pings approvers |
| Who may approve | — | checks the tapper against the channel's approver list |
| Whether a tap counts | decides, and says what the card should show | shows a decision only after the caller confirms it |
| Waiting, expiry, supersession | tracks them and tells the bot | edits the card when told |

The bot keeps no per-request state. Everything it needs to route a tap is in the button, and everything it needs to edit a card is on the card. You can restart it at any time and old cards keep working.

Unanswered means no. The bot never turns silence into a decision; if you want a card to expire, you decide when and send a status update.

## Setting up a caller

An entry in the bot's config file, and two secrets:

```toml
[callers.belt]
channel = 222222222222222222           # omit to use the fallback channel
tap_url = "http://belt.belt.svc:8000/approvals/taps"   # omit if you only send notices
token_env = "RTFC_TOKEN_BELT"          # you present this to the bot
tap_token_env = "RTFC_TAP_TOKEN_BELT"  # the bot presents this to you
```

- Caller names are 1–16 characters of `a-z`, `0-9` and `-`.
- Send `Authorization: Bearer <token>` on every request. An unknown token gets a 401 and a notice in the fallback channel.
- Check the bearer token on every tap you receive. It is the only thing that says the tap came from the bot.
- Both directions are plain HTTP inside the cluster. The bot has no Ingress.

## Where it runs

- **Address:** `http://rtfc.rtfc.svc:8000`, from inside the cluster only. There is no Ingress.
- **Managed by Flux** from cyrusae/infra `apps/rtfc`. Its README there has the steps for releasing a version, changing the config and changing a token.
- **A caller's namespace must be let in.** A NetworkPolicy admits only the namespaces of known callers and lets the bot reach only those namespaces on port 8000 for taps. A caller with its own NetworkPolicy has to allow the `rtfc` namespace in both directions too.
- **Adding a caller takes three changes** in infra `apps/rtfc`: an entry in the sealed config, its two tokens in the sealed tokens, and its namespace in the NetworkPolicy.
- **A development copy of a caller is its own caller**, with its own name and tokens, as `belt-dev` is. It uses the same bot.
- **Only one copy of the bot may be connected.** Development and production share one Discord application, and Discord sends every tap to every connected copy. Stop the production copy before starting another.

## The calls

| Call | What it does | Returns |
|---|---|---|
| `POST /v1/asks` | Posts a card with buttons and pings the channel's approvers | 201 `Posted` |
| `POST /v1/notices` | Posts a card with no buttons; pings nobody | 201 `Posted` |
| `PUT /v1/messages/{message_id}/status` | Changes a card's status block, and optionally its buttons | 204 |
| `POST /v1/messages/{message_id}/thread` | Adds text to the card's thread, creating it if needed | 201 `ThreadPosted` |
| `POST /v1/asks/preview`, `POST /v1/notices/preview` | Returns what would be posted and its length; posts nothing | 200 `Preview` |
| `POST {tap_url}` (bot → you) | Delivers a tap | you answer 200 `Outcome` |

`Posted` is `{channel_id, message_id, thread_id}`. Store it with the request: the status and thread calls need `channel_id` and `message_id`. All IDs are strings.

Errors you should expect:

| Status | Meaning |
|---|---|
| 401 | Unknown token |
| 404 | No such card, or it is not one of yours (also for `reply_to`) |
| 409 | You sent an ask but have no `tap_url` |
| 422 | The body does not match the model, or the card's computed content does not fit |
| 500 | Discord refused or was unreachable. Nothing is left half-posted: a card whose thread failed is removed. Retry. |

## If a post times out, send it again

You cannot tell a post that failed from one that worked but whose answer was lost. Send the same request again. If the first one did reach Discord, no second card is posted and you get the first card's `message_id` back; if it had a thread, the thread is not posted twice.

This works for a few minutes after the first attempt, which is how long Discord remembers. It depends on the request being the same: same request ID, hash, text, status, buttons and `reply_to`. After that window a retry posts a second card, so do not retry from a queue hours later without checking.

## A card

```json
{
  "request_id": "req-42",
  "content_hash": "9c1e4f…",
  "title": "🔐 homelab",
  "requester": [
    {"label": "via", "value": "homelab-ops (Duet)", "trust": "client"}
  ],
  "sections": [
    {"provenance": "computed", "title": "drain_node", "text": "node: kabandha"},
    {"provenance": "ratified", "title": "What it does", "text": "Evicts every pod on the node."}
  ],
  "why": [
    {"provenance": "fresh", "text": "Moving Kabandha to wired ethernet."}
  ],
  "buttons": [
    {"action": "approve_once", "label": "Approve once", "style": "success"},
    {"action": "deny", "label": "Deny", "style": "danger"}
  ],
  "expires_at": "2026-12-18T16:13:00Z"
}
```

| Field | Rules |
|---|---|
| `request_id` | 1–40 characters of letters, digits, `_`, `.`, `-`. Yours to choose; it comes back in every tap. |
| `content_hash` | 12–128 lowercase hex characters. Hash everything the person is approving, including text you place in the thread. The first 12 characters travel in each button; 8 are shown. |
| `title` | Up to 100 characters, shown as plain text. |
| `requester` | Who is asking, as label/value lines. Shown, never interpreted. |
| `sections` | The content. Each has a `provenance`, exactly one of `text`, `facts` or `rows`, an optional `title`, and an optional `place`. |
| `why` | Required on an ask, at least one part; optional on a notice. Each part is `ratified` or `fresh`. |
| `buttons` | 1–5 on an ask. `action` is 1–24 characters of `a-z`, `0-9`, `_` and is what you get back. |
| `expires_at` | Optional. Shown on the card. The bot does not act on it. |
| `reply_to` | Optional. The `message_id` of one of your own cards in the same channel; the new card is posted as a reply to it. Anything else gets a 404. |

A notice also takes `status` (default `"notice"`) and `tone`.

### Provenance: say where each piece of text came from

Every section and every part of the why carries one of three tags. The bot orders and presents by them, so the person can tell at a glance what to trust.

| Tag | Use it for | Shown as |
|---|---|---|
| `computed` | What your code calculated or will execute: the verbatim call, costs, counts, a dry run | Verbatim in a code block, in the message body |
| `ratified` | Text the person approved earlier: a gloss, a registered protocol's terms | Prose behind a quote bar, labelled *approved earlier*, in the message body |
| `fresh` | Anything an agent wrote for this request | Prose behind a quote bar, labelled *agent-written*, in the embed below, in smaller type |

The bot enforces the layout, not the truth. If you tag an agent's sentence as `computed`, it will be shown as computed. Getting the tags right is the caller's half of the bargain.

`ratified` and `fresh` text may use Discord markdown: bold, italics, lists, code spans. It cannot escape its quote, start a heading, hide a link behind other text, or ping anyone.

### Facts and rows: computed content that is not a code block

A code block is right when every character matters: a verbatim call, a diff line such as `max_tokens 512 → 1024`. For a summary or a list it reads heavily. A `computed` section can carry `facts` or `rows` instead of `text`, and the bot formats them.

```json
{"provenance": "computed", "title": "Plan", "facts": [
  {"label": "Project", "value": "grounding-gap", "role": "id"},
  {"label": "Ceiling", "value": "$0.01", "role": "money", "note": "allocations $0.00"}
]}
```

```json
{"provenance": "computed", "title": "Lots", "rows": [
  {"title": "claude-haiku-5.5-none", "facts": [
    {"value": "anthropic/claude-haiku-5.5", "role": "id"},
    {"value": "2,930 items"},
    {"value": "$2.50", "role": "money"}
  ]}
]}
```

| | Shown as |
|---|---|
| A fact | One line: the label in italics, then the value, then the note |
| A row | One bullet: the title in bold, then its facts separated by ` · ` |
| `role: "money"` | The value in bold |
| `role: "id"` | The value as a code span. For names that must match exactly. |
| `role: "plain"` (default) | The value as plain text |

You say what a value is and the bot decides how that looks. Send no markup: every label, value, note and title is escaped, so asterisks and backticks show as themselves. Facts and rows have no quote bar. On a card, a bar means a person or an agent wrote the text; no bar means code produced it.

Limits: 40 facts or 60 rows in a section, 6 facts in a row; a label is up to 30 characters, a value 80, a note 120, a row title 80. Facts and rows are for `computed` sections only. They look the same in a thread as on a card, and a long list continues in the next thread message between rows.

### Requester trust

| `trust` | Means | Shown as |
|---|---|---|
| `verified` | You checked a credential | *✓ verified* |
| `client` | The client software asserted it | *client says* |
| `claimed` | The model said so | *unverified* |

### Length

| Part | Room | When it does not fit |
|---|---|---|
| Message body (title, requester, `computed`, `ratified`) | 2,000 characters | `ratified` text moves to the thread. If the `computed` content alone is too long, the ask is refused with a 422: the bot never cuts or moves it. |
| Embed (`fresh`) | about 3,500 characters | All `fresh` text moves to the thread, and the card says so. |

Formatting adds characters: a bold value costs 4, a code span 2, a bullet 2, and each escaped character 1. To know whether a card fits before sending it, `POST /v1/asks/preview` or `POST /v1/notices/preview` with the same body. Nothing is posted. The answer has the card as it would be sent (`content`, `aside`, `thread`) and `body_chars` against `body_limit`; a card that would be refused gets the same 422.

To put something in the thread on purpose, give the section `"place": "thread"`. The card lists it by title and the thread is created in the same call. Use this for long reference text, such as the full text of a protocol: terms and a short why on the card, the text below it. A why cannot be placed in the thread.

In a thread, text is shown as quoted prose, including `computed` text, which is escaped so that it still reads exactly as written. Facts and rows look as they do on a card.

### Buttons

You choose the labels, the actions and the colours. The bot orders them: `success` (green) first, `danger` (red) second, the rest after, keeping your order within a colour. Use green for the button that lets the request go ahead and red for the one that stops it, so they sit in the same place on every card.

## Taps

When an approver taps a button, the bot POSTs this to your `tap_url`:

```json
{
  "caller": "belt",
  "request_id": "req-42",
  "hash_prefix": "9c1e4f000000",
  "action": "approve_once",
  "user_id": "333333333333333333",
  "user_name": "Cyrus",
  "tapped_at": "2026-12-18T15:58:03.120Z",
  "channel_id": "222222222222222222",
  "message_id": "444444444444444444"
}
```

Before it reaches you, the bot has checked that the button is yours, that it was tapped in your channel, and that the tapper is an approver there. Anyone else gets a private refusal and you hear nothing.

You must:

1. **Check the bearer token.**
2. **Compare `hash_prefix` with the first 12 characters of the request's current hash.** If they differ, the person was looking at an old version. Change nothing and answer with a status that says so.
3. **Treat a repeat as harmless.** The same tap can arrive twice: the person can tap twice, and the bot's card says "tap again" when a delivery fails. Applying the same decision twice must do nothing new.
4. **Answer within 10 seconds** with an `Outcome`. Do the slow work after answering.

```json
{
  "status": "approved",
  "tone": "good",
  "detail": "Single use; expires 16:13.",
  "buttons": []
}
```

| Field | Rules |
|---|---|
| `status` | 1–60 characters, free text. The bot shows it in bold; it does not interpret it. |
| `tone` | The colour of the embed's edge: `pending` (amber), `good` (green), `bad` (red), `warn` (orange), `neutral` (grey, the default). |
| `detail` | Optional, up to 300 characters. |
| `expires_at` | Optional. |
| `buttons` | Leave out to keep the buttons as they are. `[]` removes them. A list replaces them: return one standing button, such as Pause all, to keep it on an approved card. |

The card changes only when you answer. If you answer with an error, something that is not an `Outcome`, or nothing within 10 seconds, the card says the tap was not delivered, keeps its buttons, and promises that nothing changed. Make that promise true: do not apply a decision and then fail to answer.

## Changing a card later

`PUT /v1/messages/{message_id}/status` takes an `Outcome` plus `channel_id`, `request_id` and `content_hash`. Use it for anything that is not a tap: superseded, cancelled, expired, a running total. It rewrites the status block and leaves everything else on the card as it was. Nobody is pinged; Discord does not notify on edits.

`POST /v1/messages/{message_id}/thread` takes `channel_id` and 1–20 sections. Use it for commentary, for each use of a grant, for anything that would otherwise be a new card nobody needs to act on. Thread posts ping nobody. A thread that Discord archived after a week of quiet reopens when you post.

You can only change your own cards. Another caller's `message_id` gets a 404.

Discord limits how often a message can be edited. If you update a total often, send at most one status update every few seconds.

## Patterns

**A one-time approval** (the gate): one ask. On Approve, answer `approved` with no buttons and record a single-use grant bound to the full hash.

**A plan with a standing stop button** (belt): one ask. On Approve, answer `approved` and return just the stop button. It stays on the card for as long as the plan runs.

**A cancellation**: a notice with `reply_to` set to the original card, plus a status update on that card so that it stops looking pending.

**A new version of a request**: post a new ask with the new hash and `reply_to` the old card, and mark the old card `superseded` with its buttons removed. A tap that was already on its way carries the old hash prefix, and your check in step 2 above catches it.

**A protocol or grant**: an ask with the terms on the card and the full text placed in the thread. Once approved, post each use in the thread and keep the running total in the status. The card becomes the protocol's home.

**A burst of requests**: bundle them yourself, into one ask with one hash that covers all of them. The bot does not hold asks back or merge them.

## Tracing

Send a `traceparent` header and the bot's request span joins your trace. Each tap the bot forwards carries a `traceparent` of its own, so your handling of it nests under the bot's `rtfc.tap` trace. The ask and the tap are separate traces; `request_id` is on both.

## Trying it without a real caller

`scripts/dev/fake_caller.py` answers taps the way a caller would, and `scripts/dev/sample_cards.py` posts one card of each kind. See the README, "Development".
