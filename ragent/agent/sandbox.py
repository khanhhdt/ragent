import hashlib
import json
import secrets
from uuid import UUID

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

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
from ragent.db import sessions
from ragent.models import SandboxOrder, new_id

INVENTORY = {
    "LAP-100": Inventory(on_hand=5, unit_price_cents=96000, currency="USD"),
    "MON-200": Inventory(on_hand=20, unit_price_cents=27900, currency="USD"),
    "KEY-300": Inventory(on_hand=80, unit_price_cents=4900, currency="USD"),
}

CATALOG_NAMES = {
    "LAP-100": 'Laptop doanh nghiệp 14"',
    "MON-200": 'Màn hình 27" 4K',
    "KEY-300": "Bàn phím cơ văn phòng",
}

RESOURCE_PATHS = {
    "order": "orders",
    "ticket": "tickets",
    "expense": "expenses",
    "leave": "leaves",
    "access": "access-grants",
    "onboarding": "onboardings",
    "contract": "contracts",
}

DEFAULT_LEAVE_BALANCE = LeaveBalance(annual_remaining_days=12, sick_remaining_days=30)


def payload_hash(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class UnknownSKU(ValueError):
    pass


class TerminalSandboxError(RuntimeError):
    """Non-retryable connector error (e.g. HTTP 409 policy/idempotency conflict)."""


class SandboxClient:
    def __init__(self, settings: Settings):
        self.http = httpx.Client(base_url=settings.sandbox_url, headers={
            "X-Sandbox-Token": settings.sandbox_token.get_secret_value(),
        }, timeout=httpx.Timeout(8, connect=3))

    def catalog(self) -> list[CatalogItem]:
        response = self.http.get("/inventory")
        response.raise_for_status()
        return [CatalogItem.model_validate(item) for item in response.json()]

    def inventory(self, sku: str) -> Inventory:
        response = self.http.get(f"/inventory/{sku}")
        if response.status_code == 404:
            raise UnknownSKU("Unknown SKU")
        return Inventory.model_validate(response.raise_for_status().json())

    def order(self, tenant_id: str, key: str, proposal: Proposal) -> dict:
        return self.execute(f"/orders/{tenant_id}/{key}", proposal.model_dump())

    def ticket(self, tenant_id: str, key: str, proposal: TicketProposal) -> dict:
        return self.execute(f"/tickets/{tenant_id}/{key}", proposal.model_dump())

    def expense(self, tenant_id: str, key: str, proposal: ExpenseProposal) -> dict:
        return self.execute(f"/expenses/{tenant_id}/{key}", proposal.model_dump())

    def leave_balance(self, member_id: str) -> LeaveBalance:
        response = self.http.get(f"/leave-balance/{member_id}")
        if response.status_code == 404:
            return DEFAULT_LEAVE_BALANCE
        return LeaveBalance.model_validate(response.raise_for_status().json())

    def leave(self, tenant_id: str, key: str, proposal: LeaveProposal) -> dict:
        return self.execute(f"/leaves/{tenant_id}/{key}", proposal.model_dump())

    def access_grant(self, tenant_id: str, key: str, proposal: AccessProposal) -> dict:
        return self.execute(f"/access-grants/{tenant_id}/{key}", proposal.model_dump())

    def onboarding(self, tenant_id: str, key: str, proposal: OnboardingProposal) -> dict:
        return self.execute(f"/onboardings/{tenant_id}/{key}", proposal.model_dump())

    def vendor_contract(self, tenant_id: str, key: str, proposal: VendorContractProposal) -> dict:
        return self.execute(f"/contracts/{tenant_id}/{key}", proposal.model_dump())

    def lookup_receipt(self, kind: str, tenant_id: str, key: str, expected_hash: str) -> dict | None:
        prefix = RESOURCE_PATHS.get(kind, f"{kind}s")
        response = self.http.get(f"/{prefix}/{tenant_id}/{key}")
        if response.status_code == 404:
            return None
        receipt = response.raise_for_status().json()
        if receipt.get("payload_hash") != expected_hash:
            raise TerminalSandboxError("Execution key is already bound to a different proposal")
        return receipt

    def execute(self, url: str, payload: dict) -> dict:
        checksum = payload_hash(payload)
        # Also reconcile on a fresh worker after a prior process died mid-call.
        current = self.http.get(url)
        if current.status_code != 404:
            receipt = current.raise_for_status().json()
            if receipt["payload_hash"] != checksum:
                raise TerminalSandboxError("Execution key is already bound to a different proposal")
            return receipt
        try:
            response = self.http.put(url, json=payload)
            if 400 <= response.status_code < 500 and response.status_code != 429:
                detail = response.text[:200]
                try:
                    parsed = response.json()
                    if isinstance(parsed, dict) and isinstance(parsed.get("detail"), str):
                        detail = parsed["detail"]
                except Exception:
                    pass
                raise TerminalSandboxError(detail or f"Sandbox rejected request ({response.status_code})")
            return response.raise_for_status().json()
        except httpx.TransportError:
            result = self.http.get(url)
            if result.status_code == 200:
                receipt = result.json()
                if receipt["payload_hash"] == checksum:
                    return receipt
            raise


def create_app(settings: Settings | None = None, session_factory=None):
    settings = settings or Settings()
    session_factory = session_factory or sessions(settings.database_url)

    def authorized(x_sandbox_token: str = Header(default="")):
        expected = settings.sandbox_token.get_secret_value().encode()
        if not expected or not secrets.compare_digest(x_sandbox_token.encode(), expected):
            raise HTTPException(403, "Sandbox access required")

    app = FastAPI(title="Purchase sandbox", dependencies=[Depends(authorized)])

    @app.get("/inventory", response_model=list[CatalogItem])
    def list_inventory():
        return [
            CatalogItem(
                sku=sku,
                name=CATALOG_NAMES.get(sku, sku),
                on_hand=item.on_hand,
                unit_price_cents=item.unit_price_cents,
                currency=item.currency,
            )
            for sku, item in INVENTORY.items()
        ]

    @app.get("/inventory/{sku}", response_model=Inventory)
    def inventory(sku: str):
        if sku not in INVENTORY:
            raise HTTPException(404, "Unknown SKU")
        return INVENTORY[sku]

    def get_receipt(tenant_id: UUID, execution_key: UUID, kind: str, receipt_field: str | None = None):
        field = receipt_field or f"{kind}_id"
        with session_factory() as db:
            order = db.get(SandboxOrder, (str(tenant_id), str(execution_key)))
            if not order or order.kind != kind:
                raise HTTPException(404, "Receipt not found")
            return {field: order.order_id, "payload_hash": order.payload_hash}

    def create_receipt(
        tenant_id: UUID,
        execution_key: UUID,
        kind: str,
        payload: dict,
        receipt_field: str | None = None,
    ):
        field = receipt_field or f"{kind}_id"
        key = (str(tenant_id), str(execution_key))
        checksum = payload_hash(payload)
        with session_factory.begin() as db:
            insert = pg_insert if db.bind.dialect.name == "postgresql" else sqlite_insert
            db.execute(insert(SandboxOrder).values(
                tenant_id=key[0], execution_key=key[1], payload_hash=checksum, order_id=new_id(), kind=kind,
            ).on_conflict_do_nothing(index_elements=["tenant_id", "execution_key"]))
            order = db.get(SandboxOrder, key)
            if order.payload_hash != checksum or order.kind != kind:
                raise HTTPException(409, "Idempotency key is already bound to a different proposal")
            return {field: order.order_id, "payload_hash": order.payload_hash}

    @app.get("/orders/{tenant_id}/{execution_key}")
    def get_order(tenant_id: UUID, execution_key: UUID):
        return get_receipt(tenant_id, execution_key, "order")

    @app.put("/orders/{tenant_id}/{execution_key}")
    def create_order(tenant_id: UUID, execution_key: UUID, proposal: Proposal):
        if (
            proposal.sku not in INVENTORY
            or proposal.inventory != INVENTORY[proposal.sku]
            or proposal.quantity > proposal.inventory.on_hand
        ):
            raise HTTPException(409, "Proposal exceeds the sandbox inventory policy")
        return create_receipt(tenant_id, execution_key, "order", proposal.model_dump())

    @app.get("/tickets/{tenant_id}/{execution_key}")
    def get_ticket(tenant_id: UUID, execution_key: UUID):
        return get_receipt(tenant_id, execution_key, "ticket")

    @app.put("/tickets/{tenant_id}/{execution_key}")
    def create_ticket(tenant_id: UUID, execution_key: UUID, proposal: TicketProposal):
        return create_receipt(tenant_id, execution_key, "ticket", proposal.model_dump())

    @app.get("/expenses/{tenant_id}/{execution_key}")
    def get_expense(tenant_id: UUID, execution_key: UUID):
        return get_receipt(tenant_id, execution_key, "expense")

    @app.put("/expenses/{tenant_id}/{execution_key}")
    def create_expense(tenant_id: UUID, execution_key: UUID, proposal: ExpenseProposal):
        return create_receipt(tenant_id, execution_key, "expense", proposal.model_dump())

    @app.get("/leave-balance/{member_id}", response_model=LeaveBalance)
    def get_leave_balance(member_id: str):
        _ = member_id
        return DEFAULT_LEAVE_BALANCE

    @app.get("/leaves/{tenant_id}/{execution_key}")
    def get_leave(tenant_id: UUID, execution_key: UUID):
        return get_receipt(tenant_id, execution_key, "leave")

    @app.put("/leaves/{tenant_id}/{execution_key}")
    def create_leave(tenant_id: UUID, execution_key: UUID, proposal: LeaveProposal):
        if proposal.leave_type == "annual" and proposal.days > proposal.remaining_balance_days:
            raise HTTPException(409, "Requested annual leave exceeds remaining balance")
        return create_receipt(tenant_id, execution_key, "leave", proposal.model_dump())

    @app.get("/access-grants/{tenant_id}/{execution_key}")
    def get_access_grant(tenant_id: UUID, execution_key: UUID):
        return get_receipt(tenant_id, execution_key, "access", receipt_field="grant_id")

    @app.put("/access-grants/{tenant_id}/{execution_key}")
    def create_access_grant(tenant_id: UUID, execution_key: UUID, proposal: AccessProposal):
        return create_receipt(tenant_id, execution_key, "access", proposal.model_dump(), receipt_field="grant_id")

    @app.get("/onboardings/{tenant_id}/{execution_key}")
    def get_onboarding(tenant_id: UUID, execution_key: UUID):
        return get_receipt(tenant_id, execution_key, "onboarding")

    @app.put("/onboardings/{tenant_id}/{execution_key}")
    def create_onboarding(tenant_id: UUID, execution_key: UUID, proposal: OnboardingProposal):
        return create_receipt(tenant_id, execution_key, "onboarding", proposal.model_dump())

    @app.get("/contracts/{tenant_id}/{execution_key}")
    def get_vendor_contract(tenant_id: UUID, execution_key: UUID):
        return get_receipt(tenant_id, execution_key, "contract")

    @app.put("/contracts/{tenant_id}/{execution_key}")
    def create_vendor_contract(tenant_id: UUID, execution_key: UUID, proposal: VendorContractProposal):
        return create_receipt(tenant_id, execution_key, "contract", proposal.model_dump())

    return app
