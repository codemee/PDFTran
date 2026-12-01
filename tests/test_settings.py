from fastapi.testclient import TestClient

from pdftran.server import create_app


def test_settings_and_missing_key(sample_pdf, tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("PDFTRAN_FAKE", raising=False)
    c = TestClient(create_app(tmp_path / "o"))
    assert c.get("/api/settings").json()["has_key"] is False
    pid = c.put("/api/projects?name=s.pdf", content=sample_pdf.read_bytes()).json()["id"]
    r = c.post(f"/api/projects/{pid}/translate", json={"pages": "pending"})
    assert r.status_code == 400 and "金鑰" in r.json()["detail"]
    s = c.put("/api/settings", json={"api_key": " sk-ant-x ", "model": "m1"}).json()
    assert s["has_key"] and s["key_source"] == "ui" and s["model"] == "m1"
    assert "sk-ant" not in str(s)  # key is never echoed back
    assert c.put("/api/settings", json={"api_key": ""}).json()["has_key"] is False


def test_model_in_settings_json_key_in_credential_store(tmp_path, monkeypatch, memory_keyring):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    c = TestClient(create_app(tmp_path / "data"))
    assert (tmp_path / "data" / "projects").is_dir()
    c.put("/api/settings", json={"api_key": "sk-ant-secret", "model": "my-model"})
    saved = (tmp_path / "data" / "settings.json").read_text(encoding="utf-8")
    assert "my-model" in saved and "sk-ant" not in saved  # never a plain-text file
    assert memory_keyring.store[("PDFTran", "anthropic-api-key")] == "sk-ant-secret"
    c2 = TestClient(create_app(tmp_path / "data"))  # "restart": key and model come back
    s = c2.get("/api/settings").json()
    assert s["model"] == "my-model" and s["has_key"] and s["key_persisted"] is True
    assert "sk-ant" not in str(s)
    c2.put("/api/settings", json={"api_key": ""})  # clear removes it from the store too
    assert not memory_keyring.store
    assert TestClient(create_app(tmp_path / "data")).get("/api/settings").json()["has_key"] is False



def test_font_size_is_clamped_persisted_and_independent_of_the_key(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    c = TestClient(create_app(tmp_path / "d"))
    assert c.get("/api/settings").json()["font_size"] == 14           # default
    assert c.put("/api/settings", json={"font_size": 18}).json()["font_size"] == 18
    assert c.put("/api/settings", json={"font_size": 999}).json()["font_size"] == 28   # clamped
    assert c.put("/api/settings", json={"font_size": 1}).json()["font_size"] == 11
    assert c.put("/api/settings", json={"font_size": "x"}).json()["font_size"] == 14   # nonsense -> default
    c.put("/api/settings", json={"font_size": 20, "model": "m"})
    assert TestClient(create_app(tmp_path / "d")).get("/api/settings").json()["font_size"] == 20  # survives a restart
    saved = (tmp_path / "d" / "settings.json").read_text(encoding="utf-8")
    assert "font_size" in saved and "sk-ant" not in saved


def test_image_and_table_zoom_are_clamped_and_persisted(tmp_path, monkeypatch):
    monkeypatch.setattr("pdftran.credentials.load_key", lambda: None)
    c = TestClient(create_app(tmp_path))
    s = c.get("/api/settings").json()
    assert s["image_zoom"] == 1.0 and s["table_zoom"] == 1.0
    c.put("/api/settings", json={"image_zoom": 1.5, "table_zoom": 0.7})
    c.put("/api/settings", json={"image_zoom": 99, "table_zoom": "x"})
    s = c.get("/api/settings").json()
    assert s["image_zoom"] == 2.5 and s["table_zoom"] == 1.0         # clamped / invalid -> default
    c.put("/api/settings", json={"table_zoom": 0.7})
    again = TestClient(create_app(tmp_path)).get("/api/settings").json()
    assert again["table_zoom"] == 0.7 and again["image_zoom"] == 2.5  # survives a restart
