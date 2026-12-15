import logging
from contextlib import contextmanager
from functools import lru_cache

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Status, StatusCode
from prometheus_client import Counter, Gauge, Histogram

logger = logging.getLogger("ragent")
LATENCY = Histogram(
    "ragent_operation_seconds", "Operation latency", ["operation"],
    buckets=(.005, .01, .025, .05, .1, .25, .5, .75, 1, 2, 3, 5, 10, 20, 60),
)
OPERATIONS = Counter("ragent_operations_total", "Operation outcomes", ["operation", "outcome"])
CHAT_OUTCOMES = Counter("ragent_chat_outcomes_total", "RAG chat outcomes by reason", ["status", "reason"])
CHAT_FEEDBACK = Counter("ragent_chat_feedback_total", "User feedback ratings on RAG answers", ["rating", "reason"])
AGENT_RUNS = Counter("ragent_agent_runs_total", "Agent workflow run outcomes", ["workflow_id", "status"])
AGENT_EXTRACT_FALLBACKS = Counter(
    "ragent_agent_extract_fallback_total",
    "Agent LLM extraction fallbacks to deterministic heuristics",
    ["workflow_id", "reason"],
)
AGENT_APPROVAL_WAIT = Histogram(
    "ragent_agent_approval_wait_seconds", "Time between approval request and decision",
    ["workflow_id", "decision"],
    buckets=(1, 5, 15, 60, 300, 900, 3600, 14400, 43200, 86400),
)
HTTP_REQUESTS = Counter("ragent_http_requests_total", "API request outcomes", ["status_class"])
JOB_FAILURES = Counter("ragent_jobs_failed_total", "Terminal background job failures", ["kind"])
EVAL_RECALL = Gauge("ragent_evaluation_recall_at_10", "Latest hybrid evaluation recall")
EVAL_CITATIONS = Gauge("ragent_evaluation_citation_accuracy", "Latest hybrid evaluation citation accuracy")
EVAL_RECALL.set(float("nan"))
EVAL_CITATIONS.set(float("nan"))
TOKENS = Counter("ragent_llm_tokens_total", "Tokens reported by the provider", ["direction"])
COST = Counter("ragent_llm_cost_usd_total", "Estimated cost using configured rates")
TTFT = Histogram(
    "ragent_llm_ttft_seconds", "Time to first model token",
    buckets=(.1, .25, .5, .75, 1, 1.5, 2, 3, 4, 5, 10, 20, 60),
)


@lru_cache(maxsize=1)
def setup_tracing(endpoint: str, service: str):
    if endpoint:
        provider = TracerProvider(resource=Resource.create({"service.name": service}))
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, insecure=True)))
        trace.set_tracer_provider(provider)


@contextmanager
def operation(name: str):
    tracer = trace.get_tracer("ragent")
    with LATENCY.labels(name).time(), tracer.start_as_current_span(
        name, record_exception=False, set_status_on_exception=False
    ) as span:
        try:
            yield span
        except Exception as error:
            kind = type(error).__name__
            span.set_status(Status(StatusCode.ERROR))
            span.set_attribute("error.type", kind)
            OPERATIONS.labels(name, "error").inc()
            logger.warning("operation=%s outcome=error error_type=%s", name, kind)
            raise
        else:
            OPERATIONS.labels(name, "ok").inc()
