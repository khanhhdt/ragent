import argparse
import os
import time
from pathlib import Path
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid5

import httpx
from botocore.exceptions import BotoCoreError
from langgraph.checkpoint.postgres import PostgresSaver
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select

from ragent.config import Settings
from ragent.contracts import Department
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
    if settings.deployment != "demo":
        raise ValueError("Demo identities are available only in the demo configuration")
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
            existing = db.get(Member, member_id)
            if existing is None:
                db.add(Member(
                    id=member_id, tenant_id=demo_id("tenant", tenant_name), issuer=settings.oidc_issuer,
                    subject=subject, display_name=name, department=department, role=role, active=True,
                ))
            elif not existing.display_name:
                existing.display_name = name


class IdentityEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subject: str = Field(min_length=1, max_length=255)
    display_name: str | None = Field(default=None, max_length=120)
    department: Department
    role: Literal["employee", "manager", "admin", "operator"]
    active: bool = True


class IdentityManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tenant_id: UUID
    tenant_name: str = Field(min_length=1, max_length=100)
    members: list[IdentityEntry]

    @model_validator(mode="after")
    def unique_subjects(self):
        if len({member.subject for member in self.members}) != len(self.members):
            raise ValueError("Manifest contains duplicate OIDC subjects")
        return self


def sync_identities(services, manifest: IdentityManifest):
    settings = services.settings
    tenant_id = str(manifest.tenant_id)
    if settings.deployment != "prod":
        raise ValueError("Corporate identities require the prod configuration")
    if settings.oidc_group_bindings:
        for row in manifest.members:
            if row.active and f"{row.role}:{row.department}" not in settings.oidc_group_bindings:
                raise ValueError("An active membership has no configured OIDC group binding")
    with services.sessions.begin() as db:
        tenants = list(db.scalars(select(Tenant).with_for_update()))
        if any(tenant.id != tenant_id for tenant in tenants):
            raise ValueError("Production database already belongs to another tenant")
        if tenants:
            tenants[0].name = manifest.tenant_name
            tenants[0].allow_external_llm = False
        else:
            db.add(Tenant(id=tenant_id, name=manifest.tenant_name))
            db.flush()
        existing = {item.subject: item for item in db.scalars(select(Member).where(
            Member.tenant_id == tenant_id, Member.issuer == settings.oidc_issuer,
        ).with_for_update())}
        for row in manifest.members:
            current = existing.pop(row.subject, None)
            if current:
                current.active, current.department, current.role = row.active, row.department, row.role
                if row.display_name:
                    current.display_name = row.display_name
            else:
                db.add(Member(tenant_id=tenant_id, issuer=settings.oidc_issuer, **row.model_dump()))
        for current in existing.values():
            current.active = False
        # The deployment supports one authoritative issuer.
        for current in db.scalars(select(Member).where(
            Member.tenant_id == tenant_id, Member.issuer != settings.oidc_issuer,
        ).with_for_update()):
            current.active = False
    return len(manifest.members)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["provision", "seed-demo", "setup-workflows", "sync-identities"])
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args()
    settings = Settings()
    services = configure(settings)
    if args.action == "provision":
        if not settings.rag_enabled:
            return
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
        if not settings.agent_enabled:
            return
        url = settings.database_url.replace("postgresql+psycopg://", "postgresql://", 1)
        with PostgresSaver.from_conn_string(url) as saver:
            saver.setup()
    elif args.action == "sync-identities":
        if not args.manifest:
            parser.error("--manifest is required")
        count = sync_identities(services, IdentityManifest.model_validate_json(args.manifest.read_bytes()))
        print(f"Processed {count} membership entries")
    else:
        seed(settings, services, os.environ.get("DEMO_ALLOW_EXTERNAL_LLM", "false").lower() == "true")


if __name__ == "__main__":
    main()
