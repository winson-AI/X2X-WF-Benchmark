# 双端证据可比性

可比性由场景、步骤、通道、数据和实际状态共同决定。

Pair evidence by scenario ID, step and channel. On any mismatch, retain raw evidence and reasons. Recollect or block. Never count missing data as zero difference.

| 条件 | 核对与处置 |
|---|---|
| 同一业务状态 | Record input digest, account role, clock, data version, page and load signal. Verify actual consumption on both ends. |
| 同一交互时刻 | Capture initial state, delivery, callbacks and transitions. Align animations by event timestamps. Recapture on drift. |
| 同一显示范围 | Match viewport, fonts, density, safe area, locale and theme. Keep originals, both crop boxes and coordinate transforms. Never scale away offsets. |
| 内容真实 | Use semantic trees and state to distinguish valid empty states from blank, skeleton or low-information captures. Do not classify custom drawing as blank solely from missing nodes. |

After comparability passes, replay original logic assertions and check captures, trees, component parameters and events. Report mismatch reasons, untested counts and the full denominator. Never extrapolate full acceptance from a subset.
