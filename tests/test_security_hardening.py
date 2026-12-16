import pytest


@pytest.fixture
def tokenizer_path(tmp_path):
    return str(tmp_path)


def test_jwt_rejects_non_bearer_token_types(env):
    # Standard Bearer access token succeeds
    ok = env.client.get("/v1/me", headers=env.auth("alice", typ="Bearer"))
    assert ok.status_code == 200

    # ID token or Refresh token must be rejected with 401 even if signature/aud/iss are valid
    id_tok = env.client.get("/v1/me", headers=env.auth("alice", typ="ID"))
    assert id_tok.status_code == 401

    refresh_tok = env.client.get("/v1/me", headers=env.auth("alice", typ="Refresh"))
    assert refresh_tok.status_code == 401


def test_api_responses_include_no_store_and_nosniff(env):
    resp = env.client.get("/v1/me", headers=env.auth("alice"))
    assert resp.status_code == 200
    assert resp.headers.get("cache-control") == "no-store"
    assert resp.headers.get("x-content-type-options") == "nosniff"
