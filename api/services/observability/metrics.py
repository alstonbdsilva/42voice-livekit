"""Opt-in, process-local OpenTelemetry metrics exposed for Prometheus scraping.

The SDK aggregates observations in memory; recording never performs network I/O.
Each worker must be scraped directly. This provider is independent of the global
tracer provider used to route conversation traces to Langfuse.
"""

import math
from threading import Lock

from opentelemetry.metrics import Observation
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.view import ExplicitBucketHistogramAggregation, View
from opentelemetry.sdk.resources import Resource

from api.constants import ENABLE_PROMETHEUS_METRICS
from api.services.observability.active_calls import active_call_count

LATENCY_BUCKETS = (
    0.025,
    0.05,
    0.1,
    0.2,
    0.3,
    0.5,
    0.75,
    1,
    1.5,
    2,
    3,
    5,
    10,
    20,
    30,
    60,
)


class RuntimeMetrics:
    def __init__(self):
        # Only load the exporter when the feature is enabled.
        from opentelemetry.exporter.prometheus import PrometheusMetricReader
        from prometheus_client import CollectorRegistry

        self.registry = CollectorRegistry()
        self._scrape_lock = Lock()
        reader = PrometheusMetricReader(
            registry=self.registry, disable_target_info=True, scope_info_enabled=False
        )
        self.provider = MeterProvider(
            metric_readers=[reader],
            resource=Resource.create({"service.name": "voice42-api"}),
            views=[
                View(
                    instrument_name="voice42_ai_latency",
                    aggregation=ExplicitBucketHistogramAggregation(LATENCY_BUCKETS),
                ),
                View(
                    instrument_name="voice42_response_latency",
                    aggregation=ExplicitBucketHistogramAggregation(LATENCY_BUCKETS),
                ),
            ],
        )
        meter = self.provider.get_meter("voice42.observability")
        meter.create_observable_gauge(
            "voice42_active_calls",
            callbacks=[lambda _options: [Observation(active_call_count())]],
            description=(
                "Voice pipelines running in this worker, including setup and teardown"
            ),
        )
        self._create_event_gauges(meter)
        self.ai_latency = meter.create_histogram(
            "voice42_ai_latency",
            unit="s",
            description="Pipecat service response latency",
        )
        self.response_latency = meter.create_histogram(
            "voice42_response_latency",
            unit="s",
            description="Time from user silence until the bot starts speaking",
        )

    @staticmethod
    def _create_event_gauges(meter) -> None:
        # Event backbone (S1): fleet-wide numbers from the relay's Redis snapshot.
        from api.constants import REDIS_URL
        from api.events import metrics as ev

        def snap():
            return ev.read_snapshot_sync(REDIS_URL)

        def obs(pairs):
            return [Observation(v, a) for v, a in pairs]

        meter.create_observable_gauge(
            "voice42_outbox_backlog",
            callbacks=[lambda _o: obs(ev.backlog_observations(snap()))],
            description="Outbox rows not yet published to the event stream",
        )
        meter.create_observable_gauge(
            "voice42_event_consumer_lag",
            callbacks=[lambda _o: obs(ev.lag_observations(snap(), "lag"))],
            description="Stream entries not yet delivered to the consumer group",
        )
        meter.create_observable_gauge(
            "voice42_event_consumer_pending",
            callbacks=[lambda _o: obs(ev.lag_observations(snap(), "pending"))],
            description="Entries delivered to the consumer group but not yet acked",
        )

    def render(self) -> bytes:
        from prometheus_client import generate_latest

        # Exporter collection and serialization share internal state.
        with self._scrape_lock:
            return generate_latest(self.registry)

    def shutdown(self) -> None:
        self.provider.shutdown()


_runtime: RuntimeMetrics | None = None


def start() -> None:
    """Initialize once per API worker, after fork, from its lifespan."""
    global _runtime
    if _runtime is None and ENABLE_PROMETHEUS_METRICS:
        _runtime = RuntimeMetrics()


def stop() -> None:
    global _runtime
    runtime, _runtime = _runtime, None
    if runtime is not None:
        runtime.shutdown()


def get_runtime() -> RuntimeMetrics | None:
    return _runtime


def valid_duration(seconds: float) -> bool:
    return math.isfinite(seconds) and seconds >= 0
