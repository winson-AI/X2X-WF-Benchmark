# 组件到页面的验证顺序

从单组件到组合组件，再到实际页面，逐层验证可以定位差异来自组件本身还是宿主接线。

1. Match data, properties, slots, fonts and initial state. Check visibility, dimensions, baseline, color, resource hashes, hit areas and actual data and callbacks. Never bypass production bindings.
2. Add parent layout, gesture arbitration, scrolling, list reuse, adjacent content and empty states. Recheck children after enabling parent behavior.
3. Enter via production navigation. Verify stack, permissions, keyboard, system insets and business side effects. Limit harness claims to tested local behavior.

For widespread blanks or shifts, inspect host, bindings, coordinates and data first. For local gaps, inspect properties, text wrapping and icons. Replay from the smallest affected unit to the page after repairs. Keep evidence from before and after.
