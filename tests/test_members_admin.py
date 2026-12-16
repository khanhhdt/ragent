from io import BytesIO
from uuid import uuid4

from PIL import Image
import pytest

from ragent.keycloak_admin import IdentityConflict, IdentityNotFound


@pytest.fixture
def tokenizer_path(tmp_path):
    return str(tmp_path)


class FakeIdentityProvider:
    enabled = True

    def __init__(self):
        self.users: dict[str, dict] = {}
        self.password_resets: list[tuple[str, str, bool]] = []
        self.deleted: list[str] = []

    def create_user(
        self,
        *,
        username: str,
        email: str | None,
        display_name: str,
        password: str,
        temporary_password: bool = True,
        enabled: bool = True,
    ) -> str:
        for item in self.users.values():
            if item["username"] == username or (email and item["email"] == email):
                raise IdentityConflict("Tên đăng nhập hoặc email đã tồn tại trên Keycloak.")
        subject = str(uuid4())
        self.users[subject] = {
            "username": username,
            "email": email,
            "display_name": display_name,
            "password": password,
            "temporary_password": temporary_password,
            "enabled": enabled,
        }
        return subject

    def update_user(
        self,
        subject: str,
        *,
        display_name: str | None = None,
        enabled: bool | None = None,
    ) -> None:
        if subject not in self.users:
            raise IdentityNotFound("Không tìm thấy tài khoản trên Keycloak.")
        if display_name is not None:
            self.users[subject]["display_name"] = display_name
        if enabled is not None:
            self.users[subject]["enabled"] = enabled

    def reset_password(self, subject: str, *, password: str, temporary: bool = True) -> None:
        if subject not in self.users:
            raise IdentityNotFound("Không tìm thấy tài khoản trên Keycloak.")
        self.users[subject]["password"] = password
        self.password_resets.append((subject, password, temporary))

    def delete_user(self, subject: str) -> None:
        self.deleted.append(subject)
        self.users.pop(subject, None)

    def list_users_map(self) -> dict[str, dict]:
        return {
            sub: {
                "username": u["username"],
                "email": u["email"],
                "enabled": u["enabled"],
            }
            for sub, u in self.users.items()
        }


def test_members_admin_lifecycle_and_guardrails(env):
    fake_idp = FakeIdentityProvider()
    env.services.identity_provider = fake_idp

    # Non-admin users are forbidden from member management
    assert env.client.get("/v1/members", headers=env.auth("alice")).status_code == 403
    assert env.client.post(
        "/v1/members",
        headers=env.auth("linh"),
        json={
            "username": "new.staff",
            "display_name": "Nhân viên mới",
            "department": "ops",
            "role": "employee",
            "password": "TempPassword123",
        },
    ).status_code == 403

    # /v1/me exposes can_manage_members only for admin
    me_admin = env.client.get("/v1/me", headers=env.auth("admin")).raise_for_status().json()
    me_alice = env.client.get("/v1/me", headers=env.auth("alice")).raise_for_status().json()
    assert me_admin["can_manage_members"] is True
    assert me_alice["can_manage_members"] is False

    # Admin creates a new employee (creates Keycloak user + Postgres Member)
    created_resp = env.client.post(
        "/v1/members",
        headers=env.auth("admin"),
        json={
            "username": "tran.thu.ha",
            "email": "ha.tran@company.vn",
            "display_name": "Trần Thu Hà",
            "department": "HR",
            "role": "employee",
            "password": "TempPassword123",
            "temporary_password": True,
        },
    )
    assert created_resp.status_code == 201
    created = created_resp.json()
    assert created["username"] == "tran.thu.ha"
    assert created["email"] == "ha.tran@company.vn"
    assert created["department"] == "hr"
    assert created["role"] == "employee"
    assert created["active"] is True
    assert created["subject"] in fake_idp.users

    # Duplicate username returns 409
    dup_resp = env.client.post(
        "/v1/members",
        headers=env.auth("admin"),
        json={
            "username": "tran.thu.ha",
            "display_name": "Trùng tên",
            "department": "hr",
            "role": "employee",
            "password": "TempPassword123",
        },
    )
    assert dup_resp.status_code == 409

    # New employee can immediately call /v1/me using their Keycloak subject
    new_user_me = env.client.get(
        "/v1/me",
        headers=env.auth("admin", sub=created["subject"]),
    )
    assert new_user_me.status_code == 200
    assert new_user_me.json()["department"] == "hr"

    # Admin updates department & role
    patched = env.client.patch(
        f"/v1/members/{created['id']}",
        headers=env.auth("admin"),
        json={"department": "finance", "role": "manager", "display_name": "Trần Thu Hà (Trưởng nhóm)"},
    ).raise_for_status().json()
    assert patched["department"] == "finance"
    assert patched["role"] == "manager"
    assert patched["display_name"] == "Trần Thu Hà (Trưởng nhóm)"
    assert fake_idp.users[created["subject"]]["display_name"] == "Trần Thu Hà (Trưởng nhóm)"

    # Admin resets password
    reset_resp = env.client.post(
        f"/v1/members/{created['id']}/reset-password",
        headers=env.auth("admin"),
        json={"password": "NewTempPass456", "temporary": True},
    )
    assert reset_resp.status_code == 200
    assert fake_idp.password_resets[-1] == (created["subject"], "NewTempPass456", True)

    # Admin disables the employee -> immediately blocks API access & disables Keycloak user
    disabled = env.client.patch(
        f"/v1/members/{created['id']}",
        headers=env.auth("admin"),
        json={"active": False},
    ).raise_for_status().json()
    assert disabled["active"] is False
    assert fake_idp.users[created["subject"]]["enabled"] is False
    assert env.client.get("/v1/me", headers=env.auth("admin", sub=created["subject"])).status_code == 403

    # Active-only listing hides disabled member; include_inactive=true includes them
    active_list = env.client.get("/v1/members", headers=env.auth("admin")).raise_for_status().json()
    assert all(item["id"] != created["id"] for item in active_list)
    full_list = env.client.get(
        "/v1/members?include_inactive=true",
        headers=env.auth("admin"),
    ).raise_for_status().json()
    assert any(item["id"] == created["id"] and item["active"] is False for item in full_list)

    # Self-protection: admin cannot disable or demote themselves
    self_disable = env.client.patch(
        f"/v1/members/{me_admin['id']}",
        headers=env.auth("admin"),
        json={"active": False},
    )
    assert self_disable.status_code == 400
    self_demote = env.client.patch(
        f"/v1/members/{me_admin['id']}",
        headers=env.auth("admin"),
        json={"role": "employee"},
    )
    assert self_demote.status_code == 400


def test_members_admin_tenant_isolation(env):
    fake_idp = FakeIdentityProvider()
    env.services.identity_provider = fake_idp

    # Alpha admin must not see or modify Beta tenant's members
    alpha_members = env.client.get(
        "/v1/members?include_inactive=true",
        headers=env.auth("admin"),
    ).raise_for_status().json()
    assert all(item["display_name"] not in {"bob", "beta-manager"} for item in alpha_members)

    from ragent.bootstrap import demo_id
    bob_member_id = demo_id("membership", "bob")
    cross_tenant = env.client.patch(
        f"/v1/members/{bob_member_id}",
        headers=env.auth("admin"),
        json={"active": False},
    )
    assert cross_tenant.status_code == 404


def test_self_profile_and_avatar_lifecycle(env):
    # User updates their own display name and job title
    updated = env.client.patch(
        "/v1/me",
        headers=env.auth("alice", preferred_username="Alice Old JWT"),
        json={"display_name": "Nguyễn Thảo My", "job_title": "Chuyên viên vận hành"},
    ).raise_for_status().json()
    assert updated["display_name"] == "Nguyễn Thảo My"
    assert updated["job_title"] == "Chuyên viên vận hành"
    assert updated["has_avatar"] is False

    # Subsequent request with old JWT preferred_username claim MUST NOT overwrite custom display_name
    me_after = env.client.get(
        "/v1/me",
        headers=env.auth("alice", preferred_username="Alice Old JWT"),
    ).raise_for_status().json()
    assert me_after["display_name"] == "Nguyễn Thảo My"
    assert me_after["job_title"] == "Chuyên viên vận hành"

    # Non-image upload is rejected cleanly with 400
    bad_upload = env.client.put(
        "/v1/me/avatar",
        headers=env.auth("alice"),
        files={"file": ("hack.png", b"not an image at all", "image/png")},
    )
    assert bad_upload.status_code == 400

    # Valid rectangular PNG is center-cropped to 256x256 WebP and stored in DB
    buf = BytesIO()
    Image.new("RGB", (400, 200), color=(79, 70, 229)).save(buf, format="PNG")
    upload = env.client.put(
        "/v1/me/avatar",
        headers=env.auth("alice"),
        files={"file": ("avatar.png", buf.getvalue(), "image/png")},
    ).raise_for_status().json()
    assert upload["has_avatar"] is True
    assert upload["avatar_version"]

    # Same-tenant colleague (linh) can fetch alice's avatar as 256x256 WebP
    avatar_resp = env.client.get(
        f"/v1/members/{me_after['id']}/avatar",
        headers=env.auth("linh"),
    )
    assert avatar_resp.status_code == 200
    assert avatar_resp.headers["content-type"] == "image/webp"
    with Image.open(BytesIO(avatar_resp.content)) as stored:
        assert stored.format == "WEBP"
        assert stored.size == (256, 256)

    # Cross-tenant user (bob) cannot view alice's avatar
    cross_avatar = env.client.get(
        f"/v1/members/{me_after['id']}/avatar",
        headers=env.auth("bob"),
    )
    assert cross_avatar.status_code == 404

    # User deletes avatar -> 404 afterwards
    deleted = env.client.delete("/v1/me/avatar", headers=env.auth("alice")).raise_for_status().json()
    assert deleted["has_avatar"] is False
    assert env.client.get(f"/v1/members/{me_after['id']}/avatar", headers=env.auth("alice")).status_code == 404
