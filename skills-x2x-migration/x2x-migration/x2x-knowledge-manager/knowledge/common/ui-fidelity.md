# 界面还原

分析、实现和验证共用同一套组件、布局和交互依据。

Identify the source runtime and record the source framework and capture
renderer separately. Use source evidence to review fidelity during initial UI
implementation. Collect runtime evidence when UI verification is requested.
Align components incrementally and verify each repair under the existing SDD,
ledger and validation contracts. This review requires no separate inventory or
additional device service.

## Analyze: preserve information that changes the generated UI

For each reachable screen and material component variant, trace its definition
and actual caller. Record in existing UI fields:

- `visualConstraints`: composition and ordering, parent/child layout rules,
  scrolling and fixed/overlay ownership, width/height semantics and scaling,
  spacing, typography, image fitting, insets and theme-dependent presentation.
  Cite the controlling source expressions, not just screenshot coordinates.
- `bindings`, `stateRules`, `variants`: the data fields, branch conditions,
  initial/selected states and transitions that determine what is rendered.
  Follow the writer and caller; a property name or sample value is not proof.
- `evidenceRefs`: source resource declarations and runtime observations when
  available. Preserve original asset identity, content and resolution variants.
  Screenshots clarify appearance; source rules explain adaptive layout and
  behavior. Never infer window insets or data semantics solely from a picture.

Use existing screen/component IDs to tie these observations to requirements and
acceptance anchors. A generic requirement such as “show a list” must not hide
source-distinct card types or their visible state branches. Missing material
facts produce a focused analysis gap before that component is implemented.
Do not serialize the entire source tree or require every page's screenshots
before independent implementation can proceed.

For new UI runs and affected-scope amendments, the project audit hook requires recorded component responsibility, `visualConstraints` and
base/variant `behaviors`. An explicit empty array means inspected and no separate
constraint/behavior, not a way to bypass investigation. Use a page component when
there are no custom components. Existing legacy schema checks remain compatible;
this new-run gate prevents missing inventories from silently flowing into a new
implementation. It checks field coverage, not truth or visual quality. Amend
unrecorded scope from source evidence before implementing that scope.

## Implement: source-grounded first pass

Read the validated component contract, cited definition/caller, relevant source
styles/resources and any matching frozen evidence together before writing the
component. Reuse target primitives only after checking their defaults, box model,
scrolling and event semantics. Preserve constraints such as right anchoring or
available-width layout rather than hard-coding one screenshot's solved positions.

Resolve the original image/icon/font from the source or its actual dependency.
Inspect converted content when conversion is needed: a resolvable asset filename
does not prove the artwork renders. Do not replace unavailable assets with emoji,
invented SVGs or unrelated images and mark the component complete. Record a
specific resource/adapter gap with the responsible requirement instead.

Preserve the source data-to-view mapping, branch selection, ordering and event
payloads. A backend/environment problem does not authorize a new demo feed,
success toast, city toggle or fallback. Source-defined fallbacks remain valid.
For an explicitly requested visual fixture, retain source provenance and use an
isolated test entry; never overwrite production data behavior to improve a score.

Before handing off each runnable page/flow, use the existing ledger checks and
component mappings to review four things against source anchors and target refs:

1. Composition and each material variant are implemented and wired.
2. Assets, text and style/layout semantics are preserved or have explicit gaps.
3. Data bindings, selected states, transitions and event payloads are preserved.
4. Available build/static checks actually pass, with runtime limitations separate.

A check records the specific source fact, target implementation and observation;
“file exists”, “page launches” and generic PASS statements cannot close fidelity.
Carry failed checks into the normal remediation handoff. Do not compensate for
missing structure or data with repeated CSS tuning.

## Validate and route defects

Independently inspect source anchors and actual target code using the four checks
above; do not accept the implementer's prose as evidence. UI defects visible in
source/target code are IMPLEMENTATION gaps even when capture is unavailable.
Unspecified source facts are ANALYSIS gaps. Capture mismatch, unstable frames or
missing runtime prerequisites are ENVIRONMENT/provider gaps. Known target
capability differences follow the existing ADAPTATION policy.

Do not classify different displayed data as an environment issue until checking
whether target bindings, fixture use or branch logic caused the difference.
Functional stubs and synthetic success are implementation defects. A valid
schema/build, available PNG or high visual score cannot override these findings.

For requested combined runs, first repair source-confirmed structure/resource/
binding defects; then use matched captures for visual refinement. Both routes
share the existing remediation budget. Rebuild and refresh revision after edits;
reverify affected UI and behavior before final regression. Keep unverified states
in coverage and never describe a blocked comparison as a completed UI loop.

## Runtime evidence handoff

Follow configured capture provider's capture contract. Establish a compatible content
viewport and environment before source freeze, using supported adapters and
measured runtime facts. Select one representative runnable page/state to verify
the capture path before collecting all pages. Fixed dimensions are a test profile,
not replacement responsive requirements. Use the target's supported content
geometry when that reduces setup cost; never prescribe a universal device size.

Reference code remains authoritative when runtime evidence is missing. An
experimental screenshot bridge, manually inspected image or temporary simulator
patch is not a registered general adapter or a passing acceptance result.
