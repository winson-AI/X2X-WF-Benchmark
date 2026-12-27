# 录屏与瞬态验证

动画、惯性滚动、短暂提示和加载状态可能在单帧截图中消失。录屏保存完整过程，媒体文件本身只表明有输入。

Keep screenshots and paired recordings for transient or self-restoring interactions. Require semantic comparison by the project compare plugin for video.

1. Fix clock reference, viewport, test data and actions. Capture stable initial state, trigger time, transitions and final state. Record frame rate, dropped frames and duration.
2. Extract frames at trigger, first change, turning points, disappearance and completion. Align by event. Record position, content, opacity, delay and duration. Never substitute a single best frame for the sequence.
3. Repeat transient prompts. Record content, count, display window and subsequent effects per trigger. Check transitions even if final states match.
4. Report static and temporal differences. Apply the [comparability gate](comparability-gate.md) for failed triggers, alignment problems or missing evidence.
