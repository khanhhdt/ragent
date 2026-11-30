import argparse
import os
import time
from uuid import NAMESPACE_URL, uuid5

import httpx
from botocore.exceptions import BotoCoreError
from langgraph.checkpoint.postgres import PostgresSaver

from ragent.config import Settings
from ragent.models import Member, Tenant
from ragent.services import configure

DEMO_USERS = (
    ("alice", "alpha", "ops", "employee"),
    ("linh", "alpha", "ops", "manager"),
    ("minh", "alpha", "finance", "employee"),
    ("admin", "alpha", "ops", "admin"),
    ("operator", "alpha", "ops", "operator"),
    ("bob", "beta", "ops", "employee"),
    ("beta-manager", "beta", "ops", "manager"),
)


def demo_id(kind: str, name: str) -> str:
    return str(uuid5(NAMESPACE_URL, f"ragent-demo:{kind}:{name}"))


def seed(settings: Settings, services, external_llm: bool):
    with services.sessions.begin() as db:
        for tenant_name in ("alpha", "beta"):
            tenant_id = demo_id("tenant", tenant_name)
            if db.get(Tenant, tenant_id) is None:
                db.add(Tenant(
                    id=tenant_id, name=tenant_name, allow_external_llm=external_llm and tenant_name == "alpha",
                ))
        db.flush()
        for name, tenant_name, department, role in DEMO_USERS:
            subject = demo_id("subject", name)
            member_id = demo_id("membership", name)
            if db.get(Member, member_id) is None:
                db.add(Member(
                    id=member_id, tenant_id=demo_id("tenant", tenant_name), issuer=settings.oidc_issuer,
                    subject=subject, department=department, role=role, active=True,
                ))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["provision", "seed-demo", "setup-workflows"])
    args = parser.parse_args()
    settings = Settings()
    services = configure(settings)
    if args.action == "provision":
        for attempt in range(6):
            try:
                services.storage.provision()
                services.indexes.provision()
                return
            except (BotoCoreError, httpx.TransportError):
                if attempt == 5:
                    raise
                time.sleep(2)
    elif args.action == "setup-workflows":
        url = settings.database_url.replace("postgresql+psycopg://", "postgresql://", 1)
        with PostgresSaver.from_conn_string(url) as saver:
            saver.setup()
    else:
        seed(settings, services, os.environ.get("DEMO_ALLOW_EXTERNAL_LLM", "false").lower() == "true")


if __name__ == "__main__":
    main()
