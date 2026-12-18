from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from ragent.bootstrap import IdentityEntry, IdentityManifest, seed, sync_identities
from ragent.config import Settings
from ragent.db import sessions
from ragent.models import Base, Member, Tenant


def _prod_kwargs(**overrides):
    base = dict(
        _env_file=None,
        deployment="prod",
        llm_mode="api",
        llm_boundary="internal",
        llm_base_url="http://100.85.59.63:8081/v1",
        llm_model="Qwen/Qwen3.5-9B",
        embedder="bge",
        model_backend="openvino",
        model_device="cpu",
        embedding_model_path="/models/bge-m3-int8-ov",
        s3_secret_key="prod-secret-key-not-demo",
        oidc_issuer="http://localhost:8180/realms/ragent-prod",
    )
    base.update(overrides)
    return base


def test_prod_accepts_internal_lan_vllm_and_openvino_bge():
    settings = Settings(**_prod_kwargs())
    assert settings.deployment == "prod"
    assert settings.rag_enabled is True
    assert settings.agent_enabled is True
    assert settings.uses_external_llm is False


def test_prod_rejects_fake_llm_or_external_boundary():
    with pytest.raises(ValidationError, match="trusted internal model endpoint"):
        Settings(**_prod_kwargs(llm_mode="fake"))
    with pytest.raises(ValidationError, match="trusted internal model endpoint"):
        Settings(**_prod_kwargs(llm_boundary="external"))


def test_prod_rejects_demo_s3_secret_or_non_local_bge():
    with pytest.raises(ValidationError, match="non-demo S3 credential"):
        Settings(**_prod_kwargs(s3_secret_key="local-object-storage-key"))
    with pytest.raises(ValidationError, match="local BGE-M3 artifact"):
        Settings(**_prod_kwargs(embedder="e5", model_backend="torch", embedding_model_path=None))


def test_prod_blocks_demo_seed_and_allows_sync_identities(tmp_path):
    db_url = f"sqlite:///{tmp_path / 'prod.db'}"
    settings = Settings(**_prod_kwargs(database_url=db_url))
    session_factory = sessions(db_url)
    Base.metadata.create_all(session_factory.kw["bind"])
    services = SimpleNamespace(settings=settings, sessions=session_factory)

    with pytest.raises(ValueError, match="demo configuration"):
        seed(settings, services, external_llm=False)

    tenant_id = uuid4()
    manifest = IdentityManifest(
        tenant_id=tenant_id,
        tenant_name="acme-prod",
        members=[
            IdentityEntry(subject="sub-admin-1", display_name="Prod Admin", department="ops", role="admin"),
            IdentityEntry(subject="sub-emp-1", display_name="Prod Employee", department="finance", role="employee"),
        ],
    )
    count = sync_identities(services, manifest)
    assert count == 2

    with session_factory() as db:
        tenant = db.get(Tenant, str(tenant_id))
        assert tenant is not None and tenant.name == "acme-prod"
        members = db.query(Member).order_by(Member.subject).all()
        assert [(m.subject, m.role, m.department, m.active) for m in members] == [
            ("sub-admin-1", "admin", "ops", True),
            ("sub-emp-1", "employee", "finance", True),
        ]


def test_prod_enforces_oidc_group_bindings_when_configured(tmp_path):
    db_url = f"sqlite:///{tmp_path / 'prod_groups.db'}"
    settings = Settings(**_prod_kwargs(
        database_url=db_url,
        oidc_group_bindings={"admin:ops": "/ragent/admin-ops"},
    ))
    session_factory = sessions(db_url)
    Base.metadata.create_all(session_factory.kw["bind"])
    services = SimpleNamespace(settings=settings, sessions=session_factory)

    manifest = IdentityManifest(
        tenant_id=uuid4(),
        tenant_name="acme-prod",
        members=[
            IdentityEntry(subject="sub-missing-binding", display_name="No Binding", department="finance", role="employee"),
        ],
    )
    with pytest.raises(ValueError, match="OIDC group binding"):
        sync_identities(services, manifest)
