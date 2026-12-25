import json

import pytest

from aicaller.services.observability import (
    CorrelationContext,
    InMemoryErrorTracker,
    MetricsRegistry,
    ObservabilityRecorder,
    generate_correlation_id,
)


def test_correlation_ids_and_redacted_structured_events() -> None:
    cid = generate_correlation_id()
    assert cid.startswith("call-")
    ctx = CorrelationContext(call_id="call-99", correlation_id=cid, stream_sid="stream-99")

    recorder = ObservabilityRecorder()
    event = recorder.emit(
        event="provider_call",
        component="openai_realtime",
        context=ctx,
        fields={"auth": "Bearer supersecret123", "key": "sk-secret99887766"},
    )
    serialized = event.to_json()
    parsed = json.loads(serialized)
    assert parsed["call_id"] == "call-99"
    assert parsed["correlation_id"] == cid
    assert "supersecret123" not in serialized
    assert "sk-secret99887766" not in serialized
    assert "[REDACTED]" in serialized


def test_metrics_latency_takeover_and_failure_tracking() -> None:
    metrics = MetricsRegistry()
    metrics.inc("calls_total", labels={"provider": "exotel"})
    metrics.inc("calls_total", labels={"provider": "exotel"})
    metrics.set_gauge("active_calls", 3.0)
    for val in (10.0, 20.0, 30.0, 40.0, 100.0):
        metrics.observe_ms("stt_latency_ms", val)

    metrics.record_takeover("confirmed", duration_ms=420.0)
    metrics.record_failure("tts", "TimeoutError")

    snap = metrics.snapshot()
    assert metrics.counter("calls_total", labels={"provider": "exotel"}) == 2
    assert metrics.gauge("active_calls") == 3.0
    assert metrics.counter("takeover_total", labels={"outcome": "confirmed"}) == 1
    assert metrics.counter("failures_total", labels={"component": "tts", "error": "TimeoutError"}) == 1
    summary = metrics.latency_summary("stt_latency_ms")
    assert summary is not None
    assert summary.count == 5
    assert summary.min_ms == 10.0
    assert summary.p50_ms == 30.0
    assert summary.max_ms == 100.0
    assert "takeover_ms" in snap["latencies"]


def test_latency_span_and_error_tracker_capture_failures_without_secrets() -> None:
    ctx = CorrelationContext(call_id="call-err", correlation_id=generate_correlation_id())
    tracker = InMemoryErrorTracker(max_errors=5)
    recorder = ObservabilityRecorder(error_tracker=tracker)

    with recorder.span("llm_ttft_ms", ctx, component="llm") as span:
        pass
    assert span.duration_ms is not None and span.duration_ms >= 0.0

    with pytest.raises(RuntimeError), recorder.span("stt_ms", ctx, component="stt"):
        raise RuntimeError("sensitive-provider-payload")

    assert len(tracker.errors) == 1
    assert tracker.errors[0].component == "stt"
    assert tracker.errors[0].error_type == "RuntimeError"
    assert "sensitive-provider-payload" not in str(recorder.events)


def test_observability_validation_guards() -> None:
    with pytest.raises(ValueError):
        MetricsRegistry(max_samples_per_metric=0)
    with pytest.raises(ValueError):
        MetricsRegistry().observe_ms("x", -1.0)
    with pytest.raises(ValueError):
        InMemoryErrorTracker(max_errors=0)
