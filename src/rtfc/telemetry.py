"""OpenTelemetry for rtfc, kept in one module.

rtfc depends only on `opentelemetry-api`. With no SDK installed (laptop runs,
most tests) every call here is a no-op. The container installs the `otel` extra
and starts under `opentelemetry-instrument`, which sets up the SDK and OTLP
exporters from the OTEL_* environment variables and adds zero-code spans for
FastAPI (callers' requests) and aiohttp (discord.py's calls to Discord).

There is no instrumentation for httpx2, so the span around forwarding a tap to
a caller is written by hand in `forward_span`.

Telemetry must never get in the way of an ask or a tap: callbacks swallow their
own errors, and nothing here changes what the bot posts or answers.

Card text never goes on a span or a metric. Spans carry the caller, request ID,
hash prefix and action; metrics carry only the caller name and an outcome.
Card text does go in the log: `record()` writes what was posted, in full, so
Loki holds what the human was shown, joined to the trace by trace_id.
"""

import json
import logging
import os
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from opentelemetry import metrics, trace
from opentelemetry.metrics import CallbackOptions, Observation
from opentelemetry.propagate import inject
from opentelemetry.trace import SpanKind, Status, StatusCode

tracer = trace.get_tracer("rtfc")
meter = metrics.get_meter("rtfc")

# Names as Prometheus shows them, with its default OTLP translation and
# job="rtfc": rtfc_cards_posted_total, rtfc_status_updates_total,
# rtfc_taps_total, rtfc_tap_forward_duration_seconds, rtfc_auth_rejected_total,
# rtfc_gateway_connected.
CARDS = meter.create_counter(
    "rtfc.cards.posted", unit="{card}", description="Cards a caller asked the bot to post"
)
STATUS_UPDATES = meter.create_counter(
    "rtfc.status.updates",
    unit="{update}",
    description="Status changes that did not come from a tap",
)
THREAD_POSTS = meter.create_counter(
    "rtfc.thread.posts", unit="{post}", description="Additions to a card's thread"
)
TAPS = meter.create_counter(
    "rtfc.taps", unit="{tap}", description="Button taps, by what became of them"
)
FORWARD_SECONDS = meter.create_histogram(
    "rtfc.tap.forward.duration", unit="s", description="Forwarding one tap to its caller"
)
AUTH_REJECTED = meter.create_counter(
    "rtfc.auth.rejected", unit="{request}", description="Requests with an unknown credential"
)


_gateway_connected: Callable[[], bool] | None = None


def watch_gateway(connected: Callable[[], bool]) -> None:
    """Say how to tell whether the Discord gateway is connected. Feeds
    rtfc.gateway.connected (1 or 0), which the liveness alert reads: a bot whose
    HTTP side is up but which is not connected to Discord cannot ask."""
    global _gateway_connected
    _gateway_connected = connected


def _observe_gateway(_: CallbackOptions) -> list[Observation]:
    try:
        return [] if _gateway_connected is None else [Observation(int(_gateway_connected()))]
    except Exception:  # noqa: BLE001 (a metric callback must not raise)
        return []


meter.create_observable_gauge(
    "rtfc.gateway.connected",
    callbacks=[_observe_gateway],
    description="1 while the Discord gateway connection is up",
)


def annotate(**attributes: str | int | bool | None) -> None:
    """Add rtfc.* attributes to the current span (the FastAPI request span)."""
    span = trace.get_current_span()
    for key, value in attributes.items():
        if value is not None:
            span.set_attribute(f"rtfc.{key}", value)


def fail(reason: str) -> None:
    """Mark the current span as failed without raising."""
    trace.get_current_span().set_status(Status(StatusCode.ERROR, reason))


@contextmanager
def tap_span(channel_id: int, user_id: int) -> Iterator[trace.Span]:
    """One tap, from the button press to the card's edit. A tap arrives over the
    gateway with no trace of its own, so this starts one."""
    attributes = {"rtfc.channel_id": str(channel_id), "rtfc.user_id": str(user_id)}
    with tracer.start_as_current_span(
        "rtfc.tap", kind=SpanKind.SERVER, attributes=attributes
    ) as span:
        yield span


@contextmanager
def forward_span(caller: str, url: str, headers: dict[str, str]) -> Iterator[dict[str, str]]:
    """Client span around the POST to a caller's tap_url. Adds the traceparent
    header, so the caller's handling of the tap nests under it. Set
    `result["outcome"]` before leaving; it defaults to not_delivered."""
    result = {"outcome": "not_delivered"}
    start = time.perf_counter()
    with tracer.start_as_current_span(
        "rtfc.tap.forward",
        kind=SpanKind.CLIENT,
        attributes={"rtfc.caller": caller, "http.request.method": "POST", "url.full": url},
    ) as span:
        inject(headers)
        try:
            yield result
        finally:
            span.set_attribute("rtfc.outcome", result["outcome"])
            if result["outcome"] != "delivered":
                span.set_status(Status(StatusCode.ERROR, result.get("error", result["outcome"])))
            FORWARD_SECONDS.record(
                time.perf_counter() - start, {"caller": caller, "outcome": result["outcome"]}
            )


# ------------------------------------------------------------------ logs

_records = logging.getLogger("rtfc.record")


def record(event: str, message: str, **fields: object) -> None:
    """One log line saying what the bot showed or was told, free text included:
    the rendered card, thread text, a status and its detail, a tap and its
    outcome. In JSON the fields are top-level keys next to `event`; in the
    plain-text format only the short message is printed."""
    kept = {key: value for key, value in fields.items() if value not in (None, [], "")}
    _records.info(message, extra={"rtfc_fields": {"event": event} | kept})


class JsonFormatter(logging.Formatter):
    """One JSON object per line: ts, level, logger, msg, and trace_id and span_id
    when inside a span. Alloy tails stdout into Loki and lifts level and trace_id
    out of it, so logs are not sent over OTLP as well."""

    def format(self, record: logging.LogRecord) -> str:
        created = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created))
        line = {
            "ts": f"{created}.{int(record.msecs):03d}Z",
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
        }
        context = trace.get_current_span().get_span_context()
        if context.is_valid:
            line["trace_id"] = format(context.trace_id, "032x")
            line["span_id"] = format(context.span_id, "016x")
        line.update(getattr(record, "rtfc_fields", {}))
        if record.exc_info:
            line["exception"] = self.formatException(record.exc_info)
        return json.dumps(line, ensure_ascii=False)


def setup_logging() -> None:
    """RTFC_LOG_FORMAT=json (the image default) sends rtfc's, uvicorn's and
    discord.py's logs to stdout as JSON. Anything else leaves logging alone."""
    if os.environ.get("RTFC_LOG_FORMAT", "text").lower() != "json":
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(os.environ.get("RTFC_LOG_LEVEL", "INFO").upper())
    # uvicorn installs its own handlers; drop them so its lines go through ours.
    # uvicorn.access is left as uvicorn set it up: the image runs --no-access-log.
    for name in ("uvicorn", "uvicorn.error", "discord"):
        logger = logging.getLogger(name)
        logger.handlers = []
        logger.propagate = True
    # One info line per outgoing request; the forward span already records it.
    logging.getLogger("httpx2").setLevel(logging.WARNING)
