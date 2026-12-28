# @winson_ai/x2x-eval

用同一组输入比较两个实现，定位界面、功能、埋点和代码质量差异。适用于跨框架迁移、重构验收、版本回归和已有证据复核。`source` 表示基线，`target` 表示待评实现，两端的技术栈、数据格式与采集方式分别配置。

[操作手册](GUIDANCE.md) · [环境依赖](x2x-eval/dependencies.yaml) · [技能入口](x2x-eval/SKILL.md) · [配置示例](x2x-eval/config/eval-config.example.json) · [配置契约](x2x-eval/config/eval-config.schema.md)

## 包含技能

| 技能 ID | 入口 | 职责 |
|---|---|---|
| `x2x-eval` | `x2x-eval/SKILL.md` | 选择评估范围、核对证据、计算分项指标、生成报告并检查交付完整性 |
| `x2x-capture` | [采集入口](x2x-capture/SKILL.md) | 根据评估请求准备设备与应用，按状态获取截图、录屏、界面树和操作证据 |

迁移工作流依赖 [必需评估协议](x2x-eval/references/cross-skill-handoff.md)，还可通过[独立评估入口](x2x-eval/references/metric-plan.md#附加测量入口)探测当前可用能力，用冻结的源端计划逐轮复测 UI、DOM 和 Path。结果保留失败与缺证原因，供调用方安排修复和复验。单独评估无需安装迁移技能。

已有证据可直接评估。需要新增证据时，`x2x-eval` 根据状态清单生成请求，调用 `x2x-capture` 或项目自定义 Hook。两端可独立选择采集方式。参见[采集协议](x2x-eval/references/capture-hook.md)和[配置示例](x2x-eval/config/capture.example.json)。

## 工作流

| 阶段 | 输入 | 过程 | 产出 |
|---|---|---|---|
| 1. 确定范围 | 两端项目或证据目录、版本、评估目标 | 确认比较方向，选择评估维度，检查配置与工具 | `eval-config.json`、`receipts/eval-intent-plan.json` |
| 2. 建立基线 | 代码、页面状态、功能清单、共享数据 | 映射组件和功能，确定应评总数、排除项及依据 | 组件映射、状态矩阵、功能点与用例清单 |
| 3. 取得证据 | 两端实现、已采集产物或采集工具 | 按需采集或导入，核对输入摘要、实际消费、视口和交互前后状态 | 截图、节点树、事件记录、绑定证明及可比性回执 |
| 4. 分项评估 | 可比样本、代码证据、工具回执 | 按选定范围计算指标，注明缺失、阻塞与豁免原因 | 指标 JSON、分项 HTML 报告 |
| 5. 交付复核 | 计划、指标、报告与回执 | 核对必需文件、范围和报告链接，复查结论是否有证据支持 | `receipts/eval-intent-verify.json`，综合评估另有 `report.html` |

按模块评估源码时，在 `ends.target.requiredFiles` 中声明目标入口和实现文件。缺少必需文件会在生成计划前返回 `BLOCKED`，详见[操作手册](GUIDANCE.md)。各范围仅执行适用步骤。代码质量静态检查可直接使用两端源码。缺少必要证据时保留应评条目，相关指标标为 N/A 并列出原因。

## 评估范围与报告

先用 `eval_intent_router.py --intent` 分类。仅说“评估迁移效果”时，先向用户确认下表中的范围。明确选择后按 `--phase plan` 准备对应证据，最后用 `--phase report` 按[内置模板](x2x-eval/assets/)生成 HTML 并自动复核。已有报告用 `--phase verify` 单独检查。单项交付一份明细，综合交付四份相互链接的报告。

| `run.evaluationScope` | 主要输入 | 评估内容 | 报告 |
|---|---|---|---|
| `ui` | 同状态截图、输入与渲染回执，可选节点树和视频 | 像素、结构、布局、交互及动态效果 | `report-ui.html` |
| `functional` | 功能点、用例、埋点清单和逐项证据 | 功能覆盖、行为等价、埋点一致性 | `report-functional.html` |
| `code-quality` | 两端源码、可选性能回执 | 代码质量、维护风险和可观测性能 | `report-code-quality.html` |
| `full` | 上述三类输入 | 分别呈现各维度结论与证据缺口 | 三份明细及 `report.html` |

## 安装与使用

公共包发布后，在使用方项目运行 `npm install @winson_ai/x2x-eval`。

从仓库根目录检查本地包内容，或在使用方项目中安装本地包。npm 包内包含技能文件和手册。请单独准备 Python 3.9 或更高版本，按[环境依赖清单](x2x-eval/dependencies.yaml)选择所需工具和 Python 包。手册中的离线工程卫生示例只需 Python 标准库。

```bash
# 在仓库根目录预览打包清单
(cd skills-x2x-eval && npm pack --dry-run)

# 在使用方项目中安装，将路径替换为本地仓库的绝对路径
npm install /path/to/X2X-WF-Benchmark/skills-x2x-eval
```

安装后将 `node_modules/@winson_ai/x2x-eval/` 下的 `x2x-eval/` 和 `x2x-capture/` 两个目录并排复制到 Agent 的技能发现路径。仅离线评估可单独使用 `x2x-eval/`。也可直接从仓库运行 Python 脚本，参见[独立操作手册](GUIDANCE.md)。

### 调用示例

> 使用 x2x-eval 评估两个版本的 UI 还原度。基线项目为 /work/baseline，待评项目为 /work/candidate，配置为 /work/review/eval-config.json。仅复核已有证据，列出不可比状态、原因和报告路径。

## 目录说明

| 路径 | 用途 |
|---|---|
| [GUIDANCE.md](GUIDANCE.md) | 离线示例、正式任务配置、执行与排障 |
| [package.json](package.json) | npm 包元数据与发布文件范围 |
| [x2x-eval/SKILL.md](x2x-eval/SKILL.md) | 技能名称、触发说明与执行规则 |
| [x2x-capture/](x2x-capture/) | 设备准备、应用部署和采集 Hook 的内置实现 |
| [x2x-eval/dependencies.yaml](x2x-eval/dependencies.yaml) | 按任务列出工具、Python 依赖、模型权重、阶段输入和环境变量 |
| [x2x-eval/config/](x2x-eval/config/) | 配置示例、字段约束和严格验收参数 |
| [x2x-eval/scripts/](x2x-eval/scripts/) | 预检、采集、核验、计分和报告脚本 |
| [x2x-eval/references/](x2x-eval/references/) | 评估方法、证据要求和指标定义 |
| [x2x-eval/assets/](x2x-eval/assets/) | HTML 模板、探针与适配器 |
| [x2x-eval/goldenset/](x2x-eval/goldenset/) | 可选的人工标注集骨架 |
| [x2x-eval/tests/](x2x-eval/tests/) | 输入契约与回归测试 |

## 仓库与许可

[X2X-WF-Benchmark](https://github.com/winson-AI/X2X-WF-Benchmark) · `skills-x2x-eval` · MIT
