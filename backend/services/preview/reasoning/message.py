"""Reconcile visual hierarchy, page facts and authored copy before layout."""
from __future__ import annotations

import re
from typing import Any

from backend.services.preview.stages import ReasoningResult

STRONG = 0.65


def _words(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", text.casefold()))


def _clip(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    fragment = text[:limit - 1]
    return (fragment.rpartition(" ")[0] or fragment).rstrip(".,") + "…"


def _entity_detail(facts: dict) -> str:
    """Only combine attributes from one unambiguous structured entity."""
    fields = facts["fields"]

    def field(key: str) -> str:
        value = fields.get(key, {}).get("value")
        if isinstance(value, dict):
            value = value.get("name")
        return value.strip() if isinstance(value, str) else ""

    kind = facts["page_type"]
    keys = {"article": ("author",), "profile": ("jobTitle", "worksFor"),
            "event": ("startDate", "location")}
    if kind == "product":
        offer = fields.get("offers", {}).get("value")
        if isinstance(offer, dict):
            price, currency = str(offer.get("price")), str(offer.get("priceCurrency"))
            if re.fullmatch(r"\d+(?:[.,]\d+)?", price) and re.fullmatch(r"[A-Z]{3}", currency):
                return f"{price} {currency}"
    return " · ".join(filter(None, (field(key) for key in keys.get(kind, ()))))


def align_facts(facts: dict, signal: dict) -> dict:
    """Resolve conflicting subjects before either the prompt or the claim check."""
    if not signal:
        return facts
    if signal["confidence"] >= STRONG:
        # A recommendation widget can supply the only JSON-LD on a landing page.
        # Require the visible subject to corroborate it, including model numbers.
        headline = signal["headline"]
        name = _words(facts["title"])
        shared = name & _words(headline)
        missing_number = any(any(c.isdigit() for c in w) for w in name - shared)
        if facts["fields"] and shared and len(shared) >= len(name) * .7 and not missing_number:
            signal["intent"] = facts["page_type"]
            if signal.get("has_prices"):
                # The rendered offer may vary by market or selected variant.
                # A stale structured price must not displace or disambiguate it.
                facts = {**facts, "fields": {k: v for k, v in facts["fields"].items() if k != "offers"}}
        else:
            facts = {**facts, "title": headline, "fields": {}, "page_type": signal["intent"],
                     "description": signal["description"]}
    # Keep raw DOM nodes and image URLs out of the model context.
    summary = {k: signal[k] for k in ("headline", "description", "cta", "intent", "confidence")}
    if signal.get("price") and signal["intent"] == "product":
        summary["price"] = signal["price"]
    return {"viewport": summary, **facts}


def reconcile(result: ReasoningResult, facts: dict[str, Any]) -> ReasoningResult:
    signal = facts.get("viewport", {})
    measured = signal.get("confidence", 0) >= STRONG and bool(signal.get("headline"))
    if not (measured or facts["fields"]):
        return result

    headline = signal["headline"] if measured else facts["title"]
    entity = facts["title"] if facts["fields"] else ""
    if not (headline or entity):
        return result
    # Structured names often omit a visible edition, colour or model suffix.
    subject = headline if measured else entity
    detail = (signal.get("price") if measured else "") or (_entity_detail(facts) if entity else "")
    support = (signal.get("description") if measured else "") or (
        facts["description"] if entity else ""
    )
    fallback = result.source in ("html", "template")
    # Keep authored paraphrases. Repair generic headings and cards which
    # never mention a single distinctive word from the visible subject.
    anchors = {w for w in _words(subject) if len(w) >= 4 or w.isdigit()}
    copy = " ".join((result.title, result.subtitle or ""))
    generic = result.title.strip().casefold() in {"home", "welcome", "learn more", "get started"}
    repair = generic or (measured and len(anchors) >= 2 and not anchors.intersection(_words(copy)))
    if fallback or repair:
        result.title = _clip(subject, 120)
        # A page-wide review or alternate angle may belong to a different item.
        result.proof = None
        result.credibility_items = []
        if repair:
            result.variants = []
            result.description = ""
        result.subtitle = None
    if support and (fallback or repair or not result.description):
        result.description = _clip(support, 400)
    if result.subtitle and _words(result.subtitle) == _words(result.title):
        result.subtitle = None
    if not result.subtitle:
        parts = [detail] if detail else []
        if support and _words(support) != _words(subject):
            if detail and _words(detail) <= _words(support):
                parts.clear()
            parts.append(support)
        result.subtitle = _clip(" · ".join(parts), 200) or None
    if not result.description:
        result.description = result.subtitle or ""
    if measured:
        result.cta_text = signal.get("cta") or None
        kind = facts["page_type"] if entity else signal["intent"]
        result.blueprint["template_type"] = kind
        result.blueprint["layout_reasoning"] = (
            f'Visible {kind} headline “{_clip(headline, 100)}”'
            + (f' with the action “{_clip(result.cta_text, 60)}”' if result.cta_text else "")
            + ". " + (result.blueprint.get("layout_reasoning") or "")
        ).strip()
    return result
