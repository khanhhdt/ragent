import logging
import signal
from contextlib import nullcontext
from socketserver import ThreadingMixIn
from threading import Event, Thread
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from langgraph.checkpoint.postgres import PostgresSaver
from prometheus_client import make_wsgi_app
from psycopg_pool import ConnectionPool

from ragent.agent.housekeeping import run_housekeeping
from ragent.config import Settings
from ragent.jobs import enabled_job_kinds, process_one
from ragent.observability import setup_tracing
from ragent.services import configure


class _QuietHandler(WSGIRequestHandler):
    def log_message(self, format, *args):  # noqa: A002
        return


class _ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


def create_worker_http_app(stop: Event):
    metrics_app = make_wsgi_app()

    def app(environ, start_response):
        path = environ.get("PATH_INFO", "/")
        if path in {"/health", "/health/live", "/health/ready"}:
            if stop.is_set():
                start_response("503 Service Unavailable", [("Content-Type", "application/json")])
                return [b'{"status":"stopping"}']
            start_response("200 OK", [("Content-Type", "application/json")])
            return [b'{"status":"ok"}']
        return metrics_app(environ, start_response)

    return app


def start_worker_http_server(stop: Event, port: int = 9101):
    server = make_server("0.0.0.0", port, create_worker_http_app(stop), server_class=_ThreadingWSGIServer, handler_class=_QuietHandler)
    Thread(target=server.serve_forever, name="worker-http", daemon=True).start()
    return server


def _poll_loop(services, stop: Event, active_kinds: list[str]):
    while not stop.is_set():
        try:
            if not process_one(services, active_kinds):
                stop.wait(0.5)
        except Exception as error:
            logging.warning("worker_poll_error=%s", type(error).__name__)
            stop.wait(2)


def _housekeeping_loop(services, stop: Event, interval_seconds: int):
    while not stop.wait(interval_seconds):
        try:
            run_housekeeping(services)
        except Exception as error:
            logging.warning("worker_housekeeping_error=%s", type(error).__name__)


def main():
    settings = Settings()
    services = configure(settings)
    setup_tracing(settings.otel_endpoint, "ragent-worker")
    active_kinds = enabled_job_kinds(settings)
    concurrency = settings.worker_concurrency
    logging.info("worker_started kinds=%s concurrency=%s", active_kinds, concurrency)
    stop = Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stop.set())
    http_server = start_worker_http_server(stop, 9101)
    url = settings.database_url.replace("postgresql+psycopg://", "postgresql://", 1)
    handles_agent = settings.agent_enabled and bool({"purchase", "workflow"} & set(active_kinds))
    pool_context = (
        ConnectionPool(url, min_size=1, max_size=max(4, concurrency + 2), kwargs={"autocommit": True})
        if handles_agent else nullcontext()
    )
    try:
        with pool_context as pool:
            if pool:
                services.checkpointer = PostgresSaver(pool)
            housekeeper = None
            if handles_agent:
                housekeeper = Thread(
                    target=_housekeeping_loop,
                    args=(services, stop, settings.housekeeping_interval_seconds),
                    name="agent-housekeeping",
                    daemon=True,
                )
                housekeeper.start()
            if concurrency <= 1:
                _poll_loop(services, stop, active_kinds)
            else:
                workers = [
                    Thread(
                        target=_poll_loop,
                        args=(services, stop, active_kinds),
                        name=f"worker-slot-{idx + 1}",
                        daemon=True,
                    )
                    for idx in range(concurrency)
                ]
                for thread in workers:
                    thread.start()
                while not stop.is_set():
                    stop.wait(0.5)
                for thread in workers:
                    thread.join(timeout=30.0)
            if housekeeper is not None:
                housekeeper.join(timeout=5.0)
    finally:
        http_server.shutdown()
        http_server.server_close()


if __name__ == "__main__":
    main()
