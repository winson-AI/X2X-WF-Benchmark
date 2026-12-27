# X2X-WF-Benchmark

一套面向 AI 编程助手的跨技术栈迁移与评估工作流。以源端源码和真实运行行为为基准，在空项目或已有工程中实现相同功能，再用同一组输入和操作验证还原效果。

可以只做迁移、只比较两个已有实现，也可以让评估结果驱动目标端修复。仓库提供 **2 个 npm 包、15 个技能入口**，以及可离线运行的示例和测试。真实工程的构建、设备和采集能力由项目提供。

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
# 迁移与评估联动
npm install @winson_ai/x2x-migration @winson_ai/x2x-eval

# 也可以只选一个
npm install @winson_ai/x2x-migration
npm install @winson_ai/x2x-eval
```

### 让 Agent 发现技能

如果宿主支持配置技能搜索路径，可以直接指向下表中的目录。每个技能的入口是其目录内的 `SKILL.md`。

| npm 包 | 需要注册的目录 |
|---|---|
| `@winson_ai/x2x-migration` | `node_modules/@winson_ai/x2x-migration/x2x-migration/` 下的 13 个角色子目录 |
| `@winson_ai/x2x-eval` | `node_modules/@winson_ai/x2x-eval/` 下并列的 `x2x-eval/` 和 `x2x-capture/` |

也可以将技能复制到宿主扫描的目录。下面以项目级 `.agents/skills` 为例，在执行过上述任一安装方式的目录运行。脚本会跳过未安装的包和已有同名目录。升级时请核对已有副本，避免宿主加载多个同名技能。

```bash
(
  set -eu
  root="$(npm root)/@winson_ai"
  dest="${SKILLS_DIR:-$PWD/.agents/skills}"
  migration="$root/x2x-migration/x2x-migration"
  evaluation="$root/x2x-eval"
  set -- "$evaluation/x2x-eval" "$evaluation/x2x-capture"
  if [ -d "$migration" ]; then
    set -- "$@" "$migration"/x2x-*
  fi
  found=0
  for src in "$@"; do
    [ -f "$src/SKILL.md" ] || continue
    found=1
    name="$(basename "$src")"
    if [ -e "$dest/$name" ] || [ -L "$dest/$name" ]; then
      echo "已存在，跳过 $name"
      continue
    fi
    mkdir -p "$dest"
    cp -R "$src" "$dest/$name"
    echo "已安装 $name"
  done
  if [ "$found" -eq 0 ]; then
    echo "未找到 X2X 技能包，请在安装项目的根目录运行。" >&2
    exit 1
  fi
)
```

如需指定位置，在运行复制命令前将 `SKILLS_DIR` 设为宿主实际扫描的目录。复制后按宿主要求重新加载技能。在其他工程使用时，本仓库的 [AGENTS.md](AGENTS.md) 不会随 npm 安装自动生效。需要沿用这些规范时，将适用条目合入使用方已有的项目规则。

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

### 可选评估与报告

迁移配置的 `policy.evaluation.mode` 默认为 `disabled`。`advisory` 仅补充诊断。`optimize` 按显式目标追加约束，缺少必需能力时阻断。下例是需要合入完整迁移配置的片段，路径应指向含 `SKILL.md` 的评估目录。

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
- [可选评估与复验](skills-x2x-migration/x2x-migration/x2x-migration-orchestrator/references/optional-evaluation.md) · [跨技能证据交付](skills-x2x-eval/x2x-eval/references/cross-skill-handoff.md) · [三维指标契约](skills-x2x-eval/x2x-eval/references/metric-plan.md)

## 测试与发布

从仓库根目录执行。影像测试按依赖清单准备 Pillow、NumPy、SciPy、FFmpeg 和 ffprobe。测试输出中的跳过项须单独检查。

```bash
npm test --workspace @winson_ai/x2x-migration
python3 -B -m unittest discover -s skills-x2x-eval/x2x-eval/tests
npm pack --workspaces --dry-run
```

根工作区标记为 `private`，两个子包独立发布。维护者可运行 `npm whoami` 确认当前身份为 `winson_ai`，分别检查两个包的打包清单、版本和发布权限。只有获得发布授权后才执行 `npm publish --workspace @winson_ai/x2x-migration --access public` 或 `npm publish --workspace @winson_ai/x2x-eval --access public`。不要把令牌写入仓库。

两个技能包的许可声明均为 MIT。
