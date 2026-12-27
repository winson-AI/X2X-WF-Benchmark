# 评估意图路由（UI / 功能 / 代码质量 / 综合）

> 定位：把用户的评估意图**准确映射**到唯一的评估范围（scope），并据此启动正确的评估内容。
> 「UI 还原度」「功能还原度」「代码质量与性能」「综合评估」是不同作业：分母、前置、脚本、报告都不同。
> 本文固定意图分类规则、范围声明、阶段计划与产物核验（R1–R9），避免靠临场理解决定「评什么」。
>
> 执行器：`scripts/eval_intent_router.py`（`--self-test`）。
> 配套：[report-modes.md](report-modes.md)（四套报告/四种模式）、
> [ui-analysis-precondition.md](ui-analysis-precondition.md)（S0）、
> [comparability-gate.md](comparability-gate.md)（可计分性）、
> [migration-parity.md](migration-parity.md)（功能三阶段对齐）。

## 0. 为什么需要意图路由

常见误路由及其后果：

| 误路由 | 后果 |
|---|---|
| 用户要「综合评估」，只跑了 UI | 漏掉功能分母；汇总报告功能维度被迫 N/A，结论不完整 |
| 用户只要「UI 还原度」，却跑了功能 | 用功能覆盖率冒充 UI 还原度；分母口径错位 |
| 用户只要「功能还原度」，却采了 UI 截图 | 浪费采集；UI 分被误读为功能结论 |
| 意图含糊（「评估一下」）直接开跑 | 范围未定，分母/报告无法审计 |

因此：**先定范围，再开工**。范围必须写进 `eval-config.json`，并由机器门禁核验。

## 1. 四种评估范围（scope）

| scope | 回答 | 必需产物 | 不评估的维度 |
|---|---|---|---|
| `ui` | UI 像不像？差异在哪？ | `metrics/ui-scores.json` + `report-ui.html` | 功能 / 代码质量（显式 N/A） |
| `functional` | 功能全不全？逐项判定？ | `functional/migration-eval.json` + `report-functional.html` | UI / 代码质量（显式 N/A） |
| `code-quality` | 代码健康与性能如何？ | 双端 `receipts/code-quality-*.json` + `report-code-quality.html`（单报告） | UI / 功能（显式 N/A） |
| `full` | 各维度结论 + 汇总 | 上述全部 + `report.html`（汇总），**默认四份报告**：UI / 功能 / 代码质量 / 汇总 | 无；各维度独立、互不加权 |

**禁止**：输出「UI + 功能综合总分」；用一个维度的分数替代另一个维度；
把范围外维度的产物当作本轮交付（除非显式 `run.allowExtraDimensions` 豁免）。

## 2. 意图分类规则（确定性，可机检）

`eval_intent_router.py --intent "<用户原话>"` 按关键词与否定/限定词分类：

| 信号 | 关键词示例 | 判定 |
|---|---|---|
| 仅 UI | `只/仅/单独` + UI；或明确要界面且排除功能 | `ui` |
| 仅功能 | `只/仅/单独` + 功能；或明确要功能且排除界面 | `functional` |
| 仅代码质量 | `代码质量/技术债/复杂度/重复代码/死代码` 且无 UI/功能信号 | `code-quality` |
| 综合 | `综合/全面/整体/都要/两者/两个维度/UI+功能/both/full`；或同时提到 UI 与功能且无「只/仅」；或代码质量与 UI/功能同时出现 | `full`（默认含代码质量，四份报告） |
| 泛指 | 只说「还原度/迁移评估/迁移效果」未指明维度 | `full`（`assumed=true`，须向用户确认） |
| 排除代码质量 + 其他维度 | `不要代码质量` 且同时要 UI 和功能或综合 | `ambiguous` → 先澄清（full 默认含代码质量，无「UI+功能」组合范围） |
| 无法识别 | 无维度信号、只表达排除项或只要求两个维度且排除其余项 | `ambiguous` → 先澄清，不开工 |

UI 信号：`ui / 界面 / 视觉 / 像素 / 截图 / 布局 / 样式 / 页面还原`。
功能信号：`功能 / 功能点 / 用例 / 埋点 / 行为等价 / feature / functional / 功能覆盖`。
代码质量信号：`代码质量 / 性能 / 技术债 / 可维护性 / 复杂度 / 重复代码 / 死代码 / 依赖环`。

**澄清优先**。分类命令返回 `needsConfirmation` 和 `reports`。含糊或推定时，报告列表为空，应先询问「只评 UI、只评功能、只评代码质量与性能，还是综合评估？」。未收到答复时，不生成执行计划。明确的单项请求无需追问。仅项目名或路径中的英文片段不作为范围依据。

## 3. 范围声明（eval-config）

```jsonc
{
  "run": {
    "evaluationScope": "functional",
    "intent": "评估模块迁移效果",
    "confirmedScope": "functional",  // 仅在用户明确答复后记录
    "allowExtraDimensions": false                  // 显式豁免范围外维度产物（默认 false）
  }
}
```

- `evaluationScope` 缺失或非法 → `BLOCKED`，不得开工。
- 原话清晰时，分类结果必须与 `evaluationScope` 一致。原话含糊或推定时，`confirmedScope` 必须是用户明确选择的范围且与 `evaluationScope` 一致。已有结构化范围且未提供原话的配置保持兼容。

## 4. 各范围的阶段计划（启动准确的评估内容）

`eval_intent_router.py --config ... --phase plan --emit-round eval-round.json`
生成 `round_runner.py` 兼容的阶段计划；`round_runner.py --round eval-round.json` 执行。

### 4.1 `ui`

```
s0-ui-analysis      ui_analysis_gate.py          S0 分析汇总/分型/映射
p1-target-source    target_source_gate.py        G1–G11+G7b 目标源码门槛
live-capture-anchor-probe live_capture_anchor_probe.py 锚选型核验（实拍轮，可选阶段）
live-capture-start-origin live_capture_start_origin.py P0.5 起点校准闭环（实拍轮，可选阶段）
p0-start-alignment  start_alignment_gate.py      SA1–SA9 起点校准（消费上两阶段回执）
fixture-typecheck  fixture_typecheck.py        fixture 数据契约类型校验（A4，可选阶段；FAIL 即中止采集）
live-capture-preflight live_capture_preflight.py 全量快速预检 + 双端对照表（W1，可选阶段）
live-capture-batch  live_capture_batch.py        双端批量稳定采集（实拍轮，可选阶段）
comparability       comparability_gate.py        可计分性（N/A 留分母）
ui-scores           ui_scores.py                 像素/状态/视频计分
report-ui           build_report_ui.py           统一 UI 报告（live/static/shell 同版式）
```

### 4.2 `functional`

```
static-alignment    static_alignment_round.py    census→inventory→枚举→锁→复判
functional-eval     functional_migration_eval.py 三率 + 功能报告
```

### 4.3 `code-quality`

```
code-quality-metrics-{source,target}  code_quality_metrics.py      每端各跑一次（--paths 指向各自仓库）
perf-baseline         perf_baseline.py             设备侧性能（可选；会 force-stop 宿主，设备空闲时再跑）
report-code-quality   build_report_code_quality.py 代码质量与性能报告（单报告，隐藏跨入口）
```

### 4.4 `full`

`ui` 全部阶段 + `functional` 全部阶段 + `code-quality` 全部阶段 + `report-summary`
（`build_report_parity.py --mode summary`）。**代码质量默认纳入**，不以声明 `codeQuality`
段为前提；汇总只读取同一轮明细产物，不重算分母。汇总最后生成（读取明细报告存在性做相对链接）。

> S0（UI 分析汇总）是 `ui` / `full` 的前置；`functional` 不要求 S0，但要求功能分母基线
> （census/inventory/枚举收敛）。范围不同，前置不同，不得互相套用。

### 4.5 由计划生成模板报告

备好所选范围的输入后，运行 `python3 scripts/eval_intent_router.py --config eval-config.json --phase report`。入口重新检查计划，仅执行 `plan.templates` 中列出的生成阶段。功能阶段同时计算功能指标。生成完毕自动执行交付核验。可用 `--phase verify` 单独复核。

`receipts/eval-intent-report.json` 记录生成状态、模板路径、模板与报告的 SHA-256、文件路径及失败原因。计划阻断时不会生成 HTML。生成后证据不足仍返回 `BLOCKED`，已有 HTML 仅作诊断。禁止另写 HTML 或重命名其他报告绕过检查。

## 5. 机器门禁（R1–R9）

`eval_intent_router.py --config ... --phase verify` 核验：

| # | 检查 | 判据 | 违反语义 |
|---|---|---|---|
| R1 | 范围声明 | `run.evaluationScope ∈ {ui,functional,full,code-quality}` | 缺失/非法 → BLOCKED |
| R2 | 意图一致 | 明确分类或澄清后的选择与声明范围一致 | 冲突 → BLOCKED |
| R3 | 必需产物 | 按范围列出产物均存在（full 含代码质量四件套） | 缺失 → BLOCKED（不得宣称该维度已评估） |
| R4 | 维度隔离 | 范围外维度产物不存在，或显式 `allowExtraDimensions` | 混入 → BLOCKED |
| R5 | 模板与互链 | 模板固定结构匹配、占位符已填充，链接解析到实际文件。 `full` 四份报告两两互链；单独评估明细报告整块隐藏跨入口 | 缺互链/残留入口 → BLOCKED |
| R6 | 阶段一致 | 阶段计划与范围匹配（ui 不含功能阶段，反之亦然） | 错位 → BLOCKED |
| R7 | 计划可执行 | 声明功能维度时，本配置含 `functional.migrationEval.fp/tc/trk` 或 `run.functionalConfig` | `plan` 缺失 → BLOCKED；`verify` 仅告警 |
| R8 | 采集 Hook | 启用时核对采集请求与工具，交付时检查回执 | 缺失或不一致 → BLOCKED |
| R9 | 目标模块交付物 | 声明 `ends.target.requiredFiles` 时，每一项须匹配项目内的非空文件 | 缺失或无效 → BLOCKED，未声明时披露跳过 |

`plan` 阶段校验 R1、R2、R6 至 R9，`verify` 阶段校验全部。R9 在解析采集请求前执行，失败时不生成执行计划。启用 R9 的轮次在执行首步重新检查文件，防止计划生成后源码变化导致空跑。
`PASS` 只证明**路由与产物齐备**，不证明还原度达标；达标仍由各维度阈值/门禁判定。

> R5 与报告生成顺序解耦：明细报告的互链按 `run.reports` 声明生成，不依赖目标文件当时是否
> 已存在（满轮四份报告生成时点不同，按存在性渲染会让先出的写成 `未生成 · N/A`）。文件是否
> 齐全由 R5 在 `verify` 时统一核验，缺失即 BLOCKED，不会以「完成」形态带死链交付。
> R7 针对多配置轨道：功能配置只在另一份文件里时，本计划执行到 `functional-eval` 会无输入，
> 需在 `run.functionalConfig` 指明或把 `functional.migrationEval` 并入本配置。

## 6. 报告义务（按范围）

- 报告元数据行必须显示 `评估范围`（ui / functional / full / code-quality），便于追溯本轮到底评了什么。
- 报告集合（`reports_for`）：`ui`→#1；`functional`→#2；`code-quality`→`report-code-quality.html` 单份；
  `full`→**默认四份**：#1 + #2 + 代码质量报告 + 汇总（代码质量不以声明为前提，`run.reports` 只覆写文件名）。
  跨报告入口只在 `full` 出现并按 `run.reports` **声明**渲染（不按文件是否存在，避免先出的报告把后出的写成 N/A）；
  存在性由 R5 核验，缺链即 BLOCKED。
- 未评估的维度显式 `N/A + 原因`（「本轮未评估 · 见独立报告」），不用另一维度分数替代。
- `full` 的汇总报告顶部「维度总览 / 明细报告」给出 #1 / #2 跳转，代码质量明细经右上角「其他报告」入口跳转；任一缺失显式 N/A。
- 禁止「A+B 综合总分」；各维度独立成章、互不加权。

## 7. 检查清单

- [ ] 开工前已用 `--intent` 分类，`ambiguous` 已澄清、`assumed` 已确认。
- [ ] `run.evaluationScope` 已声明且与意图一致（R1/R2）。
- [ ] 阶段计划与范围匹配，未混入另一维度阶段（R6）；声明功能维度时本配置功能输入齐备（R7）。
- [ ] 必需产物齐备；范围外产物未混入或已显式豁免（R3/R4）。
- [ ] `full` 四份报告两两互链（R5）；单独评估跨入口整块隐藏。
- [ ] 报告元数据显示评估范围；未评估维度 N/A + 原因；无综合总分。
