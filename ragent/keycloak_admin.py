from __future__ import annotations

import logging
from datetime import datetime, timezone
from threading import Lock
from time import monotonic
from typing import Any

import httpx

from ragent.config import Settings

logger = logging.getLogger("ragent.keycloak_admin")


class IdentityConflict(Exception):
    pass


class IdentityUnavailable(Exception):
    pass


class IdentityNotFound(Exception):
    pass


def _split_display_name(display_name: str) -> tuple[str, str]:
    parts = display_name.strip().split()
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    return " ".join(parts[:-1]), parts[-1]


class KeycloakAdminClient:
    """Thin client for Keycloak Admin REST API to manage internal employee accounts."""

    def __init__(self, settings: Settings):
        self._base_url = settings.keycloak_admin_url.rstrip("/")
        self._realm = settings.keycloak_realm.strip() or "ragent"
        self._username = settings.keycloak_admin_username.strip()
        self._password = settings.keycloak_admin_password.get_secret_value()
        self._client_id = settings.keycloak_admin_client_id.strip()
        self._client_secret = settings.keycloak_admin_client_secret.get_secret_value()
        self._timeout = settings.keycloak_timeout_seconds
        self._lock = Lock()
        self._access_token: str = ""
        self._token_expires_at: float = 0.0

    @property
    def enabled(self) -> bool:
        has_client_creds = bool(self._client_id and self._client_secret)
        has_password_creds = bool(self._username and self._password)
        return bool(self._base_url and (has_client_creds or has_password_creds))

    def _get_token(self, force_refresh: bool = False) -> str:
        if not self.enabled:
            raise IdentityUnavailable("Keycloak Admin API chưa được cấu hình.")
        with self._lock:
            now = monotonic()
            if not force_refresh and self._access_token and now < self._token_expires_at:
                return self._access_token
            if self._client_id and self._client_secret:
                token_url = f"{self._base_url}/realms/{self._realm}/protocol/openid-connect/token"
                payload = {
                    "grant_type": "client_credentials",
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                }
            else:
                token_url = f"{self._base_url}/realms/master/protocol/openid-connect/token"
                payload = {
                    "grant_type": "password",
                    "client_id": "admin-cli",
                    "username": self._username,
                    "password": self._password,
                }
            try:
                response = httpx.post(token_url, data=payload, timeout=self._timeout)
            except httpx.HTTPError as exc:
                raise IdentityUnavailable(f"Không thể kết nối Keycloak Admin API: {exc}") from exc
            if response.status_code >= 400:
                raise IdentityUnavailable(
                    f"Xác thực Keycloak Admin API thất bại ({response.status_code})."
                )
            data = response.json()
            token = data.get("access_token")
            if not token:
                raise IdentityUnavailable("Keycloak không trả về access_token hợp lệ.")
            expires_in = int(data.get("expires_in", 60))
            self._access_token = token
            self._token_expires_at = now + max(10, expires_in - 15)
            return token

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> httpx.Response:
        url = f"{self._base_url}/admin/realms/{self._realm}{path}"
        for attempt in range(2):
            token = self._get_token(force_refresh=attempt > 0)
            try:
                response = httpx.request(
                    method,
                    url,
                    headers={"Authorization": f"Bearer {token}"},
                    json=json_body,
                    params=params,
                    timeout=self._timeout,
                )
            except httpx.HTTPError as exc:
                raise IdentityUnavailable(f"Lỗi kết nối tới Keycloak: {exc}") from exc
            if response.status_code == 401 and attempt == 0:
                continue
            return response
        raise IdentityUnavailable("Không thể xác thực với Keycloak Admin API.")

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
        first_name, last_name = _split_display_name(display_name)
        body: dict[str, Any] = {
            "username": username,
            "firstName": first_name,
            "lastName": last_name,
            "enabled": enabled,
            "emailVerified": bool(email),
            "credentials": [
                {
                    "type": "password",
                    "value": password,
                    "temporary": temporary_password,
                }
            ],
        }
        if email:
            body["email"] = email

        response = self._request("POST", "/users", json_body=body)
        if response.status_code == 409:
            raise IdentityConflict("Tên đăng nhập hoặc email đã tồn tại trên Keycloak.")
        if response.status_code >= 400:
            detail = ""
            try:
                detail = response.json().get("errorMessage") or ""
            except Exception:
                detail = ""
            raise IdentityUnavailable(
                detail or f"Không thể tạo tài khoản trên Keycloak ({response.status_code})."
            )

        location = response.headers.get("Location", "")
        if location and "/users/" in location:
            return location.rstrip("/").rsplit("/", 1)[-1]

        # Fallback: query by exact username
        lookup = self._request("GET", "/users", params={"username": username, "exact": "true"})
        if lookup.status_code == 200:
            items = lookup.json()
            if items and items[0].get("id"):
                return str(items[0]["id"])
        raise IdentityUnavailable("Đã tạo user nhưng không đọc được mã định danh từ Keycloak.")

    def update_user(
        self,
        subject: str,
        *,
        display_name: str | None = None,
        enabled: bool | None = None,
    ) -> None:
        current_resp = self._request("GET", f"/users/{subject}")
        if current_resp.status_code == 404:
            raise IdentityNotFound("Không tìm thấy tài khoản trên Keycloak.")
        if current_resp.status_code >= 400:
            raise IdentityUnavailable(f"Không thể đọc thông tin tài khoản Keycloak ({current_resp.status_code}).")
        payload = current_resp.json()
        if display_name is not None:
            first_name, last_name = _split_display_name(display_name)
            payload["firstName"] = first_name
            payload["lastName"] = last_name
        if enabled is not None:
            payload["enabled"] = enabled

        put_resp = self._request("PUT", f"/users/{subject}", json_body=payload)
        if put_resp.status_code >= 400:
            raise IdentityUnavailable(f"Không thể cập nhật tài khoản Keycloak ({put_resp.status_code}).")

        if enabled is False:
            try:
                self._request("POST", f"/users/{subject}/logout")
            except IdentityUnavailable:
                logger.warning("Failed to revoke Keycloak sessions for subject=%s", subject)

    def reset_password(self, subject: str, *, password: str, temporary: bool = True) -> None:
        response = self._request(
            "PUT",
            f"/users/{subject}/reset-password",
            json_body={
                "type": "password",
                "value": password,
                "temporary": temporary,
            },
        )
        if response.status_code == 404:
            raise IdentityNotFound("Không tìm thấy tài khoản trên Keycloak.")
        if response.status_code >= 400:
            raise IdentityUnavailable(f"Không thể đặt lại mật khẩu trên Keycloak ({response.status_code}).")

    def delete_user(self, subject: str) -> None:
        try:
            self._request("DELETE", f"/users/{subject}")
        except IdentityUnavailable:
            logger.warning("Rollback delete_user failed for subject=%s", subject)

    def list_users_map(self) -> dict[str, dict[str, Any]]:
        if not self.enabled:
            return {}
        try:
            response = self._request("GET", "/users", params={"max": 500})
            if response.status_code != 200:
                return {}
            result: dict[str, dict[str, Any]] = {}
            for item in response.json():
                uid = item.get("id")
                if uid:
                    result[str(uid)] = {
                        "username": item.get("username"),
                        "email": item.get("email"),
                        "enabled": item.get("enabled"),
                    }
            return result
        except IdentityUnavailable:
            return {}

    def list_user_sessions(self, subject: str) -> list[dict[str, Any]]:
        if not self.enabled:
            return []
        response = self._request("GET", f"/users/{subject}/sessions")
        if response.status_code == 404:
            return []
        if response.status_code >= 400:
            raise IdentityUnavailable(
                f"Không thể tải danh sách phiên đăng nhập từ Keycloak ({response.status_code})."
            )
        sessions: list[dict[str, Any]] = []
        for raw in response.json() or []:
            sid = raw.get("id")
            if not sid:
                continue
            start_ms = raw.get("start")
            last_ms = raw.get("lastAccess")
            clients_map = raw.get("clients") or {}
            sessions.append({
                "id": str(sid),
                "ip_address": raw.get("ipAddress") or None,
                "started_at": (
                    datetime.fromtimestamp(start_ms / 1000, tz=timezone.utc).isoformat()
                    if isinstance(start_ms, (int, float))
                    else None
                ),
                "last_access_at": (
                    datetime.fromtimestamp(last_ms / 1000, tz=timezone.utc).isoformat()
                    if isinstance(last_ms, (int, float))
                    else None
                ),
                "clients": list(clients_map.values()) if isinstance(clients_map, dict) else [],
            })
        sessions.sort(key=lambda item: item.get("last_access_at") or "", reverse=True)
        return sessions

    def revoke_session(self, session_id: str) -> None:
        response = self._request("DELETE", f"/sessions/{session_id}")
        if response.status_code in {200, 204, 404}:
            return
        raise IdentityUnavailable(
            f"Không thể đăng xuất phiên khỏi Keycloak ({response.status_code})."
        )
