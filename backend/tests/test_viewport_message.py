"""Cross-check what the model sees and what survives on the final card."""
import json

import pytest

from backend.services.preview.extraction.page_facts import extract_page_facts, grounded_copy
from backend.services.preview.reasoning.message import align_facts, reconcile
from backend.services.preview.stages import ReasoningResult


def facts_for(name="Falcon 24", confidence=.91):
    product = {"@type": "Product", "name": name, "offers": {"price": "175", "priceCurrency": "EUR"}}
    facts = extract_page_facts(
        f'<title>Shop</title><script type="application/ld+json">{json.dumps(product)}</script>',
        "https://shop.test/bikes",
    )
    return align_facts(facts, {
        "headline": "Falcon 24", "description": "A steel frame for mountain trails.",
        "cta": "Add to bag", "confidence": confidence, "intent": "landing",
        "image": {"src": "unneeded"}, "evidence": {},
    })


@pytest.mark.parametrize("source", ["template", "html", "ai", "cache"])
def test_specific_product_beats_generic_copy(source):
    facts = facts_for()
    result = reconcile(ReasoningResult(source=source, title="Welcome"), facts)
    assert result.title == "Falcon 24"
    assert result.subtitle == "175 EUR · A steel frame for mountain trails."
    assert result.cta_text == "Add to bag"
    assert result.blueprint["template_type"] == "product"
    assert "image" not in facts["viewport"]


def test_a_different_model_number_does_not_supply_the_offer():
    facts = facts_for("Falcon 25")
    assert not facts["fields"]
    result = reconcile(ReasoningResult(source="template", title="Shop"), facts)
    assert result.title == "Falcon 24"
    assert result.subtitle == "A steel frame for mountain trails."
    assert "175" not in json.dumps(facts)


def test_keep_authored_copy_and_ground_dynamic_numbers():
    facts = facts_for("Falcon 25")
    result = ReasoningResult(title="Take the Falcon 24 off road", subtitle="Save 80%")
    reconcile(grounded_copy(result, facts), facts)
    assert result.title == "Take the Falcon 24 off road"
    assert result.subtitle == "A steel frame for mountain trails."


def test_ambiguous_measurements_do_not_override_metadata():
    facts = facts_for(confidence=.4)
    facts["fields"] = {}
    result = ReasoningResult(title="Compare all bikes", source="template")
    assert reconcile(result, facts).title == "Compare all bikes"
    assert not result.cta_text


def test_reasoning_cache_tracks_visible_copy_even_with_identical_html_and_pixels(monkeypatch):
    from types import SimpleNamespace
    from backend.services.preview.budgets import StageBudget
    from backend.services.preview.observability.job_trace import JobTrace
    from backend.services.preview.reasoning import stage
    from backend.services.preview.stages import CaptureResult, PipelineState

    url = "https://shop.test/season"
    cache, calls = {}, []

    def author(state, capture, brief):
        calls.append(state.shared["page_facts"]["viewport"]["headline"])
        return ReasoningResult(title="Welcome", source="ai")

    monkeypatch.setattr(stage, "ReasoningCache", SimpleNamespace(get=cache.get, set=cache.__setitem__))
    monkeypatch.setattr(stage, "_call_art_director", author)
    monkeypatch.setattr(stage, "run_with_deadline", lambda fn, **kw: fn())
    monkeypatch.setattr(stage, "screenshot_phash", lambda _: "same")
    for title in ("Winter climbing classes", "Winter climbing classes", "Summer paddling classes"):
        state = PipelineState(url=url, config=SimpleNamespace(), trace=JobTrace(url=url),
                              budget=StageBudget(total_s=60))
        capture = CaptureResult(url=url, html="<title>Shop</title>", screenshot_bytes=b"x" * 2048,
                                dom_data={"viewport": {"width": 900, "height": 600, "elements": [
                                    {"role": "h1", "text": title, "fontSize": 56, "fontWeight": 700,
                                     "x": 40, "y": 120, "width": 650, "height": 70}
                                ]}})
        assert stage.run_reasoning(state, capture).title == title
    assert calls == ["Winter climbing classes", "Summer paddling classes"]


def test_rendered_edition_and_local_price_survive_shorter_catalog_name():
    facts = facts_for()
    facts.pop("viewport")
    facts = align_facts(facts, {
        "headline": "Falcon 24 – Arctic edition", "description": "Lightweight steel frame.",
        "confidence": .89, "price": "899 kr.", "has_prices": True,
        "cta": "", "intent": "landing",
    })
    result = reconcile(ReasoningResult(source="template", title="Shop"), facts)
    assert result.title == "Falcon 24 – Arctic edition"
    assert result.subtitle == "899 kr. · Lightweight steel frame."
    assert "175" not in json.dumps(facts)


def test_replace_duplicate_deck_with_supporting_detail():
    result = reconcile(ReasoningResult(title="Falcon 24", subtitle="FALCON 24!"), facts_for())
    assert result.subtitle == "175 EUR · A steel frame for mountain trails."
