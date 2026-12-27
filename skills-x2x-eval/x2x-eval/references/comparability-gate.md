# 可计分性门禁（comparability gate · 哪些对比可以打分）

> 定位：在像素/DOM 指标与报告计分之前，先把「**这一对双端证据能不能被当作迁移差异**」
> 判定清楚。判不了的、明显不可比的，一律 `N/A` 保留分母，不评分、不进均值，
> 更不得用空白图或不同内容的截图凑一对。
>
> 配套：[honest-delivery.md](honest-delivery.md)（N/A 与分母纪律）、
> [render-fidelity-and-interaction-sample-gates.md](render-fidelity-and-interaction-sample-gates.md)
> （有画面 ≠ 正确 render）、[ui-comparison-boundaries.md](ui-comparison-boundaries.md)（四列与复现性）。
> 执行器：`scripts/comparability_gate.py`（`--self-test`）。

## 0. 问题定义

跨引擎 UI 评分的失败模式，除了「起点没对齐」，还有一类常被忽略：
**把不该比的两张图拿去算分**。典型情形：

1. 一端空白/只剩宿主壳，另一端有内容 → 像素分低，被解释成「迁移差异大」；
2. 两端都是很小的低色数片段（纯色块、骨架条、极小图标）→ 分数对噪声/压缩极敏感，
   既不能证明还原，也不能证明回归；
3. 一端根本没消费这轮 mock（缺绑定/消费回执），画面是默认数据或缓存 → 比的是两份不同数据；
4. 双端截图尺寸不同（裁切/缩放/状态栏处理不一致）→ SSIM 结构对不上；
5. after 态的数据身份不一致（刷新后一端换了数据、另一端没换）→ 把「数据差异」算成「交互差异」。

这些情形的共同点：**差异不是迁移造成的**。给它们打分，等于伪造结论。

## 1. 三层判据

可计分 = 三层同时成立：

| 层 | 判据 | 失败原因码 |
|---|---|---|
| **证据存在** | 双端截图存在且可读；双端尺寸一致；采集坐标空间一致（同为全屏或同为去系统栏内容区）；绑定/消费回执齐备；after 身份对账一致 | `*_MISSING` / `SIZE_MISMATCH` / `CAPTURE_SPACE_MISMATCH` / `*_BINDING_MISSING` / `AFTER_IDENTITY_MISMATCH` |
| **画面有效** | 双端均 nonBlank（非空白判据：`max(std) > 8 且 distinctColors > 1000`） | `*_BLANK` |
| **信息充分** | 默认两端都低于 `minColors`（默认 3000）时阻断，单端不足见下文双端语义 | `*_LOW_INFO` |

说明：

- **nonBlank 是「有画面」的底线**，不是「正确 render」的证明；信息量门槛在此之上再筛一层。
- `minColors` 只回答「这幅图有没有足够信息支撑像素比较」，不回答「内容对不对」；
  内容一致性由绑定回执、after 身份与人工抽查承担。
- 阈值必须写进配置并随回执发布；不得在脚本里按轮次改常量。
- 低色数不等于空白：双端都有画面但都低于信息量门槛时，报告应写「低信息量 · N/A」，
  而不是「空白」或「0 分」。
- **采集坐标空间与防二次裁剪**：若产物通过 `.capture.json`、evidence 或 manifest 声明 `captureSpace`（如 `mode: "full-screen"` 或 `mode: "app-content"` / `preCropped: true`），双端模式不一致时阻断计分并记 `CAPTURE_SPACE_MISMATCH`（在 `disclosures.captureSpace` 中披露）；双端均为预裁剪的 `app-content` 时，`eval_lib.subject_crop_box()` 自动跳过 `content_band()` 避免二次裁剪，并在 `crop.preCropped` 与 `disclosures.captureSpace` 中显式标记。

直接评估时核对首图、交互后图和 DOM 的已声明摘要、端、状态及视口。显式指定图片时核验实际被评分的文件。独立后态回执须与基态中的后态摘要一致。同名场景优先匹配状态标识，禁止用夹具别名覆盖不可比结果。

已同步 App Content 的组件可以使用与截图同空间、同状态的冻结 DOM 提供树证据，不依赖特定平台的原生 XML。无树、错态、几何冲突或证据过期时保留缺证说明。交互四图尺寸不一致时保留为 N/A，禁止截取共同左上角掩盖偏移。
原屏文件指定 App Content 时先按实际内容边界同步各通道。跨技能清单导入会自动派生并绑定快照，详见[交付契约](cross-skill-handoff.md)。

## pageChecks

可选的基础页面核验。按页面契约预先选定两个以上有区分度的可见文字，避免用通用按钮、敏感数据或随输入变化的值确定页面。相邻状态共享底层内容时，应声明排除文字，例如弹窗标题。未指定的状态沿用默认规则。

```json
{
  "comparabilityGate": {
    "pageChecks": {
      "overview": {"anchors": ["Account overview", "Recent activity"], "exclude": ["Confirm changes"]}
    }
  }
}
```

- 独立配置 pageChecks 时，状态必须为 `kind=page`、`unit=page` 的基础页面，使用 `ends/{source,target}/<state>.png`。组件与 `#after` 不参与。每端都必须匹配全部锚点并且不包含排除文字，色彩丰富的错页也阻断。核验前对文字做 NFKC 归一、忽略大小写、折叠空白、去掉行首项目符号。锚点按整行匹配，排除文字按子串匹配。
- 通过[跨技能交付](cross-skill-handoff.md#页面核验与检查点组件)导入时，执行绑定的基础页可以分别声明初始和动作后锚点。由导入器生成对应的门禁状态并冻结规则。此时仅使用交付清单中与该端、该帧绑定的 DOM，不允许替换为相邻页面或本地追加的 OCR。
- 独立运行时优先使用本地 OCR。macOS 上可分别运行 `swift scripts/page_ocr.swift source ends/source/overview.png` 和 `swift scripts/page_ocr.swift target ends/target/overview.png`。其他平台可由可信识别器生成同名 `.ocr.json`，字段为 `state`、`end`、原 PNG 的 `sha256`、`lines` 数组。每行含 `text` 与左上角原点的归一化 `bounds=[x,y,width,height]`。OCR 可能含敏感信息，限本地使用。哈希用于检查文件一致性，采集来源需另行验证。
- 独立运行缺少 OCR 文件时，允许读取同名 `.dom.json` 的 `nodes`，要求 `.capture.json` 为 OBSERVED，截图与树摘要、状态、端和视口一致。已有 OCR 错页或过期时不会改用节点树。
- PNG 至少 2048 字节，短边至少 64 px。去掉上下各 4% 后，灰度相对中位数偏差至少 24 的像素占比须达到 0.1%，横向灰度跳变至少 24 的占比须达到 0.08%。各文字框内至少三行像素各有六次跳变，过滤空白和纯色骨架。该区域只用于核验，不裁剪评分图。
- **锚点选词避坑**：避免选用被半透明遮罩（scrim）覆盖或背景模糊的底层文字（其水平灰度跳变弱，易未过边沿门槛），也避免少于 4 个字符的极短按钮词（如 `Yes`/`OK` 宽度窄，单行横向跳变不足 6 次）。弹窗/浮层状态优先选前景正文或较长按钮文案；不确定时可先运行 `python3 scripts/page_evidence.py --suggest-anchors ends/source/<state>.png ends/target/<state>.png <state>` 列出双端均过可见性门槛的共同候选词。
- 仅双端通过时替代色数条件。保留对比度、尺寸、稳定性、动画同步和外来窗口检查。回执保存原色数、结构信号、匹配数、证据摘要和 `disclosures.pageStatus`（`LOW_INFO_VERIFIED` 或 `VERIFIED`）。无结构、证据缺失或不一致、文字不匹配分别记 `*_NO_STRUCTURE`、`*_UNVERIFIED`、`*_WRONG_STATE`。缺图仍为 `*_MISSING`。
- 计分及出报告前从 `run.outputRoot` 上一级的 `receipts/comparability-gate.json` 复核证据。修改规则、图片或识别结果后重新跑门禁（显式传 `--out <work>/receipts/comparability-gate.json` 确保回执同步）及指标。未核验的交互后截图单独保留。页面统计见 `pageDiagnostics`，不计入 G12/G13。同源数据、起点和行为等价性仍需独立验证。

## 1a. 判据 v2：就绪证据链、LOW_INFO 双端语义与空态语义

在三层判据之上，按「就绪证据链（ready ∧ 绑定）」修正三类把「画面已静止」误判为
「不可比」的假阳性（`liveCapture.contentGatePolicy`，默认 `evidence-chain-v2`；
`legacy-dark-row` 复现旧口径）。修正不改任何阈值，只把否决权交还给更强的证据：

1. **就绪证据链覆盖（requireStableRender）**：manifest `stable=False` 的超时行，
   当就绪证据链在位（ready 回执 ∧ fixtureBound）且超时原因属于以下三类时判「已稳定」，
   逐行披露 `row.disclosures.contentGateRecovery`：
   - `low-content` ∧ 非空白：浅色内容可能低于深色行阈值，结合就绪、绑定与帧稳定性判断。
   - 空白族（`duplicate-frame`/`subject-blank`/`blank-or-tiny` ∧ manifest 非空白=False）：
     画面静止且为空——是否可比由空态语义（下第 3 条）判定，空白帧与同端其它空白帧
     同签名不构成「未渲染」证据；
   - `duplicate-frame` ∧ 非空白：ready/绑定/非空白在位时为真实渲染的数据巧合（两个
     fixture 渲染出同画面）而非宿主兜底——判已稳定并披露 `duplicateGroup`（样本冗余
     可见不隐藏）。
   `splash-like`（高饱和启动页）、`still-changing`（画面未静止）、`ready-missing` 与证据链
   缺失保持 `*_UNSTABLE`，不放宽。已采清单（采集侧 v2 落地前的旧数据）由本门禁按同一
   证据链重判，新采集在 `wait_stable` 内不再产生这类超时行。
2. **LOW_INFO 双端语义**：单端低信息 = 渲染差异（色数是像素层该计量的差异，不构成
   「不可比」），仅逐行披露 `row.disclosures.lowInfoEnds`；双端同低（两帧都缺乏可判
   信息）才保留 `*_LOW_INFO` N/A。
3. **空态语义**（`capturePhenotyping.emptyStatePolicy.enabled` 声明时，契约见
   mock-matrix §4）：注入干净（双端 fixtureBound ∧ 无 FIXTURE_MISS）的空白对——
   - `blank-vs-content`（单端空白）：真实分歧 → `COMPARABLE`（像素层自然判 FAIL，
     披露 `row.disclosures.blankSemantics`）；
   - `blank-vs-blank`（双端同空）：按空态政策计「一致」→ N/A 留分母并记
     `BOTH_BLANK_CONSISTENT`（不进可比对均值、不冒充一致通过、不计 0 分）；
   - 注入不干净的空白维持 `*_BLANK` N/A（采集故障，非空态语义）。
   空态政策未声明时维持旧口径（空白一律 N/A）。
4. **兜底特赦**（`emptyStatePolicy.fallbackStates` 声明兜底 / 空态夹具 id 列表时生效）：
   只有声明过的状态在双端同为空白（且注入干净）时计「一致」——不计分、不进均值，
   `row.disclosures.fallbackState=true`，汇总计入 `summary.fallbackConsistent`；未声明的
   双端空白不再计一致，维持 `*_BLANK` N/A 并披露 `blankSemantics=blank-vs-blank-undeclared`
   （采集故障不能冒充空态）。未声明该列表时沿用第 3 条口径。
   **空白并不就是兜底**：声明须有夹具文档证据，逐 id 对照 mock-set 夹具的 `dataState`
   （`fallback`/`empty`）或 `provenance` 中的兜底 / 空态标记（否定表述如「非兜底」不算）；
   无标记、`dataState=normal` 或文档缺失的声明一律拒绝（按未声明处理），留痕于
   `thresholds.emptyStatePolicy.rejectedFallbackStates`。
   判空白时一并采信采集清单的 `nonBlank=false`（按内容带判定）：整图对比度会被状态栏抬高，
   「白页加状态栏」在整图像素判据下不是空白。

回执新增汇总计数：`summary.contentGateRecovered`（就绪链恢复行数）、
`lowInfoDisclosed`（单端低信息披露行数）、`consistentBlank`（双端一致空态行数）、
`foreignWindow`（外来窗口披露行数）；
`thresholds.contentGatePolicy` 与 `thresholds.emptyStatePolicy` 随回执发布。

5. **外来窗口覆盖**（`foreignWindowPolicy.appPackages` 声明被测应用包名后启用，可按端用
   `appPackagesByEnd` 覆写）：布局树里**完全没有被测应用包名的节点、却出现其他窗口
   （系统 UI / 桌面 / 其他应用）的节点** → 该端记 `*_FOREIGN_WINDOW` N/A（截图是在被
   覆盖时拍的）。这是正向证据判定：空白页面照样会 dump 出应用自身节点，**空白不触发
   本判据**；应用节点与外来节点并存（如最近任务浮层）只披露
   `row.disclosures.foreignWindows`，不改判。
`render_fidelity` 的 G12/G13 稳定判据与本节同口径（gateCrossCheck 一致性）。

## 2. 判定结果

| 结果 | 含义 | 后续动作 |
|---|---|---|
| `COMPARABLE` | 可作为迁移差异的评分证据 | 进入像素/DOM/交互指标与均值 |
| `N/A` | 不可比，附逐条原因码 + 人读解释 | **保留分母**；不评分、不进均值；报告中显式列出 |
| `BLOCKED` | 门禁本身无法运行（配置缺状态、摘要缺失） | 停止计分与报告结论，先补配置 |

`COMPARABLE` 只证明「这一对可比较」，**不证明 UI 已还原**；`N/A` 也不是 0 分。

## 3. 分母与均值纪律

1. **分母不缩**：所有声明状态（含 N/A）都计入分母；报告写「可比对 X / 总数 N」。
2. **均值只对可比对态计算**：SSIM / LPIPS / DOM 均值、分档分布、最差值等，
   分母是 `COMPARABLE` 集合；不得把 N/A 当 0 拉低均值，也不得只报可比对态而隐去 N/A 数量。
3. **禁止补位**：单端缺失时不得用另一端截图、页面裁剪图、其他批次截图补位。
4. **逐条原因**：每个 N/A 必须有原因码 + 人读解释，进入「未解决问题」集中表。
5. **交互态分口径**：`#after` 态的可比性独立判定（身份对账、四图齐备），
   不与静态态混算；静态可比不代表 after 可比。
6. **页面态单列**：页面级不要求组件级绑定回执，但要求同数据回放与同起点；

**`#after` 态自动派生（实拍轮）**：未显式给 `comparabilityGate.states` 时，除静态态外，
`comparability_gate.py` 从 `ends/interaction/capture-manifest-<end>.json` 自动派生
`<fid>#after` 态——after 截图取 `roots/<end>/<fid>#after.png`、fixtureBound 复用静态
manifest 行旁证、期望身份取 `afterDir`（`mock-set/after/<fid>.json` 的
`afterInputSha256`），与双端交互回执 `afterInputSha256s` 逐条对账；缺回执或不一致 →
`AFTER_IDENTITY_MISMATCH` 留分母。
`deriveAfter:false` 保留显式接管口径；页面态仍须显式声明（避免臆造身份）。
   页面分与组件/楼层分不混算。

## 4. 配置与回执

```jsonc
{
  "comparabilityGate": {
    "enabled": true,                 // false = 可审计豁免（须写原因）
    "minColors": 3000,                // 信息量门槛（distinctColors）
    "minStd": 8,                      // 低对比度补充门槛（默认与 nonBlank 一致，可收紧）
    "requireFixtureBound": true,      // 非 page 态要求双端绑定/消费回执
    "requireSizeEqual": true,         // 双端截图尺寸必须一致
    "requireAfterIdentity": true,     // after 态要求身份对账
    "roots": {"source": "ends/source", "target": "ends/target"},
    "captureManifests": {             // 可选：自动派生 static 态 + 取 fixtureBound 旁证
      "source": "ends/source/capture-manifest.json",
      "target": "ends/target/capture-manifest.json"
    },
    "states": [                       // after / page 必须显式声明（避免臆造身份）
      {"state": "card-x-default#after", "fixtureId": "card-x", "kind": "after",
       "expectedAfterSha256": "<canonical-after-sha256>",
       "evidence": {"source": {"fixtureBound": true, "afterInputSha256": "<sha>"},
                    "target": {"fixtureBound": true, "afterInputSha256": "<sha>"}}}
    ]
  }
}
```

回执 `receipts/comparability-gate.json`：

```jsonc
{
  "contract": "comparability-gate.md",
  "verdict": "PASS",
  "thresholds": {"minColors": 3000, "minStd": 8, "...": "..."},
  "rows": [
    {"state": "...", "kind": "static", "verdict": "COMPARABLE|N/A",
     "reasons": [{"code": "TARGET_LOW_INFO", "label": "目标端低信息量（色数不足）"}],
     "source": {"png": "...", "std": 0, "colors": 0, "size": [0, 0],
                "nonBlank": true, "fixtureBound": true},
     "target": {"…": "…"}}
  ],
  "summary": {"total": 0, "comparable": 0, "na": 0,
              "comparableShare": 0.0, "byReason": {}},
  "scored": ["..."], "na": ["..."]
}
```

报告生成器必须消费该回执：`scored` 决定计分集合，`na` 决定 N/A 清单与原因；
回执缺失时按「未运行可计分门禁」披露，不得默认全部计分。
`scripts/ui_scores.py` 同样先读该回执：命中 `N/A` 的状态不进入像素均值，
并在 `ui-scores.json#summary.comparabilityGate` 回写口令；缺失时退回 `valid_png`（非空白）判定并显式标注。

```bash
python3 scripts/comparability_gate.py --config eval-config.json \
    --out receipts/comparability-gate.json --list-na
python3 scripts/comparability_gate.py --self-test
```

## 5. 报告呈现契约

1. **KPI 必须并列**：`可比对（计分）X / 不可比（N/A）Y / 状态总数 N`；
   均值卡注明「分母 = 可比对态」。
2. **匹配对卡片**：不可比的对保留四列证据，但打 `不可比 · N/A` 徽章并写原因；
   不使用「空白 vs 内容」的图作为对齐证据。
3. **明细表**：每个状态一行，列 `状态 / 类型 / S_pixel / S_state / DOM / 计分状态 / N/A 原因`；
   `计分状态` 只有 `SCORED` / `N/A` 两值，不用空值或 0。
4. **未解决问题**：按原因码聚合（缺失 / 空白 / 低信息量 / 未绑定 / 尺寸 / 身份），
   逐条列出状态名与处置建议。
5. **不做「洗白式」汇总**：不得只展示可比对态的漂亮均值而隐去 N/A 数量；
   也不得把 N/A 从分母删除后再算覆盖率。

## 6. 与其它门槛的分工

| 门槛 | 回答 | 关系 |
|---|---|---|
| S0 UI 分析汇总 | 评什么、怎么分型、哪些是已知差异 | 决定分母来源 |
| P-1 / P0 / P0.5 | 双端是否可比（设备/数据/起点/容器） | 可计分门禁的前置；未过即无有效证据 |
| nonBlank 判据 | 画面是否为空 | 本门禁的第二层 |
| G12 渲染保真度 | 是否「正确 render」而非「有画面」 | 与本门禁互补：G12 约束宣称，本门禁约束计分 |
| **可计分门禁** | **这一对能不能打分** | 位于指标计算之前、报告计分之前 |

不得用本门禁 PASS 冒充「双端已正确 render」「交互样本已验证」或「验收通过」。

## 7. 检查清单

- [ ] 所有声明状态都出现在门禁回执里（含 N/A）。
- [ ] N/A 都有原因码 + 人读解释，并进入报告「未解决问题」。
- [ ] 均值/分档/最差值只基于 `COMPARABLE`，且报告写明分母。
- [ ] 没有用单端图、页面裁剪图或既有截图补位。
- [ ] after 态独立判定身份，未与静态态混算。
- [ ] 页面态单列，未与组件/楼层混算。
- [ ] 阈值来自配置并随回执发布，脚本内无轮次常量。
- [ ] 回执缺失时显式披露「可计分门禁未运行」，不默认全计分。

## 8. 截图结论更准确（A1–A3）

### A1 · 主体裁剪（`normalization.cropTo = subject-bbox`，默认）

稀疏组件只占屏幕一角，整图背景会稀释像素差异。可比性、像素与 UI 评分应采用一致的裁剪规则。

- **主体框**：每端取「内容带内非背景像素」的外接框（`live_capture_lib.subject_box`）。
  门禁的 std/色数在**各端自身主体框**内计算（并集框会把「位置不同」误判成空白），阈值随
  框面积缩放（A2）。
- **裁剪顺序**（`eval_lib.score_candidates`，三种口径一致）：
  ① 完整设备截图（原图留存，保证证据可追溯）→ ② **先剔状态栏**：两端裁到**同一区间**，即双端
  内容带的交集 `contentBand`（树宿主内容带优先，无树时回退像素实测的状态栏底缘）→ ③ 再按 crop
  口径**四边定界**（主体框 x/y/w/h，见下）→ ④ 只对 ③ 之后的区域做像素比较。两端各自的内容带
  不一致时 `bandMismatch=true` 随行披露（仍按交集比较）。布局树/DOM 在双端渲染时直接采集并
  归一后比较，**不经过截图裁剪**。
  **page 粒度例外（`normalization.crop.pageCrop = full-screen`，默认）**：page 态不走裁剪——
  全屏整图对照（截图/录制直接整幅），状态栏等 OS chrome 如实入图入分，展示层与计分层同口径
  （`subject_crop_box` 返回 `mode=page-full-frame`、`contentBand=null`；报告四列同全屏）。
  page 空白/低信息量判定随之在全屏图上（状态栏像素计入），空白判读由色数阈值与采集侧就绪
  证据链（content-gate v2）兜底；`pageCrop=content-band` 回旧口径（主体框 ∩ 内容带），
  全屏与内容带两口径的分数**不可互比**。
- **像素评分的比较区域**（`normalization.crop.scoreAlign`，`eval_lib.score_candidates`）：
  - `own`：各端按自身主体框裁剪，左上角对齐，比较两者交集。起点门禁负责校验宿主偏移。两端主体框的
    位置/尺寸差作为诊断量 `subjectDelta {dx, dy, dw, dh, iou}` 逐状态披露，**不计入分数**；
    尺寸差本身是布局差异，看 `subjectDelta` 与 DOM `boundsMatchRatio`、`matchedIoUMean` 和局部尺寸差。
  - 位置不一致（两端主体框 IoU < `disjointIou`，如源端左上、目标端右下的回顶按钮）属于真实
    缺陷而非亚像素偏移：不进入 `own` 对齐，沿用 `own-boxes-min`——各自位置各比一次，逐指标
    取最差；一端有部件另一端空白的位置得低分，位置错误不被留白掩盖。摘要
    `subjectDelta.positionMismatch` 列出这些状态。
  - `union`：并集框，两端使用相同坐标。
  - `diff-bbox`：双端像素差非全 0 的首/末行+首/末列共同包围盒、两端同一坐标（references/diff-bbox-crop.md
    的五步策略；先剔状态栏内容带。差全 0 回退整图、差异区 < `minCompareSide` 回退主体并集框，回退原因随行
    披露 `row.crop.reason`）。位置/尺寸差计入像素分。
  - 两端主体框交集边长 < `minCompareSide`（8px）→ `SUBJECT_OVERLAP_TOO_SMALL`，N/A 留分母。
- 回执逐行披露 `crop {mode, boxes, compare, subjectDelta, areaRatio, reason}`，指标
  `summary.cropNote` 说明口径、`summary.subjectDelta` 汇总位置/尺寸差；`cropTo: none` 回到整图。

**裁剪与整图不可直接比较**。裁剪会改变文本、边缘与背景的权重。按相同区域标定阈值与噪声底，使用 `pixel-metrics.json` 的 `summary.thresholdBasis` 披露判定依据，未标定时只作诊断。

标定用 `noise_floor.py`，两种输入，比较区域都与计分相同（各端自身主体框对齐交集）：

- `noiseFloor.repeatRuns`（**重复截图**）：同一 mock-set、同一宿主，用只改 `run.id` /
  `run.outputRoot` 的配置副本跑两遍 `live_capture_batch.py --end both --only-static`，
  按 fixture × 端 两两配对。它量的是**采集噪声**（就绪判定、图片加载时序、动画相位），
  不含跨端渲染差异。回执 `identicalShare` 接近 1 时建议阈值 ≈ 1 − margin，含义只是
  「低于阈值不是采集噪声」，不说明跨端渲染（字体栅格化、字距）能达到该值。
- `noiseFloor.pairsDir`：人工确认合格的成对截图 `<name>.a.png` / `.b.png`（可带 `.xml`）。

回执 `scoringBasis`（实际比较区域）与 `scoringBasisExpected`（计分口径）不一致时
`basisConsistent=false`、建议阈值不可用；报告 F 节据此披露。OCR 类既有指标可用 `--no-ocr` 跳过。

### A2 · 阈值随裁剪面积与单元类型缩放

`minColors_eff = max(colorsFloor, minColors × areaRatio^0.5) × unitFactor`（component 0.6、
floor 0.8、card/page 1.0，`normalization.crop`）。小区域按有效面积缩放阈值，仍须核验非空白与真实内容。

### A3 · 自动播放动画同步

轮播/ swiper 等自动播放组件两端帧不同步时像素分只反映「截到了哪一帧」。配置
`comparabilityGate.animationSync {fixtures|kinds|units, mode: freeze|frame-index, frameIndex}`，
批量采集通过启动变量 `freeze`/`freezeAnimation`（默认 0，不改变既有行为）要求宿主冻结；
门禁检查两端 manifest 行的 `animSync`：均为 `frozen` 或同为 `frame-index:N` 才可比，否则
`N/A · ANIMATION_UNSYNCED`，`live_capture_qa.py` 给出对应 retake 动作。宿主未实现令牌时
这类 fixture 如实 N/A，不以「差不多同一帧」计分。
