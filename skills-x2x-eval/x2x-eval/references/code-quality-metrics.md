# 代码质量与性能指标（工具调用入口与口径）

> 状态：本维度是**独立诊断维度**。它与 UI 还原度、功能还原度互不加权、互不替代
> （见[评估意图路由](eval-intent-routing.md)），不参与任何一轮的通过判定。
> 报告：`report-code-quality.html`（由 `build_report_code_quality.py` 生成）。

## 扫描根目录

`--paths` 指定源码范围。脚本从首个目录上溯查找项目标记，进入用户主目录或文件系统根之前停止。未找到时以所选目录为根，避免个人配置、其他工程的测试和依赖串入结果。可用 `--project-root DIR` 明确指定包含全部扫描目录的工程根。项目配置、静态测试可达性和产物统计可能涉及该根目录，复核 `projectRoot` 与 `paths` 后再解读结果。

## 1. 为什么单独一条链

迁移评估原本只回答「像不像」（UI）与「通不通」（功能）。代码本身的质量
（复杂度、重复、死代码、依赖结构、类型与卫生）既不影响也不被前两条覆盖，
但它决定后续维护成本，也需要能回溯到工具实测。因此指标由脚本生成，每项保留工具回执。

## 2. 范围与报告入口

本维度是 `run.evaluationScope` 的第四个取值 **`code-quality`**（`eval_intent_router.py`）：

| 用户意图 | scope | 出哪些报告 | 跨报告入口 |
|---|---|---|---|
| 只要代码质量/技术债/复杂度/性能基线 | `code-quality` | 仅 `report-code-quality.html` | 整块隐藏（R5 检查不得出现「其他报告」） |
| 综合评估（含代码质量 + UI/功能） | `full` | **默认四份**：UI + 功能 + 代码质量 + 汇总（代码质量不以声明为前提） | 按 `run.reports` **声明**两两互链（只覆写文件名）；缺链 R5 BLOCKED |
| 只要 UI / 只要功能 | `ui` / `functional` | 对应单份 | 整块隐藏；本维度产物同时存在视为范围外（R4） |

`full` 默认纳入代码质量四件套（双端指标回执 + 报告 + 报告回执）进必需产物（R3）。
`run.reports` 只覆写文件名（可选）；`codeQuality` 段配置扫描路径/阈值：

```json
{"run": {"evaluationScope": "full",
         "reports": {"ui": "report-ui.html", "functional": "report-functional.html",
                     "summary": "report.html", "codeQuality": "report-code-quality.html"}},
 "codeQuality": {"paths": ["<repo>/src"]}}
```

## 3. 命令

```bash
S=<skill>/scripts

# ① 指标计算（每端一份回执）
python3 $S/code_quality_metrics.py --paths <repo>/src \
    --out receipts/code-quality-source.json --project-config \
    --perf-receipt perf/baseline.json

# ② 设备侧性能（可选；会 force-stop 宿主，设备空闲时再跑）
python3 $S/perf_baseline.py --config <eval-config.json> --out perf/baseline.json
python3 $S/perf_baseline.py --config <eval-config.json> --no-force-stop   # 不重启宿主的温启动口径

# ③ 报告
python3 $S/build_report_code_quality.py --config code-quality-config.json
```

`code-quality-config.json` 只有三样东西：`run`（标识与说明）、`ends.<端>.label`、
`ends.<端>.receipt`（回执路径）。报告不重新计算任何数字，回执里是 N-A 的地方报告里也是 N-A。

## 4. 探测项与工具

| 探测项 | 指标 | 工具 | 取不到时的处理 |
|---|---|---|---|
| `size` | 代码行、文件数、语言数、注释密度 | scc / tokei / cloc | N-A `tool-missing` |
| `complexity` | 函数数、圈复杂度 P50/P90/P95、超长/超参函数、长函数占比 | lizard | N-A（命令不在 PATH 时回退 `python3 -m lizard`） |
| `duplication` | 重复率（行 / 令牌）、克隆块数 | jscpd | N-A |
| `dead-code` | 未引用文件/导出/类型、未用与未声明依赖、每千行密度 | knip | 未加 `--project-config` → N-A（入口配置属于项目） |
| `lint` | 错误/告警数与每千行密度 | 项目 eslint，退 ruff | N-A，原因里带真实失败提示（如缺配置文件） |
| `types` | 类型错误数与每千行密度 | 项目自带 tsc（`--noEmit`） | 无 tsconfig → N-A「不适用」 |
| `coverage` | 执行覆盖率（行/分支/函数）+ **静态可达性**（测试文件数、可达源码文件与占比） | 读既有覆盖率报告；无报告时本地解析 import 图 | 执行覆盖率无报告 → 该列 N-A，可达性仍给出（两者分列，不混算） |
| `cycles` | 依赖环数、模块数、孤立模块 | dependency-cruiser，退 madge | 解析到 0 模块 → N-A（**0 模块不等于 0 环**） |
| `security` | 规则命中按严重度、密钥泄漏 | semgrep、gitleaks | N-A |
| `hotspots` | 时间窗内提交次数分布、变更 × 复杂度热点 | git + lizard | 无 git 既有 / 无复杂度 → N-A |
| `artifacts` | 源码与产物体积、依赖数、锁文件、最大文件 | 本地文件元数据 | 无项目 → N-A |
| `perf-hints` | 大文件、超长函数、同步 IO、循环内 await、any 逃逸 | 本地正则 + 复杂度 | 只作定位线索 |
| `hygiene` | `@ts-ignore`、`eslint-disable`、调试输出、TODO、空 catch | 本地正则 | 计数不判定 |
| `runtime-perf` | Activity 首帧（`am start -W`）、**页面首帧**（下命令→画面非空白）、PSS、瞬时 CPU | 读 `perf_baseline.py` 采集回执 | 无回执 → N-A 并给出可执行命令；单端缺采只影响该端列 |

安装（本机现状可能缺任一项，回执里 `missingTools` 与 `installHints` 会列出）：

```bash
brew install scc lizard gitleaks semgrep        # 或 pipx install lizard semgrep ruff
npm i -g jscpd knip dependency-cruiser typescript@5
```

`typescript` 版本要落在 dependency-cruiser 支持的区间（<7）：装 7 时它会因找不到
转译器而**扫不到任何 TS 模块**，得到假的「0 环」。脚本因此优先使用被扫项目自带的
`node_modules/.bin`，并在证据里记 `source=project-local | local | python-module | npx-unpinned`。

## 5. 口径纪律

- **N-A 留在分母**：工具缺失、超时、未授权、解析失败一律 `status=N-A` + 原因，
  不填 0、不剔除（EVAL-14）。整份回执的 `summary.naBreakdown` 逐项列明。
- **不写脏被扫目录**：工具报告写到临时目录（`--scratch` 可固定）；默认不读取被扫项目
  的工具配置，需要时显式 `--project-config`。源项目只读（GEN-50）。
- **阈值预注册**：`duplicationPctMax=3.0`、`coverageLinesMin=80`、`ccnP90Max=15`、
  `longFunctionSharePctMax=5.0`（参考 Sonar way 量级）。默认**不裁决**；加 `--gate` 才出
  PASS/BLOCKED，且只裁决「有数」的指标。轮内不得下调。
- **可复现**：同一输入两次运行，除生成时刻、单条命令耗时、临时目录外逐字段一致。
- **跨端不可直接互比**：两端仓库的代码范围、入口配置完整度、规则集不同，
  规模与计数类指标不能读成「谁更好」；要比较须先取共同核心范围（EVAL-23）。
- **线索不是结论**：`perf-hints`、`hygiene` 来自正则与近似，只用于定位；
  性能结论要设备侧实测，质量问题要人工确认。

## 6. 设备侧性能（`perf_baseline.py`）

### 页面首帧（metric `page`）

在 `perf.pageLaunch.<side>` 分别提供可信的 `template`、`state`、`runId` 和 `maxWaitSec`。模板须与被测环境匹配。下列检查适用于支持这些命令的设备适配器。

- 每轮先 `force-stop` 宿主，再执行模板命令，然后按 `intervalSec`（默认 0.4s）截屏判空，
  首次判为「有内容」的时刻即首帧；N 轮给均值与区间。
- 判据与实拍采集链同一口径（`std > 12 ∨ 色数 ≥ 300`，见 `live_capture_lib.img_stats`），
  避免「性能一套判据、采集另一套」。
- 页面首帧是**墙钟时间**，含宿主启动、容器加载、页面渲染，与 `coldStart`（只到 Activity 首帧）
  不是同一口径，报告里两列并列并标注倍率。
- 分别披露两端启动方式、缓存策略与网络耗时，测量边界不一致时禁止直接比较。
- 超时仍空白 → 该端记 `na`（页面没起来或通道不通），不填 0。

### 静态可达性（`coverage` 探测项）

没有执行覆盖率时，脚本解析测试文件的相对 import（含传递）与字符串路径引用，
给出「测试摸到了多少源码文件」。它**不等于执行覆盖率**：import 了没跑到也算，
别名（`@/…`）、动态 require、运行时反射看不见；两端引用方式不同时长得不具可比性，须披露。



- 冷启动 = `am start -W` 的 TotalTime，默认每次前 `force-stop`，N 次给分布。
- `--no-force-stop`：不重启宿主。进程原本没跑 → 首启算冷启动；已在跑 → 只记温启动，
  **不给均值**（否则 `TotalTime:0` 会把冷启动数字抹平）。设备被别的轮次占用时用这个。
- CPU 先按 `pidof` 拿 pid 再从 `top` 命中（toybox 会截断进程名、表头列数与数据列数不一致），
  `dumpsys cpuinfo` 只作兜底（其统计窗口可能是几分钟前的）。
- 取不到值记 `na` 字段并保留在报告里；通道缺失（无 adb）不中断，两端各记 N-A。

## 7. 产物

```
receipts/code-quality-{source,target}.json    指标回执（contract code-quality-metrics-v1）
perf/baseline.json                            设备侧性能（contract perf-baseline-v2）
report-code-quality.html                      代码质量与性能报告
receipts/report-code-quality.json             报告 QA 回执（模板哈希、输入回执哈希、N-A 清单）
```

## 8. 自测

```bash
python3 $S/code_quality_metrics.py --self-test          # 解析、N-A 归因、门禁、可复现
python3 $S/build_report_code_quality.py --self-test     # 版式、N-A 呈现、fail-closed 输入
python3 $S/perf_baseline.py --self-test                 # 设备输出解析与冷/温启动口径
```
