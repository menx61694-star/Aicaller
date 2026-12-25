from __future__ import annotations

import json
import secrets
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import TracebackType
from typing import Protocol, Self

from aicaller.security.controls import redact_secrets


def generate_correlation_id() -> str:
    return f"call-{secrets.token_hex(8)}"


@dataclass(frozen=True)
class CorrelationContext:
    call_id: str
    correlation_id: str
    stream_sid: str | None = None


@dataclass(frozen=True)
class TelemetryEvent:
    event: str
    level: str
    call_id: str
    correlation_id: str
    component: str
    timestamp: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    fields: dict[str, object] = field(default_factory=dict)

    def to_json(self) -> str:
        payload: dict[str, object] = {
            "timestamp": self.timestamp,
            "level": self.level,
            "event": self.event,
            "call_id": self.call_id,
            "correlation_id": self.correlation_id,
            "component": self.component,
            **self.fields,
        }
        return json.dumps(payload, separators=(",", ":"), sort_keys=True)


def sanitize_event_fields(fields: dict[str, object]) -> dict[str, object]:
    sanitized: dict[str, object] = {}
    for key, value in fields.items():
        if isinstance(value, str):
            sanitized[key] = redact_secrets(value)
        else:
            sanitized[key] = value
    return sanitized


@dataclass(frozen=True)
class LatencySummary:
    count: int
    min_ms: float
    p50_ms: float
    p95_ms: float
    max_ms: float


class MetricsRegistry:
    """In-memory counters, gauges, latency histograms, takeover & failure metrics."""

    def __init__(self, *, max_samples_per_metric: int = 1000) -> None:
        if max_samples_per_metric < 1:
            raise ValueError("max_samples_per_metric must be positive")
        self.max_samples_per_metric = max_samples_per_metric
        self._counters: dict[str, int] = defaultdict(int)
        self._gauges: dict[str, float] = {}
        self._timings: dict[str, list[float]] = defaultdict(list)

    def inc(self, name: str, value: int = 1, *, labels: dict[str, str] | None = None) -> None:
        key = self._key(name, labels)
        self._counters[key] += value

    def set_gauge(self, name: str, value: float, *, labels: dict[str, str] | None = None) -> None:
        key = self._key(name, labels)
        self._gauges[key] = value

    def observe_ms(
        self,
        name: str,
        duration_ms: float,
        *,
        labels: dict[str, str] | None = None,
    ) -> None:
        if duration_ms < 0:
            raise ValueError("duration_ms must be non-negative")
        key = self._key(name, labels)
        samples = self._timings[key]
        samples.append(duration_ms)
        if len(samples) > self.max_samples_per_metric:
            del samples[: len(samples) - self.max_samples_per_metric]

    def counter(self, name: str, *, labels: dict[str, str] | None = None) -> int:
        return self._counters.get(self._key(name, labels), 0)

    def gauge(self, name: str, *, labels: dict[str, str] | None = None) -> float | None:
        return self._gauges.get(self._key(name, labels))

    def latency_summary(
        self,
        name: str,
        *,
        labels: dict[str, str] | None = None,
    ) -> LatencySummary | None:
        samples = self._timings.get(self._key(name, labels))
        if not samples:
            return None
        ordered = sorted(samples)
        n = len(ordered)
        p50_idx = min(n - 1, round(0.50 * (n - 1)))
        p95_idx = min(n - 1, round(0.95 * (n - 1)))
        return LatencySummary(
            count=n,
            min_ms=ordered[0],
            p50_ms=ordered[p50_idx],
            p95_ms=ordered[p95_idx],
            max_ms=ordered[-1],
        )

    def record_takeover(self, outcome: str, *, duration_ms: float | None = None) -> None:
        self.inc("takeover_total", labels={"outcome": outcome})
        if duration_ms is not None:
            self.observe_ms("takeover_ms", duration_ms)

    def record_failure(self, component: str, error_type: str) -> None:
        self.inc("failures_total", labels={"component": component, "error": error_type})

    def snapshot(self) -> dict[str, object]:
        return {
            "counters": dict(self._counters),
            "gauges": dict(self._gauges),
            "latencies": {
                key: {
                    "count": summary.count,
                    "min_ms": round(summary.min_ms, 2),
                    "p50_ms": round(summary.p50_ms, 2),
                    "p95_ms": round(summary.p95_ms, 2),
                    "max_ms": round(summary.max_ms, 2),
                }
                for key in self._timings
                if (summary := self.latency_summary(key)) is not None
            },
        }

    @staticmethod
    def _key(name: str, labels: dict[str, str] | None) -> str:
        if not labels:
            return name
        label_str = ",".join(f"{k}={v}" for k, v in sorted(labels.items()))
        return f"{name}{{{label_str}}}"


@dataclass(frozen=True)
class CapturedError:
    component: str
    error_type: str
    call_id: str
    correlation_id: str
    timestamp: str


class ErrorTracker(Protocol):
    def capture(self, *, component: str, error_type: str, context: CorrelationContext) -> None: ...


class InMemoryErrorTracker:
    """Bounded sanitized error tracker capturing error classes without secret payloads."""

    def __init__(self, *, max_errors: int = 200) -> None:
        if max_errors < 1:
            raise ValueError("max_errors must be positive")
        self.max_errors = max_errors
        self._errors: list[CapturedError] = []

    def capture(self, *, component: str, error_type: str, context: CorrelationContext) -> None:
        self._errors.append(
            CapturedError(
                component=component,
                error_type=error_type,
                call_id=context.call_id,
                correlation_id=context.correlation_id,
                timestamp=datetime.now(UTC).isoformat(),
            )
        )
        if len(self._errors) > self.max_errors:
            del self._errors[: len(self._errors) - self.max_errors]

    @property
    def errors(self) -> tuple[CapturedError, ...]:
        return tuple(self._errors)


class ObservabilityRecorder:
    """Unified structured event log, metrics, latency spans, and error tracking."""

    def __init__(
        self,
        *,
        metrics: MetricsRegistry | None = None,
        error_tracker: ErrorTracker | None = None,
        max_events: int = 500,
    ) -> None:
        if max_events < 1:
            raise ValueError("max_events must be positive")
        self.metrics = metrics or MetricsRegistry()
        self.error_tracker = error_tracker or InMemoryErrorTracker()
        self.max_events = max_events
        self._events: list[TelemetryEvent] = []

    def emit(
        self,
        *,
        event: str,
        component: str,
        context: CorrelationContext,
        level: str = "INFO",
        fields: dict[str, object] | None = None,
    ) -> TelemetryEvent:
        record = TelemetryEvent(
            event=event,
            level=level.upper(),
            call_id=context.call_id,
            correlation_id=context.correlation_id,
            component=component,
            fields=sanitize_event_fields(fields or {}),
        )
        self._events.append(record)
        if len(self._events) > self.max_events:
            del self._events[: len(self._events) - self.max_events]
        return record

    def record_error(
        self,
        *,
        component: str,
        error: BaseException,
        context: CorrelationContext,
    ) -> None:
        error_type = type(error).__name__
        self.metrics.record_failure(component, error_type)
        self.error_tracker.capture(component=component, error_type=error_type, context=context)
        self.emit(
            event="component_error",
            component=component,
            context=context,
            level="ERROR",
            fields={"error_type": error_type},
        )

    def span(self, metric_name: str, context: CorrelationContext, *, component: str) -> LatencySpan:
        return LatencySpan(self, metric_name, context, component=component)

    @property
    def events(self) -> tuple[TelemetryEvent, ...]:
        return tuple(self._events)


class LatencySpan:
    """Context manager measuring monotonic stage latency in milliseconds."""

    def __init__(
        self,
        recorder: ObservabilityRecorder,
        metric_name: str,
        context: CorrelationContext,
        *,
        component: str,
    ) -> None:
        self.recorder = recorder
        self.metric_name = metric_name
        self.context = context
        self.component = component
        self._start = 0.0
        self.duration_ms: float | None = None

    def __enter__(self) -> Self:
        self._start = time.perf_counter()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        elapsed_ms = max(0.0, (time.perf_counter() - self._start) * 1000.0)
        self.duration_ms = elapsed_ms
        self.recorder.metrics.observe_ms(self.metric_name, elapsed_ms)
        self.recorder.emit(
            event=f"{self.metric_name}_completed",
            component=self.component,
            context=self.context,
            fields={"duration_ms": round(elapsed_ms, 3), "errored": exc is not None},
        )
        if exc is not None:
            self.recorder.record_error(
                component=self.component,
                error=exc,
                context=self.context,
            )
