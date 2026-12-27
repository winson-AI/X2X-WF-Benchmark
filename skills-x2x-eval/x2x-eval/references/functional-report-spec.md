# x2x-eval · 功能迁移评估报告规范（functional-report-spec）

> 定位：**报告层契约**。规定 `functional_migration_eval.py`（三阶段对齐范式 P3 执行器）产出的
> 自包含 HTML 报告（`report-functional.html`）必须具备的结构、数据注入与状态编码。
> 模板主源：`assets/functional_report_template.html`（`dashboard_template.html` 的姊妹件，
> 同主题变量/同自包含约束）；与 [三阶段对齐范式](migration-parity.md)、
> [抽取口径规范](extraction-caliber.md)、[诚实交付契约](honest-delivery.md)、
> [报告模板与评估模式](report-modes.md)（四套模板 / 四种模式）配套。
> 本报告是**评估维度 #2（功能实现）**的详细报告；UI 维度见 `report-ui.html`，
> 迁移对齐汇总见 `report.html`。
> 设计目标：**结构清晰、分母可见、分数紧邻口径、未解决随分披露**——评审者无需滚动寻找即可
> 回答「做了什么/分母多大/分数怎么来/还差什么」。

---

## 1. 四区块信息架构（顶层固定顺序，与 dashboard-spec 同族）

| # | 区块 | 回答的问题 | 必含内容 |
|---|---|---|---|
| **§1** | **整体指导 / 执行状态** | 这轮评估什么？三阶段走到哪？ | run 标识、源/目标端标签、判定方法徽章、**三阶段执行状态**（P1 冻结分母 → P2 逐点判定 → P3 计算的门禁/计数回执）、**判定方法与口径声明**（五态/三态/gating 语义一句话定义） |
| **§2** | **评估数据** | 分数是多少？分母多大？怎么联动？ | KPI 卡（三大指标：功能覆盖率/行为等价率/埋点准确率，严格+宽松+排除口径分列）、状态分布、**模块/分组聚合**、**指标联动关系**（分数=分子/分母的逐项拆解与披露桶映射） |
| **§3** | **逐项清单（分母全集）** | 每一条判定与证据？ | FP/TC/TRK 三 tab 全量表 + 搜索/状态/模块筛选 + 双端证据列（sourceEvidence/targetEvidence）+ autoDerived 标记 |
| **§4** | **结论与未解决问题** | 能交付吗？还差什么？ | **缺口清单（未解决问题随分披露）**、**口径与限制** |

**禁止**：用单一综合分代替三率分列；把 blocked/pending 折进分母或分子；证据列缺席；
缺口只写「待优化」不写具体条目。

## 2. 数据注入契约（占位符 + JSON 数据岛）

模板为纯静态骨架，执行器做**占位符替换 + JSON 数据岛注入**（无模板引擎依赖）：

| 占位符 | 含义 |
| --- | --- |
| `__RUN_ID__` / `__RUN_SUFFIX__` / `__SRC_LABEL__` / `__TGT_LABEL__` / `__METHOD__` | run 标识与双端/方法标签；`__RUN_SUFFIX__` 为可选运行编号后缀（` · <run.id>`），只进 `<title>` / `<h1>` |
| `__PHASE__` / `__METHOD_SEC__` | §1 三阶段回执 / 口径声明段 |
| `__KPI__` / `__METRICS__` / `__DIST__` | §2 KPI 卡 / 指标 JSON 岛（`const M`）/ 分布聚合 |
| `__FPN__` / `__TCN__` / `__TRKN__` / `__FP_JSON__` / `__TC_JSON__` / `__TRK_JSON__` | 三表计数与逐项 JSON 数据岛（`const DATA={fp,tc,trk}`） |
| `__FP_LBL__` / `__TC_LBL__` / `__TRK_LBL__` / `__FP_CLR__` / `__TC_CLR__` / `__TRK_CLR__` | 状态显示名与色码映射（驱动 badge/筛选） |
| `__PASS__` / `__FAIL__` / `__BLOCK__` / `__PEND__` / `__AUTO__` | 行为等价披露桶与 gating 计数 |
| `__GAPS__` / `__LIMITS__` / `__BADGES__` | §4 缺口清单 / 口径限制 / 头部徽章 |

JSON 注入必须 `json.dumps(..., ensure_ascii=False)` 且字符串值经 HTML 转义防注入。

## 3. 状态编码与披露桶

- **FP 五态**：full / part / none / none-platform / none-dissolved（后两者保留分母、报告单列
  排除口径参考值——见 migration-parity §判定模型）
- **TRK 三维度三态**：ok / part / miss
- **TC gating 四桶**：通过 / 不一致（构成行为等价分母）+ **blocked / pending 单独披露不进分母**；
  `autoDerived=true` 标记自动判定，显式 result 优先
- badge 色码沿用 dashboard 家族语义（绿=通过/ok、蓝=full、黄=part、红=none/miss/不一致、
  灰=披露桶、紫=平台特例类）

## 4. 自包含约束（离线可评审）

无外链、无运行时依赖、无字体/CDN 引用；样式与交互（tab 切换、搜索、状态/模块筛选）全部
内联；图片不出现（功能报告以文本证据为主）。与 `dashboard_template.html` 共用主题变量
（暗色 `:root` 变量集），保证双板块视觉同族。

## 4.1 标题口径与模式关系

- 报告基础标题固定为「功能还原度评估报告（跨框架跨语言）」，`<title>` / `<h1>` 可接
  ` · <run.id>` 作为**可选运行编号后缀**；侧栏品牌只写范式名，不写 run id。
  模板内不得硬编码具体轮次/仓库/设备。
- 本报告只回答功能实现维度；**不包含** UI 截图四列。UI 维度以链接指向
  `report-ui.html`，汇总看板以链接指向 `report.html`。
- Functional-only 模式下可不生成 UI / 汇总报告；此时跨维度只给出「本轮未评估」说明，
  不得用功能分替代 UI 还原度。
- 四种评估模式的产物与命名见 [report-modes.md](report-modes.md)。

## 5. 模板双源与漂移守卫

- **主源**：`assets/functional_report_template.html`（版本化、可独立演进/diff/评审）
- **兜底**：执行器内嵌 `TEMPLATE` 副本（单文件分发场景）
- **漂移守卫**：`functional_migration_eval.py --self-test` 断言两源逐字节一致——格式演进时
  须同步两处（或删除内嵌副本改纯外部源）；self-test 同时全链路构建合成报告断言关键要素

## 6. 与既有文档的关系

| 文档 | 分工 |
| --- | --- |
| [dashboard-spec.md](dashboard-spec.md) | UI 隔离组件范式 dashboard（四区块、图片/视频 base64 内嵌）——本规范为**功能迁移报告**的姊妹契约 |
| [migration-parity.md](migration-parity.md) | 三阶段对齐范式全口径（P1/P2/P3、判定模型、JSONL 输入契约、报告纪律） |
| [extraction-caliber.md](extraction-caliber.md) | 分子分母抽取口径（本报告数字的来源规范） |
| [honest-delivery.md](honest-delivery.md) | 每个分数紧邻分母口径、未解决随分披露的诚实交付纪律 |
