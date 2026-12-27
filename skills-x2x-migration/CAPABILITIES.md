# X2X 能力与扩展边界

源端重复采样按确定性一致性检查，不自动估算容差。指标扩展使用有摘要的声明式定义，在同一实测样本内计算。工程策略覆盖声明的画面、组件和动作检查点，交互覆盖逐帧核对源端实测节点，时序组件保留逐状态实测值，按出现状态的最大偏差验收，支持初始状态和指定动作后的独立阈值。指标分别记录来源和最优值，目标重复测量取最大偏差，部分采样只用于诊断。已确认的超限进入修复任务，同时保留补采义务。各状态独立核对有效改善，退化和新增失败优先处理。历史候选按路径和计划采样次数保留完整指标组合，源码变更需重新构建并按原样本独立复核。新增指标先核对可复用的历史原件。可测性恢复、数值改善与修复预测分开评价，工程级验收不能拼接不同轮次的局部最佳值。

[指标契约](x2x-migration/x2x-migration-orchestrator/references/fidelity-checks.md)支持指定区域、录屏采样帧、布局组件和动作检查点。项目知识可指导选择阈值和采集适配器。控制器独立计算偏差，原有精确比较、业务断言和审计仍须通过。

## 事件路径与原样本复验

[事件路径协议](x2x-migration/x2x-migration-orchestrator/references/event-path.md)连接源端运行记录、逐步结构、触发间隔和业务对象。端侧适配器提供实际采集和重放，编排器按任务注入知识并核验双端证据。实现失败回到目标代码修复，重建后按原路径独立复验。

[执行探针](x2x-migration/x2x-migration-orchestrator/references/skill-routing.md)将技术栈资料与已授权的构建、运行和采集适配器关联。源端行为可对账到已有测试、任务和依赖分片。[内容区比较](x2x-migration/x2x-migration-orchestrator/references/fidelity-checks.md)将失配像素定位到源端组件。按已解析的生产源码位置修复目标实现，再用新构建预览并正式回放。

## 角色分工

| 阶段 | 技能 | 交接依据 |
|---|---|---|
| 编排 | [Orchestrator](x2x-migration/x2x-migration-orchestrator/SKILL.md) | 范围、执行策略、尝试预算、最终状态 |
| 知识查询 | [Knowledge Query](x2x-migration/x2x-knowledge-query/SKILL.md) | 双端技术条件、任务主题、可用资料和待核实项 |
| 知识管理 | [Knowledge Manager](x2x-migration/x2x-knowledge-manager/SKILL.md) | 索引、资料摘要、适用条件、冲突与受审经验 |
| 理解 | [Source Analyst](x2x-migration/x2x-source-analyst/SKILL.md) | 存量资料、源端运行记录、代码与界面定位 |
| 能力映射 | [Capability Mapper](x2x-migration/x2x-capability-mapper/SKILL.md) | 核对源端行为与目标端候选，记录建项、复用、适配或新增的依据 |
| SDD | [Spec Designer](x2x-migration/x2x-spec-designer/SKILL.md) | OpenSpec 需求、设计与任务 |
| TDD | [Test Designer](x2x-migration/x2x-test-designer/SKILL.md) | 输入、动作、预期、异常和边界用例 |
| 实现 | [Target Implementer](x2x-migration/x2x-target-implementer/SKILL.md) | 复用决策、目标代码、用例与文件映射 |
| 复验 | [Test Validator](x2x-migration/x2x-test-validator/SKILL.md) | 实际运行和逻辑、API、交互断言 |
| 界面 | [Visual Aligner](x2x-migration/x2x-visual-aligner/SKILL.md) | 前后截图、树、组件参数和资源证据 |
| 归因 | [Diagnostician](x2x-migration/x2x-migration-diagnostician/SKILL.md) | 差异位置、影响范围、下一轮修复建议 |
| 决策 | [Escalation](x2x-migration/x2x-migration-escalation/SKILL.md) | 冲突、授权和恢复条件 |
| 审计 | [Auditor](x2x-migration/x2x-migration-auditor/SKILL.md) | 覆盖、回归、变更边界与退回项 |

## 从迁移目标选择检查

| 迁移对象 | 需要核实的证据 | 不能据此推断的结论 |
|---|---|---|
| 逻辑库、接口或服务 | 相同输入、返回值、异常、调用参数、次数与副作用。按需提供服务和数据复位 | 构建成功不能证明业务行为。没有界面的场景说明 UI 和 DOM 不适用的依据 |
| 页面、单步与连续交互 | 同一初态、动作接收者、每步状态、布局与业务事件。根据冻结规则增加关键区域和动态帧 | 首尾截图不能证明中间动作、导航或请求正确，也不能代表视口外内容 |
| 增量迁移 | 目标符号与调用点、保护范围、已知消费者的回归用例、合并后全量验证 | 同名符号不能证明语义等价，已列消费者不能代表所有动态调用方 |
| 整体交付 | 对照需求、源码事实、分支实测、未归属文件、执行路径和未销项问题，复核副作用证据和跨状态延续的修复预算 | 冻结范围通过不能推断未声明的业务已迁移 |

[规划预览](x2x-migration/x2x-migration-orchestrator/references/planning.md)负责暴露缺口。项目适配器实际解析、建项、生成和运行。宿主核实角色独立性、执行环境和原始证据。控制器依据冻结条件核验回执并约束状态转换。

## 插件分界

通用控制器固定执行顺序、冻结、证据检查、差异反馈与退出条件。各适配器按[协议](x2x-migration/x2x-migration-orchestrator/references/protocol.md)交换 JSON。不同迁移方向可独立替换下表中的实现。

| 扩展点 | 包内能力 | 项目侧接入 |
|---|---|---|
| 源端与目标端 | 两端独立的准备、构建、运行、观察和分析接口 | 构建系统、设备驱动、模拟器、预览、代码图或语言服务 |
| 迁移规划 | [双端盘点与规格设计](x2x-migration/x2x-migration-orchestrator/references/planning.md)、源端探索、条件与分支补测、依赖分片、先验冲突检查、复用与保护范围核验 | 给出迁移边界，核实实际能力与业务预期，按项目提供建项及验证命令 |
| 源码覆盖 | [源文件依赖与行为查漏](x2x-migration/x2x-source-analyst/references/coverage.md)、宿主对照、候选用例与归属检查 | 指定入口与必查事实，补充项目解析器、动态分支和排除依据 |
| 框架转换 | 算术表达式转换、控件事件迁移样例 | 语言转换器、组件库、模型或工程专用生成器 |
| 知识与文库 | [双端路由](x2x-migration/x2x-migration-orchestrator/references/skill-routing.md)、语言与框架规则、方向映射、按主题检索和外部快照冻结 | 按项目版本选择框架文档、组件目录、API 和私有库。冲突以经核实的业务资料为准 |
| 浏览器 | [命令行与 Computer Use 自动降级](x2x-migration/x2x-migration-orchestrator/references/browser-verification.md)、本地预览、前后双帧稳定性检查、真实图标摘要 | 提供项目控件绑定、具备内置浏览器权限的宿主或外部采集钩子 |
| 验收 | 结构化值和 PNG 或 JPEG 摘要比较，逐项归因 | 提供真实资源引用、调用轨迹、设备截图。录屏需另配采集及语义比较器 |
| 交互与业务 | [可见操作检查](x2x-migration/x2x-visual-aligner/references/evidence.md)、[原始业务事件](x2x-migration/x2x-test-validator/references/behavior-evidence.md)、导航到达和同次采集身份 | 提供完整运行树、探针窗口、实测参数和构建依据 |
| 样本和观测 | [绑定外部样本与检查分支](x2x-migration/x2x-migration-orchestrator/references/scenario-inputs.md)、[双端预检和字段重算](x2x-migration/x2x-migration-orchestrator/references/field-checks.md) | 提供脱敏数据、字段白名单、输入消费记录和可观测能力 |
| 测试设计 | [断言依据和重复用例检查](x2x-migration/x2x-migration-orchestrator/references/case-quality.md) | 标明可核实的独立预期，解释不同输入下相同的断言 |
| 实现追踪 | [源码事实、数据流和目标片段核对](x2x-migration/x2x-migration-orchestrator/references/implementation-trace.md) | 声明实现位置、复用依据和结果字段，复核语义 |
| 交付产物 | [同组构建一致性](x2x-migration/x2x-migration-orchestrator/references/build-groups.md) | 声明同一交付范围，提供实际加载及独立审计的产物 |
| 动作与状态 | [逐步执行核验](x2x-migration/x2x-migration-orchestrator/references/action-evidence.md)与[运行时入口反查](x2x-migration/x2x-migration-orchestrator/references/runtime-coverage.md) | 声明每步接收者和预期，采集相邻状态，复核动态入口遗漏 |
| 观测关联 | [同次观测与冲突检查](x2x-migration/x2x-migration-orchestrator/references/observation-sources.md) | 按端保存探针原件，声明可比较的业务值 |
| 运行会话 | [入口、初态、检查点与复位](x2x-migration/x2x-migration-orchestrator/references/runtime-session.md) | 提供设备或服务的探测、构建、部署、读回和释放能力 |
| UI 与 DOM | [整屏、区域、动态帧与语义组件](x2x-migration/x2x-migration-orchestrator/references/fidelity-checks.md) | 视觉检查按需使用 Pillow，提供真实帧、录屏比较器和可核对的树 |
| 连续业务路径 | [多个触发窗口](x2x-migration/x2x-migration-orchestrator/references/path-windows.md) | 每一步保留实际操作、事件标识、时间与状态 |
| 审计与复验 | [问题销项与分流](x2x-migration/x2x-migration-orchestrator/references/audit-findings.md) | 按原条件重新实测并提交独立复审依据 |
| 评估与反馈 | [联合报告与受审经验](x2x-migration/x2x-migration-orchestrator/references/assessment.md) | 核对实际调用归属、范围差量和用例通过情况，确认经验的适用条件与反例 |
| 交付复核 | [证据时效与补证清单](x2x-migration/x2x-migration-orchestrator/references/delivery-review.md) | 确认当前文件，按路径补证，保留历史结论 |
| 复盘 | [场景结果与修复效果](x2x-migration/x2x-migration-orchestrator/references/scenario-retrospect.md) | 核实原始证据与变化原因，保留不完整历史的未知项 |
| 诊断 | [跨状态覆盖与导航](x2x-migration/x2x-migration-orchestrator/references/runtime-coverage.md)、[局部视觉试调](x2x-migration/x2x-visual-aligner/references/visual-preview.md) | 绑定动作现场，按当前候选构建刷新目标帧，保留全量验证 |
| 迭代 | [原样本复测](x2x-migration/x2x-migration-orchestrator/references/evidence.md)、按输入归因、跨轮预算、独立审计命令 | 根因分析、修复策略、审计身份隔离和人工决策界面 |
| 分片与恢复 | [分片控制器](x2x-migration/x2x-migration-orchestrator/references/slices.md)处理依赖图、冻结、状态序号、恢复、重开、全量验收和审计绑定 | 宿主安排执行身份、运行项目命令并保存原始证据 |

## 交付前核对

1. 沿需求、源码位置、冻结用例、实现文件和双端观测逐项核对。说明排除项、未知项和缺失原件。
2. 核对图标、图片、字体、文案及资源变体的实际消费位置。发生转换时保留原件、转换依据和双端摘要，拒绝占位资源。
3. 核对组件类型、默认值、单位、间距、层级、状态、可访问性与事件。核对接口的请求、响应、错误、顺序和副作用。对同一运行核对前置分支、每步前后状态和写入结果。保留源端合法的幂等行为，排查目标端提前带入结果的情况。
4. 读取[联合评估](x2x-migration/x2x-migration-orchestrator/references/assessment.md)，按实际检查记录复核每个适用维度。设备缺失、基线无效、输入不可比时保留未验证状态。诊断评分与报告建议不授予交付资格。

## 真实工程复验

[执行与验收契约](x2x-migration/x2x-migration-orchestrator/references/live-verification.md)说明如何绑定双端设备与构建、审查源端局部渲染波动、按动作检查业务集合，并在源码复验时保护已恢复的业务行为。

稳定采集按状态、时间和连续帧校验，物理动作与原生路径逐步绑定。单工程 CLI 可核验构建部署凭据，并按预设指标规则在隔离副本修改目标源码后重测。平台驱动、构建工具和允许的候选修改由项目注入。详见[协议](x2x-migration/x2x-migration-orchestrator/references/protocol.md#真实设备的稳定采集与控制器修复)。

移交独立评估（`x2x-eval`）时，可通过 `scripts/eval_handoff.py` 导出 `x2x.handoff/v1` 清单，校验双端 XYWH 视口、截图尺寸与文件摘要，保留实际动作的步骤、接收者和时钟原点，透传 `stateBucket` 远端受控态分桶与 `actionTimeline` 录屏时间线。详见[跨技能评估交付契约](x2x-migration/x2x-migration-orchestrator/references/protocol.md#跨技能评估交付契约x2xhandoffv1)。

[指标对账](x2x-migration/x2x-migration-orchestrator/references/metric-plan.md)按源端冻结的状态和动作定位 UI、DOM、Path 的差异。像素一致率与误差指标分别按收益和误差方向判界，原生验证仍须逐项完成。

## 可选评估

支持单次与分片模式自动交付原生观测，按 UI、DOM、Path 定位差异，按初始、动作后和指定步骤对账。按目标和状态归并重复失败，跟踪源码调整、构建复采、补证、退化和最终复验。详见[可选评估与迁移复验](x2x-migration/x2x-migration-orchestrator/references/optional-evaluation.md)。
