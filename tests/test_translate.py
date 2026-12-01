from types import SimpleNamespace as NS

from pdftran.translate import ClaudeTranslator, TranslationRequest


class FakeClient:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        return self.replies.pop(0)


TEXT = NS(content=[NS(type="text", text="好的")], stop_reason="end_turn")
TOOL = NS(content=[NS(type="tool_use", name="submit_translation",
                      input={"page_translation": "譯", "carry_translation": None, "new_terms": [{"source": "a", "target": "b"}]})],
          stop_reason="tool_use")


def test_auto_tool_choice_and_retry_on_plain_text():
    c = FakeClient([TEXT, TOOL])
    res = ClaudeTranslator(client=c)(TranslationRequest(page=1, page_source="x"))
    assert res.page_translation == "譯" and res.new_terms[0]["target"] == "b"
    assert all(k["tool_choice"] == {"type": "auto"} for k in c.calls) and len(c.calls) == 2


def test_gives_up_after_max_attempts():
    import pytest

    with pytest.raises(RuntimeError, match="submit_translation"):
        ClaudeTranslator(client=FakeClient([TEXT] * 3))(TranslationRequest(page=1, page_source="x"))


def test_parse_tolerates_malformed_new_terms():
    from pdftran.translate import parse_tool_input

    r = parse_tool_input({
        "page_translation": "譯",
        "carry_translation": "",
        "new_terms": ["Pod => 容器組", "bad item", {"source": "API", "target": "API", "note": None}, 42],
    })
    assert [(t["source"], t["target"]) for t in r.new_terms] == [("Pod", "容器組"), ("API", "API")]
    assert r.carry_translation is None
    r2 = parse_tool_input('{"page_translation": "x", "new_terms": "[{\\"source\\": \\"a\\", \\"target\\": \\"b\\"}]"}')
    assert r2.new_terms == [{"source": "a", "target": "b", "note": ""}]
    assert parse_tool_input({"page_translation": "x", "new_terms": "none"}).new_terms == []


def test_system_prompt_asks_for_latex_maths():
    from pdftran.translate import SYSTEM_PROMPT

    assert "latexmath:[" in SYSTEM_PROMPT and "[latexmath]" in SYSTEM_PROMPT and "++++" in SYSTEM_PROMPT
