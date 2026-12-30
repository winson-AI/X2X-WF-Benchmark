# X2X-WF-Benchmark

一套面向 AI 编程助手的跨技术栈迁移与评估工作流。以源端源码和真实运行行为为基准，在空项目或已有工程中实现相同功能，再用同一组输入和操作验证还原效果。

正式迁移依赖 x2x-eval，每轮评估结果直接决定修复或复验。也可以独立评估两个已有实现。仓库提供 **2 个 npm 包、15 个技能入口**，以及可离线运行的示例和测试。真实工程的构建、设备和采集能力由项目提供。

[安装](#安装) · [离线试跑](#离线试跑) · [迁移手册](skills-x2x-migration/GUIDANCE.md) · [评估手册](skills-x2x-eval/GUIDANCE.md) · [Agent 全局规范](AGENTS.md)

## 选择入口

| 想完成的任务 | 从哪里开始 | 主要产物 |
|---|---|---|
| 把现有功能迁移到另一种语言、框架或平台 | [x2x-migration-orchestrator](skills-x2x-migration/x2x-migration/x2x-migration-orchestrator/SKILL.md) | 双端分析、OpenSpec、用例、目标代码、复验与审计记录 |
| 评估迁移、重构或版本回归 | [x2x-eval](skills-x2x-eval/x2x-eval/SKILL.md) | 按范围生成指标、证据缺口和 HTML 报告 |
| 为评估准备运行环境并采集证据 | [x2x-capture](skills-x2x-eval/x2x-capture/SKILL.md) | 截图、录屏、界面树、动作及采集回执 |

迁移包内的 13 个角色覆盖编排、源码分析、规格与测试设计、能力映射、知识管理与查询、目标实现、独立验证、视觉对齐、诊断、审计及升级处理。详见[迁移能力清单](skills-x2x-migration/CAPABILITIES.md)。评估和采集随同一个包分发，已有完整证据时可直接离线复核。

## 安装

准备 Node.js 18+、npm 9+ 和 Python 3.9+。以下命令使用 Bash 或 Zsh。npm 负责分发技能文件，Python 库、浏览器、编译工具和设备工具按任务准备，见[评估依赖](skills-x2x-eval/x2x-eval/dependencies.yaml)与[采集依赖](skills-x2x-eval/x2x-capture/dependencies.yaml)。

### 从源码安装

首次使用先克隆仓库。已有工作副本可直接在仓库根目录从 `npm ci` 开始。该命令会按锁文件重建当前项目的 `node_modules`。两个包会链接到当前仓库的 `node_modules/@winson_ai/`，无需等待公共包发布。

```bash
git clone https://github.com/winson-AI/X2X-WF-Benchmark.git
cd X2X-WF-Benchmark
npm ci
npm ls --workspaces --depth=0
```

若要在另一个项目中使用本地副本，在使用方项目中运行以下命令，替换为实际仓库绝对路径。

```bash
REPO=/path/to/X2X-WF-Benchmark
npm install "$REPO/skills-x2x-migration" "$REPO/skills-x2x-eval"
```

### 从 npm 安装

两个包使用 `@winson_ai` 作用域。**公共包发布后**，在使用方项目内任选以下一条命令。若 npm 返回 404，请先确认包已发布，或使用上面的本地安装方式。

```bash
# 迁移会自动安装兼容的评估与采集包
npm install @winson_ai/x2x-migration

# 只做独立评估
npm install @winson_ai/x2x-eval
```

### 让 Agent 发现技能

安装迁移包后，在项目根目录执行以下命令。安装器默认写入当前项目的 `.agents/skills`，也可为两条命令都追加 `--dest DIR`。npm 安装本身不会写入宿主技能目录。

```bash
npx --no-install x2x-skills install
npx --no-install x2x-skills doctor
```

检查输出中有 15 个入口且 `missing` 为空。安装会跳过相同副本，发现同名内容冲突时中止，请先核对本地改动。检查命令只读，核对包、技能身份、契约和基础入口。项目所需的工具和采集通道另用 `preflight` 核验。

仅安装评估包时，可将 `node_modules/@winson_ai/x2x-eval/` 下的 `x2x-eval` 与 `x2x-capture` 注册到宿主。重新加载技能后使用。仓库的 [AGENTS.md](AGENTS.md) 不随 npm 安装自动生效。

## 离线试跑

### 验证一次迁移

在安装了迁移包的项目中运行。示例在新的临时目录中将 Python 金额逻辑迁移到 JavaScript，保留首次差异、修复和复验记录。

```bash
(
  set -eu
  cd "$(npm root)/@winson_ai/x2x-migration"
  entry=x2x-migration/x2x-migration-orchestrator/scripts/x2x.py
  work="$(mktemp -d)"
  profile="$(python3 -B examples/adapters/prepare.py price "$work/project")"
  python3 -B "$entry" preflight "$profile"
  python3 -B "$entry" check "$profile"
  python3 -B "$entry" run "$profile" --out "$work/run"
  python3 -B "$entry" assess "$work/run" --out "$work/report"
  echo "$work/report/assessment.md"
)
```

重点看 `result.json` 的用例结果和 `assessment.md` 的工程交付状态。示例中 3 个用例可以全部通过，工程范围与目标清单仍需复核。这个逻辑示例不验证 UI 或 DOM。要试跑界面迁移，可继续查看[数量按钮示例](skills-x2x-migration/examples/README.md)。

### 验证评估入口

```bash
EVAL="$(npm root)/@winson_ai/x2x-eval/x2x-eval"
python3 -B "$EVAL/scripts/eval_intent_router.py" --intent "只评代码质量"
python3 -B "$EVAL/scripts/evaluation_adapter.py" --describe
```

第一条 Python 命令应识别为 `code-quality`。第二条列出本机可用的指标、通道和缺少的依赖。按[评估手册第 2 节](skills-x2x-eval/GUIDANCE.md#2-跑通离线示例)可以用两个本地文件生成第一份 HTML 报告。

## 接入真实工程

1. **现状理解。** 确认源端、目标端、范围和运行条件。分析源端入口与分支，盘点目标端已有实现，结合人工提供的规格、用例和知识库，冻结输入、预期与阈值。
2. **迁码与复验。** 按依赖执行分片，构建并部署目标端，沿同一路径回放。对照 UI 视觉、DOM 结构和 Path 交互，定位源码差异。修改后重新构建、预览并验证受影响范围。
3. **验收与交付。** 复核每个必测目标、同构建重复采样和历史退化。保留失败与缺证，独立审计后给出范围明确的结论。

可以直接向支持这些技能的 Agent 提交以下任务。

> 使用 x2x-migration-orchestrator，将 /work/source 的搜索功能增量迁移到 /work/target。保留目标端已有功能。先分析双端和空结果、正常结果、清空搜索三个状态，用源端实测生成规格与用例。先用 x2x-eval 的 advisory 模式诊断，列出无法采集的证据。

> 使用 x2x-eval，基于 /work/review/eval-config.json 中的双端证据做综合评估。分别报告 UI、功能、代码质量与性能，标出不可比的状态和复验建议。不要修改应用代码。

### 迁移必需评估与独立报告

按源端实际执行区分入口、状态和绘制位置。需要业务耗时时使用隔离探针并核实功能对照。多文件候选必须绑定同一基准和失败证据，整组验证及恢复，重试沿用既有预算。

先区分源端动态内容、工具采集开销和业务响应。按冻结规则和实际观测定位差异。单次流程可通过受控提案插件动态生成补丁，修改后重新构建并复验。恢复旧候选仍须重新验收。

对动态页面和业务状态转换，先核实源端就绪条件、复采基准与局部效果。用原始样本复核每次修复，分别报告局部业务变化和视频可测性。参见[动态内容、动作效果和源码复验](skills-x2x-migration/x2x-migration/x2x-migration-orchestrator/references/live-verification.md)。

单次、分片及最终验收都要求 x2x-eval。源端路径、输入、可观测通道与阈值确定必评范围。纯业务逻辑核对同一输入的实际输出，命令型路径核对绑定的断言与执行结果。界面路径按已有约束核对 App Content、DOM、交互与时序。未测项不计通过。

`policy.evaluation.mode` 仅控制附加测量，省略或 `disabled` 仍执行必评。`advisory` 仅补充诊断。`optimize` 按显式目标追加约束，缺少必需能力时阻断。下例是需要合入完整迁移配置的片段，路径应指向含 `SKILL.md` 的评估目录。

```json
{
  "routing": {
    "skillPaths": { "x2x-eval": "/work/project/.agents/skills/x2x-eval" }
  },
  "policy": {
    "evaluation": { "mode": "advisory" }
  }
}
```

独立评估的 `run.evaluationScope` 支持 `ui`、`functional`、`code-quality` 和 `full`，分别输出 `report-ui.html`、`report-functional.html`、`report-code-quality.html` 以及综合入口 `report.html`。报告生成成功与工程通过验收是两个结论。

- [双端规划](skills-x2x-migration/x2x-migration/x2x-migration-orchestrator/references/planning.md) · [适配器与知识库路由](skills-x2x-migration/x2x-migration/x2x-migration-orchestrator/references/skill-routing.md)
- [必需评估与复验](skills-x2x-migration/x2x-migration/x2x-migration-orchestrator/references/optional-evaluation.md) · [跨技能证据交付](skills-x2x-eval/x2x-eval/references/cross-skill-handoff.md) · [三维指标契约](skills-x2x-eval/x2x-eval/references/metric-plan.md)

真实工程可按源端行为配置动态因素对照实验、焦点与遮挡检查、应用内业务重复测量和多文件修复策略。源端耗时异常先复核基准，退化恢复后核对重新构建与采样证据。候选必须通过独立复验，实验数据不能替代普通构建的正式结果。详见[运行状态、采样与策略选择](skills-x2x-migration/x2x-migration/x2x-migration-orchestrator/references/live-verification.md#受控实验与状态复验)。

### 真实工程的证据复核

| 场景 | 操作 |
|---|---|
| 要求从零迁移 | 在[独立基线](skills-x2x-migration/x2x-migration/x2x-migration-orchestrator/references/planning.md#独立基线)核对原始工程、依赖和默认入口，隔离已有改动 |
| 同一手势多次停靠在不同位置 | 用 [`source_stability.py --drift-details`](skills-x2x-migration/x2x-migration/x2x-migration-orchestrator/references/optional-evaluation.md#源端稳定性预检) 记录源端每对样本的变化区域，保留失败原件 |
| AVD 转码失败 | 核对[失败回执和隔离原片](skills-x2x-eval/x2x-eval/references/capture-hook.md#失败原片与时序诊断)，仅对未完成的状态重新采集 |
| 已核实范围内没有业务埋点 | 按[零埋点诊断](skills-x2x-eval/x2x-eval/references/measurement-contract.md#零埋点诊断)显式记录原因。严格验收保持阻断，其他独立明细仍可生成 |
| 质量扫描涉及无关目录 | 检查 [`projectRoot`](skills-x2x-eval/x2x-eval/references/code-quality-metrics.md#扫描根目录) 和扫描路径，必要时指定 `--project-root` |

### 控制大规模评估成本

- 先复核已有的两次独立源端观测。用[源端稳定性预检](skills-x2x-migration/x2x-migration/x2x-migration-orchestrator/references/optional-evaluation.md#源端稳定性预检)区分系统栏变化、应用内容变化和输入错误，避免在基准不可比的情况下反复构建目标端。
- [构建归档](skills-x2x-migration/x2x-migration/x2x-migration-orchestrator/references/build-groups.md#构建文件去重)支持同一证据根内按摘要保存独立副本。验证器在每条命令内合并相同构建文件的重复读取。
- 评估端可按[采集协议](skills-x2x-eval/x2x-eval/references/capture-hook.md#双端并行与补采)启用双设备并行。采集中断后用 `eval_driver.py --config "$CFG" --recovery-plan` 先核对每对原件。
- SSIM 与 Pixelmatch 自动分块计算，保留原分辨率、阈值和分母。验收仍须完成全部冻结路径、样本和独立审计。

## 测试与发布

从仓库根目录执行。影像测试按依赖清单准备 Pillow、NumPy、SciPy、FFmpeg 和 ffprobe。测试输出中的跳过项须单独检查。

```bash
npm test --workspace @winson_ai/x2x-migration
python3 -B -m unittest discover -s skills-x2x-eval/x2x-eval/tests
npm pack --workspaces --dry-run
```

根工作区标记为 `private`，两个子包独立发布。先确保依赖的评估包已经可用，再发布迁移包。维护者可运行 `npm whoami` 确认当前身份为 `winson_ai`，分别检查两个包的打包清单、版本和发布权限。只有获得发布授权后才执行 `npm publish --workspace @winson_ai/x2x-migration --access public` 或 `npm publish --workspace @winson_ai/x2x-eval --access public`。不要把令牌写入仓库。

两个技能包的许可声明均为 MIT。
