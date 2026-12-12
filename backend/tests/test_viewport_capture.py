"""Offline Chromium checks for the geometry supplied to preview reasoning."""
from pathlib import Path

import pytest

pytest.importorskip("playwright")
from playwright.sync_api import sync_playwright

from backend.services.playwright_screenshot import _extract_scientific_dom, chromium_launch_kwargs


@pytest.fixture(scope="module")
def page():
    with sync_playwright() as driver:
        kwargs = chromium_launch_kwargs()
        if not kwargs.get("executable_path") and not Path(driver.chromium.executable_path).exists():
            pytest.skip("Install Playwright Chromium to exercise viewport extraction")
        browser = driver.chromium.launch(**kwargs)
        try:
            page = browser.new_page(viewport={"width": 900, "height": 500}, device_scale_factor=2)
            page.route("**/*", lambda route: route.abort())
            yield page
        finally:
            browser.close()


def test_measures_rendered_hierarchy_without_overlay_or_offscreen_noise(page):
    page.set_content("""
        <style>
            body {margin:0}
            h1 {margin:0;font:700 40px/50px sans-serif}
            button {background:#123456;color:white}
        </style>
        <main>
            <h1>Explore <span>the Arctic</span></h1>
            <p>Small group expeditions</p>
            <button><span>Check dates</span></button>
            <div style="opacity:0"><h1>Transparent</h1></div>
            <h2 style="visibility:hidden">Hidden</h2>
            <div role="dialog"><button>Accept all</button></div>
            <h2 style="position:absolute;left:950px">Next slide</h2>
            <h2 style="position:absolute;top:800px">Below fold</h2>
            <h2 style="position:absolute;top:320px">Covered</h2>
            <div style="position:absolute;top:310px;background:white;width:100%;height:100px"></div>
            <canvas style="position:absolute;top:450px;left:200px;width:200px;height:100px"></canvas>
        </main>""")
    dom = _extract_scientific_dom(page)
    view = dom["viewport"]
    assert (view["width"], view["height"]) == (900, 500)
    headline, paragraph, button, media = view["elements"]
    assert headline["role"] == "h1" and headline["text"] == "Explore the Arctic"
    assert (headline["fontSize"], headline["fontWeight"], headline["height"]) == (40, 700, 50)
    assert paragraph["group"] == headline["group"] == button["group"] != 0
    assert button["backgroundColor"] == "rgb(18, 52, 86)"
    assert button["text"] == "Check dates"
    assert media["role"] == "img" and media["visibleFraction"] == pytest.approx(0.5)
    assert dom["hierarchy"]["primary_headline"]["text"] == headline["text"]


def test_bounds_evidence_and_recognizes_nonsemantic_hero(page):
    page.set_content("""
        <nav><a href="/">Home</a></nav>
        <section style="background-image:url('https://example.invalid/hero.png')">
            <div style="font-size:38px">Quiet mornings</div>
            <div role="heading" aria-level="1">In the mountains</div>
        </section>""" + "<span>Detail </span>" * 300)
    elements = _extract_scientific_dom(page)["viewport"]["elements"]
    assert len(elements) == 96
    assert elements[0]["region"] == "nav"
    assert elements[1]["src"] == "https://example.invalid/hero.png"
    assert elements[2]["fontSize"] == 38
    assert elements[3]["role"] == "h1"


def test_component_headline_keeps_all_words_together(page):
    from backend.services.preview.extraction.viewport import infer_viewport

    page.set_content("""
        <main>
          <div style="font:700 56px sans-serif"><span>Discover</span> <em>the</em> <span>fjords</span></div>
          <p>Five days in a sea kayak.</p>
          <button>Book now</button>
        </main>""")
    viewport = _extract_scientific_dom(page)["viewport"]
    result = infer_viewport(viewport)
    assert result["headline"] == "Discover the fjords"
    assert result["confidence"] >= .65
    assert result["evidence"]["candidates"] == 1
    assert result["cta"] == "Book now"


def test_long_copy_fits_every_card_shape_after_fonts_load(page):
    from backend.services import premium_card_renderer as renderer

    # A local data URI exercises panel and avatar layouts without HTTP.
    image = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='450' height='400'%3E%3C/svg%3E"
    for size in renderer.CARD_SIZES.values():
        page.set_viewport_size({"width": size.width, "height": size.height})
        for layout in ("product", "split", "profile", "editorial", "typographic"):
            page.set_content(renderer._build_html(
                title="Hand-sewn wool blankets for your next adventure in the great outdoors",
                subtitle="Warm enough for cold evenings and light enough to bring along for every trip into the mountains.",
                url_label="north.test", brand_name="North Coast", panel="#143747",
                accent="#FFAAAA", ink="#FFFFFF", logo_data_uri=None, visual_data_uri=image,
                layout=layout, mood="calm", size=size, image_first=True, measured_subject=True,
                page_intent="booking", cta_text="Book a tour",
            ))
            page.evaluate("document.fonts.ready")
            page.evaluate(renderer._FIT_CARD)
            assert page.evaluate("""() => {
                const text = document.querySelector('.text');
                return !!text.querySelector('.subtitle,.deck') &&
                       text.scrollHeight <= text.clientHeight && text.scrollWidth <= text.clientWidth;
            }"""), (size.key, layout)
