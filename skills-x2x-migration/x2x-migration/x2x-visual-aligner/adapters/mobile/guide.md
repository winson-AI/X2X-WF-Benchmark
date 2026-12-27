# X2X 移动端适配 · 视觉对齐

> 此页是移动端专项适配说明。仅在选用对应适配器时生效。

## 用途

本示例使用源端截图检查界面差异，视觉修复过程独立于正式迁移验收。

1. Add or repair a deterministic KMP/Android Compose preview screenshot path.
2. Inspect the Android source project, when available, to extract source-backed UI structure, resources, and initial state.
3. Generate KMP screenshots through Gradle.
4. Compare KMP screenshots against user-supplied Android reference screenshots.
5. Apply targeted, source-backed UI fixes and rerun the node until aligned, blocked, or the loop limit is reached.

Use supplied Android screenshots only for the matching screens. Never replace or alter the canonical migration verdict.

## 状态与取证流程

```mermaid
flowchart TD
    A[源端页面与状态] --> B{稳定状态}
    B -->|否| C[检查状态变化]
    B -->|是| D[匹配视口或滚动范围]
    D --> E[采集双端截图和界面树]
    E --> F[比较布局与资源差异]
    F --> G{已授权修复}
    G -->|是| H[修复指定界面并重新采集]
    H --> E
    G -->|否| I[向验证者提交原始证据]
    C --> I
```

When the reference is missing, use the bundled [Android capture](scripts/capture.py) with an authorized device and the [capture protocol](references/capture-hook.md). Record page, state, coverage, viewport, density, locale, theme,
device or preview, source baseline and image hashes for both sides. Keep preview scores
separate from device evidence. Never delay production loading to obtain a frame.
When invoked during validation, consume existing evidence only. Any fix must return to
an implementation packet with explicit file ownership. See the [state design table](../../../x2x-test-designer/templates/ui-state-test-design.md).

## Inputs

Required:

- `kmp_project_path`: target KMP project root.
- `android_reference_screenshot_path`: Android source/reference screenshot path. Accept either one file or a directory of screenshots.

Optional:

- `android_source_project_path`: Android source project root. Strongly prefer this for the selected migration and benchmark; use it to inspect XML layouts, resources, Activity/Fragment setup, adapters, and state/data initialization before choosing UI fixes.
- `scope`: screen/state name such as `home`, `detail`, `empty`, `dark`.
- `preview_entrypoint`: preferred Composable or app entrypoint if known.
- `viewport`: width/height/density. Default to the Android reference screenshot dimensions when possible.
- `output_dir`: default `.a2k/nodes/ui-visual-aligner/`.
- Set multimodal_model_config to an approved local runtime configuration. Obtain explicit authorization before sending any screenshot off-device.

The multimodal model config is separate from ordinary coding/text models. Use it only for visual semantic inspection and issue selection. Never print its API key in logs or reports.

## Artifacts

Write all node artifacts under:

```text
<target>/.a2k/nodes/ui-visual-aligner/
```

Required outputs:

- `input-contract.json`: normalized inputs, screenshot inventory, viewport assumptions.
- `android-ui-source-contract.json`: Android source-backed screen contract when `android_source_project_path` is available; otherwise write an explicit skipped/blocker contract with the reason.
- `preview-plan.md`: detected app entrypoints, existing previews/tests, and chosen screenshot strategy.
- `screenshot-run.md`: commands executed, screenshot outputs, pass/fail status.
- `score-report/<visual_id>/score.json`: deterministic screenshot evidence from `../../scripts/ui_visual_score.py`.
- `score-report/<visual_id>/heatmap.png` and `side-by-side.png`: visual evidence for semantic inspection.
- `visual-issues.json`: at most two semantic, actionable UI issues selected after inspecting screenshots and score artifacts.
- `visual-alignment-report.md`: findings, fixes, remaining gaps, and rerun commands.

When fixes are applied, also write:

- `remediation-log.md`: changed files, reason for each fix, evidence, and rerun status.

## Node Workflow

### Step 1: Normalize Inputs

- Verify `kmp_project_path` exists and contains a Gradle wrapper or Gradle project.
- Verify each Android reference screenshot exists and is readable.
- If `android_source_project_path` is provided, verify it exists and contains an Android project or module; if it is unavailable, record the missing source in `input-contract.json` and do not pretend screenshot-only repair is source-backed.
- Create the artifact directory.
- Write `input-contract.json` with absolute paths.
- If multiple screenshots are supplied, derive stable `visual_id`s from filenames.

### Step 2 — Extract the source UI contract

When `android_source_project_path` is available, inspect the Android source before selecting visual fixes. Write:

```text
<artifact-dir>/android-ui-source-contract.json
```

The contract must include source file paths and evidence for:

- Screen entrypoints: launcher/route Activity, Fragment, Compose entry, or navigation destination related to `scope`.
- Layout topology: XML root, included layouts, major regions, RecyclerView/ViewPager/TabLayout/CoordinatorLayout relationships, and first-viewport section order.
- Resource map: background images, vector/png drawables, icons, colors, styles/themes, text appearances, dimens, and any resource aliases used by the screen. Start from `.a2k/nodes/phase1/resource_parity_matrix.json` when it exists, then fill gaps from Android source.
- Adapter/component map: adapters, view holders, item layouts, custom views, and binding code that determine repeated sections.
- Initial state/data: default city/account/tab, loading/empty/error handling, fixture/sample data, API response mapping, permissions/location/speech gates, and scroll position assumptions.
- Screenshot alignment notes: which source-backed state best matches each Android reference screenshot and what remains unknown.

If source inspection is impossible, write `android-ui-source-contract.json` with `status: "SKIPPED_NO_ANDROID_SOURCE"` or `status: "BLOCKED"` and the exact reason. Do not use this to block screenshot capture; it blocks only source-backed repair.

Use this contract to choose fixes. The screenshot is the visual oracle, but Android source and Phase 1 contracts are the structural oracle.

Before scanning Android source from scratch, read these existing migration contracts when present:

- `.a2k/nodes/phase1/ui_tree.json`: consume `resource_refs`, `runtime_binding`, and first-viewport structure when available.
- `.a2k/nodes/phase1/resource_parity_matrix.json`: consume required/optional resource mappings and target paths.
- `.a2k/nodes/phase2/resource_fill_status.json`: consume migrated, substituted, and missing resource status.

If a required first-viewport resource is missing from KMP, prefer migrating the real source resource or reporting the exact blocker over approximating it.

### Step 3: Discover Existing UI And Screenshot Capability

Inspect the KMP project for:

- Compose app entrypoints: `fun App()`, `JetcasterApp`, `MainScreen`, `NavHost`, `setContent`.
- Existing `@Preview` functions.
- Existing `androidUnitTest`, Roborazzi, Paparazzi, screenshot tests, or Compose UI test dependencies.
- Existing Gradle tasks matching `roborazzi|paparazzi|screenshot|record|verify|testDebugUnitTest`.

Prefer existing project conventions. Do not add Roborazzi if an equivalent screenshot path already exists and can generate PNGs automatically.

### Step 4: Add Or Repair Preview Screenshot Capture

If no automated screenshot path exists, use the Roborazzi pattern in [references/preview-capture.md](references/preview-capture.md).

Before hand-editing Gradle files, run the bootstrap script in dry-run mode, then apply it when the report is acceptable:

```bash
<python> scripts/setup_preview_capture.py \
  --project <target> \
  --module <module-name-if-known> \
  --package <test-package-if-known> \
  --entrypoint-call "App()" \
  --visual-id <visual_id> \
  --reference <android-reference.png> \
  --dry-run
```

If the dry-run report has no blocking warnings, rerun without `--dry-run`. The script performs common idempotent setup:

- add missing Maven repositories and version catalog entries;
- apply the Roborazzi plugin and Android unit test dependencies;
- enable Android resources for unit tests;
- add `recordA2kPreviewScreenshots`;
- generate `A2kPreviewScreenshotTest.kt` with Robolectric context initialization;
- normalize known Android-only vector color references such as `@android:color/white` and `?attr/colorControlNormal`.

If the script cannot safely detect the module, package, or Gradle structure, use its JSON report as the checklist and apply the remaining edits manually.

Minimum requirements:

- Add Android JVM screenshot dependencies only to Android test/debug scopes.
- Add one focused screenshot test per `visual_id`.
- Use a deterministic viewport close to the Android reference screenshot.
- Wait for stable UI content before capture.
- Output screenshots under:

```text
<target>/<module>/build/outputs/a2k-preview-screenshots/<visual_id>.png
```

If a project has multiple `@Preview`s:

- Do not rely on Android Studio to enumerate/export previews.
- Convert each important preview/screen-state into an explicit screenshot test method.
- Name screenshots by `visual_id`, state, theme, and viewport, for example `home_discover_phone.png`.

If the target Composable is ambiguous, choose the real app entrypoint first. Use narrower screen Composables only when the screenshot needs a specific state that the app entrypoint cannot reach deterministically.

### Step 5 — Capture target screenshots

Run the discovered or added command. For the Roborazzi pattern, use:

```bash
./gradlew :<module>:clean :<module>:recordA2kPreviewScreenshots
```

If Gradle caches the test and no PNG is generated, disable up-to-date/build-cache for the screenshot-related test task and record task, then rerun.

Store command logs under:

```text
.a2k/logs/visual/
```

### Step 6: Score And Inspect Screenshots

Use deterministic metrics as supporting evidence. The final alignment decision must come from semantic region inspection plus at most two actionable issues.

Load an explicit endpoint and a local private configuration only after approval. Model calls are disabled by default.

```yaml
platform:
  ui_visual_alignment:
    multimodal_model:
      enabled: true
      name: <vision-capable-model>
      base_url: <openai-compatible-base-url>
      api_key: <secret>
      provider: openai
```

If `enabled` is true but `name`, `base_url`, or `api_key` is missing, write `visual-issues.json` and `visual-alignment-report.md` with verdict `BLOCKED` for semantic inspection rather than guessing from text-only reasoning. Deterministic score artifacts may still be produced.

Use the bundled scoring script. Prefer a workspace Python/virtualenv with Pillow available, such as `<repo>/.venv/bin/python`; if `python3` lacks Pillow, do not treat that as a visual failure.

```bash
<python-with-pillow> ../../scripts/ui_visual_score.py \
  --reference <android-reference.png> \
  --candidate <target-preview.png> \
  --out <artifact-dir>/score-report/<visual_id> \
  --profile mobile-app
```

Rules:

- Match screenshots by `visual_id`.
- Check `android-ui-source-contract.json` before selecting issues. Prefer source-backed root causes such as missing drawable resource, wrong include/section order, wrong adapter item layout, wrong initial route/state, or missing style/dimens over screenshot-only symptoms.
- Check `resource_parity_matrix.json` and `resource_fill_status.json` before declaring a resource missing. If the Android source matrix lists a concrete file, the issue is "resource not migrated" rather than "resource unavailable".
- First inspect the Android reference screenshot and KMP screenshot directly.
- Segment the UI into semantic regions before selecting issues: status/system area, app header/search/tabs, main content, repeated cards/list/grid/media, overlays/dialogs, bottom navigation or anchored panels.
- Ignore phone status indicators such as time, signal, Wi-Fi, operator, battery, and simulator chrome. Use them only to reason about safe-area/full-screen alignment.
- Treat small uniform scale or resolution differences as acceptable when anchors, hierarchy, spacing relationships, readability, and visible item count remain equivalent.
- Do not claim equivalence when screenshots have different route, state, theme, locale, data fixture, or scroll position.
- Treat missing KMP screenshots as a node failure, not as a visual pass.

The scoring script writes deterministic evidence:

- image sizes and normalized dimensions.
- global visual score, edge score, color score, mean absolute error, and height delta.
- heatmap and side-by-side review image.

After deterministic scoring, run the bundled semantic inspector. This is the step that actually uses the Suite-configured multimodal model; do not replace it with the coding agent's text-only judgment.

```bash
<python-with-yaml> ../../scripts/semantic_visual_inspect.py \
  --runtime-config "$RUNTIME_CONFIG" \
  --reference <android-reference.png> \
  --candidate <target-preview.png> \
  --score <artifact-dir>/score-report/<visual_id>/score.json \
  --out <artifact-dir>/visual-issues.json \
  --visual-id <visual_id>
```

If the script returns `BLOCKED`, stop semantic repair for that `visual_id` and report the exact reason. Do not fall back to the coding/text model for screenshot issue selection.

Do not let low raw image score alone drive code changes. Use the score artifacts to find candidate regions, then use `semantic_visual_inspect.py` to choose zero, one, or two issues.

Write `visual-issues.json`:

```json
{
  "overall": 84.2,
  "comparability": 0.93,
  "issues": [
    {
      "area": "bottom navigation",
      "problem": "The bottom navigation is floating too high and overlaps the content list.",
      "likely_code_area": "Check Scaffold bottomBar, navigation container padding, and safe-area/inset handling.",
      "severity": "high",
      "evidence": "score-report/home/side-by-side.png"
    }
  ]
}
```

Issue selection rules:

- Output at most two issues. Prefer one strong issue over two weak issues.
- Output `[]` if no visible, meaningful, code-actionable issue remains.
- Do not report status bar/time/battery differences.
- Do not report pure uniform scaling unless it causes clipping, overlap, wrong anchors, unreadable text, or materially different visible content.
- Prefer root-cause issues over symptoms: "bottom bar not anchored" is better than "bottom bar is 40 px too high".

### Step 7: Auto-Fix Selected UI Issues

Apply only narrow fixes for issues selected in `visual-issues.json` and supported by screenshot evidence, source/KMP code, and migration artifacts. Common fix classes:

- Layout: padding, spacing, width/height, scroll/inset, clipped content, bottom bar overlap.
- Typography: font size, weight, line count, overflow, text color.
- Color/theme: background, surface, selected/unselected state colors.
- Resources/images: target field parsed but not rendered, missing image loader, placeholder-only rendering.
- Safe area/full-screen: content under status bar, missing edge-to-edge handling, incorrect inset consumption.
- State: wrong route, tab, list state, loading/empty/error state, dialog/sheet visibility, or scroll position.

When Android source is available:

- Prefer migrating or mapping real source resources over approximating them with gradients, placeholder colors, or invented icons.
- Preserve Android source section order and first-viewport hierarchy unless the KMP target has a documented platform-specific reason to differ.
- If the source shows a drawable/style/dimens/adapter that is missing in KMP, report the exact source path and either migrate it or mark that specific resource as blocked.

Do not invent fake data to make screenshots look closer. If Android shows real source data, route the equivalent target data into the renderer. If data is unavailable, report a blocker or accepted difference with impact.

After each fix, rerun screenshot generation and scoring. Limit to 3 repair loops per `visual_id` unless the user explicitly asks to continue.

### Step 8: Report Node Result

Write `visual-alignment-report.md` with:

- Inputs and screenshot pairs.
- Android source contract summary and whether repairs were source-backed or screenshot-only.
- Preview/screenshot capture changes.
- Commands run and generated PNG paths.
- Score metrics, heatmap paths, side-by-side paths, and selected visual issues.
- Fixes applied.
- Remaining gaps and whether they are fixable, blocked, or accepted differences.
- Final verdict: `PASS`, `FAIL`, `PARTIAL`, or `BLOCKED`.

## Boundaries

- Do not run full migration validation unless the user asks.
- Do not require original Android APK/emulator automation. The Android side may be a manually supplied screenshot.
- Do not claim pixel-perfect parity; report measured visual similarity and remaining visible differences.
- Do not silently change unrelated screens, architecture, dependency strategy, or platform code.
- Preserve user changes in the worktree.
