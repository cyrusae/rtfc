"""Telemetry: spans, metrics and JSON logs, using the OTel SDK's in-memory
exporters (a dev dependency). Nothing leaves the process."""

import json
import logging

import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient
from opentelemetry import metrics, trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from rtfc import telemetry
from rtfc.app import create_app
from rtfc.taps import check_tap

from .conftest import APPROVER, BELT_CHANNEL, STRANGER
from .test_taps import CUSTOM_ID, forward

SPANS = InMemorySpanExporter()
READER = InMemoryMetricReader()
_provider = TracerProvider()
_provider.add_span_processor(SimpleSpanProcessor(SPANS))
trace.set_tracer_provider(_provider)
metrics.set_meter_provider(MeterProvider(metric_readers=[READER]))

BELT = {"Authorization": "Bearer belt-token"}


@pytest.fixture(autouse=True)
def clear_spans():
    SPANS.clear()
    yield


def total(name: str, **labels) -> float:
    """Sum of a metric's points whose attributes include `labels`."""
    data = READER.get_metrics_data()
    return sum(
        getattr(point, "value", None) or getattr(point, "count", 0)
        for resource in (data.resource_metrics if data else [])
        for scope in resource.scope_metrics
        for metric in scope.metrics
        if metric.name == name
        for point in metric.data.data_points
        if labels.items() <= dict(point.attributes).items()
    )


def span(name: str):
    (found,) = [s for s in SPANS.get_finished_spans() if s.name == name]
    return found


def test_a_delivered_tap_is_one_trace_that_reaches_the_caller(config) -> None:
    seen = {}

    def caller(request: httpx.Request) -> httpx.Response:
        seen["traceparent"] = request.headers.get("traceparent")
        return httpx.Response(200, json={"status": "approved", "buttons": []})

    before = total("rtfc.taps", caller="belt", outcome="delivered")
    with telemetry.tap_span(BELT_CHANNEL, APPROVER):
        forward(config, caller)

    tap, sent = span("rtfc.tap"), span("rtfc.tap.forward")
    assert sent.parent.span_id == tap.context.span_id
    # The caller's own spans can nest under the forward span.
    assert seen["traceparent"].split("-")[2] == format(sent.context.span_id, "016x")
    assert tap.attributes["rtfc.request_id"] == "req-42"
    assert tap.attributes["rtfc.action"] == "resume"
    assert tap.attributes["rtfc.outcome"] == "delivered"
    assert sent.status.is_ok or sent.status.status_code.name == "UNSET"
    assert total("rtfc.taps", caller="belt", outcome="delivered") == before + 1
    assert total("rtfc.tap.forward.duration", caller="belt", outcome="delivered") >= 1


def test_an_undelivered_tap_is_an_error_span_and_is_counted(config) -> None:
    def caller(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    before = total("rtfc.taps", caller="belt", outcome="not_delivered")
    forward(config, caller)
    sent = span("rtfc.tap.forward")
    assert sent.status.status_code.name == "ERROR"
    assert sent.attributes["rtfc.outcome"] == "not_delivered"
    assert total("rtfc.taps", caller="belt", outcome="not_delivered") == before + 1


def test_refused_taps_are_counted_by_reason_without_inventing_caller_labels(config) -> None:
    before = total("rtfc.taps", caller="belt", outcome="refused_not_approver")
    check_tap(config, CUSTOM_ID, BELT_CHANNEL, STRANGER)
    assert total("rtfc.taps", caller="belt", outcome="refused_not_approver") == before + 1

    check_tap(config, "v1:made-up-name:r:abc:deny", BELT_CHANNEL, APPROVER)
    assert total("rtfc.taps", caller="made-up-name") == 0
    assert total("rtfc.taps", caller="unknown", outcome="refused_unknown_caller") >= 1


def test_posting_and_rejecting_are_counted(config, messenger, ask) -> None:
    posted = total("rtfc.cards.posted", caller="belt", kind="ask", outcome="posted")
    rejected = total("rtfc.auth.rejected")
    with TestClient(create_app(config, messenger)) as client:
        client.post("/v1/asks", json=ask, headers=BELT)
        client.post("/v1/asks", json=ask, headers={"Authorization": "Bearer who"})
        ask["sections"][1]["text"] = "y" * 5000
        client.post("/v1/asks", json=ask, headers=BELT)
    assert total("rtfc.cards.posted", caller="belt", kind="ask", outcome="posted") == posted + 1
    assert total("rtfc.cards.posted", caller="belt", outcome="too_long") >= 1
    assert total("rtfc.auth.rejected") == rejected + 1


def test_gateway_gauge_follows_the_connection(config, messenger) -> None:
    with TestClient(create_app(config, messenger)):
        assert total("rtfc.gateway.connected") == 1
        messenger.is_ready = False
        assert total("rtfc.gateway.connected") == 0


def test_the_callers_credential_never_reaches_a_span(config) -> None:
    with telemetry.tap_span(BELT_CHANNEL, APPROVER):
        forward(config, lambda request: httpx.Response(200, json={"status": "approved"}))
    exported = "".join(s.to_json() for s in SPANS.get_finished_spans())
    assert "rtfc.tap.forward" in exported
    assert "tap-token" not in exported


def test_json_log_lines_carry_the_trace_id() -> None:
    record = logging.LogRecord("rtfc.taps", logging.WARNING, __file__, 1, "tap %s", ("x",), None)
    plain = json.loads(telemetry.JsonFormatter().format(record))
    assert plain["level"] == "warning" and plain["msg"] == "tap x"
    assert "trace_id" not in plain
    with telemetry.tap_span(BELT_CHANNEL, APPROVER) as current:
        inside = json.loads(telemetry.JsonFormatter().format(record))
    assert inside["trace_id"] == format(current.get_span_context().trace_id, "032x")


class _Lines(logging.Handler):
    """Formats each record as it is logged, as the real stdout handler does."""

    def __init__(self) -> None:
        super().__init__()
        self.setFormatter(telemetry.JsonFormatter())
        self.by_event: dict[str, dict] = {}

    def emit(self, record: logging.LogRecord) -> None:
        line = json.loads(self.format(record))
        self.by_event[line["event"]] = line


def test_the_log_records_what_was_shown_but_spans_do_not(config, messenger, ask) -> None:
    ask["why"][0]["text"] = "FREE-TEXT-WHY"
    records, handler = logging.getLogger("rtfc.record"), _Lines()
    records.addHandler(handler)
    records.setLevel(logging.INFO)
    try:
        with TestClient(create_app(config, messenger)) as client:
            client.post("/v1/asks", json=ask, headers=BELT)
        with telemetry.tap_span(BELT_CHANNEL, APPROVER):
            forward(
                config,
                lambda request: httpx.Response(200, json={"status": "approved", "detail": "NOTE"}),
            )
    finally:
        records.removeHandler(handler)
    card, tap = handler.by_event["card_posted"], handler.by_event["tap"]
    assert "FREE-TEXT-WHY" in card["aside"] and "node: kabandha" in card["content"]
    assert card["buttons"] == ["approve_once: Approve once", "deny: Deny"]
    assert card["request_id"] == "req-42"
    assert (tap["action"], tap["user_name"]) == ("resume", "cyrus")
    assert (tap["status"], tap["detail"]) == ("approved", "NOTE")
    assert tap["trace_id"] == format(span("rtfc.tap").context.trace_id, "032x")

    exported = "".join(s.to_json() for s in SPANS.get_finished_spans())
    assert "FREE-TEXT-WHY" not in exported and "NOTE" not in exported
