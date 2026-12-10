"""Prompt building and Claude call for one page."""

from __future__ import annotations

import base64
import json
import os
import re
from dataclasses import dataclass, field
from typing import Protocol

DEFAULT_MODEL = "claude-sonnet-5-5"
MAX_ATTEMPTS = 3

SYSTEM_PROMPT = """你是專業的技術文件翻譯。請把使用者提供的 PDF 頁面內容翻譯成繁體中文（台灣用語），並輸出 AsciiDoc。

規則：
1. 只翻譯 <carry_source>（上一頁延續到本頁的未完段落）與 <page_source>（本頁內容），<previous_source>/<previous_translation> 僅供前後文與用詞一致參考，不可重複翻譯。
2. <carry_source> 是上一頁最後一段、句子尚未結束的前半。若 <page_source> 的第一個段落是它的接續（句子從上頁延續過來），請把 <carry_source> 與該第一個段落「合併成同一段」翻譯成通順的譯文，放入 carry_translation，且該第一個段落不可在 page_translation 重複出現；若第一個段落並非接續（上頁其實已結束），carry_translation 只翻譯 <carry_source>。沒有 carry_source 時 carry_translation 為 null。
3. <page_source> 中以 [H] 開頭的行是標題，請用 AsciiDoc 標題語法（== 、=== …；一律從 `==` 開始，單一個 `=` 保留給整份文件的標題，不要使用）並移除 [H] 標記；其餘為一般段落，段落之間空一行。
4. 程式碼、指令、路徑、變數名稱、URL 保持原文；程式碼用 `----` 區塊，並在區塊前一行標上語言，例如 `[source,python]`（語言用小寫通用名稱：python、javascript、java、c、cpp、bash、json、sql、html、css 等；無法判斷或只是純輸出／純文字時用 `[source,text]`），行內用反引號。條列用 `*`，編號用 `.`。
   <page_source> 中形如 `[IMG:p003-1.png]` 的獨立一行，是原文在該處有一張圖片：請把這一行原封不動、獨立成一行，放在譯文中對應的位置（不要翻譯、不要改檔名、不要自己加 image:: 語法）。圖說（如「Figure 2.1 …」）照常翻譯，放在圖片那一行之後。圖片那一行不是文字，所以**絕不是**上一頁未完段落的接續；即使它是 <page_source> 的第一行，也不可與 <carry_source> 合併。
   圖片行之後若跟著 `[圖中文字]` … `[/圖中文字]` 區塊（每行一項），那是圖片裡面的文字。這個區塊**不要**放進 page_translation；請把其中需要翻譯的文字（單字、片語、標籤）翻成繁體中文，放進 figure_texts：image 填圖片檔名（例如 p002-v1.svg），items 為 [{source: 原文, target: 譯文}]。數字、單位、單純的符號或變數名（如 x0、w1、z、+）不需要列出；沒有需要翻譯的文字就省略那張圖。
   數學公式不翻譯，一律寫成 LaTeX：行內公式用 `latexmath:[x^2 + y^2]`，獨立成行的公式用 `[latexmath]` 區塊（內容放在 `++++` 之間）。公式內若要寫 `]`，請寫成 `\\]`。PDF 擷取出的公式常是零散的符號，請依上下文還原成正確的 LaTeX；沒有把握時保留原文字，不要亂猜。
5. 必須採用 <glossary> 中的譯名。專有名詞/關鍵術語若不在術語表中，請在 new_terms 回報（source 原文、target 譯名、note 簡短備註）；一般詞彙不要回報。
6. 不要輸出頁碼、頁眉頁尾，也不要加入任何說明文字。
7. 頁與頁交界處的段落（以下只在對應的標籤出現時適用）：
   a. 有 <previous_translation>、沒有 <carry_source>，而它的最後一段其實是 <page_source> 第一個段落的前半（句子跨頁）：請把兩者合併成通順的一段，放在 page_translation 開頭，並把 previous_last_paragraph 設為 ""（空字串，系統會刪掉上一頁的那一段，避免重複）；若只需改寫上一頁最後一段，填入改寫後的完整譯文；不需更動就設為 null。
   b. 有 <next_source>，而 <page_source> 的最後一段其實是 <next_source> 第一個段落的前半：請把兩者合併成通順的一段，放在 page_translation 結尾，並把 next_first_paragraph 設為 ""（系統會刪掉 <next_translation> 的第一段）；若只需改寫下一頁第一段，填入改寫後的完整譯文；不需更動就設為 null。除此之外不要翻譯 <next_source>，<next_translation> 只供前後文參考。
   c. <previous_translation> 的最後一段若已包含 <page_source> 開頭段落的譯文（上一頁重翻時已合併），不要重複翻譯那一個段落。
8. 一律透過 submit_translation 工具回傳結果。"""

# appended to the system prompt only when a picture of the page is attached
IMAGE_RULE = """
9. 本次另附本頁的畫面圖片。圖片只用來判斷版面：標題層級、表格結構、多欄閱讀順序、圖說與圖片的對應、程式碼縮排。內容一律以 <page_source> 的文字為準，圖中文字若與它不同，以 <page_source> 為準；不要翻譯只出現在圖片、而不在 <page_source> 的內容。"""

TOOL = {
    "name": "submit_translation",
    "description": "回傳本頁翻譯結果",
    "input_schema": {
        "type": "object",
        "properties": {
            "carry_translation": {"type": ["string", "null"], "description": "上一頁延續段落的完整譯文（AsciiDoc）；無則 null"},
            "page_translation": {"type": "string", "description": "本頁內容的 AsciiDoc 譯文"},
            "previous_last_paragraph": {
                "type": ["string", "null"],
                "description": "上一頁譯文最後一段的處理：null＝不動；\"\"＝刪除（已併入本頁第一段）；其他字串＝改成這段譯文",
            },
            "next_first_paragraph": {
                "type": ["string", "null"],
                "description": "下一頁譯文第一段的處理：null＝不動；\"\"＝刪除（已併入本頁最後一段）；其他字串＝改成這段譯文",
            },
            "new_terms": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "source": {"type": "string"},
                        "target": {"type": "string"},
                        "note": {"type": "string"},
                    },
                    "required": ["source", "target"],
                },
            },
            "figure_texts": {
                "type": "array",
                "description": "圖片裡文字的翻譯（只有 page_source 出現 [圖中文字] 區塊時才需要）",
                "items": {
                    "type": "object",
                    "properties": {
                        "image": {"type": "string", "description": "圖片檔名，例如 p002-v1.svg"},
                        "items": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {"source": {"type": "string"}, "target": {"type": "string"}},
                                "required": ["source", "target"],
                            },
                        },
                    },
                    "required": ["image", "items"],
                },
            },
        },
        "required": ["carry_translation", "page_translation", "new_terms"],
    },
}


@dataclass
class TranslationRequest:
    page: int
    page_source: str
    carry_source: str | None = None
    previous_source: str | None = None
    previous_translation: str | None = None
    glossary: list[dict] = field(default_factory=list)
    page_image: bytes | None = None  # JPEG of this page; only when the "attach page images" option is on
    # the next page, sent when this page is translated again (so a paragraph running over the page break can be settled)
    next_source: str | None = None
    next_translation: str | None = None  # only if the next page is translated already


@dataclass
class TranslationResult:
    page_translation: str
    carry_translation: str | None = None
    new_terms: list[dict] = field(default_factory=list)
    # edits to the paragraph on the other side of a page break: None = leave it, "" = remove it, else = replace it
    previous_last_paragraph: str | None = None
    next_first_paragraph: str | None = None
    figure_texts: list[dict] = field(default_factory=list)  # [{"image": "p002-v1.svg", "items": [{"source", "target"}]}]


class Translator(Protocol):
    def __call__(self, req: TranslationRequest) -> TranslationResult: ...


def build_user_message(req: TranslationRequest) -> str:
    parts = []
    if req.previous_source or req.previous_translation:
        parts.append(f"<previous_source>\n{req.previous_source or ''}\n</previous_source>")
        parts.append(f"<previous_translation>\n{req.previous_translation or ''}\n</previous_translation>")
    gl = "\n".join(
        f"- {t['source']} => {t['target']}" + (f"（{t['note']}）" if t.get("note") else "") for t in req.glossary
    )
    parts.append(f"<glossary>\n{gl}\n</glossary>")
    if req.carry_source:
        parts.append(f"<carry_source>\n{req.carry_source}\n</carry_source>")
    parts.append(f"<page_source page=\"{req.page}\">\n{req.page_source}\n</page_source>")
    if req.next_source:
        parts.append(f"<next_source page=\"{req.page + 1}\">\n{req.next_source}\n</next_source>")
        if req.next_translation:
            parts.append(f"<next_translation>\n{req.next_translation}\n</next_translation>")
    return "\n\n".join(parts)


_TERM_SPLIT = re.compile(r"\s*(?:=>|->|→|＝|=|：|:|\s-\s)\s*")


def _as_json(value):
    """Models occasionally send a JSON-encoded string where an object/array is expected."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _normalize_terms(raw) -> list[dict]:
    raw = _as_json(raw)
    if isinstance(raw, dict):  # {"source": "target"} or a single term object
        raw = [raw] if "source" in raw and "target" in raw else [{"source": k, "target": v} for k, v in raw.items()]
    terms: list[dict] = []
    for item in raw if isinstance(raw, list) else []:
        item = _as_json(item)
        if isinstance(item, str):  # e.g. "Pod => 容器組"
            parts = _TERM_SPLIT.split(item, maxsplit=1)
            item = {"source": parts[0], "target": parts[1]} if len(parts) == 2 else None
        if isinstance(item, dict) and item.get("source") and item.get("target"):
            terms.append({k: str(item.get(k) or "") for k in ("source", "target", "note")})
    return terms


def _normalize_figure_texts(raw) -> list[dict]:
    raw = _as_json(raw)
    if isinstance(raw, dict):  # {"p002-v1.svg": [...]} or a single {"image":…, "items":…}
        raw = [raw] if "image" in raw else [{"image": k, "items": v} for k, v in raw.items()]
    out: list[dict] = []
    for entry in raw if isinstance(raw, list) else []:
        entry = _as_json(entry)
        if not isinstance(entry, dict) or not entry.get("image"):
            continue
        items = [{"source": t["source"], "target": t["target"]} for t in _normalize_terms(entry.get("items"))]
        if items:
            out.append({"image": str(entry["image"]).strip(), "items": items})
    return out


_LEAK = re.compile(r"</?[a-z_]+>\s*<parameter name=\"([a-z_]+)\">", re.S)


def _recover_leaked_params(data: dict) -> dict:
    """The model sometimes writes the tool-call markup inside one string value, e.g. carry_translation ends with
    `</carry_translation><parameter name="page_translation">…`; the later parameters then never become keys and the page
    comes back empty. Split such a value at the markup and give the pieces back to their own keys."""
    out = dict(data)
    for key, value in data.items():
        if not isinstance(value, str) or '<parameter name="' not in value:
            continue
        marks = list(_LEAK.finditer(value))
        if not marks:
            continue
        out[key] = value[: marks[0].start()].strip()
        for i, m in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(value)
            piece = re.sub(r"\s*</parameter>\s*$", "", value[m.end():end].strip())
            if not out.get(m.group(1)):  # never override a key the model did send properly
                out[m.group(1)] = piece
    return out


def parse_tool_input(data) -> TranslationResult:
    data = _as_json(data)
    if not isinstance(data, dict):
        raise RuntimeError(f"submit_translation 參數格式不正確：{str(data)[:200]}")
    data = _recover_leaked_params(data)
    carry = data.get("carry_translation")

    def edit(key: str) -> str | None:  # null / missing = untouched; "" = remove
        v = data.get(key)
        return None if v is None else str(v)

    return TranslationResult(
        page_translation=str(data.get("page_translation") or ""),
        carry_translation=str(carry) if carry else None,
        previous_last_paragraph=edit("previous_last_paragraph"),
        next_first_paragraph=edit("next_first_paragraph"),
        new_terms=_normalize_terms(data.get("new_terms")),
        figure_texts=_normalize_figure_texts(data.get("figure_texts")),
    )


def user_content(req: TranslationRequest):
    """The user message: plain text, or [page picture, text] when the picture is attached."""
    text = build_user_message(req)
    if not req.page_image:
        return text
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(req.page_image).decode()}}
    return [image, {"type": "text", "text": f"（上方圖片是第 {req.page} 頁的畫面，僅供參考版面。）\n\n{text}"}]


class ClaudeTranslator:
    def __init__(self, model: str | None = None, client=None, max_tokens: int = 8192):
        self.model = model or os.environ.get("PDFTRAN_MODEL") or DEFAULT_MODEL
        self.max_tokens = max_tokens
        if client is None:
            import anthropic

            client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY
        self.client = client

    def __call__(self, req: TranslationRequest) -> TranslationResult:
        # Some models reject forced tool_choice ("tool"/"any"), so use "auto" and
        # retry if the model answers in plain text instead of calling the tool.
        for _ in range(MAX_ATTEMPTS):
            resp = self.client.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                system=SYSTEM_PROMPT + (IMAGE_RULE if req.page_image else ""),
                tools=[TOOL],
                tool_choice={"type": "auto"},
                messages=[{"role": "user", "content": user_content(req)}],
            )
            for block in resp.content:
                if getattr(block, "type", None) == "tool_use" and block.name == TOOL["name"]:
                    return parse_tool_input(block.input)
        raise RuntimeError(f"模型連續 {MAX_ATTEMPTS} 次未呼叫 submit_translation（stop_reason={resp.stop_reason}）")


class DemoTranslator:
    """No-API stand-in (PDFTRAN_FAKE=1) to try the UI: echoes the source as fake AsciiDoc."""

    def __call__(self, req: TranslationRequest) -> TranslationResult:
        import time

        time.sleep(0.4)

        def conv(text: str) -> str:
            return "\n\n".join(
                ("== " + p[4:] if p.startswith("[H] ") else p) for p in text.split("\n\n")
            )

        figure_texts = []
        for m in re.finditer(r"\[IMG:([\w.\-]+)\]\n\[圖中文字\]\n(.*?)\n\[/圖中文字\]", req.page_source, re.S):
            items = [{"source": line, "target": "【示範】" + line} for line in m.group(2).split("\n")[:3]]
            figure_texts.append({"image": m.group(1), "items": items})
        source = re.sub(r"\n\[圖中文字\]\n.*?\n\[/圖中文字\]", "", req.page_source, flags=re.S)
        paras = source.split("\n\n") if source else []
        carry = None
        if req.carry_source:  # merge the carried tail with the first paragraph, like the real prompt asks
            first = paras.pop(0) if paras and not paras[0].startswith("[IMG:") else ""  # a picture never continues text
            carry = "【示範承接段】" + req.carry_source + " " + first
        return TranslationResult(
            page_translation="【示範譯文】\n\n" + conv("\n\n".join(paras)),
            carry_translation=carry,
            new_terms=[],
            figure_texts=figure_texts,
        )
