from collections import defaultdict
from collections.abc import Iterator
from threading import Lock
from time import monotonic, time as wall_time
from typing import Annotated

import httpx
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from ragent.agent.routes import create_router as create_agent_router
from ragent.agent.workflows import approver_roles, has_active_delegation
from ragent.config import Settings
from ragent.gateway import GatewayUnavailable
from ragent.ingestion.routes import create_router as create_ingestion_router
from ragent.models import Job, Member, RateLimitCounter, utcnow
from ragent.observability import HTTP_REQUESTS, operation, setup_tracing
from ragent.rag.retrieval import ProviderForbidden, RetrievalUnavailable
from ragent.rag.routes import create_router as create_rag_router
from ragent.security import authenticate
from ragent.services import Services, configure


def create_app(settings: Settings | None = None, services: Services | None = None) -> FastAPI:
    settings = settings or Settings()
    services = services or configure(settings)
    setup_tracing(settings.otel_endpoint, "ragent-api")
    app = FastAPI(title="Ragent Enterprise AI", version="0.1.0")
    bearer = HTTPBearer(auto_error=False)
    counts = defaultdict(int)
    rate_lock = Lock()
    window = int(monotonic() // 60)

    def db_session() -> Iterator[Session]:
        with services.sessions() as db:
            yield db

    DB = Annotated[Session, Depends(db_session)]

    def identity(db: DB, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
        if not credentials:
            raise HTTPException(401, "Bearer token required", headers={"WWW-Authenticate": "Bearer"})
        return authenticate(db, credentials.credentials, settings)

    Actor = Annotated[Member, Depends(identity)]

    def throttle(member: Member, operation_name: str, limit: int):
        if settings.rate_limit_backend == "db":
            window_start = int(wall_time() // 60)
            with services.sessions.begin() as rl_db:
                insert = pg_insert if rl_db.bind.dialect.name == "postgresql" else sqlite_insert
                stmt = insert(RateLimitCounter).values(
                    member_id=member.id,
                    operation=operation_name,
                    window_start=window_start,
                    count=1,
                ).on_conflict_do_update(
                    index_elements=["member_id", "operation", "window_start"],
                    set_={"count": RateLimitCounter.count + 1},
                ).returning(RateLimitCounter.count)
                current_count = rl_db.scalar(stmt)
            if current_count is not None and current_count > limit:
                raise HTTPException(429, "Rate limit exceeded", headers={"Retry-After": "60"})
            return

        nonlocal window
        with rate_lock:
            current = int(monotonic() // 60)
            if current != window:
                counts.clear()
                window = current
            key = (member.id, operation_name)
            if counts[key] >= limit:
                raise HTTPException(429, "Rate limit exceeded", headers={"Retry-After": "60"})
            counts[key] += 1

    @app.exception_handler(ProviderForbidden)
    def forbidden_provider(_request, _error):
        return JSONResponse({"detail": "Tenant policy forbids this model provider"}, status_code=403)

    @app.exception_handler(GatewayUnavailable)
    @app.exception_handler(RetrievalUnavailable)
    @app.exception_handler(BotoCoreError)
    @app.exception_handler(ClientError)
    @app.exception_handler(httpx.TransportError)
    def temporarily_unavailable(_request, _error):
        return JSONResponse({"detail": "A required service is temporarily unavailable"}, status_code=503)

    @app.middleware("http")
    async def trace_request(request: Request, call_next):
        with operation("api_request") as span:
            response = await call_next(request)
            route = request.scope.get("route")
            if route:
                span.set_attribute("http.route", route.path)
            span.set_attribute("http.response.status_code", response.status_code)
            response.headers["X-Content-Type-Options"] = "nosniff"
            if request.url.path.startswith("/v1/"):
                HTTP_REQUESTS.labels(f"{response.status_code // 100}xx").inc()
                response.headers["Cache-Control"] = "no-store"
            return response

    @app.get("/health/live", include_in_schema=False)
    def live():
        return {"status": "ok"}

    @app.get("/health/ready", include_in_schema=False)
    def ready(db: DB):
        db.execute(text("SELECT 1"))
        return {"status": "ready"}

    @app.get("/metrics", include_in_schema=False)
    def metrics(db: DB):
        backlog = db.execute(select(Job.kind, Job.status, func.count()).group_by(Job.kind, Job.status))
        expired_leases = db.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.status == "running", Job.locked_until.is_not(None), Job.locked_until <= utcnow())
        ) or 0
        job_metrics = ["# TYPE ragent_jobs gauge"]
        job_metrics.extend(
            f'ragent_jobs{{kind="{kind}",status="{status}"}} {count}'
            for kind, status, count in backlog if kind in {"ingest", "delete", "purchase", "workflow", "evaluate"}
            and status in {"queued", "running", "failed", "succeeded"}
        )
        job_metrics.append("# TYPE ragent_jobs_expired_leases gauge")
        job_metrics.append(f"ragent_jobs_expired_leases {expired_leases}")
        payload = generate_latest() + ("\n".join(job_metrics) + "\n").encode()
        return Response(payload, headers={"Content-Type": CONTENT_TYPE_LATEST})

    @app.get("/v1/me")
    def me(db: DB, member: Actor):
        return {
            "id": member.id, "tenant_id": member.tenant_id, "role": member.role,
            "department": member.department, "model": services.gateway.model,
            "can_approve": settings.agent_enabled and (
                member.role in approver_roles(settings) or has_active_delegation(db, member)
            ),
            "features": {"rag": settings.rag_enabled, "agent": settings.agent_enabled},
        }

    @app.get("/v1/members")
    def members(db: DB, member: Actor):
        if member.role != "admin":
            raise HTTPException(403, "Tenant admin required")
        return [
            {
                "id": item.id, "subject": item.subject, "display_name": item.display_name,
                "department": item.department, "role": item.role,
            }
            for item in db.scalars(select(Member).where(
                Member.tenant_id == member.tenant_id, Member.active.is_(True)
            ).order_by(Member.department, Member.display_name, Member.subject))
        ]

    @app.get("/v1/directory")
    def directory(db: DB, member: Actor):
        rows = list(db.scalars(select(Member).where(
            Member.tenant_id == member.tenant_id, Member.active.is_(True)
        ).order_by(Member.department, Member.display_name, Member.subject)))
        return {
            "departments": sorted({item.department for item in rows if item.department}),
            "members": [
                {
                    "id": item.id, "subject": item.subject, "display_name": item.display_name,
                    "department": item.department, "role": item.role,
                }
                for item in rows
            ],
        }

    if settings.rag_enabled:
        app.include_router(create_ingestion_router(settings, services, DB, Actor, throttle))
        app.include_router(create_rag_router(settings, services, DB, Actor, throttle))
    if settings.agent_enabled:
        app.include_router(create_agent_router(settings, services, DB, Actor, throttle))
    return app
