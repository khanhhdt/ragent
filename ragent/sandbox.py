import hashlib
import json
import secrets
from uuid import UUID

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from ragent.config import Settings
from ragent.contracts import Inventory, Proposal
from ragent.db import sessions
from ragent.models import SandboxOrder, new_id

INVENTORY = {
    "LAP-100": Inventory(on_hand=5, unit_price_cents=96000, currency="USD"),
    "MON-200": Inventory(on_hand=20, unit_price_cents=27900, currency="USD"),
    "KEY-300": Inventory(on_hand=80, unit_price_cents=4900, currency="USD"),
}


def payload_hash(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class UnknownSKU(ValueError):
    pass


class SandboxClient:
    def __init__(self, settings: Settings):
        self.http = httpx.Client(base_url=settings.sandbox_url, headers={
            "X-Sandbox-Token": settings.sandbox_token.get_secret_value(),
        }, timeout=httpx.Timeout(8, connect=3))

    def inventory(self, sku: str) -> Inventory:
        response = self.http.get(f"/inventory/{sku}")
        if response.status_code == 404:
            raise UnknownSKU("Unknown SKU")
        return Inventory.model_validate(response.raise_for_status().json())

    def order(self, tenant_id: str, key: str, proposal: Proposal) -> dict:
        url = f"/orders/{tenant_id}/{key}"
        # Also reconcile on a fresh worker after a prior process died mid-call.
        current = self.http.get(url)
        if current.status_code != 404:
            receipt = current.raise_for_status().json()
            if receipt["payload_hash"] != payload_hash(proposal.model_dump()):
                raise RuntimeError("Order key is already bound to a different proposal")
            return receipt
        try:
            return self.http.put(url, json=proposal.model_dump()).raise_for_status().json()
        except httpx.TransportError:
            result = self.http.get(url)
            if result.status_code == 200:
                receipt = result.json()
                if receipt["payload_hash"] == payload_hash(proposal.model_dump()):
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

    @app.get("/inventory/{sku}", response_model=Inventory)
    def inventory(sku: str):
        if sku not in INVENTORY:
            raise HTTPException(404, "Unknown SKU")
        return INVENTORY[sku]

    @app.get("/orders/{tenant_id}/{execution_key}")
    def get_order(tenant_id: UUID, execution_key: UUID):
        with session_factory() as db:
            order = db.get(SandboxOrder, (str(tenant_id), str(execution_key)))
            if not order:
                raise HTTPException(404, "Order not found")
            return {"order_id": order.order_id, "payload_hash": order.payload_hash}

    @app.put("/orders/{tenant_id}/{execution_key}")
    def create_order(tenant_id: UUID, execution_key: UUID, proposal: Proposal):
        key = (str(tenant_id), str(execution_key))
        checksum = payload_hash(proposal.model_dump())
        with session_factory.begin() as db:
            if (
                proposal.sku not in INVENTORY
                or proposal.inventory != INVENTORY[proposal.sku]
                or proposal.quantity > proposal.inventory.on_hand
            ):
                raise HTTPException(409, "Proposal exceeds the sandbox inventory policy")
            insert = pg_insert if db.bind.dialect.name == "postgresql" else sqlite_insert
            db.execute(insert(SandboxOrder).values(
                tenant_id=key[0], execution_key=key[1], payload_hash=checksum, order_id=new_id(),
            ).on_conflict_do_nothing(index_elements=["tenant_id", "execution_key"]))
            order = db.get(SandboxOrder, key)
            if order.payload_hash != checksum:
                raise HTTPException(409, "Idempotency key is already bound to a different proposal")
            return {"order_id": order.order_id, "payload_hash": order.payload_hash}

    return app
