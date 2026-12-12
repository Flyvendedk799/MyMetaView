"""Estimate the first screen's message from measured browser geometry.

Weights are ranking heuristics. Confidence expresses prominence and separation
from competitors, not a calibrated probability. Never author or translate copy.
"""
import math
import re
from statistics import median
from typing import Optional

from .validators import is_low_information_hook


_NOISE = re.compile(
    r"cookie (?:preferences|policy|settings|consent)|we use cookies|accept all|reject all|"
    r"skip to (?:main|content)|privacy choices|enable javascript|verify you are human|"
    r"^(?:menu|close|home|login|log in|sign in|dismiss|next|previous|search|open menu)$", re.I
)
# Match a whole, single displayed price. Ranges, subscriptions, strike-through
# offers and "from" qualifiers cannot be safely shortened to one amount.
_PRICE = re.compile(r"(?:[$€£¥]\s*\d[\d., ]*|\d[\d., ]*\s*(?:[$€£¥]|kr\.?|EUR|DKK|NOK|SEK|GBP|USD))", re.I)
_ACTION = {
    "product": r"add to (?:cart|bag|basket)|buy now|pre.?order|læg i (?:indkøbs)?kurv|legg i handlekurv|køb nu|kjøp nå",
    "event": r"tickets?|rsvp|register for (?:the )?event|billetter|tilmeld dig",
    "booking": r"book(?: now| a| your| an| online|$)|reserve|schedule|check availability|bestil tid|book tid|reserver|bestil bord",
    "signup": r"sign up|get started|start (?:for free|.*trial)|create account|try free",
    "contact": r"contact|enquire|get (?:a quote|in touch)|kontakt",
    "article": r"read (?:the )?(?:full )?(?:article|story|report)|læs artiklen|les artikkelen",
    "documentation": r"view docs|read the docs|api reference",
}
_TOPIC = {
    "pricing": r"pricing|plans and prices|choose (?:a|your) plan|priser|abonnementer",
    "documentation": r"documentation|api reference|quickstart|installation guide",
    "event": r"conference|webinar|summit|festival|konference|konferanse",
    "profile": r"about me|my portfolio",
    "article": r"by .+ ·|\d+ min read",
}


def _intent(text, patterns):
    return next((name for name, pattern in patterns.items()
                 if re.search(rf"\b(?:{pattern})\b", text, re.I)), None)


def _number(value):
    try:
        value = float(value)
        return value if math.isfinite(value) else 0
    except (ValueError, TypeError, OverflowError):
        return 0


def _rgb(color):
    match = re.fullmatch(r"rgb\((\d{1,3}), *(\d{1,3}), *(\d{1,3})\)", str(color))
    if match:
        channels = tuple(map(int, match.groups()))
        if max(channels) <= 255:
            return channels


def _palette(hero, action):
    """Recover colour from the winning elements when brand sampling failed."""
    palette = {}
    for value in (hero.get("backgroundColor"), hero.get("color"),
                  action.get("backgroundColor"), action.get("color")):
        rgb = _rgb(value)
        if not rgb or max(rgb) - min(rgb) < 24:
            continue
        colour = "#%02X%02X%02X" % rgb
        if colour not in palette.values():
            palette["accent_color" if palette else "primary_color"] = colour
        if len(palette) == 2:
            break
    return palette


def _luminance(color):
    # Only use known opaque computed colours. Transparent backgrounds can
    # cover a photograph, so an assumed white background would bias ranking.
    channels = _rgb(color)
    if channels:
        rgb = [c / 255 for c in channels]
        linear = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in rgb]
        return sum(a * b for a, b in zip(linear, (.2126, .7152, .0722)))


def _visible(viewport, width, height):
    for el in viewport["elements"][:500]:
        if not isinstance(el, dict) or el.get("region") in ("nav", "footer", "aside"):
            continue
        x, y, w, h = (_number(el.get(k)) for k in ("x", "y", "width", "height"))
        if w <= 0 or h <= 0:
            continue
        fraction = min(_number(el.get("visibleFraction", 1)),
                       (min(x + w, width) - max(x, 0)) / w,
                       (min(y + h, height) - max(y, 0)) / h)
        role = str(el.get("role"))
        if fraction < (.2 if role == "img" else .55):
            continue
        text = " ".join(str(el.get("text") or "").split())
        if role != "img" and (not text or _NOISE.search(text)):
            continue
        fg, bg = (_luminance(el.get(k)) for k in ("color", "backgroundColor"))
        contrast = None
        if fg is not None and bg is not None and role != "img":
            contrast = (max(fg, bg) + .05) / (min(fg, bg) + .05)
            if contrast < 1.5:
                continue
        yield dict(raw=el, text=text, role=role, x=x, y=y, w=w, h=h,
                   size=_number(el.get("fontSize")), weight=_number(el.get("fontWeight")),
                   visibility=fraction, contrast=contrast)


def _score(el, body, height):
    text, role = el["text"], el["role"]
    if role not in ("h1", "h2", "h3", "heading", "p", "span", "div", "strong"):
        return {}
    if _PRICE.fullmatch(text) or el["raw"].get("removed"):
        return {}
    if not 3 <= len(text) <= 160 or not any(c.isalpha() for c in text):
        return {}
    # Short model names (e.g. X100) can be the whole product heading.
    model = any(c.isdigit() for c in text) and role in ("h1", "h2")
    if not model and is_low_information_hook(text) and (len(text) >= 6 or text.isascii()):
        return {}
    heading = role in ("h1", "h2", "h3", "heading")
    if not heading and el["size"] < body * 1.45:
        return {}
    return {
        "scale": .34 * min(1, max(0, math.log2(max(1, el["size"] / body)) / 1.7)),
        "semantics": .22 if role == "h1" else .15 if heading else .05,
        "weight": .10 * min(1, max(0, (el["weight"] - 350) / 350)),
        "position": .12 * max(0, 1 - abs(el["y"] / height - .24)),
        "contrast": .08 * min(1, (el["contrast"] or 4.5) / 7),
        "specificity": .14 * min(1, len(set(text.casefold())) / 13),
    }


def image_box(viewport: dict, image: dict) -> Optional[dict]:
    """Clip CSS coordinates before converting to scale-independent fractions."""
    try:
        w, h = float(viewport["width"]), float(viewport["height"])
        x, y, iw, ih = (float(image[k]) for k in ("x", "y", "width", "height"))
    except (TypeError, KeyError, ValueError, OverflowError):
        return None
    if not all(map(math.isfinite, (w, h, x, y, iw, ih))) or min(w, h, iw, ih) <= 0:
        return None
    left, top = max(x, 0), max(y, 0)
    width, height = min(w, x + iw) - left, min(h, y + ih) - top
    # Avoid slivers, banners and partially scrolled subjects.
    if min(width, height) < 100 or width * height < 0.55 * iw * ih:
        return None
    if not 0.35 <= width / height <= 3.5:
        return None
    # A full-bleed background often has the headline and controls painted
    # over it. Never repeat those pixels alongside the same headline.
    for el in viewport.get("elements") or []:
        if not isinstance(el, dict) or not el.get("text") or el.get("role") in ("img", "image"):
            continue
        try:
            ex, ey, ew, eh = (float(el[k]) for k in ("x", "y", "width", "height"))
        except (TypeError, KeyError, ValueError, OverflowError):
            continue
        if left <= ex + ew / 2 <= left + width and top <= ey + eh / 2 <= top + height:
            return None
    return {"x": left / w, "y": top / h, "width": width / w, "height": height / h}


def infer_viewport(viewport: dict) -> dict:
    if not isinstance(viewport, dict) or not isinstance(viewport.get("elements"), list):
        return {}
    width, height = (_number(viewport.get(k)) for k in ("width", "height"))
    if min(width, height) <= 0:
        return {}
    elements = list(_visible(viewport, width, height))
    body = median([e["size"] for e in elements if e["role"] == "p" and 12 <= e["size"] <= 22] or [16])
    ranked = []
    for el in elements:
        parts = _score(el, body, height)
        if parts:
            ranked.append((sum(parts.values()) * el["visibility"], el, parts))
    if not ranked:
        return {}
    ranked.sort(key=lambda item: -item[0])
    score, hero, parts = ranked[0]
    title = hero["text"]
    second = next((s for s, e, _ in ranked if e["text"].casefold() != title.casefold()), 0)
    margin = score - second
    confidence = score * (.55 + .45 * min(1, margin / .18))
    best = {}

    def consider(key, value, rank):
        if rank > best.get(key, (0,))[0]:
            best[key] = (rank, value)

    for el in elements:
        role, text = el["role"], el["text"]
        if el is hero or el["raw"].get("removed") or text.casefold() == title.casefold():
            continue
        # Distance between rectangles, normalized for mobile and desktop.
        dx = max(0, hero["x"] - el["x"] - el["w"], el["x"] - hero["x"] - hero["w"]) / width
        dy = (el["y"] - hero["y"] - hero["h"]) / height
        gap = max(0, dy, (hero["y"] - el["y"] - el["h"]) / height)
        group = hero["raw"].get("group")
        if group and el["raw"].get("group") not in (None, 0, group):
            continue
        if role == "img":
            area = min(width, el["w"]) * min(height, el["h"]) / (width * height)
            if area >= .035 and image_box(viewport, el["raw"]) and not re.search(
                    r"\b(?:logo|icon|avatar)\b", str(el["raw"].get("alt")), re.I):
                consider("image", el["raw"], math.sqrt(area) * el["visibility"] - gap - dx)
        elif el["y"] >= hero["y"] and dx <= .08:
            if role in ("button", "a", "link") and len(text) <= 60 and gap <= .42:
                # A primary control usually has a larger hit area and heavier
                # label than the adjacent secondary link.
                area = min(1, el["w"] * el["h"] / (body * body * 32))
                emphasis = min(1, max(0, (el["weight"] - 400) / 300))
                rank = (.2 + .25 * bool(_intent(text, _ACTION)) + .15 * (role == "button")
                        + .25 * area + .15 * emphasis - gap - dx)
                consider("cta", el, rank)
            elif gap <= .22 and _PRICE.fullmatch(text):
                consider("price", text, 1 - gap - dx)
            elif role in ("p", "span", "div", "h2", "h3") and 15 <= len(text) <= 400 and gap <= .22:
                if text.casefold() not in title.casefold() and title.casefold() not in text.casefold():
                    consider("description", text, .3 + .2 * (role == "p") + .15 * min(len(text)/60, 1) - 2*gap - dx)

    action = best.get("cta", (0, {}))[1]
    cta = action.get("text", "")
    intent = (_intent(title, _TOPIC) or _intent(cta, _ACTION)
              or ("article" if hero["raw"].get("region") == "article" else "landing"))
    prices = {e["text"] for e in elements if _PRICE.fullmatch(e["text"])}
    price = best.get("price", (0, ""))[1] if len(prices) == 1 else ""
    return {
        "palette": _palette(hero["raw"], action.get("raw", {})),
        "price": price, "has_prices": bool(prices),
        "headline": title, "description": best.get("description", (0, ""))[1],
        "cta": cta, "intent": intent, "confidence": round(confidence, 3),
        "image": best.get("image", (0, {}))[1],
        "evidence": {"role": hero["role"], "score": round(score, 3),
                     "margin": round(margin, 3), "candidates": len(ranked),
                     "visibility": round(hero["visibility"], 3),
                     "contributions": {k: round(v, 3) for k, v in parts.items()}},
    }
