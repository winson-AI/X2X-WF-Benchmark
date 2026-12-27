# 界面截图的可重复性

截图的可比性取决于数据、时间、动画与设备环境。

Use when selected by the router or a work packet with tag `ui-screenshot-determinism`.

## Deterministic evidence

- Fix clock, locale, timezone, random seeds and generated identifiers.
- Freeze or explicitly advance animation progress.
- Replace remote images and network data with deterministic test providers.
- Capture meaningful states such as loading, empty, error and success separately.
- Use UI semantics and callback assertions for behavior; reserve screenshots for visual properties
  that semantics cannot prove.
- Keep test-clock waits separate from real wall-clock or external-device waits.

This reference does not add pixel parity to the migration validator. Pixel comparison remains the
standalone visual aligner's responsibility. The validator may use deterministic UI runtime evidence
only for contract-required structure, state and interaction checks.

## Validation

Reject screenshot evidence that depends on current time, live services, uncontrolled animation or
remote assets. Record fixture provenance so deterministic traffic cannot appear as production
network evidence.

参考资料为 rcosteira79/android-skills android-testing.
