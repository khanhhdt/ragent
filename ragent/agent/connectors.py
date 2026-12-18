from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from ragent.agent.sandbox import (
    DEFAULT_LEAVE_BALANCE,
    RESOURCE_PATHS,
    SandboxClient,
    TerminalSandboxError,
    UnknownSKU,
    payload_hash,
)
from ragent.config import Settings
from ragent.contracts import (
    AccessProposal,
    CatalogItem,
    ExpenseProposal,
    Inventory,
    LeaveBalance,
    LeaveProposal,
    OnboardingProposal,
    Proposal,
    TicketProposal,
    VendorContractProposal,
)


class ERPConnector(Protocol):
    def catalog(self) -> list[CatalogItem]: ...
    def inventory(self, sku: str) -> Inventory: ...
    def order(self, tenant_id: str, key: str, proposal: Proposal) -> dict: ...
    def expense(self, tenant_id: str, key: str, proposal: ExpenseProposal) -> dict: ...
    def vendor_contract(self, tenant_id: str, key: str, proposal: VendorContractProposal) -> dict: ...
    def lookup_receipt(self, kind: str, tenant_id: str, key: str, expected_hash: str) -> dict | None: ...


class ITSMConnector(Protocol):
    def ticket(self, tenant_id: str, key: str, proposal: TicketProposal) -> dict: ...
    def lookup_receipt(self, kind: str, tenant_id: str, key: str, expected_hash: str) -> dict | None: ...


class HRMConnector(Protocol):
    def leave_balance(self, member_id: str) -> LeaveBalance: ...
    def leave(self, tenant_id: str, key: str, proposal: LeaveProposal) -> dict: ...
    def onboarding(self, tenant_id: str, key: str, proposal: OnboardingProposal) -> dict: ...
    def lookup_receipt(self, kind: str, tenant_id: str, key: str, expected_hash: str) -> dict | None: ...


class IAMConnector(Protocol):
    def access_grant(self, tenant_id: str, key: str, proposal: AccessProposal) -> dict: ...
    def revoke_access_grant(self, tenant_id: str, key: str) -> dict: ...
    def lookup_receipt(self, kind: str, tenant_id: str, key: str, expected_hash: str) -> dict | None: ...


class HTTPConnectorAdapter:
    """Production REST adapter for external ERP / ITSM / HRM / IAM systems with idempotent execution."""

    def __init__(
        self,
        base_url: str,
        bearer_token: str = "",
        *,
        timeout_seconds: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ):
        headers = {"Accept": "application/json"}
        if bearer_token:
            headers["Authorization"] = f"Bearer {bearer_token}"
        self.base_url = base_url.rstrip("/")
        self.http = httpx.Client(
            base_url=self.base_url,
            headers=headers,
            timeout=httpx.Timeout(timeout_seconds, connect=3.0),
            transport=transport,
        )

    def catalog(self) -> list[CatalogItem]:
        response = self.http.get("/inventory")
        response.raise_for_status()
        return [CatalogItem.model_validate(item) for item in response.json()]

    def inventory(self, sku: str) -> Inventory:
        response = self.http.get(f"/inventory/{sku}")
        if response.status_code == 404:
            raise UnknownSKU("Unknown SKU")
        return Inventory.model_validate(response.raise_for_status().json())

    def leave_balance(self, member_id: str) -> LeaveBalance:
        response = self.http.get(f"/leave-balance/{member_id}")
        if response.status_code == 404:
            return DEFAULT_LEAVE_BALANCE
        return LeaveBalance.model_validate(response.raise_for_status().json())

    def order(self, tenant_id: str, key: str, proposal: Proposal) -> dict:
        return self._execute("order", tenant_id, key, proposal.model_dump())

    def ticket(self, tenant_id: str, key: str, proposal: TicketProposal) -> dict:
        return self._execute("ticket", tenant_id, key, proposal.model_dump())

    def expense(self, tenant_id: str, key: str, proposal: ExpenseProposal) -> dict:
        return self._execute("expense", tenant_id, key, proposal.model_dump())

    def leave(self, tenant_id: str, key: str, proposal: LeaveProposal) -> dict:
        return self._execute("leave", tenant_id, key, proposal.model_dump())

    def access_grant(self, tenant_id: str, key: str, proposal: AccessProposal) -> dict:
        return self._execute("access", tenant_id, key, proposal.model_dump())

    def revoke_access_grant(self, tenant_id: str, key: str) -> dict:
        url = f"/access-grants/{tenant_id}/{key}"
        response = self.http.delete(url)
        if response.status_code == 404:
            return {"revoked": True, "already_absent": True}
        if 400 <= response.status_code < 500 and response.status_code != 429:
            raise TerminalSandboxError(response.text[:200] or f"IAM revoke rejected ({response.status_code})")
        return response.raise_for_status().json()

    def onboarding(self, tenant_id: str, key: str, proposal: OnboardingProposal) -> dict:
        return self._execute("onboarding", tenant_id, key, proposal.model_dump())

    def vendor_contract(self, tenant_id: str, key: str, proposal: VendorContractProposal) -> dict:
        return self._execute("contract", tenant_id, key, proposal.model_dump())

    def lookup_receipt(self, kind: str, tenant_id: str, key: str, expected_hash: str) -> dict | None:
        prefix = RESOURCE_PATHS.get(kind, f"{kind}s")
        response = self.http.get(f"/{prefix}/{tenant_id}/{key}")
        if response.status_code == 404:
            return None
        receipt = response.raise_for_status().json()
        if receipt.get("payload_hash") != expected_hash:
            raise TerminalSandboxError("Execution key is already bound to a different proposal")
        return receipt

    def _execute(self, kind: str, tenant_id: str, key: str, payload: dict) -> dict:
        prefix = RESOURCE_PATHS.get(kind, f"{kind}s")
        url = f"/{prefix}/{tenant_id}/{key}"
        checksum = payload_hash(payload)

        current = self.http.get(url)
        if current.status_code != 404:
            receipt = current.raise_for_status().json()
            if receipt.get("payload_hash") != checksum:
                raise TerminalSandboxError("Execution key is already bound to a different proposal")
            return receipt

        try:
            response = self.http.put(
                url,
                json=payload,
                headers={"Idempotency-Key": f"{tenant_id}:{key}"},
            )
            if 400 <= response.status_code < 500 and response.status_code != 429:
                detail = response.text[:200]
                try:
                    parsed = response.json()
                    if isinstance(parsed, dict) and isinstance(parsed.get("detail"), str):
                        detail = parsed["detail"]
                except Exception:
                    pass
                raise TerminalSandboxError(detail or f"Connector rejected request ({response.status_code})")
            return response.raise_for_status().json()
        except httpx.TransportError:
            check = self.http.get(url)
            if check.status_code == 200:
                receipt = check.json()
                if receipt.get("payload_hash") == checksum:
                    return receipt
            raise


@dataclass
class ConnectorBundle:
    erp: Any
    itsm: Any
    hrm: Any
    iam: Any

    def for_action(self, action_key: str) -> Any:
        if action_key in {"order", "expense", "contract"}:
            return self.erp
        if action_key == "ticket":
            return self.itsm
        if action_key in {"leave", "onboarding"}:
            return self.hrm
        if action_key == "access":
            return self.iam
        return self.erp

    def lookup_receipt(self, kind: str, tenant_id: str, key: str, expected_hash: str) -> dict | None:
        connector = self.for_action(kind)
        return connector.lookup_receipt(kind, tenant_id, key, expected_hash)


def build_connectors(settings: Settings, sandbox: SandboxClient | Any) -> ConnectorBundle:
    erp = (
        HTTPConnectorAdapter(settings.erp_connector_url, settings.erp_connector_token.get_secret_value())
        if settings.erp_connector_url else sandbox
    )
    itsm = (
        HTTPConnectorAdapter(settings.itsm_connector_url, settings.itsm_connector_token.get_secret_value())
        if settings.itsm_connector_url else sandbox
    )
    hrm = (
        HTTPConnectorAdapter(settings.hrm_connector_url, settings.hrm_connector_token.get_secret_value())
        if settings.hrm_connector_url else sandbox
    )
    iam = (
        HTTPConnectorAdapter(settings.iam_connector_url, settings.iam_connector_token.get_secret_value())
        if settings.iam_connector_url else sandbox
    )
    return ConnectorBundle(erp=erp, itsm=itsm, hrm=hrm, iam=iam)


def get_connectors(services) -> ConnectorBundle:
    if getattr(services, "connectors", None) is not None:
        return services.connectors
    return ConnectorBundle(
        erp=services.sandbox,
        itsm=services.sandbox,
        hrm=services.sandbox,
        iam=services.sandbox,
    )
