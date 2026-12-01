import io
import json
import time
import zipfile

from fastapi.testclient import TestClient

from pdftran.server import create_app
from tests.test_pipeline import Fake


def _translated_project(c, sample_pdf):
    pid = c.put("/api/projects?name=sample.pdf", content=sample_pdf.read_bytes()).json()["id"]
    c.post(f"/api/projects/{pid}/translate", json={"pages": "pending"})
    for _ in range(50):
        info = c.get(f"/api/projects/{pid}").json()
        if not info["running"] and all(p["status"] == "done" for p in info["pages"]):
            break
        time.sleep(0.1)
    c.put(f"/api/projects/{pid}/glossary", json=[{"source": "Pod", "target": "容器組"}])
    return pid


def _zip(members: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)
    return buf.getvalue()


def test_export_then_import_roundtrip_into_another_data_folder(sample_pdf, tmp_path):
    a = TestClient(create_app(tmp_path / "a", translator_factory=Fake))
    pid = _translated_project(a, sample_pdf)
    r = a.get(f"/api/projects/{pid}/archive")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    names = set(zipfile.ZipFile(io.BytesIO(r.content)).namelist())
    assert {"source.pdf", "state.json", "glossary.json", f"{pid}.adoc"} <= names

    b = TestClient(create_app(tmp_path / "b", translator_factory=Fake))   # "another computer"
    imported = b.post("/api/projects/import", content=r.content)
    assert imported.status_code == 200
    new_id = imported.json()["id"]
    assert new_id == pid
    before, after = a.get(f"/api/projects/{pid}").json(), b.get(f"/api/projects/{new_id}").json()
    assert [p["status"] for p in before["pages"]] == [p["status"] for p in after["pages"]]
    assert after["glossary"] == before["glossary"]
    assert b.get(f"/api/projects/{new_id}/adoc").text == a.get(f"/api/projects/{pid}/adoc").text
    assert b.get(f"/api/projects/{new_id}/pdf").content == sample_pdf.read_bytes()
    assert [p["id"] for p in b.get("/api/projects").json()] == [new_id]


def test_import_never_overwrites_an_existing_project(sample_pdf, tmp_path):
    c = TestClient(create_app(tmp_path / "a", translator_factory=Fake))
    pid = _translated_project(c, sample_pdf)
    blob = c.get(f"/api/projects/{pid}/archive").content
    second = c.post("/api/projects/import", content=blob).json()["id"]
    third = c.post("/api/projects/import", content=blob).json()["id"]
    assert {pid, second, third} == {pid, f"{pid}-2", f"{pid}-3"}
    assert len(c.get("/api/projects").json()) == 3


def test_import_rejects_bad_files(sample_pdf, tmp_path):
    c = TestClient(create_app(tmp_path / "a", translator_factory=Fake))
    pid = _translated_project(c, sample_pdf)
    good = zipfile.ZipFile(io.BytesIO(c.get(f"/api/projects/{pid}/archive").content))
    state, pdf = json.loads(good.read("state.json")), good.read("source.pdf")

    def imp(content):
        return c.post("/api/projects/import", content=content)

    assert imp(b"not a zip").status_code == 400
    assert imp(_zip({"readme.txt": "x"})).status_code == 400                                  # not a project
    assert imp(_zip({"source.pdf": pdf, "state.json": "{broken"})).status_code == 400          # unreadable state
    assert imp(_zip({"source.pdf": b"nope", "state.json": json.dumps(state)})).status_code == 400
    wrong = dict(state, pages=state["pages"][:1])                                              # page count differs
    assert imp(_zip({"source.pdf": pdf, "state.json": json.dumps(wrong)})).status_code == 400
    odd = json.loads(json.dumps(state)); odd["pages"][0]["status"] = "bogus"
    assert imp(_zip({"source.pdf": pdf, "state.json": json.dumps(odd)})).status_code == 400
    assert imp(_zip({"source.pdf": pdf, "state.json": json.dumps(state)})).status_code == 200  # the good one still works
    assert len(c.get("/api/projects").json()) == 2                                            # failures left nothing behind


def test_import_resets_running_pages(sample_pdf, tmp_path):
    c = TestClient(create_app(tmp_path / "a", translator_factory=Fake))
    pid = _translated_project(c, sample_pdf)
    good = zipfile.ZipFile(io.BytesIO(c.get(f"/api/projects/{pid}/archive").content))
    state = json.loads(good.read("state.json"))
    state["pages"][0]["status"] = "running"
    r = c.post("/api/projects/import", content=_zip({"source.pdf": good.read("source.pdf"), "state.json": json.dumps(state)}))
    assert c.get(f"/api/projects/{r.json()['id']}").json()["pages"][0]["status"] == "pending"


def test_delete_project(sample_pdf, tmp_path):
    c = TestClient(create_app(tmp_path / "a", translator_factory=Fake))
    pid = _translated_project(c, sample_pdf)
    folder = tmp_path / "a" / "projects" / pid
    assert folder.exists()
    assert c.delete(f"/api/projects/{pid}").json() == {"deleted": pid}
    assert not folder.exists()
    assert c.get(f"/api/projects/{pid}").status_code == 404
    assert c.get("/api/projects").json() == []
    assert c.delete(f"/api/projects/{pid}").status_code == 404
    assert c.delete("/api/projects/..").status_code in (404, 405)       # never touches anything outside projects/
    assert (tmp_path / "a").exists()


def test_delete_refuses_while_translating(sample_pdf, tmp_path):
    class Slow(Fake):
        def __call__(self, req):
            time.sleep(0.6)
            return super().__call__(req)

    c = TestClient(create_app(tmp_path / "a", translator_factory=Slow))
    pid = c.put("/api/projects?name=sample.pdf", content=sample_pdf.read_bytes()).json()["id"]
    c.post(f"/api/projects/{pid}/translate", json={"pages": "pending"})
    time.sleep(0.2)
    r = c.delete(f"/api/projects/{pid}")
    assert r.status_code == 409 and "停止" in r.json()["detail"]
    c.post(f"/api/projects/{pid}/stop")
    for _ in range(50):
        if not c.get(f"/api/projects/{pid}").json()["running"]:
            break
        time.sleep(0.1)
    assert c.delete(f"/api/projects/{pid}").status_code == 200
