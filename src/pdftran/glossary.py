"""Glossary accumulation, locking and impact analysis."""

from __future__ import annotations


def _key(source: str) -> str:
    return source.strip().casefold()


def relevant_terms(glossary: list[dict], *texts: str | None) -> list[dict]:
    """Terms whose source text occurs in any of the given texts."""
    hay = "\n".join(t for t in texts if t).casefold()
    return [t for t in glossary if _key(t["source"]) and _key(t["source"]) in hay]


def merge_terms(glossary: list[dict], new_terms: list[dict], page: int) -> list[dict]:
    """Add terms reported by the model. Existing sources are never overwritten."""
    known = {_key(t["source"]) for t in glossary}
    added = []
    for nt in new_terms or []:
        source = (nt.get("source") or "").strip()
        target = (nt.get("target") or "").strip()
        if not source or not target or _key(source) in known:
            continue
        known.add(_key(source))
        term = {
            "source": source,
            "target": target,
            "note": (nt.get("note") or "").strip(),
            "first_page": page,
            "locked": False,
        }
        glossary.append(term)
        added.append(term)
    return added


def apply_user_edit(old: list[dict], new: list[dict]) -> tuple[list[dict], set[str]]:
    """Normalise a user-edited glossary.

    Returns (final glossary, set of casefolded sources whose translation changed
    or that were added/removed). Edited or added terms become locked.
    """
    old_by_key = {_key(t["source"]): t for t in old}
    final: list[dict] = []
    changed: set[str] = set()
    seen: set[str] = set()
    for t in new:
        source = (t.get("source") or "").strip()
        k = _key(source)
        if not k or k in seen:
            continue
        seen.add(k)
        target = (t.get("target") or "").strip()
        prev = old_by_key.get(k)
        term = {
            "source": source,
            "target": target,
            "note": (t.get("note") or "").strip(),
            "first_page": t.get("first_page") or (prev or {}).get("first_page") or 0,
            "locked": bool(t.get("locked")),
        }
        if prev is None or prev["target"] != target:
            changed.add(k)
            term["locked"] = True
        final.append(term)
    for k in old_by_key:
        if k not in seen:
            changed.add(k)
    return final, changed


def inconsistent_terms(pages: list[dict], terms: list[dict]) -> dict[int, list[str]]:
    """Translated pages whose source contains a new term but whose translation does not use the term's target:
    only those can disagree with the glossary (a page that already says the same thing needs no retranslation).
    Maps each such page to the terms (their source words) that disagree."""
    out: dict[int, list[str]] = {}
    for p in pages:
        if not (p.get("translation") or p.get("carry_translation")):
            continue
        src = "\n".join([p.get("carry_in") or ""] + [q["text"] for q in p["own"]]).casefold()
        tr = ((p.get("translation") or "") + "\n" + (p.get("carry_translation") or "")).casefold()
        hit = [t["source"] for t in terms if _key(t["source"]) and _key(t["target"]) and _key(t["source"]) in src and _key(t["target"]) not in tr]
        if hit:
            out[p["n"]] = hit
    return out


def inconsistent_pages(pages: list[dict], terms: list[dict]) -> list[int]:
    return list(inconsistent_terms(pages, terms))


def affected_terms(pages: list[dict], changed: set[str]) -> dict[int, list[str]]:
    """Maps each page whose source text contains a changed term to those terms (casefolded sources)."""
    out: dict[int, list[str]] = {}
    for p in pages:
        hay = "\n".join([p.get("carry_in") or ""] + [q["text"] for q in p["own"]]).casefold()
        hit = sorted(k for k in changed if k and k in hay)
        if hit:
            out[p["n"]] = hit
    return out


def affected_pages(pages: list[dict], changed: set[str]) -> list[int]:
    """Page numbers whose source text contains any changed term."""
    return list(affected_terms(pages, changed))
