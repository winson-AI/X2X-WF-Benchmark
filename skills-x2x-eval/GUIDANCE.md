# x2x-eval 操作手册

[返回 README](README.md) · [技能入口](x2x-eval/SKILL.md) · [配置契约](x2x-eval/config/eval-config.schema.md)

第一次使用可以直接运行第 1、2 节，生成一份可打开的 HTML 报告。正式评估从第 3 节开始，另建工作目录，避免混入示例数据。第 4 节按评估范围列出前置条件、流程和指标。已有报告时可直接阅读第 5 节。

## 1. 定位技能并检查环境

使用 Bash 或 Zsh，先进入包含 `package.json`、`GUIDANCE.md` 和 `x2x-eval/` 的**包根目录**。仓库中的位置为 `skills-x2x-eval/`，npm 安装后为 `node_modules/@winson_ai/x2x-eval/`。后续命令在同一终端中执行。

```bash
export SKILL_DIR="$PWD/x2x-eval"
export PYTHONDONTWRITEBYTECODE=1
test -f "$SKILL_DIR/SKILL.md" && test -f "$SKILL_DIR/scripts/preflight.py"
python3 --version
python3 "$SKILL_DIR/scripts/eval_intent_router.py" --intent "只评代码质量"
```

使用 Python 3.9 或更高版本。最后一条命令应识别出 `code-quality`。若已将技能复制到 Agent 目录，直接将 `SKILL_DIR` 设为包含 `SKILL.md` 的实际目录。

### 按任务准备依赖

打开 [dependencies.yaml](x2x-eval/dependencies.yaml)，先在 `profiles` 找到要运行的步骤，再按名称查 `tools` 和 `python_groups`。工具的 `required` 表示是否所有任务都需要。只在启用某个通道时准备该通道的依赖。YAML 供查阅和自动化工具读取，现有脚本仍使用 `eval-config.json`，无需安装 YAML 解析库。

| 任务 | 准备方式 |
|---|---|
| 第 2 节离线示例 | 选择 `offline_hygiene`，只需 Python 标准库，无需设备、网络或 npm 安装 |
| 功能评估 | 直接对已有清单计分可选 `functional_migration_eval`。运行 `functional_inventory.py` 生成清单还需 `image_io` 组，使用 HomeGraph 时再叠加 `homegraph` |
| UI 计分、完整环境预检、回归测试 | 在独立 Python 环境中安装 `imaging` 组，可执行 `python3 -m pip install numpy scipy Pillow` |
| OCR、感知距离、视频 | 按需叠加 `ocr`、`lpips`、`dists` 或 `clip` 组。核对模型权重与 `environment` 中的路径。视频通道另查 FFmpeg 和适用的回退工具 |
| 录制冻结、设备采集、代码图 | 选取对应步骤和设备工具。按 `stages` 将[外部输入](x2x-eval/references/external-inputs.md)填入任务配置的 `externalInputs` |
| 代码质量专项检测 | 用 `python3 "$SKILL_DIR/scripts/code_quality_metrics.py" --list` 查看检测项及备选工具。缺失项在报告中单列 |

第 3 节的 `--inputs-only` 只检查阶段输入路径。需要完整环境预检时执行 `python3 "$SKILL_DIR/scripts/preflight.py" --config "$CFG" --json`。完整预检会尝试通过 `npx` 运行 HomeGraph，可能联网下载工具。离线示例可直接跳过此步。

## 2. 跑通离线示例

示例在临时目录生成两份最小源码，只检查调试输出、待办标记等工程卫生问题。用它验证两端读入、分项报告与交付检查。

### 2.1 准备输入

```bash
export WORK="$(mktemp -d)"
export CFG="$WORK/eval-config.json"
mkdir -p "$WORK/source" "$WORK/target" "$WORK/ends" "$WORK/receipts"
printf '%s\n' 'export const value = 1' > "$WORK/source/value.js"
printf '%s\n' 'export const value = 1' 'console.log(value)' > "$WORK/target/value.js"

python3 - <<'PY'
import json, os
from pathlib import Path
root = Path(os.environ["WORK"]).resolve()
cfg = {
    "run": {"id": root.name, "outputRoot": str(root / "ends"),
            "intent": "只评代码质量", "evaluationScope": "code-quality"},
    "ends": {side: {"label": label, "project": str(root / side)}
             for side, label in [("source", "基线实现"), ("target", "待评实现")]}
}
Path(os.environ["CFG"]).write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
PY
```

### 2.2 规划、检测与交付

```bash
python3 "$SKILL_DIR/scripts/eval_intent_router.py" --config "$CFG" --phase plan
python3 "$SKILL_DIR/scripts/preflight.py" --config "$CFG" --inputs-only --stage offline --json
for side in source target; do
  python3 "$SKILL_DIR/scripts/code_quality_metrics.py" \
    --config "$CFG" --paths "$WORK/$side" --only hygiene --no-npx \
    --out "$WORK/receipts/code-quality-$side.json" || break
done
python3 "$SKILL_DIR/scripts/eval_intent_router.py" --config "$CFG" --phase report
printf '%s\n' "$WORK/report-code-quality.html"
```

### 2.3 判断是否成功

打开最后打印的报告路径。对照 `receipts/code-quality-source.json` 和 `receipts/code-quality-target.json` 中的 `hygiene` 行，待评实现应多一处调试输出。未扫描项不能算作通过。`receipts/eval-intent-verify.json` 中的 `PASS` 表示报告和回执符合所选范围的交付要求。项目验收还需检查指标、阈值及每项证据。

## 3. 配置正式任务

### 先判断用户意图

将示例参数替换为实际请求。

```bash
python3 "$SKILL_DIR/scripts/eval_intent_router.py" --intent "评估模块迁移效果"
```

若 `needsConfirmation=true`，先请用户选择 UI、功能、代码质量与性能或综合，等待答复后再准备任务。例如用户补充“只看功能”，保留原话，填写 `"intent": "评估模块迁移效果", "evaluationScope": "functional", "confirmedScope": "functional"`。若原话已经明确，无需重复提问或填写 `confirmedScope`。项目名出现 UI 并不意味着要做界面评估。

### 准备工作目录

为每次评估选择独立目录。先把下方路径改为可写的新目录，再复制模板。

```bash
export WORK="/path/to/review/run-001"
export CFG="$WORK/eval-config.json"
mkdir -p "$WORK/ends" "$WORK/receipts"
cp -n "$SKILL_DIR/config/eval-config.example.json" "$CFG"
cd "$WORK"
```

编辑 `$CFG`。示例只用于规划，正式评估前需要替换占位值。

| 配置 | 填写方式 |
|---|---|
| `run.id`、`run.outputRoot` | 唯一标识及 `$WORK/ends` 的实际绝对路径。JSON 不会展开 shell 变量 |
| `run.intent`、`run.evaluationScope` | 保留用户原话，选择 `ui`、`functional`、`code-quality` 或 `full`，两者应一致 |
| `ends.source`、`ends.target` | 分别设置基线与待评实现的 `project` 绝对路径和 `label`。按需补充组件目录、扩展名、输入字段及回执标记 |
| `externalInputs` | 只提供本次使用的工具。相对路径从配置文件目录解析，命令行相对路径从当前工作目录解析 |
| `dataContract`、`stateMatrix` | UI 评估指定共享输入、页面、状态、操作及预期变化。两端以相同状态标识关联证据 |
| `functional.migrationEval` | 功能或综合评估提供 `fp`、`tc`、`trk` 与计量协议要求的证据 |

让 `eval-config.json`、`receipts/`、`mock-set/` 和 `ends/` 位于同一工作目录。评估产物与项目源码分开存放。需要探针时仅操作已授权的评估副本。

### 核对目标模块交付物

评估源码中的指定模块时，先从目标项目约定、实际路由和模块映射中确认交付位置。将下列示例合入 `ends.target`，根据任务修改路径。仅将确实要求交付的文件列为必需项。

```json
{
  "project": "/path/to/candidate",
  "requiredFiles": ["src/feature/Entry.kt", "src/feature/state/**/*.kt"]
}
```

每一项都要在项目内命中至少一个非空普通文件。示例要求同时存在入口文件和至少一个状态实现。核对通过后仍需检查业务可达性。若模块被合并、内联或改名，先按实际实现更新映射。

出现 R9 阻塞时，检查 `receipts/eval-intent-plan.json` 的 `checks`，核对项目版本与缺失路径。此时 `plan` 为空，不会导出新轮次。不要启动采集、计算分数或沿用旧报告。仅复核已有证据时可省略 `requiredFiles`，应在结论中注明未核验当前源码。

### 生成计划与检查依赖

```bash
python3 "$SKILL_DIR/scripts/eval_intent_router.py" --config "$CFG" --phase plan
python3 "$SKILL_DIR/scripts/preflight.py" --config "$CFG" --inputs-only --stage offline --json
```

读取 `receipts/eval-intent-plan.json` 的 `checks`、`plan.templates`、`plan.stages` 和 `plan.requiredArtifacts`。计划检查不会启动采集。离线预检核对已声明的目标交付物与阶段输入。需要其他阶段时替换 `offline` 或重复传入 `--stage`。

| 阶段 | 所需 `externalInputs` 字段 |
|---|---|
| `identity` | `replayBundle` |
| `freeze` | `sourceRequestRecord` 和 `replayBundle` |
| `capture` | 新增采集使用 `capture.hook`，旧版视频或 DOM 采集使用 `externalInputs.captureProducer` |
| `adapters` | 非空的 `adapterFiles` 本地文件列表 |

## 4. 按范围执行

单项按对应小节准备输入，然后执行 `--phase report`。综合评估先完成 4.1 至 4.3 的输入准备，只在 4.4 执行一次 `--phase report`。该命令按模板渲染，不会重新采集、扫描或执行性能测试，功能维度会读取三份清单并重新计算指标。

### 4.1 代码质量与性能

**前置条件**　两端源码可读，扫描目录、排除规则和检测项可比。先用 `--list` 确认工具可用性。执行覆盖率需要已有覆盖率报告。比较运行性能时还需两端的采集回执，并记录设备、构建模式、启动方式、采样次数和计时起止点。

```mermaid
flowchart TD
    A["确定扫描范围和规则"] --> B["分别扫描两端源码"]
    B --> C{"检测项有有效结果？"}
    C -->|是| D["按相同口径对比"]
    C -->|否| E["标记 N-A 并记录原因"]
    D --> F{"有可比的性能回执？"}
    E --> F
    F -->|是| G["对比耗时和资源占用"]
    F -->|否| H["列出缺测项或环境差异"]
    G --> I["汇总质量与性能报告"]
    H --> I
```

| 评估指标 | 如何判断差异 |
|---|---|
| 文件数、代码行数、产物体积 | 先看扫描范围和规模。比较问题数时同时看每千行密度，避免把规模变化当作质量变化 |
| 圈复杂度 P50/P90/P95、长函数占比、重复率 | P95 升高时优先排查复杂函数，再结合重复块和频繁变更的文件定位风险 |
| 未引用项、依赖环、Lint、类型错误、安全规则命中、工程卫生 | 核对工具、规则和严重度。解析到 0 个模块时无法判定有无依赖环 |
| 行、分支、函数覆盖率及静态可达率 | 前三项来自测试执行结果。静态可达率只说明测试依赖能触达多少源码文件 |
| 启动首帧、页面首帧、PSS、CPU | 相同条件下比较耗时和资源占用，分别核对单位与样本。静态性能提示仅用于定位 |

**操作步骤**

将两个示例路径替换为配置中的项目目录。两端采用相同的检测范围。`--no-npx` 禁止临时下载检测工具，`--list` 可查看工具可用性。

```bash
python3 "$SKILL_DIR/scripts/code_quality_metrics.py" --list
python3 "$SKILL_DIR/scripts/code_quality_metrics.py" --config "$CFG" \
  --paths "/path/to/baseline" --no-npx --out "$WORK/receipts/code-quality-source.json"
python3 "$SKILL_DIR/scripts/code_quality_metrics.py" --config "$CFG" \
  --paths "/path/to/candidate" --no-npx --out "$WORK/receipts/code-quality-target.json"
# 仅代码质量评估时运行
python3 "$SKILL_DIR/scripts/eval_intent_router.py" --config "$CFG" --phase report
```

需要性能数据时先核对设备、启动命令和测量边界。`perf_baseline.py` 可能停止并重新启动应用，仅在获授权的环境运行。取得性能回执后通过 `--perf-receipt` 接入质量检测。详见[代码质量与性能](x2x-eval/references/code-quality-metrics.md)。

### 4.2 UI 还原度

**按需取证**　如果手头只有项目和应用包，先按[采集协议](x2x-eval/references/capture-hook.md)配置设备、应用和所需通道。用 `eval_driver.py --config "$CFG" --plan` 预览每端请求，再执行采集。内置技能可启动已有 AVD、安装 APK 并按状态截图或录屏。已有符合要求的证据可跳过设备准备。仅使用页面诊断示例时，检查 `pageStates`，组件指标仍单独统计。

**前置条件**　明确组件、组合、页面及各自的状态清单。两端使用同一输入和状态标识，对齐视口、主题、字体与操作起点，保留输入消费和渲染证据。静态比较需要成对截图，交互比较需要两端操作前后共四张图，时序比较还需可对齐的视频或帧序列。

```mermaid
flowchart TD
    A["冻结评估单元与状态清单"] --> B["按状态绑定输入和采集证据"]
    B --> C{"输入、起点和渲染可比？"}
    C -->|否| D["保留分母并记录不可比原因"]
    C -->|是| E["计算像素分"]
    E --> F{"有有效交互事件？"}
    F -->|是| G["计算状态分与乘积"]
    F -->|否| H["保留像素分，状态相关分记 N/A"]
    D --> I["按层级汇总得分与缺口"]
    G --> I
    H --> I
    I --> J["核对报告声明与证据"]
```

| 评估指标 | 计算与解读 |
|---|---|
| 可计分覆盖率 | 组件场景按 `summary.scored / summary.denominator.componentScenarios` 计算像素可计分比例。用 `naBreakdown` 查缺口，用 `eventUiScored` 查有状态分的单元数 |
| 像素分 `S_pixel` | 默认权重为 40% SSIM、30% 归一化 LPIPS、15% 归一化 PSNR、15% 归一化 MSE。越高越接近。LPIPS 缺测时其余权重重新归一化，比较前检查 `renormalized` |
| 状态分 `S_state` | 有效事件的 `eventUi` 均值。每个事件按操作后相似度 50%、变化幅度一致性 25%、变化区域相似度 25% 计分。两端均无可观测变化时，该事件记为 N/A |
| 综合视觉分 `S_pixel_state` | 同一单元的 `S_pixel × S_state`，再对有效单元求均值。无有效事件时该单元的乘积为 N/A。不能直接相乘两个汇总均值 |
| 视频分 `videoComposite` | [视频 v2](x2x-eval/references/video-channel-transient-protocol.md) 对分页和导航按关键帧 40%、步骤末帧 30%、步骤一致率 30% 计分。其他录屏按关键帧 70%、场景变化一致度 30% 计分。时长和编码帧数只检查采集质量 |

采集前确定[模块静动态权重和交互页](x2x-eval/references/module-ui.md)。多步分页须指定可区分各页的标题区域并逐页往返。若源端漏翻，保留样本并双端复采。报告 B.3.2 列出标题错位、未切换及仅测到画面变化的步骤。任一交互页缺分，模块分为 N/A。复现旧版时显式选择 `video-v1`，历史组件短片规则见[指标定义](x2x-eval/references/methodology.md)。

**操作步骤**

1. 按[分析摘要](x2x-eval/references/ui-analysis-precondition.md)准备组件、组合、页面及状态清单，记录拆分、合并和缺失。用 `ui_analysis_gate.py` 检查范围。需要注入时先核验[源码边界](x2x-eval/references/eval-precondition.md)。
2. 有离线证据时核对状态、输入摘要、两端截图和消费回执。新增取证遵循[数据契约](x2x-eval/references/data-contract.md)和[采集手册](x2x-eval/references/live-capture-preparation.md)，先验证少量状态，再批量采集。
3. 配置 `dataContract.mockSet` 和 `run.denominatorLabel`。按[指标定义](x2x-eval/references/methodology.md)预先确定 `normalization.thr_lpips`、`normalization.psnrRef` 和 `normalization.mseRef` 等计分参数。按计划生成绑定证明、同数据清单、渲染回执和注入汇总。
4. 证据齐备后依次运行下列命令。必要检查阻断时，先核对对应回执。缺少运行时证据时只交付有依据的诊断。

```bash
python3 "$SKILL_DIR/scripts/comparability_gate.py" --config "$CFG" \
  --out "$WORK/receipts/comparability-gate.json"
python3 "$SKILL_DIR/scripts/render_fidelity.py" --config "$CFG"
# 仅涉及录屏时运行下一行
python3 "$SKILL_DIR/scripts/video_metrics.py" --config "$CFG"
python3 "$SKILL_DIR/scripts/ui_scores.py" --config "$CFG"
# 仅 UI 评估时运行，综合评估在 4.4 生成后再执行下方声明检查
python3 "$SKILL_DIR/scripts/eval_intent_router.py" --config "$CFG" --phase report
python3 "$SKILL_DIR/scripts/eval_claim_gate.py" --config "$CFG" \
  --report "$WORK/report-ui.html" --receipt "$WORK/receipts/render-fidelity.json" \
  --out "$WORK/receipts/eval-claim-gate.json"
```

查阅 `ends/metrics/ui-scores.json` 与 `report-ui.html`。先看可比数量、阻塞原因和证据，再看分数。完整步骤见 [UI 评估流程](x2x-eval/references/ui-evaluation.md)。

录屏异常时按[失败原片与时序诊断](x2x-eval/references/capture-hook.md#失败原片与时序诊断)检查留档。静态通过不抵消动态失败。

### 4.3 功能与埋点

范围内未识别业务埋点时先核实检索清单。仅显式[零埋点诊断](x2x-eval/references/measurement-contract.md#零埋点诊断)支持空 TRK，结果保留 N/A。

**前置条件**　先确定范围和允许差异。功能点（FP）记录行为规格和源码位置，用例（TC）关联功能点并提供前置状态、操作、预期和实际结果，埋点（TRK）列出触发时机、标识与参数。关键行为需有可追溯的运行时证据。正式验收前按测量契约冻结分母、公式和证据，准备独立复判与可靠性检查材料。

Java、Kotlin 和 Kotlin 脚本证据可写作 `src/Page.java:18-24,36`、`ui/View.kt:L12` 或 `build.gradle.kts:9`。每段区间取首行生成快照。优先填写相对项目根的完整路径，避免同名文件混淆。

```mermaid
flowchart TD
    A["枚举功能点、用例和埋点"] --> B{"清单和引用完整？"}
    B -->|否| C["补齐缺项并消除重复"]
    C --> A
    B -->|是| D["冻结清单并逐项核对实现"]
    D --> E{"用例有显式结果？"}
    E -->|是| F["核对实际结果与证据"]
    E -->|否| G["按关联功能点推断并标记来源"]
    F --> H["分别统计覆盖率、等价率和埋点一致率"]
    G --> H
    H --> I{"测量证据和可靠性满足要求？"}
    I -->|是| J["按约定阈值验收"]
    I -->|否| K["补证复判或仅作诊断"]
```

| 评估指标 | 计算与解读 |
|---|---|
| 功能覆盖率 `featureCoverage` | 严格值 `ratioStrict` = 完整实现数 ÷ 全部 FP。宽松值 `ratioLoose` =（完整数 + 0.5 × 部分实现数）÷ 全部 FP。排除平台专属项的 `ExPlatform` 指标另列，并核对排除依据 |
| 行为等价率 `behaviorEquivalence` | `ratio = pass / (pass + fail)`。受阻 `blocked` 和待判 `pending` 单列。没有完成用例时 JSON 的 `ratio` 为 `null`，界面和终端显示 N/A，不能通过验收。实际执行且全部失败时才显示 0%。`ratioAllScope = pass / 全部 TC` |
| 埋点一致率 `trackingParity` | 逐项核对是否触发、事件标识、参数键及取值来源。严格值 = 一致数 ÷ 全部 TRK。宽松值给部分一致项 0.5 的权重 |
| 结果可信度 | 查看 `autoDerived` 自动推断数量、`confidence.metricCI` 置信区间和 `acceptance.verdict`。推断占比超过 50% 时，标题使用“推断等价率”。关键路径仍需逐项检查实测证据 |

**操作步骤**

按[功能清单契约](x2x-eval/references/migration-parity.md)准备功能点、用例和埋点三份 JSONL，核对 ID 唯一性、用例引用、实现位置及运行时结果。严格验收还需按[测量契约](x2x-eval/references/measurement-contract.md)提供锁、图谱、枚举、复判和多次测量证据。

```bash
# 仅功能评估时运行
python3 "$SKILL_DIR/scripts/eval_intent_router.py" --config "$CFG" --phase report
```

指标写入 `ends/functional/migration-eval.json`。逐项复核完整实现、部分实现、缺失和待确认项的依据。功能明细默认位于 `$WORK/report-functional.html`。

### 4.4 综合评估

**前置条件**　使用同一轮次、同一对实现版本和 `full` 配置。按计划备齐前三节所需输入和回执。若设置了 `run.reports`，核对自定义文件名与报告链接。

```mermaid
flowchart TD
    A["按计划核对三类输入"] --> B{"轮次、版本、范围一致？"}
    B -->|否| C["纠正配置并重跑受影响项"]
    C --> A
    B -->|是| D["生成汇总并执行交付检查"]
    D --> E{"必需产物和互链齐全？"}
    E -->|否| F["按检查项修复后重新生成"]
    F --> D
    E -->|是| G["逐维度核对证据与验收条件"]
```

**评估指标**　并列呈现 UI 可计分覆盖率与视觉分、功能覆盖率与行为等价率、埋点一致率、质量与性能差异。逐项列出缺测、阻断和未达标项，保留各自的分母与阈值。交付完整性由第 6 节单独检查。

**操作步骤**

统一生成三份明细和汇总。命令自动检查模板结构、未填占位符和互链的实际目标。

```bash
python3 "$SKILL_DIR/scripts/eval_intent_router.py" --config "$CFG" --phase report
```

查看 `receipts/eval-intent-report.json` 的 `generated`，逐项核对模板、输出路径、状态与 SHA-256。若仅有诊断产物且检查为 `BLOCKED`，列出缺失证据和受影响结论。打开 `$WORK/report.html`，逐一检查三个明细链接。保留各维度自己的分母和验收条件，一个维度的高分不能抵消其他维度的证据缺口。

## 5. Report 解读

### 5.1 先找到本次评估的报告

以下路径相对 `$WORK`，采用第 4 节的默认文件名和输出位置。单项评估直接打开对应明细。综合评估从汇总页进入各明细，核对运行标识、两端版本和评估范围。

| 范围 | 打开文件 | 先看什么 | 回查依据 |
|---|---|---|---|
| `full` | `report.html` | 各维度结论、未解决问题、三份明细链接 | `receipts/eval-intent-plan.json` 与 `receipts/eval-intent-verify.json` |
| `ui` | `report-ui.html` | 指标总览、可计分单元数、未测原因 | `ends/metrics/ui-scores.json`、`receipts/comparability-gate.json`、`receipts/render-fidelity.json` |
| `functional` | `report-functional.html` | 三阶段执行状态、可靠性、模块分布、缺口清单 | `ends/functional/migration-eval.json` 及对应 FP、TC、TRK 条目 |
| `code-quality` | `report-code-quality.html` | 先看 A 区分母与证据边界，再看 B 区质量和 C 区性能，最后核对 D 区限制与 E 区环境 | `receipts/code-quality-source.json`、`receipts/code-quality-target.json` 及性能回执 |

### 5.2 判断结果能支持什么结论

| 看到的信号 | 能确认的内容 | 下一步 |
|---|---|---|
| 交付检查 `PASS` | 本次范围要求的产物和链接通过检查 | 对照事先约定的指标阈值逐项判断，另查关键场景证据 |
| 计划或交付检查 `BLOCKED` | 有检查项阻断流程 | 查 `checks` 中的失败项，按第 6 节处理 |
| `N/A`、`N-A` 或指标值为 `null` | 该项未得到有效数值 | 区分不适用、工具缺失、样本不可比和证据不足。保留原始分母及原因，不能当作 0 分或通过 |
| `diagnostic` 或可靠性检查 `BLOCK` | 现有结果只能用于定位问题，严格模式下可能中止出报 | 复核[可靠性检查](x2x-eval/references/reliability-acceptance.md)，补充缺失证据后重跑 |
| 用例 `autoDerived=true` | 结果由关联功能点推断 | 检查显式判定的数量和依据，关键用例补看实际输入、输出或日志 |

### 5.3 从异常指标定位到证据

- **UI 静态分高、状态分低或缺失**。从 `summary` 查有效样本数，再到 `perScenario` 找到同一状态的事件。对照两端操作前后四图，区分操作未生效、变化区域不同和采集缺失。若两端均无可观测变化，先核对预期与事件回执。
- **功能覆盖率高、行为等价率低**。从模块分布进入缺口清单，按失败用例 ID 回查关联 FP 的实现位置与实际输出。埋点缺口再按触发时机、事件标识、参数逐项比对。
- **质量问题数上升或性能变慢**。先核对两端扫描范围、工具配置和样本条件，再看每千行密度、耗时和占用。第 2 节示例中，待评实现多一处调试输出，可从 B 区工程卫生项追溯到 `hygiene` 回执。其他未扫描项仍需单独评估。

### 5.4 算例：95% 的行为等价率能否支持验收？

假设清单有 100 条用例，其中 76 条通过、4 条不一致、12 条受阻、8 条待判。假设已判定的 80 条都有运行时证据。

| 读数 | 计算 | 可以得出的结论 |
|---|---|---|
| 已判定用例等价率 `ratio` | 76 ÷ (76 + 4) = **95%** | 已有结论的 80 条中，仍有 4 条不一致 |
| 判定完成比例 | (76 + 4) ÷ 100 = **80%** | 还有 20 条没有结论，需要分别处理受阻和待判项 |
| 全范围通过占比 `ratioAllScope` | 76 ÷ 100 = **76%** | 当前证据支持清单中 76 条通过 |

仅凭 95% 无法判定整体验收通过。先检查 4 条不一致和 20 条未判定用例是否涉及关键路径，再对照约定阈值与证据要求给出结论。若存在自动推断，还应单列推断数量和实测范围。

### 5.5 最终验收检查

- [ ] 两端版本、运行标识、评估范围与本次计划一致。
- [ ] 每项比例均能追溯到分子和分母，缺测、受阻、待判与排除项均有说明。
- [ ] 关键路径有运行时证据，自动推断与显式判定已区分。
- [ ] 逐项核对约定阈值和适用的可靠性检查。未约定阈值时只陈述观测结果与风险。
- [ ] 汇总与明细一致，报告链接和证据可打开，未解决问题附有影响范围和复核方法。

## 6. 复核与排障

```bash
python3 "$SKILL_DIR/scripts/eval_intent_router.py" --config "$CFG" --phase verify
```

检查 `receipts/eval-intent-verify.json` 的 `verdict` 和 `checks`，再核对分项报告与输入证据。交付时保留配置、原始证据、回执和报告之间的相对位置。

| 现象 | 处理 |
|---|---|
| 找不到脚本或模板 | 确认 `$SKILL_DIR/SKILL.md` 存在，保留整个 `x2x-eval/` 目录 |
| 计划返回 `BLOCKED` | 对照 R2 检查意图和范围，按 R7 补齐功能输入，按 R8 核对采集 Hook，按 R9 核对目标版本及必需文件 |
| 预检出现 `missingRequired` | 对照阶段与 `results[].detail` 检查路径、文件和工具接口 |
| 指标为 N/A | 查明输入身份、回执、可比性或工具缺口。保留原因，勿用零值补齐 |
| 交付复核未通过 | R3 检查必需文件，R4 检查范围外产物，R5 检查报告互链。不同范围使用独立工作目录 |

需要复现完整流程时，可用[轮次执行器](x2x-eval/references/round-runner.md)记录命令和产物哈希。迁移安装位置后重新生成阶段计划，避免复用包含原目录绝对路径的命令。

已有双端交付清单时，可按[源端指标计划](x2x-eval/references/metric-plan.md)逐项复核三维指标。逐状态对照计划分母、有效源端、可比项及失败项，区分补证和源码修复。动作后页面和步骤组件使用各自的采集回执。

迁移控制器也可按[附加测量入口](x2x-eval/references/metric-plan.md#附加测量入口)调用 `scripts/evaluation_adapter.py`。先用 `--describe` 核对依赖、通道和可用指标，再为每轮选择新的输出目录和结果文件。请保留[各端执行标识](x2x-eval/references/cross-skill-handoff.md#双端执行身份)，用同一份源端计划检查目标端改动后的构建预览。命令退出成功只表示产出了诊断结果，正式交付仍需通过原生验收。
