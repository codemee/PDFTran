import keyring
import keyring.backend
import pymupdf
import pytest


def make_pdf(path, pages):
    """pages: list of list[(text, fontsize)]; adds header + page number footer."""
    doc = pymupdf.open()
    for i, items in enumerate(pages, 1):
        page = doc.new_page()
        page.insert_text((72, 30), "Running Header", fontsize=9)
        y = 90
        for text, size in items:
            rect = pymupdf.Rect(72, y, 523, y + 200)
            used = page.insert_textbox(rect, text, fontsize=size)
            lines = max(1, round((200 - used) / (size * 1.2)))
            y += lines * size * 1.25 + 14
        page.insert_text((290, 810), str(i), fontsize=9)
    doc.save(path)
    doc.close()


BODY = 11


@pytest.fixture
def sample_pdf(tmp_path):
    p = tmp_path / "sample.pdf"
    make_pdf(
        p,
        [
            [("Chapter One", 20), ("The first paragraph is complete.", BODY),
             ("This paragraph starts on page one and keeps going across the", BODY)],
            [("page boundary until it finally ends here.", BODY),
             ("A second paragraph on page two ends properly.", BODY),
             ("Another page-two paragraph about the Kubernetes cluster.", BODY)],
            [("Page three is a single complete paragraph.", BODY)],
        ],
    )
    return p


class MemoryKeyring(keyring.backend.KeyringBackend):
    priority = 1

    def __init__(self):
        self.store = {}

    def get_password(self, service, username):
        return self.store.get((service, username))

    def set_password(self, service, username, password):
        self.store[(service, username)] = password

    def delete_password(self, service, username):
        self.store.pop((service, username), None)


@pytest.fixture(autouse=True)
def memory_keyring():
    """Never touch the real OS credential store in tests."""
    backend = MemoryKeyring()
    keyring.set_keyring(backend)
    yield backend
