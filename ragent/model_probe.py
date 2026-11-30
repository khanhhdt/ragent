"""Check the configured real model contract with a synthetic prompt."""
from ragent.config import Settings
from ragent.contracts import PurchaseSpec
from ragent.gateway import APIGateway


def main():
    settings = Settings()
    if settings.llm_mode != "api":
        raise SystemExit("Model probe requires an API endpoint")
    gateway = APIGateway(settings)
    models = gateway.client.get("models").raise_for_status().json()["data"]
    if gateway.model not in {item["id"] for item in models}:
        raise SystemExit("Configured served model ID is missing from /v1/models")
    result = gateway.purchase("Mua 2 máy LAP-100.")
    if result != PurchaseSpec(sku="LAP-100", quantity=2):
        raise SystemExit("Model failed the Vietnamese structured streaming smoke test")
    print("Model list and streamed structured response verified")


if __name__ == "__main__":
    main()
