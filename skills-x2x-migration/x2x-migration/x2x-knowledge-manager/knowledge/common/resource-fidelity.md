# 资源还原

资源原件、引用位置和实际画面共同说明还原程度。

Apply these checks to every visible asset used by the migrated feature.
Trace each asset from the active source branch to its target consumer and
verify its rendering in the corresponding state.

## Inventory before generation

Analyze traces each visible icon/image through its source usage, implementation
or dependency symbol, state conditions and resolved resource. Include inline SVG,
data URIs, icon fonts and code-defined vector paths; scanning image files alone
misses them. Inspect imports, CSS and compiled resource references. For
Also inspect ImageView/SVG/custom components, URL constants and service fields.
Preserve active/inactive, light/dark, tint, stroke, viewBox and mirroring variants.

Trace the consuming render branch, not just the constant declaration. Record
`usageCondition`, `sourceUsageLocation`, source display size/content mode and any
API-field override/fallback precedence. An image can contain its own text and
background, or belong only to a two-item layout; downloading it does not make it
the icon for another layout. For a captured state, resolve which branch and
resource actually rendered. Keep unresolved runtime overrides explicit rather
than silently treating a fallback constant as the observed asset.
Establish reachability from the active entry first: when old and V2 components
coexist, similarly named imports/constants are not interchangeable. Bind the
resource mapping and its regression fixture to the actual caller chain. A
passing test built from an inactive component's fields is not source parity.

Persist `<run>/resources/resource-manifest.json` with `sourceRevision` and an
`assets` array. Each record includes `assetId`, `role`, `sourceLocation`,
`sourceSymbol` or `sourceUrl`, `states`, `sourceFile`, `sha256`, `mimeType`,
`width`, `height`, `targetFile`, `targetReferences`, `level`, `status`, and
`reason`. Unknown values remain null with a reason. Link records to the SDD's
existing asset/component evidence; do not change a validated SDD silently.

## Source levels and missing assets

- L1: source artwork is available. Copy it or deterministically convert its
  actual geometry to a representation verified for the target runtime.
- L2: artwork is defined in a dependency or code. Resolve the exact source
  symbol and dependency version to original artwork; record provenance.
  A target official icon is not automatically equivalent: verify geometry,
  state and semantics or record it as an explicit adaptation.
- L3: original artwork cannot be resolved. Record `MISSING_SOURCE_ASSET` and
  affected states; retain an equal-size empty slot with a source-symbol TODO.
  Missing artwork prevents visual-fidelity completion for affected states.

Do not substitute Unicode/emoji glyphs, unrelated assets, or SVG paths invented
from memory for source icons. Ordinary text containing these characters is not
an icon violation; judge its UI role and source evidence. Deterministic rendering
of actual source paths is allowed. Basic source-defined borders, radii and solid
backgrounds may be translated to target styles without inventing new artwork.

## Runtime resources

For explicitly inventoried remote raster assets use the package helper:

```bash
<python-with-pillow> scripts/freeze_resources.py \
  --manifest <run>/resources/source-assets.json --output <run>/resources/frozen-01
```

Each input record must identify one resource with a unique `assetId` and exact
`sourceUrl`; a group such as "multiple URLs" is not a resource identity. Keep
source symbol/location and affected states with it. This helper fetches only
the inventoried URLs, verifies raster contents and writes original bytes plus
`frozenFile`, final URL, MIME, dimensions and SHA-256. Use a fresh output directory;
partial failure/interruption preserves the full required inventory and unresolved
items. For an unchanged inventory pass `--reuse <previous-collection>` with a new
output directory: verify existing bytes/hashes and fetch only unresolved items.
Changed inventory or tampered frozen bytes rejects reuse. Static URL collection
does not require a running source device. Code-defined
vectors, Lottie and runtime-resolved URLs still need their own provenance/render
workflow; the raster helper must not claim to handle them. FROZEN means source
bytes verified, not target markup wired, rendered or visually accepted.

Capture records final resolved URLs and relevant response-field provenance with
the source state. Freeze required comparison assets as bytes with MIME, dimensions
and SHA-256 where accessible. HTTP 200 or a .png suffix does not prove image data.
Record inaccessible bytes as missing; never claim URL-only evidence is frozen.
Reuse an unchanged baseline; supplement only missing resources or changed states.
Keep fixture assets separate from production dynamic data bindings. Do not hardcode
stale feeds into production merely to match a screenshot. Screenshots/trees alone
do not establish resource freezing; current adapters may require an explicit
resource collection step, whose absence must be reported.

## Implement and validate

Before writing a page, Implement resolves its required assets and records target
paths/references in the manifest. Inspect actual content, not only filenames.
Verify vector support against the actual target documentation; preserve
source geometry when rasterizing and use the exact target rendering dimensions.
Check XML validity, empty/placeholder artwork, clipping, fill/stroke, transparency
and tint channels. Build success is not rendering proof.

Validate each visible resource against the manifest, its live node and fresh
runtime evidence. Unregistered glyph substitutions are implementation defects;
missing source provenance is an analysis gap; unavailable capture is an environment
gap. L3 may permit further independent generation but never a visual PASS. Compare
resource identity before spending layout-repair rounds. A model's visual opinion
cannot override a known missing or wrong asset.

For an empty-card or missing-media repair, trace the active caller's DTO envelope
through normalization into the selected renderer. Preserve that nesting and the
source-defined subtype in a focused regression sample; a flattened synthetic
object can pass while the production envelope still loses its fields. Exercise
the same sample against the retained pre-repair code and repaired code. Label
synthetic samples as local binding evidence, not observed service data or E2E.
