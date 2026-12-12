"""Offline regression for pages sharing the same brand, metadata and shell."""
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from PIL import Image

pytest.importorskip("playwright")
from playwright.sync_api import sync_playwright

from backend.services.playwright_screenshot import _extract_scientific_dom, chromium_launch_kwargs
from backend.services import premium_card_renderer as renderer
from backend.services.preview.budgets import StageBudget
from backend.services.preview.composition.builder import build_spec
from backend.services.preview.observability.job_trace import JobTrace
from backend.services.preview.reasoning.stage import run_reasoning
from backend.services.preview.stages import BrandResult, CaptureResult, PipelineState


SHELL = """
<title>North Coast</title>
<meta property="og:title" content="Welcome to North Coast">
<meta property="og:description" content="Discover everything we have to offer.">
<style>
body { margin: 0; font: 18px sans-serif; color: #143747 }
nav { height: 72px; background: #d3ebef }
nav h1 { margin: 0; font-size: 58px }
main { margin: 100px 55px; width: 510px }
h2 { font: bold 52px/1.1 sans-serif; margin: 0 }
button { font: bold 18px sans-serif; background: #163747; color: white; padding: 14px }
img { position: absolute; top: 100px; right: 40px; width: 540px; height: 510px }
</style>
<nav><h1>North Coast</h1></nav>
<h1 hidden>Summer clearance</h1>
<div role="dialog" style="position:fixed;bottom:0"><button>Accept all</button></div>
"""

PRINT = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 540 510">
<rect width="540" height="510" fill="#faeac9"/>
<circle cx="337" cy="183" r="115" fill="#ef5624"/>
<path fill="#156378" d="M0 308L141 150L303 311L445 211L540 312V510H0Z"/>
<path fill="#103042" d="M0 360L240 221L418 355L540 297V510H0Z"/>
<path fill="#54b5bc" d="M0 420Q180 367 540 420V510H0Z"/>
</svg>"""


def test_same_metadata_distinct_rendered_messages(tmp_path, monkeypatch):
    cases = [
        ("product", "Midnight sun print", "A signed linocut on cotton paper.", "Add to cart", "product"),
        ("article", "How the fjords formed", "A field guide to the traces left by glaciers.", "Read the story", "editorial"),
        ("booking", "Paddle the inner coast", "Small group kayak tours from the harbour.", "Book now", "typographic"),
    ]
    outputs = set()
    with sync_playwright() as driver:
        kwargs = chromium_launch_kwargs()
        if not kwargs.get("executable_path") and not Path(driver.chromium.executable_path).exists():
            pytest.skip("Install Playwright Chromium to exercise viewport rendering")
        # Reuse one offline browser across the three renders. Keep Chromium's
        # default process model so closing a render context leaves the source alive.
        kwargs.pop("args", None)
        browser = driver.chromium.launch(**kwargs)
        monkeypatch.setattr(renderer, "_rasterize", lambda doc, size: renderer._shoot(browser, doc, size))
        page = browser.new_page(viewport={"width": 1200, "height": 720}, offline=True)
        for intent, title, support, action, layout in cases:
            media = f'<img src="data:image/svg+xml,{quote(PRINT)}" alt="Sun over mountains">' if intent == "product" else ""
            page.set_content(SHELL + f"<main><h2>{title}</h2><p>{support}</p><button>{action}</button>{media}</main>")
            url = f"https://north.test/{len(outputs)}"
            capture = CaptureResult(url=url, html=page.content(), screenshot_bytes=page.screenshot(),
                                    dom_data=_extract_scientific_dom(page))
            state = PipelineState(url=url, config=SimpleNamespace(enable_ai_reasoning=False),
                                  trace=JobTrace(url=url), budget=StageBudget(total_s=60))
            story = run_reasoning(state, capture)
            assert (story.title, story.subtitle, story.cta_text) == (title, support, action)
            assert story.blueprint["template_type"] == intent
            spec = build_spec(state, capture, BrandResult(brand_name="North Coast"), story)
            if intent == "product":
                # The only CSS action colour is nearly identical to the panel.
                # Borrow orange from the print instead of drawing a grey button.
                accent = spec.colors["accent_color"]
                assert int(accent[1:3], 16) > 210 and int(accent[5:], 16) < 65
            png, rendered = renderer.render_premium_card_detailed(**spec.render_kwargs())
            (tmp_path / f"{intent}.png").write_bytes(png)
            assert rendered == layout
            with Image.open(BytesIO(png)) as card:
                assert card.format == "PNG" and card.size == (1200, 630)
                # The product print's orange sun must survive crop and compositing.
                if intent == "product":
                    thumbnail = card.convert("RGB").resize((120, 63))
                    colors = thumbnail.getcolors(maxcolors=120 * 63)
                    assert sum(count for count, (r, g, b) in colors
                               if r > 210 and 55 < g < 120 and b < 65) > 60
            outputs.add(png)
        browser.close()
    assert len(outputs) == len(cases)
