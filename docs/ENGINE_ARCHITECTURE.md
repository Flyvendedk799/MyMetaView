# Preview Engine — architecture

What `ENGINE_ROADMAP.md` proposed, as it now stands. The roadmap is kept beside
this as the record of *why*; this describes the engine you will actually read.

---

## The shape

```
backend/services/
  preview_engine.py          the public surface: config in, result out (407 lines)
  premium_card_renderer.py   the one rasterizer — HTML/CSS through Chromium
  preview_reasoning.py       the single-pass art director

  preview/
    pipeline.py              the coordinator: the order the stages run in
    stages.py                the typed contract between them
    budgets.py               per-stage deadlines
    retry.py                 what gets retried, and idempotency

    capture/                 screenshot + HTML, hedged across providers
    extraction/              brand identity, logo candidate resolution
    reasoning/               the art director's model map and output contract
    composition/             turning a request into a renderable fact
    rendering/               the renderer call, the spec, typography rules
    quality/                 pixel metrics, soft-pass policy, the vision critic
    caching/                 four layers, and their invalidation
    net/                     one guarded, pooled HTTP session
    assets/                  SVG rasterization, logo contrast, focal crops
    observability/           reason codes, job traces, diagnosis
    corpus/                  the golden URLs and their scoring
```

Each stage is a function between two dataclasses. Testing one means building a
small object rather than standing up a browser, a vision model and an object
store — which is why `backend/tests/test_preview_stages.py` runs in under a
second.

## The pipeline

```
cache → capture → classify → (extract ∥ upload) → reason → compose → render → grade
```

Four rules it enforces, none of which lived anywhere legible before:

**Every stage has a deadline**, clamped to what remains of the total. One 600s
timeout is a hang detector, not a budget: a stalled capture burned ten minutes
of a worker and no stage ever got the chance to degrade.

**Every fallback records a degradation code.** A finished generation carries an
ordered trail:

```
capture_ok → brand_logo_fallback_favicon → composition_focal_crop_rejected
           → premium_render_ok → quality_pass
```

A job that limped through five fallbacks and one that sailed through were
otherwise the same "success". The trail is in the job trace, both activity logs,
and the Admin → Engine page, which renders each step as a sentence.

**Degradation means a simpler spec into the same renderer**, never an older
renderer. When reasoning fails, `build_minimal_spec` composes title, brand
colours and wordmark with no model call, and the premium renderer draws it. The
four PIL stacks that produced the "gradient-only" regression class are gone.

**The thing that gets graded is the rendered PNG** — including the fallback.

## Quality

`preview/quality/pixel_metrics.py` measures the artefact:

| measurement | catches |
|---|---|
| title / eyebrow contrast | white-on-white type (WCAG ratio from real pixels) |
| overflow | copy clipped at the safe-area edge |
| logo occupancy | a smudge in the corner where a mark should be |
| palette ΔE | a card whose colours have nothing to do with the site |
| gradient-only | the 6.5 regression: a pretty gradient, no content |
| balance | everything crammed in one corner |

Two things it deliberately does **not** score as defects, because both are
design choices and the gate acts on these numbers:

- **An absent logo.** A brand with no mark renders the wordmark. Pass
  `expect_logo=False`.
- **A bleeding panel.** A `split` or `product` card's visual reaches three edges
  on purpose. Pass `layout`; the engine always knows it.

The policy in `quality/policy.py` asks two separate questions. *Is it broken?* —
answered from pixels, and no threshold argues a broken card into acceptability.
*Is it good enough?* — the profile's numbers, where a below-target card can
still soft-pass, because a slightly weak real card beats a fallback that is
generic by construction.

## The customer's brand

Brand settings are configured per connected domain on the app's **My Site** tab,
and the SaaS job resolves the row for the domain being previewed (falling back
to the organization default) before it builds the engine config.
`preview/branding.py` owns the whole contract, so the list cannot drift:

- `engine_payload(row, …)` is the **only** way a row becomes engine settings. It
  carries every field in `SIGNIFICANT_FIELDS` and applies plan gating (card
  controls collapse to `auto`, the watermark stays without the entitlement). The
  job used to hand-pick six fields, so *what you do*, *who it's for* and *tone
  of voice* were saved and never reached the prompt.
- `STOCK_PALETTE` / `STOCK_FONTS` say which values are nobody's choice. A row
  still holding MetaView's stock blue does not stand in for a page with no
  palette (`customised_palette`), and the stock font is the card's own type
  (`chosen_font`). "Inter" was the stock font and was never drawable — it is
  neither embedded nor installed — so every app card lost the Bricolage display
  face the demo draws with. It now reads as `auto`.

| what the user set | where it lands |
|---|---|
| name, tagline, what they do, audience, voice | the art director's brief (`identity_brief`), and the wordmark / subtitle on the card |
| palette | forced when *always use my brand colours* is on; otherwise used when the page yielded no real palette of its own — but only colours actually customised |
| logo | read from our own storage (or a guarded fetch) and drawn in place of the scraped mark, after the usability and panel-contrast check |
| font | the card's display and body stacks (`_font_stacks`), when one was chosen |
| layout / panel / accent | composition overrides, on the authored card *and* the deterministic fallback |
| hide the MetaView mark | the watermark, when the plan includes it |
| voice (explicit only) | also a post-hoc rewrite of the meta description; `auto` makes no extra model call |

The demo has no brand settings, so none of this touches it: an empty payload
takes every path exactly where it went before.

**Inheritance.** Reading a domain's brand writes nothing: a domain without its
own row shows — and follows — the organization default (`inherits_default`).
The first save gives it its own row, seeded from the default; `DELETE
/brand?domain_id=` puts it back. Editing the default invalidates the cached view
of every domain that follows it.

**The sample.** `preview/brand_sample.py` draws the My Site sample with the
engine's own rules — `engine_payload` gating, `apply_card_preferences`,
`chosen_font`, and `fit_logo` (the same usability + contrast fix as
`build_spec`) — and renders the **unsaved draft** posted by the form, returned
inline as a data URI rather than uploaded per keystroke.

**Fill from my site.** `preview/extraction/site_brand.py` reads the domain's
home page with the engine's own extractors and returns suggestions (name,
strapline from `<title>`, description, palette, logo). A palette the domain
brand cache sampled from a real screenshot wins over the HTML-only read, and the
sampler's synthetic slate is never suggested. Nothing is saved until the user
saves.

**Validation.** `schemas/brand.py` normalises colours to `#rrggbb`, restricts
layout / panel / accent / voice / font to what the renderer and prompt
understand, requires an http(s) `logo_url`, and trims free text (empty means
"keep inferring"). Only a *change* to the white-label name needs the plan —
the tab always sends the field, and treating a carried-along `null` as an
attempt to set it returned 402 on every save for every non-Agency account.

**Disregarding it.** A page that is not really the site's — a guest post, a
co-branded landing page — can be generated from the page alone: the gallery's
create/edit dialog carries a *disregard my site branding* toggle, the job takes
`ignore_site_branding`, and the flag is stored on the preview so a re-roll or a
bulk re-run does not quietly re-brand the card. It is recorded on the trace as
`brand_settings_disregarded`. The white-label entitlement is the one thing it
does not switch off — hiding the mark is paid for, not a styling preference.

## Models

`preview/reasoning/models.py` is the one table. Purposes name what they need;
the table says which model answers and with what parameters; `PREVIEW_MODEL_*`
env vars override, so a migration is a deploy variable rather than a release.

Vision reasoning runs on the flagship because it is reading a screenshot and
authoring a composition. Classification, tag extraction and brand-name cleanup
do not, and paying flagship rates for them was most of the per-preview cost.

`ModelSpec.supports_temperature` is how the gateway's rejected parameters became
config. `openai_compat` remains as a net for paths not yet converted, and now
logs a warning naming the caller when it drops something.

## Caching

Four layers, each keyed by what actually determines it:

| layer | key | TTL |
|---|---|---|
| screenshot | URL | 6h |
| brand | **domain** | 7d |
| reasoning | content hash + model + prompt version + **identity brief** | 14d |
| result | URL + lane, matched on **brand signature** | 24h / 48h demo |

Keying brand by domain is what makes a bulk job over one site extract its brand
once rather than once per URL. Saving brand settings or uploading a logo clears
the domain's brand cache and the org's cached previews — before that, a customer
who uploaded a logo waited out the TTL and reasonably concluded it had failed.

The result cache is keyed by URL, which was safe only while every card for a URL
looked the same. It no longer is: the customer's palette, mark, font, card
preferences and identity all reach the render, so a stored card is served only
when `branding.brand_signature` matches the branding this generation is running
with — otherwise it is a miss, recorded as `result_cache_brand_changed`. The
identity brief is likewise part of the reasoning key, because it is part of the
prompt: copy written for one brand must never be served to another.

The reasoning cache doubles as an eval asset: every entry is a real page's
art-director output under the current prompt. `replay_reasoning` reads them as a
regression baseline. **Bump `PROMPT_VERSION` in `reasoning/stage.py` when you
edit a prompt**, or the run will serve output the previous prompt authored.

## Safety

Every outbound fetch goes through `preview/net`, which resolves the host and
refuses anything not globally routable, re-guards each redirect hop, and pools
connections behind one browser-UA session with retry and backoff. The engine
runs inside the infrastructure network, so "fetch this URL" was also "reach this
private address".

A host that *does not resolve* raises `UnresolvableHost` rather than a plain
refusal: that is a transient network failure, and the retry policy treats the
two oppositely.

## Regression gate

`backend/scripts/preview_engine/run_corpus.py` runs the golden corpus, keeps
every rendered PNG, scores its pixels, records a trend point against the commit,
and compares against a stored baseline.

```bash
# nightly: run, score, record the trend, promote to baseline if clean
python -m backend.scripts.preview_engine.run_corpus \
    --output-dir artifacts/baseline --update-baseline

# PR: a capped slice, gated
python -m backend.scripts.preview_engine.run_corpus \
    --output-dir artifacts/pr --gate --max-urls 12
```

`--gate` fails on a regression and names the URLs. Nightly promotes a run to
baseline only when it did not regress, so a bad night cannot quietly become the
new normal. Absolute floors sit underneath the comparison so slow drift cannot
land somewhere unacceptable.

Twelve non-Latin URLs are in the main corpus, not an opt-in slice: a typography
change that breaks CJK should fail the ordinary run.

## Where to look when a card is wrong

1. **Admin → Engine** — recent generations, filterable to the degraded ones.
   Each shows its trail as sentences plus per-stage time and cost.
2. The job id in the activity log (`job_trace_id`) opens one trace directly.
3. `GET /api/v1/preview-diagnosis/cost` — p50/p95 and spend per stage and lane.
4. Traces live 48 hours in Redis.

## Local development

```bash
pytest backend/tests                     # ~300 tests, no network, no browser
python -m backend.scripts.preview_engine.run_corpus --dry-run
```

The renderer needs Chromium. When Playwright's managed download is absent or a
different version, point at a system binary:

```bash
export PLAYWRIGHT_CHROMIUM_EXECUTABLE=/path/to/chrome
```

`cairosvg` is optional — without it, scraped SVG logos fall back to the
wordmark rather than failing.

## Things that will bite you

- **Bump `PROMPT_VERSION`** when editing an art-director prompt, or the
  reasoning cache serves the old prompt's output.
- **Pass `layout` to `score_card`** from anywhere inside the engine. Without it
  a split card's panel reads as overflow.
- **The corpus baseline lives in CI cache**, not the repo. A fresh branch has no
  baseline and the first run establishes one rather than failing.
- **`enable_multi_agent` is gone.** So is the orchestrator. Tests assert its
  absence; that is deliberate.
- **Anything new that changes a card from brand settings belongs in
  `branding.SIGNIFICANT_FIELDS`** *and* `branding.engine_payload`, or the
  result cache will keep serving cards generated before the customer changed
  it — or the field will never reach the engine at all. `test_site_branding`
  asserts every significant field survives the real job.
- **The card's faces are embedded in `assets/premium_fonts.css`.** Every rule
  once carried `format('woff2') format('woff2')`, which voids the `src`
  descriptor: Chromium registered no face and every card was drawn in a system
  sans, silently. `test_card_fonts.py` checks the rules, and asks Chromium to
  load Bricolage wherever a browser is available. Regenerate that file with
  care.
- **A stock value is not a choice.** New defaults belong in
  `branding.STOCK_PALETTE` / `STOCK_FONTS`, or an untouched account gets
  MetaView's look presented as its own.

## How the viewport drives a card

The local Chromium capture measures up to 96 visible elements immediately
before taking the screenshot. Geometry is in CSS pixels. The viewport width
and height convert a subject rectangle to fractions of the screenshot, so a
high device pixel ratio does not move the crop. Remote image and HTML-only
providers can omit measurements. In that case the existing vision, structured
data and metadata paths still work.

`extraction/viewport.py` ranks candidate headlines using relative font scale,
heading semantics, weight, vertical position, contrast and character diversity.
Visibility discounts a clipped candidate. A close second reduces confidence.
The 0.65 threshold is a heuristic for choosing the dominant headline. It
does not measure factual accuracy, click-through rate or the probability of
a particular user intention. The inferred purpose relies on action and topic
phrases, with limited language coverage.

`reasoning/message.py` checks the measured subject against structured facts
before the model reads them. It keeps matching product, article, event and
profile details separate from unrelated recommendations. The template lane
uses the same evidence without calling a model. Explicit customer layout
settings take precedence over automatic composition.

For a generated result, compare `ui_elements` with
`quality_scores.debug.viewport_evidence`. The latter records the winning
role, weighted contributions, visibility and lead over the next distinct
candidate. The pixel quality gate separately measures the rendered image.
The full list of measured nodes stays local to the capture and composition
stages.

Run `python -m pytest -q backend/tests/test_viewport*.py` with Playwright
Chromium installed. The offline journey holds site metadata constant across
a print, an article and a kayak tour. It checks the headline, supporting
line, action, rendered layout, dimensions and retention of the print's
distinctive colour. Set `PLAYWRIGHT_CHROMIUM_EXECUTABLE` to an installed
Chromium binary if needed. Check for skipped browser tests before reporting
coverage.
