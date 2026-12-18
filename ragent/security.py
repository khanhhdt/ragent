from functools import lru_cache

import jwt
from fastapi import HTTPException
from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session

from ragent.config import Settings
from ragent.models import Document, DocumentGrant, DocumentVersion, Member


@lru_cache(maxsize=8)
def jwks(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(url, timeout=4)


def authenticate(db: Session, token: str, settings: Settings) -> Member:
    url = settings.oidc_jwks_url or f"{settings.oidc_issuer}/protocol/openid-connect/certs"
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "RS256" or not header.get("kid"):
            raise jwt.InvalidTokenError()
        key = jwks(url).get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            key=key.key,
            algorithms=["RS256"],
            audience=settings.oidc_audience,
            issuer=settings.oidc_issuer,
            options={"require": ["exp", "iat", "sub", "iss", "aud"]},
        )
        token_type = claims.get("typ")
        if token_type is not None and str(token_type).lower() != "bearer":
            raise jwt.InvalidTokenError("Unexpected token type")
    except (jwt.PyJWTError, ValueError):
        raise HTTPException(401, "Invalid access token", headers={"WWW-Authenticate": "Bearer"}) from None
    member = db.scalar(
        select(Member).where(
            Member.issuer == claims["iss"], Member.subject == claims["sub"], Member.active.is_(True)
        )
    )
    if member is None:
        raise HTTPException(403, "Active membership required")
    if settings.deployment == "prod" and settings.oidc_group_bindings:
        group = settings.oidc_group_bindings.get(f"{member.role}:{member.department}")
        groups = claims.get(settings.oidc_groups_claim)
        if not group or not isinstance(groups, list) or group not in groups:
            raise HTTPException(403, "Corporate group membership required")
    if not member.display_name_custom:
        raw_name = claims.get("name") or claims.get("preferred_username") or claims.get("email")
        if isinstance(raw_name, str):
            cleaned_name = raw_name.strip()[:120]
            if cleaned_name and cleaned_name != member.display_name:
                member.display_name = cleaned_name
                db.commit()
    return member


def readable_documents(member: Member):
    scope = [Document.tenant_id == member.tenant_id, Document.deleted.is_(False)]
    if member.role != "admin":
        grant = exists().where(
            DocumentGrant.document_id == Document.id,
            or_(
                (DocumentGrant.kind == "member") & (DocumentGrant.grantee == member.id),
                (DocumentGrant.kind == "department") & (DocumentGrant.grantee == member.department),
            ),
        )
        scope.append(or_(Document.owner_id == member.id, grant))
    return scope


def permitted_versions(
    db: Session, member: Member, version_ids: list[str], *, active_only: bool = False
) -> set[str]:
    if not version_ids:
        return set()
    # A request can outlive a role change or a disabled account.
    db.refresh(member)
    if not member.active:
        return set()
    statement = (
        select(DocumentVersion.id)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(
            *readable_documents(member),
            DocumentVersion.id.in_(version_ids),
            DocumentVersion.status.in_(("ready", "archived")),
        )
    )
    if active_only:
        statement = statement.where(Document.active_version_id == DocumentVersion.id)
    return set(db.scalars(statement))
