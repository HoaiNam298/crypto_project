import json
from datetime import UTC, datetime, timedelta

import pytest
from app.decisions.versions import digest, manifests
from app.knowledge.service import CATALOG, get_document, knowledge_catalog
from fastapi.testclient import TestClient
from test_auth import ORIGIN, login
from test_auth import auth_app as auth_app


def test_sourced_catalog_is_bound_to_local_domain_and_not_expert_claimed():
    docs = knowledge_catalog()
    assert {d["id"] for d in docs} == {"EMA", "RSI", "ATR", "RELATIVE_VOLUME"}
    for d in docs:
        assert d["content_version"] == "KB_V1" and d["review_status"] == "SOURCE_CHECKED"
        assert d["expert_reviewed"] is False
        assert d["source_url"].startswith("https://www.tradingview.com/support/")
        assert d["algorithm_manifest_digest"] == digest(manifests()["INDICATORS_V1"][1])
        checksum = d.pop("content_digest")
        assert digest(d) == checksum
    assert "20" in get_document("RELATIVE_VOLUME")["project_formula"]
    assert "10" in get_document("RELATIVE_VOLUME")["source_notes"]
    assert "không phải bộ lọc" in get_document("ATR")["project_usage"]


def test_draft_content_is_not_published_or_available_to_tools(tmp_path):
    raw = json.loads(CATALOG.read_text(encoding="utf8"))
    raw["review_status"] = "DRAFT"
    path = tmp_path / "draft.json"
    path.write_text(json.dumps(raw), encoding="utf8")
    assert knowledge_catalog(path) == [] and get_document("EMA", path) is None


@pytest.mark.parametrize("change", ["duplicate", "http", "expert", "future", "naive"])
def test_invalid_source_claims_are_rejected(tmp_path, change):
    raw = json.loads(CATALOG.read_text(encoding="utf8"))
    if change == "duplicate":
        raw["documents"][1]["id"] = "EMA"
    elif change == "http":
        raw["documents"][0]["source_url"] = "javascript:alert(1)"
    elif change == "expert":
        raw["expert_reviewed"] = True
    elif change == "future":
        raw["verified_at"] = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    else:
        raw["verified_at"] = "2025-01-01T00:00:00"
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps(raw), encoding="utf8")
    with pytest.raises(ValueError):
        knowledge_catalog(path)


def test_knowledge_api_requires_auth_and_has_stable_source_reference(auth_app):
    app, _, _ = auth_app
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get("/api/v1/knowledge").status_code == 401
        assert login(client).status_code == 200
        data = client.get("/api/v1/knowledge").json()["data"]
        assert len(data) == 4
        ema = client.get("/api/v1/knowledge/EMA")
        assert ema.json()["data"]["knowledge_ref"] == "KB_V1:EMA"
        assert ema.headers["cache-control"] == "no-store"
        assert client.get("/api/v1/knowledge/UNKNOWN").status_code == 404
        assert client.post("/api/v1/knowledge", json={}).status_code == 405
