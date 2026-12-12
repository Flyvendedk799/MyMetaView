from backend.services.preview.extraction.viewport import infer_viewport


def node(role, text, y=140, size=48, **extra):
    return {"role": role, "text": text, "x": 40, "y": y, "width": 480,
            "height": 64, "fontWeight": 700, "fontSize": size, **extra}


def analyze(*elements):
    return infer_viewport({"width": 1200, "height": 800, "elements": list(elements)})


def test_geometry_over_dom_order_and_tag_with_grouped_support():
    image = node("img", "", x=610, height=350, alt="Green touring bike")
    result = analyze(
        node("h1", "Pedal company", 10, 16), node("h2", "Cookie preferences", size=80),
        node("h2", "Camping gear", y=780, size=80),
        node("h2", "Trail bike model 24", group=2),
        node("p", "Offers for another section", 205, 18, group=3),
        node("p", "A steel frame for rough terrain.", 220, 18, group=2),
        node("button", "Sign up", 60, 16), node("button", "Add to cart", 320, 16),
        node("img", "", x=560, height=400, alt="Company logo"), image,
    )
    assert result["headline"] == "Trail bike model 24"
    assert result["description"] == "A steel frame for rough terrain."
    assert result["cta"] == "Add to cart"
    assert result["image"] == image
    assert result["intent"] == "product"
    assert result["confidence"] > .65
    assert result["evidence"]["candidates"] == 2


def test_equal_competing_tiles_reduce_confidence():
    first = node("h2", "Explore the Amalfi coast")
    second = node("h2", "Explore the Baltic coast", x=600)
    assert analyze(first, second)["confidence"] < .65 < analyze(first)["confidence"]


def test_no_usable_signal():
    assert not infer_viewport(None)
    assert not analyze(None, {}, node("h1", "Home"), node("h1", "Behind the modal", visibleFraction=.1),
                       node("h1", "A hidden heading", color="rgb(0, 0, 0)", backgroundColor="rgb(2, 2, 2)"),
                       node("button", "Buy now"))


def test_localized_mobile_message_preserved():
    result = infer_viewport({"width": 375, "height": 760, "elements": [
        node("h1", "Vælg mellem vores priser", width=290, size=36),
        node("button", "Kontakt", y=260, width=180, size=16),
    ]})
    assert result["intent"] == "pricing"
    assert result["headline"] == "Vælg mellem vores priser"
    assert result["cta"] == "Kontakt"


def test_primary_control_and_unambiguous_displayed_price():
    product = [node("h1", "Handwoven cotton rug"),
               node("a", "Contact", y=260, width=65, height=20, fontWeight=400),
               node("button", "Add to basket", y=260, width=220, height=52)]
    price = node("p", "899 kr.", y=205, size=22)
    result = analyze(*product, price)
    assert result["cta"] == "Add to basket"
    assert result["price"] == "899 kr."
    assert not analyze(*product, price, node("p", "699 kr.", y=230))["price"]
    assert not analyze(*product, dict(price, removed=True))["price"]


def test_palette_comes_from_subject_and_winning_action():
    result = analyze(node("h1", "Trail bike model 24", color="rgb(20, 55, 71)"),
                     node("button", "Add to basket", y=260, backgroundColor="rgb(217, 96, 42)"))
    assert result["palette"] == {"primary_color": "#143747", "accent_color": "#D9602A"}


def test_text_covered_backdrop_does_not_displace_clean_product_photo():
    photo = node("img", "", x=640, height=440, alt="Camera")
    result = analyze(node("img", "", x=0, y=0, width=1200, height=700),
                     node("h1", "X100"), photo, node("button", "Legg i handlekurv", y=260))
    assert result["intent"] == "product"
    assert result["headline"] == "X100"
    assert result["image"] == photo


def test_local_action_meaning_and_removed_copy():
    result = analyze(node("h1", "Kajaktur i havnen"),
                     node("p", "Tilbuddet er udløbet", y=208, size=17, removed=True),
                     node("button", "Bestil tid", y=260))
    assert result["intent"] == "booking"
    assert not result["description"]
    assert analyze(node("h1", "The winter collection"),
                   node("a", "Download our book guide", y=260))["intent"] == "landing"
