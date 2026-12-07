import logging
import signal
from contextlib import nullcontext
from threading import Event

from langgraph.checkpoint.postgres import PostgresSaver
from prometheus_client import start_http_server
from psycopg_pool import ConnectionPool

from ragent.config import Settings
from ragent.jobs import enabled_job_kinds, process_one
from ragent.observability import setup_tracing
from ragent.services import configure


def main():
    settings = Settings()
    services = configure(settings)
    setup_tracing(settings.otel_endpoint, "ragent-worker")
    active_kinds = enabled_job_kinds(settings)
    logging.info("worker_started kinds=%s", active_kinds)
    stop = Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stop.set())
    start_http_server(9101)
    url = settings.database_url.replace("postgresql+psycopg://", "postgresql://", 1)
    needs_checkpointer = settings.agent_enabled and bool({"purchase", "workflow"} & set(active_kinds))
    pool_context = (
        ConnectionPool(url, min_size=1, max_size=4, kwargs={"autocommit": True})
        if needs_checkpointer else nullcontext()
    )
    with pool_context as pool:
        if pool:
            services.checkpointer = PostgresSaver(pool)
        while not stop.is_set():
            try:
                if not process_one(services):
                    stop.wait(.5)
            except Exception as error:
                logging.warning("worker_poll_error=%s", type(error).__name__)
                stop.wait(2)


if __name__ == "__main__":
    main()
