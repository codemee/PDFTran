from fastapi.testclient import TestClient

from pdftran.server import create_app


def _client(tmp_path, lister, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("PDFTRAN_FAKE", raising=False)
    return TestClient(create_app(tmp_path / "d", models_lister=lister))


def test_models_need_a_key(tmp_path, monkeypatch):
    c = _client(tmp_path, lambda k: [], monkeypatch)
    r = c.post("/api/models", json={})
    assert r.status_code == 400 and "金鑰" in r.json()["detail"]


def test_models_use_the_typed_key_without_storing_it(tmp_path, monkeypatch):
    seen = []
    c = _client(tmp_path, lambda k: seen.append(k) or [{"id": "claude-a", "name": "A"}, {"id": "claude-b", "name": "B"}], monkeypatch)
    r = c.post("/api/models", json={"api_key": "  sk-ant-typed "}).json()
    assert [m["id"] for m in r["models"]] == ["claude-a", "claude-b"] and seen == ["sk-ant-typed"]
    assert c.get("/api/settings").json()["has_key"] is False          # checking a key does not save it
    c.put("/api/settings", json={"api_key": "sk-ant-stored"})
    c.post("/api/models", json={})
    assert seen[-1] == "sk-ant-stored"                                # no typed key: the stored one is used
    c.post("/api/models", json={"api_key": "sk-ant-typed2"})
    assert seen[-1] == "sk-ant-typed2"                                # a typed key wins over the stored one


def test_models_report_invalid_keys_and_other_failures(tmp_path, monkeypatch):
    class AuthErr(Exception):
        status_code = 401

    def bad(key):
        raise AuthErr("invalid x-api-key")

    c = _client(tmp_path, bad, monkeypatch)
    r = c.post("/api/models", json={"api_key": "sk-ant-bad"})
    assert r.status_code == 401 and "無效" in r.json()["detail"] and "sk-ant" not in r.text

    def boom(key):
        raise RuntimeError("network down")

    r = _client(tmp_path, boom, monkeypatch).post("/api/models", json={"api_key": "sk-ant-x"})
    assert r.status_code == 502 and "network down" in r.json()["detail"]
