import time

from fastapi.testclient import TestClient

from pdftran.server import create_app
from tests.test_pipeline import Fake


def test_api_flow(sample_pdf, tmp_path):
    app = create_app(tmp_path / "out", translator_factory=Fake)
    c = TestClient(app)
    r = c.put("/api/projects?name=sample.pdf", content=sample_pdf.read_bytes())
    assert r.status_code == 200
    pid = r.json()["id"]
    assert c.put("/api/projects?name=x.pdf", content=b"nope").status_code == 400
    assert c.post(f"/api/projects/{pid}/translate", json={"pages": "pending"}).json()["started"]
    for _ in range(50):
        info = c.get(f"/api/projects/{pid}").json()
        if not info["running"] and all(p["status"] == "done" for p in info["pages"]):
            break
        time.sleep(0.1)
    assert all(p["status"] == "done" for p in info["pages"])
    adoc = c.get(f"/api/projects/{pid}/adoc").text
    assert "// @page 1" in adoc and "// @span 1-2" in adoc
    assert c.get(f"/api/projects/{pid}/pdf").headers["content-type"] == "application/pdf"
    g = c.put(f"/api/projects/{pid}/glossary", json=[{"source": "Kubernetes", "target": "K8s"}]).json()
    assert g["stale"] == [2]
    assert c.get("/vendor/pdf.min.mjs").headers["content-type"].startswith("text/javascript")
    assert c.get("/").status_code == 200
