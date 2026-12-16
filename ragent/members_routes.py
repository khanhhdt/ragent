import logging
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ragent.contracts import (
    MemberCreateRequest,
    MemberResetPasswordRequest,
    MemberUpdateRequest,
)
from ragent.keycloak_admin import IdentityConflict, IdentityNotFound, IdentityUnavailable
from ragent.models import Member

logger = logging.getLogger("ragent.members")


def _serialize_member(item: Member, idp_info: dict | None = None) -> dict:
    return {
        "id": item.id,
        "subject": item.subject,
        "display_name": item.display_name,
        "department": item.department,
        "role": item.role,
        "active": item.active,
        "username": idp_info.get("username") if idp_info else None,
        "email": idp_info.get("email") if idp_info else None,
    }


def create_router(settings, services, DB, Actor) -> APIRouter:
    router = APIRouter(prefix="/v1/members", tags=["members"])

    def require_admin(actor: Member) -> None:
        if actor.role != "admin":
            raise HTTPException(403, "Tenant admin required")

    def idp_client():
        return getattr(services, "identity_provider", None)

    @router.get("")
    def list_members(db: DB, actor: Actor, response: Response, include_inactive: bool = False):
        require_admin(actor)
        idp = idp_client()
        idp_enabled = bool(idp and idp.enabled)
        response.headers["X-Idp-Managed"] = "true" if idp_enabled else "false"
        stmt = select(Member).where(Member.tenant_id == actor.tenant_id)
        if not include_inactive:
            stmt = stmt.where(Member.active.is_(True))
        rows = list(db.scalars(stmt.order_by(Member.active.desc(), Member.department, Member.display_name, Member.subject)))
        users_map = idp.list_users_map() if idp_enabled else {}
        return [_serialize_member(item, users_map.get(item.subject)) for item in rows]

    @router.post("", status_code=201)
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

    @router.patch("/{member_id}")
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
            active_admins = db.scalar(
                select(func.count())
                .select_from(Member)
                .where(
                    Member.tenant_id == actor.tenant_id,
                    Member.role == "admin",
                    Member.active.is_(True),
                )
            ) or 0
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

    @router.post("/{member_id}/reset-password")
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
