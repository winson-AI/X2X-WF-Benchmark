# 无设备静态诊断轮：code-fidelity 代码级还原度评分口径

> 适用：设备/实拍通道未就绪（static-diagnostic 轮）时，对跨框架迁移
> 做**源码级**对齐度量。该分只反映结构/样式/接线的静态对齐，**不是像素验收、不可与 SSIM 互比、不冒充实拍结论**；
> 实拍恢复后像素分另算，诊断分保留不覆盖。本口径给静态诊断轮统一的可复算公式与判据。

## 1. 前置与分母

- 先过 `ui_analysis_gate.py`（A1–A9）：组件清单/交互分型/跨端映射摘要自洽；
- 用 `check_component_refs.cjs` 给出目标端 usingComponents 0 悬空客观锚点，作为 structure 子分可信度前提；
- 分母 = S0 映射的全部源组件；dissolve/missing 按 §3 规则处理，不漏不造。

## 2. 四子分与权重（每对 0–1，file:line 可审计）

| 子分 | 权重 | 判据 |
|---|---|---|
| structure 结构 | 0.30 | 模板/DOM 层级、子部件组成、条件分支、列表分发一一对应；目标依赖文件齐全且引用可解析 |
| style 样式 | 0.30 | 布局（flex/定位/滚动容器）、尺寸/间距/padding/margin、圆角、背景色/暗黑变量、字号字重、行数限制；单位换算口径一致（viewportUnit vw vs scale/rpx2dp） |
| interaction 交互 | 0.20 | 事件绑定与 handler 对应（bindtap↔onClick、bindscroll、bindrefresherrefresh）、triggerEvent 转发链、生命周期等价；交互分型一致 |
| data 数据 | 0.20 | props 字段同名同义、条件渲染依赖字段一致、分发 key（contentType/variant）覆盖、埋点触发与参数来源对应 |

`codeLevel = 0.30·structure + 0.30·style + 0.20·interaction + 0.20·data`，保留 3 位。

## 3. 客观档位（减少主观漂移）

- 1.00 完全对应（允许框架语法差异与等价单位换算）；0.75 主干一致、≤2 处非关键差异；
  0.50 核心在但有明确缺口；0.25 仅壳/少量要素；0.00 无对应或职责不等价。
- 映射方式约束：`direct/rename` 正常评；`merge` 按组合覆盖度、分母仍按源计（多源共享目标分，报告注明）；
  `split` 取拆分要素并集；`inline` 以宿主渲染结果评、structure 封顶 0.75；
  `dissolve` 记 null（N/A 留分母、不计均值、单列）；`missing` 记 0、计均值、入未解决问题。
- 静态层无法确认的项不给满分，按 0.5 中性档并注「未在静态层确认」。

## 4. 聚合与证据纪律

- `codeLevelMean` = 可评分对（dissolve 除外）算术平均（4 位）；另按 kind（floor/card/component）分组均值定位薄弱层。
- 每个扣分点写入 perPair.notes 并附**双端 file:line**；非等价项（引擎能力/设计确认差异，nonEquivalent=true）正常打分但入「已知差异」，不称回归。
- 客观锚点优先于人工/LLM 汇总：组件数用 `find`/脚本机械计数，
  引用完整性、机械测试（node:test 通过率）作为 structure/interaction 的旁证。

## 5. 与实拍/配对的边界

- 静态分高 ≠ 像素一致：样式值静态对齐但运行时可能因容器/单位/动画产生差异（见 static-alignment-pipeline）。
- 同源数据未闭合前，**禁止**把源端实时画面与目标冻结 fixture 算 paired 像素分；静态轮像素项一律 N/A 留分母。
- 建议产物：`metrics/code-fidelity.json`（perPair 四子分+notes+file:line、summary 均值/分组）、
  人读报告标注「static code-level diagnostic (NOT pixel acceptance)」。
