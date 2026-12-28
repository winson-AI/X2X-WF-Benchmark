# X2X Migration · 通用跨端迁移

用 [metricPolicy.coverage](x2x-migration/x2x-migration-orchestrator/references/fidelity-checks.md) 从源端检查点展开工程指标。交互覆盖检查源端动作前后及临时控件。可给单个状态追加更严格的阈值。即使整体偏差变小，也会检查其他状态是否退化。可分别采样源端和目标端，先核实源端稳定性，再要求同一目标构建每次运行都达标。结合[历史候选和修复效果](x2x-migration/x2x-migration-orchestrator/references/assessment.md)检查跨轮次退化。整体评估列出每条路径的必测指标、超限量与建议动作，交付时逐项复核同一轮正式测量。

在用例或分片路径中按需设置[验收指标与阈值](x2x-migration/x2x-migration-orchestrator/references/fidelity-checks.md)。按源端运行证据定位每个超限状态，核对修复任务和对应的生产源码片段。修改目标代码并重建预览，再用原路径逐项复验。采样提前失败时保留已知缺陷及完整补采要求。

将指定功能从源工程迁移到目标工程。语言、框架、运行设备与工具由项目配置选择。同一组场景贯穿源端实测、OpenSpec、测试设计、生成、复验与审计。

[编排入口](x2x-migration/x2x-migration-orchestrator/SKILL.md) · [运行与配置](GUIDANCE.md) · [能力边界](CAPABILITIES.md) · [插件协议](x2x-migration/x2x-migration-orchestrator/references/protocol.md)

## 安装后从技能路径启动

公共包发布后，在使用方项目运行 `npm install @winson_ai/x2x-migration`。本地安装可运行 `npm install /path/to/X2X-WF-Benchmark/skills-x2x-migration`。迁移依赖同作用域的 x2x-eval。执行 `npx --no-install x2x-skills install` 和 `npx --no-install x2x-skills doctor` 注册并核对 15 个技能。源码开发先在仓库根目录执行 `npm ci`。

宿主提供已安装的 x2x-migration-orchestrator 技能目录 ENTRY。使用项目配置文件 PROFILE 运行下列命令。安装器可以只复制各个技能目录，无需保留仓库、示例或包根。

```bash
python3 "$ENTRY/scripts/x2x.py" route "$PROFILE"
```

```mermaid
flowchart TD
    A[宿主技能路径] --> B[编排入口与规则]
    P[项目配置] --> B
    B --> C{所需知识技能可用}
    C -->|缺失| D[提示用户授权]
    D -->|同意| E[安装并重新发现]
    E --> B
    D -->|未授权| F[暂停迁移]
    C -->|已安装| G[校验索引并按主题加载]
    G --> H[双端环境与迁移流程]
```

内置资料存放在 x2x-knowledge-manager 技能内。默认按同级目录定位，也支持宿主指定的技能目录、SKILL.md 路径和多根目录。详见[安装架构、授权交互和自定义知识技能](x2x-migration/x2x-migration-orchestrator/references/skill-routing.md)。

## 迁移工作流

先核对要迁哪些行为，再选执行方式。用[执行适配器](x2x-migration/x2x-migration-orchestrator/references/skill-routing.md)绑定端侧知识和实测能力。对含系统状态栏的画面，冻结[应用内容区域](x2x-migration/x2x-migration-orchestrator/references/fidelity-checks.md)，按同一坐标复核截图、录屏取帧和组件差异。已有运行轨迹时，可[从源端事件生成路径并复验修复](x2x-migration/x2x-migration-orchestrator/references/event-path.md)。人工规格、用例、设计稿和项目规则均可选。已有资料优先核实并复用，缺少业务预期时结合源码和源端实测补齐。

```mermaid
flowchart TD
    A[核对双端工程范围与资料] --> B[源端入口与依赖]
    A --> C[目标复用与保护]
    B --> Q[从源端 DOM 事件与相邻帧生成候选路径]
    Q --> D[核实入口并结合知识与先验起草规格和用例]
    C --> D
    D --> E{可执行且覆盖充分}
    E -->|缺少预期| X[explore 采集源端及组件清单并复核草稿]
    X --> D
    E -->|条件或分支待核实| F[补齐分析缺口与业务输入并实测分支和写入对象]
    F -->|命中符合预期| D
    F -->|与推断冲突| Y[保留原实测并复核替代输入]
    Y --> D
    E -->|可执行| G{执行方式}
    G -->|run| H[实测源端后冻结，在副本生成]
    G -->|slices| I[实测规划路径后冻结，逐片实施复验]
    H --> J[核对执行身份、调用先后、逐次写入与三维证据]
    I --> J
    J --> EV{x2x-eval 逐样本核验源端契约}
    EV -->|满足| K{验证与独立审计}
    EV -->|差异或缺证| L
    K -->|实现或证据问题| L[按原样本修复或补采]
    L -->|实现差异| R[对照源端源码、截图、DOM 与事件调整目标代码]
    R --> S[重新构建、预览与原路径回放]
    S --> J
    L -->|预算内补证| J
    L -->|单次失败可恢复且已复核新策略| H
    L -->|停滞或超限| M[归档并重新规划]
    K -->|范围变化| N[复核双端差量与受影响分片]
    P -->|范围变化| N
    N --> A
    K -->|通过| O[PASS 或 COMPLETE]
    O --> P[复核范围、证据和未测项]
    P -->|待补证或有差异| Q{复测是否解决原问题}
    Q -->|首次或已消除部分问题| G
    Q -->|原问题均未解决| R[诊断并补强检查或重新规划]
    R -->|补强后有预算| G
    R -->|预算耗尽| M
    P -.后续任务选用受审经验.-> D
```

沿同一输入和操作路径分别核对 UI 视觉、DOM 或等价结构树的布局、Path 功能交互。纯逻辑任务说明界面维度不适用的依据。图中回路包括宿主和人工操作。一次运行中只能在冻结范围和重试预算内修复。需要改范围时先归档，按新范围重新规划。报告及经验候选不会自动改写计划或验收结果。

| 入口 | 适用条件 | 交付判定 |
|---|---|---|
| `x2x.py run` | 项目提供可信的生成、执行、比较和审计插件 | 冻结范围内 PASS |
| `x2x.py slices` | 宿主分配角色，按 DAG 推进分片，支持中断和恢复 | 全量回归与独立审计后 COMPLETE |

详见[分片使用手册](x2x-migration/x2x-migration-orchestrator/references/slices.md)。可选的移动适配器由正式技能携带。示例目录只提供教程和参考适配器，测试目录提供输入与回归用例。

## 使用完整包预览示例

在包根目录执行 `python3 x2x-migration/x2x-migration-orchestrator/scripts/x2x.py route examples/mobile/route.json --query Button`。查看两端的技术栈、文档、环境和缺口。正式运行自动选路，详见[路由手册](x2x-migration/x2x-migration-orchestrator/references/skill-routing.md)。

## 双端过程目录

通用运行器支持 `run "$PROFILE" --workspace "$WORK"`。路由预览会显示 artifactPair，实际执行会在方向目录下再创建独立的运行目录。已有 --out 参数继续指定完整路径。[目录规则和证据位置](x2x-migration/x2x-migration-orchestrator/references/artifacts.md)中包含两种模式的区别。具体名称见[示例对照表](examples/README.md)。

## 单次运行如何复测

迁移前用 `python3 -B "$ENTRY/scripts/x2x.py" plan "$PROFILE"` 只读盘点双端工程。按[双端理解与迁移规划](x2x-migration/x2x-migration-orchestrator/references/planning.md)核对入口、目标复用方案、人工需求、知识依据和分片顺序。配置 `planning` 后，单次运行与分片控制器从同一组事实派生规格和测试义务。

```mermaid
flowchart TD
    A[构建并采集源端] --> B{独立预期与实测一致}
    B -->|冲突| C[保留冲突，阻塞或请求决策]
    B -->|一致| D[冻结规格、用例与基线]
    D --> E[按目标决策生成或复用实现]
    E --> F[构建目标端并全量回放]
    F --> G{证据可比且检查通过}
    G -->|不可比| H[保留缺口并阻塞]
    G -->|实现差异| I[定位差异，核对重试条件]
    G -->|通过| J{独立审计}
    J -->|退回| K{退回原因}
    K -->|仅缺目标端证据| L[保留实现，核对重试条件]
    L -->|可重试| F
    K -->|需改实现| I
    I -->|可重试| E
    I -->|停滞或超限| M[NEEDS_REPLAN]
    L -->|停滞或超限| M
    M -->|恢复记录可用且已复核新策略| A
    H -->|恢复记录可用且已排除阻塞| A
    K -->|遗漏测试或范围| M
    K -->|源端缺证或环境不可用| H
    J -->|无遗留且原件核验通过| P[PASS]
    P --> Q{联合评估仍有未核实的调用差异}
    Q -->|有且证据有效、原预算充足| A
    Q -->|修复证据失效| H
    Q -->|有且原预算耗尽| R[重新规划]
    Q -->|无| S[继续核对覆盖范围与工程回归]
```

按[审计问题分流](x2x-migration/x2x-migration-orchestrator/references/audit-findings.md)决定下一步。返回阻塞或需要重新规划时，保留旧目录，按[联合评估](x2x-migration/x2x-migration-orchestrator/references/assessment.md)核对恢复资格和剩余预算，使用新目录重新实测。分片模式的恢复、变更和终审退回见[控制命令](x2x-migration/x2x-migration-orchestrator/references/slices.md)。

### 覆盖检查与复测

以源端实测为准。按业务输入逐项核验，跨调用的数据依赖须由两端实测支持。纠偏失败时保留历史并追加不同输入。相同输出可能来自不同分支、预置结果或漏掉的状态写入。按[迁移规划](x2x-migration/x2x-migration-orchestrator/references/planning.md)核实分支路径和副作用，按[逐步取证](x2x-migration/x2x-migration-orchestrator/references/action-evidence.md)检查同一动作前后的状态。交付前同时检查 `scope.effectCoverage` 和未关闭的 `repairBudget`。

通过[源码检查与原样本复测](x2x-migration/x2x-migration-orchestrator/references/evidence.md)核对用例遗漏、裁剪宿主差异、可见操作及业务副作用。每个失败样本可追溯到冻结输入和原始证据。单次运行和分片验证共用专项检查。使用分片时，请按协议核对哪些观测由控制器复算，哪些由项目命令验证。

使用 `preflight` 核对[样本来源与分支条件](x2x-migration/x2x-migration-orchestrator/references/scenario-inputs.md)，并按端查看[字段采集缺口](x2x-migration/x2x-migration-orchestrator/references/field-checks.md)。运行后通过[跨状态对账](x2x-migration/x2x-migration-orchestrator/references/runtime-coverage.md)查找未触发的入口和未到达的页面。需要调试布局时，可用[组件试调](x2x-migration/x2x-visual-aligner/references/visual-preview.md)比较本次候选帧。试调需要 Pillow，正式验收仍按原范围独立执行。

冻结前查看[用例质量](x2x-migration/x2x-migration-orchestrator/references/case-quality.md)，区分重复场景和待核实预期。通过[实现追踪](x2x-migration/x2x-migration-orchestrator/references/implementation-trace.md)把源码事实、目标代码与实测字段相连。跨路径验证同一产物时使用[构建分组](x2x-migration/x2x-migration-orchestrator/references/build-groups.md)。[场景复盘](x2x-migration/x2x-migration-orchestrator/references/scenario-retrospect.md)单独统计初次通过、修复和退化。

跨端界面按[知识路由](x2x-migration/x2x-migration-orchestrator/references/skill-routing.md)注入采集指南。以源端组件清单补齐[布局与状态检查](x2x-migration/x2x-migration-orchestrator/references/fidelity-checks.md)，核对各步新增、消失和变化的节点。

从[运行时入口](x2x-migration/x2x-migration-orchestrator/references/runtime-coverage.md)反查未测控件。对连续操作启用[逐步取证](x2x-migration/x2x-migration-orchestrator/references/action-evidence.md)，对独立采集器启用[同次观测核对](x2x-migration/x2x-migration-orchestrator/references/observation-sources.md)。交付前运行[证据复核](x2x-migration/x2x-migration-orchestrator/references/delivery-review.md)，按路径查看失效原因和补证建议。

按业务需要冻结[运行会话](x2x-migration/x2x-migration-orchestrator/references/runtime-session.md)、[视觉与语义布局](x2x-migration/x2x-migration-orchestrator/references/fidelity-checks.md)和[连续触发窗口](x2x-migration/x2x-migration-orchestrator/references/path-windows.md)。两种执行模式均逐项核对真实执行与原始证据。按[审计问题](x2x-migration/x2x-migration-orchestrator/references/audit-findings.md)复验修复后，通过 [assess](x2x-migration/x2x-migration-orchestrator/references/assessment.md) 生成整体评估、补证清单和待人工复核的经验候选。

## 双端浏览器验证

界面示例默认使用 auto。命令行 Playwright 无法启动时，运行器自动向 Computer Use 宿主请求双端重采，保留原失败原因。宿主缺失或证据不全时返回 BLOCKED。已有配置沿用原执行方式。详见[验证流程、插件接入与排查](x2x-migration/x2x-migration-orchestrator/references/browser-verification.md)。

## 选择入口

| 场景 | 起点 | 可直接验证的内容 |
|---|---|---|
| 首次试跑 | [金额计算](tests/fixtures/price/profile.json) | Python → JavaScript，记录差异、按本地规则重新生成、独立复测 |
| 界面控件 | [数量按钮](tests/fixtures/counter/profile.json) | HTML → Web Components，复用 SVG，采集交互前后截图、DOM、参数与计数，支持命令行 Playwright 与内置浏览器自动切换 |
| 接入新工程 | [插件协议](x2x-migration/x2x-migration-orchestrator/references/protocol.md) | 分别配置双端适配器、生成器、知识库与验收策略 |
| 更多迁移方向 | [示例目录](examples/README.md) | 参考不同框架、交互方式和工程规模下的适配方式 |

在本包根目录运行以下命令。需要 Python 3.9+ 和 Node.js 18+，逻辑示例无需安装依赖。

```bash
G=x2x-migration/x2x-migration-orchestrator
D=$(mktemp -d)
PROFILE=$(python3 -B examples/adapters/prepare.py price "$D/project")
python3 -B "$G/scripts/x2x.py" preflight "$PROFILE"
python3 -B "$G/scripts/x2x.py" check "$PROFILE"
python3 -B "$G/scripts/x2x.py" run "$PROFILE" --out "$D/price"
cat "$D/price/result.json"
python3 -B "$G/scripts/x2x.py" assess "$D/price" --out "$D/report"
cat "$D/report/assessment.md"
```

本例只验证金额逻辑。报告中 UI 和 DOM 可为 `N/A`，未配置源码覆盖时范围为 `UNKNOWN`。即便所有冻结用例通过，也要单独复核项目范围。见[报告判读](x2x-migration/x2x-migration-orchestrator/references/assessment.md)。

全套离线回归执行 `npm test`。仅验证独立安装时执行 `npm run test:installed`，测试会把正式角色复制到新目录，使用独立项目验证分片、恢复、全量复验和审计。运行结果保存在指定新目录中，示例不会覆盖原工程。真实迁移需为项目提供可信的适配器及可执行环境。通用技能保留在 `x2x-migration/` 下，可按宿主约定分别安装 13 个角色目录。编排入口携带规则，知识管理角色携带索引与正文。安装后的运行不依赖包根目录、Git 或示例。

界面迁移可按端声明 [DOM 采集能力](x2x-migration/x2x-migration-orchestrator/references/skill-routing.md)，用 [组合组件语义字段](x2x-migration/x2x-migration-orchestrator/references/fidelity-checks.md) 对齐不同技术栈。按源端实际执行路径复核未映射组件和不可观测区域，复测所有适用维度。

混合工程可按[模块、用例和状态路由知识](x2x-migration/x2x-migration-orchestrator/references/skill-routing.md)，用[执行探针](x2x-migration/x2x-migration-orchestrator/references/protocol.md)核实能力。列表复用和页面跳转按[源端业务身份](x2x-migration/x2x-migration-orchestrator/references/fidelity-checks.md)复验。补充采集知识后按[评估手册](x2x-migration/x2x-migration-orchestrator/references/assessment.md)接续。

## 真实工程复验

[执行与验收契约](x2x-migration/x2x-migration-orchestrator/references/live-verification.md)说明如何绑定双端设备与构建、审查源端局部渲染波动、按动作检查业务集合，并在源码复验时保护已恢复的业务行为。

## 必需评估

每轮按源端范围调用 x2x-eval，核对 UI、DOM、Path 的状态与步骤覆盖，按显式目标追加源码修复、构建预览和多样本复验。详见[必需评估与迁移复验](x2x-migration/x2x-migration-orchestrator/references/optional-evaluation.md)。
