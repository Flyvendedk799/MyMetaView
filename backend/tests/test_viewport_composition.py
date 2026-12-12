"""Composition follows the measured subject while respecting saved direction."""
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from backend.services.preview.budgets import StageBudget
from backend.services.preview.composition.builder import build_spec, _image_box
from backend.services.preview.observability.job_trace import JobTrace
from backend.services.preview.stages import BrandResult, CaptureResult, PipelineState, ReasoningResult
from backend.services.premium_card_renderer import _build_html


def compose(intent, *, layout="auto", confidence=.9, blank=False, image=True, colors=None):
    url = "https://example.org"
    config = SimpleNamespace(brand_settings={"preview_layout": layout}, progress_callback=None)
    state = PipelineState(url=url, config=config, trace=JobTrace(url=url), budget=StageBudget(total_s=120))
    screenshot = Image.new("RGB", (1200, 800), "white")
    if not blank:
        ImageDraw.Draw(screenshot).ellipse((50, 100, 550, 690), fill="red")
    buf = BytesIO()
    screenshot.save(buf, format="PNG")
    capture = CaptureResult(url=url, screenshot_bytes=buf.getvalue(), dom_data={
        "viewport": {"width": 600, "height": 400},
        "viewport_intent": {
            "confidence": confidence, "intent": intent,
            "image": {"x": 0, "y": 50, "width": 300, "height": 300} if image else {},
        },
    })
    return build_spec(state, capture, BrandResult(colors=colors or {}), ReasoningResult(title="Wool blanket"))


@pytest.mark.parametrize("intent, layout", [("profile", "profile"), ("product", "product"), ("landing", "split"), ("article", "split"), ("documentation", "split")])
def test_measured_subject_uses_device_independent_focus(intent, layout):
    spec = compose(intent)
    assert spec.composition["layout"] == layout
    assert spec.composition["visual_focus"] == {"x": 0, "y": .125, "width": .5, "height": .75}
    assert spec.composition["image_first"]
    assert spec.visual_data_uri.startswith("data:image/png;base64,")


def test_customer_direction_and_weak_or_flat_signals():
    assert not compose("product", layout="editorial").visual_data_uri
    assert compose("product", layout="editorial").composition["layout"] == "editorial"
    assert compose("article", image=False).composition["layout"] == "editorial"
    assert compose("article", blank=True).composition["layout"] == "editorial"
    assert not compose("product", confidence=.2).visual_data_uri
    assert not compose("product", blank=True).visual_data_uri


def test_overlaid_text_and_offscreen_slivers_are_not_clean_subjects():
    viewport = {"width": 800, "height": 600, "elements": [
        {"x": 150, "y": 100, "width": 400, "height": 40, "text": "Book a table", "role": "h1"}
    ]}
    assert not _image_box(viewport, {"x": 0, "y": 0, "width": 800, "height": 600})
    assert not _image_box(viewport, {"x": 640, "y": 0, "width": 400, "height": 400})


def test_sharp_subject_stays_separate_from_brand_and_booking_action():
    doc = _build_html(
        title="Friday supper", subtitle="Seasonal menu", url_label="example.org",
        brand_name="Diner", panel="#000000", accent="#FFAAAA", ink="#FFFFFF",
        logo_data_uri="logo", visual_data_uri="photo", layout="split", mood="calm",
        image_first=True, measured_subject=True, page_intent="booking", cta_text="Book a table",
    )
    assert doc.index('class="visual-solo"') < doc.index('class="text"')
    assert 'class="logo" src="logo"' in doc
    assert 'class="chip">Book a table' in doc


@pytest.mark.parametrize("panel", ["#CE346B", "#777777", "#389BB0", "#F8EF00", "#001112"])
def test_secondary_copy_meets_contrast_on_brand_panels(panel):
    from backend.services.premium_card_renderer import _contrast, _legible_tint, _text_on

    ink = _text_on(panel)
    assert _contrast(ink, panel) >= 4.5
    assert _contrast(_legible_tint("#899ABC", panel, ink), panel) >= 4.5

def test_subject_colour_never_overrides_configured_brand():
    brand = {"primary_color": "#102030", "accent_color": "#FFCC00"}
    assert compose("product", colors=brand).colors == brand
    assert compose("product").colors["accent_color"] == "#FF0000"
