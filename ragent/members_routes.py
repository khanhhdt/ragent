from io import BytesIO
import logging
from uuid import UUID

from fastapi import APIRouter, File, HTTPException, Request, Response, UploadFile
import jwt
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ragent.agent.workflows import approver_roles, has_active_delegation
from ragent.contracts import (
    MemberCreateRequest,
    MemberResetPasswordRequest,
    MemberUpdateRequest,
    ProfileUpdateRequest,
)
from ragent.keycloak_admin import IdentityConflict, IdentityNotFound, IdentityUnavailable
from ragent.models import Member, Tenant, utcnow

logger = logging.getLogger("ragent.members")

MAX_AVATAR_UPLOAD_BYTES = 2 * 1024 * 1024  # 2 MB
MAX_AVATAR_DIMENSION = 8000
AVATAR_SIZE = (256, 256)
ALLOWED_AVATAR_FORMATS = {"PNG", "JPEG", "WEBP"}


def _avatar_version(item: Member) -> str | None:
    if not item.avatar_updated_at:
        return None
    return item.avatar_updated_at.isoformat()


def serialize_profile(db, member: Member, settings, services) -> dict:
    tenant = db.get(Tenant, member.tenant_id)
    return {
        "id": member.id,
        "tenant_id": member.tenant_id,
        "role": member.role,
        "department": member.department,
        "display_name": member.display_name,
        "job_title": member.job_title,
        "has_avatar": member.avatar_updated_at is not None,
        "avatar_version": _avatar_version(member),
        "model": services.gateway.model,
        "can_approve": settings.agent_enabled
        and (member.role in approver_roles(settings) or has_active_delegation(db, member)),
        "can_manage_members": member.role == "admin",
        "can_view_audit": member.role in {"admin", "operator"},
        "can_manage_workspace": member.role == "admin",
        "workspace": {
            "name": tenant.name if tenant else "Ragent",
            "brand_name": tenant.brand_name if tenant else None,
            "brand_tagline": tenant.brand_tagline if tenant else None,
            "maintenance_notice": tenant.maintenance_notice if tenant else None,
        },
        "features": {"rag": settings.rag_enabled, "agent": settings.agent_enabled},
    }


def _extract_session_id(request: Request) -> str | None:
    auth_header = request.headers.get("authorization") or ""
    if not auth_header.lower().startswith("bearer "):
        return None
    token = auth_header[7:].strip()
    if not token:
        return None
    try:
        claims = jwt.decode(token, options={"verify_signature": False, "verify_exp": False})
    except jwt.PyJWTError:
        return None
    sid = claims.get("sid") or claims.get("session_state")
    return str(sid) if sid else None


def _serialize_member(item: Member, idp_info: dict | None = None) -> dict:
    return {
        "id": item.id,
        "subject": item.subject,
        "display_name": item.display_name,
        "job_title": item.job_title,
        "department": item.department,
        "role": item.role,
        "active": item.active,
        "has_avatar": item.avatar_updated_at is not None,
        "avatar_version": _avatar_version(item),
        "username": idp_info.get("username") if idp_info else None,
        "email": idp_info.get("email") if idp_info else None,
    }


def _process_avatar(raw: bytes) -> bytes:
    if not raw:
        raise HTTPException(400, "Tệp ảnh đại diện trống.")
    if len(raw) > MAX_AVATAR_UPLOAD_BYTES:
        raise HTTPException(413, "Ảnh đại diện không được vượt quá 2 MB.")
    try:
        with Image.open(BytesIO(raw)) as img:
            if img.format not in ALLOWED_AVATAR_FORMATS:
                raise HTTPException(400, "Chỉ hỗ trợ định dạng ảnh PNG, JPEG hoặc WebP.")
            width, height = img.size
            if width <= 0 or height <= 0 or width > MAX_AVATAR_DIMENSION or height > MAX_AVATAR_DIMENSION:
                raise HTTPException(400, "Kích thước ảnh không hợp lệ.")
            oriented = ImageOps.exif_transpose(img)
            if oriented.mode not in ("RGB", "RGBA"):
                oriented = oriented.convert("RGBA" if "A" in oriented.getbands() else "RGB")
            cropped = ImageOps.fit(oriented, AVATAR_SIZE, method=Image.Resampling.LANCZOS)
            out = BytesIO()
            cropped.save(out, format="WEBP", quality=82, method=4)
            return out.getvalue()
    except HTTPException:
        raise
    except (UnidentifiedImageError, OSError, ValueError):
        raise HTTPException(400, "Tệp tải lên không phải ảnh hợp lệ.") from None


def create_router(settings, services, DB, Actor) -> APIRouter:
    router = APIRouter(tags=["members"])

    def require_admin(actor: Member) -> None:
        if actor.role != "admin":
            raise HTTPException(403, "Tenant admin required")

    def idp_client():
        return getattr(services, "identity_provider", None)

    @router.patch("/v1/me")
    def update_me(payload: ProfileUpdateRequest, db: DB, actor: Actor):
        if "display_name" in payload.model_fields_set and payload.display_name is not None:
            actor.display_name = payload.display_name
            actor.display_name_custom = True
            idp = idp_client()
            if idp and idp.enabled:
                try:
                    idp.update_user(actor.subject, display_name=payload.display_name)
                except (IdentityNotFound, IdentityUnavailable) as exc:
                    logger.warning(
                        "Keycloak display_name sync skipped for member=%s: %s", actor.id, exc
                    )
        if "job_title" in payload.model_fields_set:
            actor.job_title = payload.job_title
        db.commit()
        db.refresh(actor)
        return serialize_profile(db, actor, settings, services)

    @router.put("/v1/me/avatar")
    async def upload_my_avatar(db: DB, actor: Actor, file: UploadFile = File(...)):
        raw = await file.read(MAX_AVATAR_UPLOAD_BYTES + 1)
        webp_bytes = _process_avatar(raw)
        actor.avatar_bytes = webp_bytes
        actor.avatar_updated_at = utcnow()
        db.commit()
        db.refresh(actor)
        return {
            "has_avatar": True,
            "avatar_version": _avatar_version(actor),
        }

    @router.delete("/v1/me/avatar")
    def delete_my_avatar(db: DB, actor: Actor):
        actor.avatar_bytes = None
        actor.avatar_updated_at = None
        db.commit()
        return {"has_avatar": False, "avatar_version": None}

    @router.get("/v1/members/{member_id}/avatar")
    def get_member_avatar(member_id: UUID, db: DB, actor: Actor):
        target = db.scalar(
            select(Member).where(
                Member.id == str(member_id),
                Member.tenant_id == actor.tenant_id,
            )
        )
        if target is None or target.avatar_updated_at is None or not target.avatar_bytes:
            raise HTTPException(404, "Avatar not found")
        version = _avatar_version(target) or ""
        return Response(
            content=target.avatar_bytes,
            media_type="image/webp",
            headers={
                "Cache-Control": "private, max-age=86400",
                "ETag": f'"{version}"',
            },
        )

    @router.get("/v1/me/sessions")
    def list_my_sessions(request: Request, actor: Actor):
        current_sid = _extract_session_id(request)
        idp = idp_client()
        if not idp or not idp.enabled:
            return {
                "enabled": False,
                "current_session_id": current_sid,
                "items": [],
            }
        try:
            sessions = idp.list_user_sessions(actor.subject)
        except IdentityUnavailable as exc:
            raise HTTPException(503, str(exc)) from None
        return {
            "enabled": True,
            "current_session_id": current_sid,
            "items": [
                {
                    **item,
                    "is_current": bool(current_sid and item["id"] == current_sid),
                }
                for item in sessions
            ],
        }

    @router.delete("/v1/me/sessions/{session_id}")
    def revoke_my_session(session_id: str, actor: Actor):
        idp = idp_client()
        if not idp or not idp.enabled:
            raise HTTPException(503, "Chưa cấu hình Keycloak Admin API để quản lý phiên đăng nhập.")
        try:
            owned_sessions = idp.list_user_sessions(actor.subject)
        except IdentityUnavailable as exc:
            raise HTTPException(503, str(exc)) from None
        if not any(s["id"] == session_id for s in owned_sessions):
            raise HTTPException(404, "Không tìm thấy phiên đăng nhập thuộc tài khoản của bạn.")
        try:
            idp.revoke_session(session_id)
        except IdentityUnavailable as exc:
            raise HTTPException(503, str(exc)) from None
        return {"id": session_id, "revoked": True}

    @router.post("/v1/me/sessions/logout-others")
    def logout_other_sessions(request: Request, actor: Actor):
        current_sid = _extract_session_id(request)
        idp = idp_client()
        if not idp or not idp.enabled:
            raise HTTPException(503, "Chưa cấu hình Keycloak Admin API để quản lý phiên đăng nhập.")
        try:
            owned_sessions = idp.list_user_sessions(actor.subject)
            revoked = 0
            for session in owned_sessions:
                if current_sid and session["id"] == current_sid:
                    continue
                idp.revoke_session(session["id"])
                revoked += 1
        except IdentityUnavailable as exc:
            raise HTTPException(503, str(exc)) from None
        return {"revoked": revoked}

    @router.get("/v1/members")
    def list_members(db: DB, actor: Actor, response: Response, include_inactive: bool = False):
        require_admin(actor)
        idp = idp_client()
        idp_enabled = bool(idp and idp.enabled)
        response.headers["X-Idp-Managed"] = "true" if idp_enabled else "false"
        stmt = select(Member).where(Member.tenant_id == actor.tenant_id)
        if not include_inactive:
            stmt = stmt.where(Member.active.is_(True))
        rows = list(
            db.scalars(
                stmt.order_by(
                    Member.active.desc(),
                    Member.department,
                    Member.display_name,
                    Member.subject,
                )
            )
        )
        users_map = idp.list_users_map() if idp_enabled else {}
        return [_serialize_member(item, users_map.get(item.subject)) for item in rows]

    @router.post("/v1/members", status_code=201)
    def create_member(payload: MemberCreateRequest, db: DB, actor: Actor):
        require_admin(actor)
        idp = idp_client()
        if not idp or not idp.enabled:
            raise HTTPException(
                503,
                "Chưa cấu hình kết nối Keycloak Admin API để tạo tài khoản mới.",
            )
        try:
            subject = idp.create_user(
                username=payload.username,
                email=payload.email,
                display_name=payload.display_name,
                password=payload.password,
                temporary_password=payload.temporary_password,
                enabled=True,
            )
        except IdentityConflict as exc:
            raise HTTPException(409, str(exc)) from None
        except IdentityUnavailable as exc:
            raise HTTPException(503, str(exc)) from None

        new_member = Member(
            tenant_id=actor.tenant_id,
            issuer=settings.oidc_issuer,
            subject=subject,
            display_name=payload.display_name,
            display_name_custom=True,
            department=payload.department,
            role=payload.role,
            active=True,
        )
        try:
            db.add(new_member)
            db.commit()
            db.refresh(new_member)
        except IntegrityError:
            db.rollback()
            idp.delete_user(subject)
            raise HTTPException(409, "Tài khoản thành viên này đã tồn tại trong hệ thống.") from None
        except Exception:
            db.rollback()
            idp.delete_user(subject)
            raise

        logger.info(
            "member_created actor=%s tenant=%s member=%s username=%s department=%s role=%s",
            actor.id,
            actor.tenant_id,
            new_member.id,
            payload.username,
            new_member.department,
            new_member.role,
        )
        return _serialize_member(
            new_member,
            {"username": payload.username, "email": payload.email},
        )

    @router.patch("/v1/members/{member_id}")
    def update_member(member_id: UUID, payload: MemberUpdateRequest, db: DB, actor: Actor):
        require_admin(actor)
        target = db.scalar(
            select(Member).where(
                Member.id == str(member_id),
                Member.tenant_id == actor.tenant_id,
            )
        )
        if target is None:
            raise HTTPException(404, "Không tìm thấy thành viên trong tổ chức của bạn.")

        if target.id == actor.id:
            if payload.active is False:
                raise HTTPException(400, "Không thể tự vô hiệu hóa tài khoản của chính bạn.")
            if payload.role is not None and payload.role != "admin":
                raise HTTPException(400, "Không thể tự hạ quyền quản trị viên của chính bạn.")

        losing_admin = target.role == "admin" and target.active and (
            payload.active is False or (payload.role is not None and payload.role != "admin")
        )
        if losing_admin:
            active_admins = (
                db.scalar(
                    select(func.count())
                    .select_from(Member)
                    .where(
                        Member.tenant_id == actor.tenant_id,
                        Member.role == "admin",
                        Member.active.is_(True),
                    )
                )
                or 0
            )
            if active_admins <= 1:
                raise HTTPException(400, "Tổ chức phải có ít nhất một quản trị viên đang hoạt động.")

        idp = idp_client()
        sync_name = payload.display_name if payload.display_name is not None else None
        sync_enabled = payload.active if payload.active is not None else None
        if idp and idp.enabled and (sync_name is not None or sync_enabled is not None):
            try:
                idp.update_user(
                    target.subject,
                    display_name=sync_name,
                    enabled=sync_enabled,
                )
            except IdentityNotFound:
                logger.warning(
                    "Keycloak user not found for subject=%s while updating member=%s; applying DB update",
                    target.subject,
                    target.id,
                )
            except IdentityUnavailable as exc:
                raise HTTPException(503, str(exc)) from None

        if payload.display_name is not None:
            target.display_name = payload.display_name
            target.display_name_custom = True
        if payload.department is not None:
            target.department = payload.department
        if payload.role is not None:
            target.role = payload.role
        if payload.active is not None:
            target.active = payload.active

        db.commit()
        db.refresh(target)

        logger.info(
            "member_updated actor=%s tenant=%s member=%s department=%s role=%s active=%s",
            actor.id,
            actor.tenant_id,
            target.id,
            target.department,
            target.role,
            target.active,
        )
        users_map = idp.list_users_map() if (idp and idp.enabled) else {}
        return _serialize_member(target, users_map.get(target.subject))

    @router.post("/v1/members/{member_id}/reset-password")
    def reset_member_password(
        member_id: UUID,
        payload: MemberResetPasswordRequest,
        db: DB,
        actor: Actor,
    ):
        require_admin(actor)
        target = db.scalar(
            select(Member).where(
                Member.id == str(member_id),
                Member.tenant_id == actor.tenant_id,
            )
        )
        if target is None:
            raise HTTPException(404, "Không tìm thấy thành viên trong tổ chức của bạn.")

        idp = idp_client()
        if not idp or not idp.enabled:
            raise HTTPException(
                503,
                "Chưa cấu hình kết nối Keycloak Admin API để đặt lại mật khẩu.",
            )
        try:
            idp.reset_password(
                target.subject,
                password=payload.password,
                temporary=payload.temporary,
            )
        except IdentityNotFound as exc:
            raise HTTPException(404, str(exc)) from None
        except IdentityUnavailable as exc:
            raise HTTPException(503, str(exc)) from None

        logger.info(
            "member_password_reset actor=%s tenant=%s member=%s temporary=%s",
            actor.id,
            actor.tenant_id,
            target.id,
            payload.temporary,
        )
        return {"status": "ok"}

    return router
