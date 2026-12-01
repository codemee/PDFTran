from fastapi.testclient import TestClient

from pdftran.server import create_app


def test_token_required_when_configured(tmp_path):
    c = TestClient(create_app(tmp_path / "d", token="s3cret"))
    assert c.get("/api/settings").status_code == 401
    assert c.get("/").status_code == 401
    assert c.get("/api/settings?token=wrong").status_code == 401
    r = c.get("/?token=s3cret", follow_redirects=False)  # what the desktop window opens
    assert r.status_code in (302, 307) and "pdftran_token" in r.headers["set-cookie"]
    assert "samesite=strict" in r.headers["set-cookie"].lower()
    assert c.get("/api/settings").status_code == 200  # cookie now stored in the client
    assert c.get("/").status_code == 200


def test_no_token_means_open_web_mode(tmp_path):
    assert TestClient(create_app(tmp_path / "d")).get("/api/settings").status_code == 200
