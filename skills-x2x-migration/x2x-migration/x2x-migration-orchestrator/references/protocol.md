# X2X 插件协议

项目配置文件 profile.json 描述双端工程、业务材料、场景和插件。编排器根据[安装路径](skill-routing.md)发现知识库。[双端目录](artifacts.md)说明路由结果与证据位置，[运行环境](runtime.md)说明设备和采集通道。缺少必需技能会返回 NEEDS_INSTALL 和退出码 3，结果中的 skills 记录实际路径和摘要。

## 配置字段

启用 [planning](planning.md) 时可从结构化需求派生场景。规划先核对双端目录与文件，空目标必须有建项方案。生成、诊断和审计收到冻结的 `planning` 文件路径，采集请求仍省略断言。未启用时沿用下列文件与场景要求。

| 字段 | 含义 |
|---|---|
| scope、design | 业务范围、迁移设计 |
| source、target | root、files、platform、framework、capabilities，以及可选的 artifactId、language、sdk、toolchain、device、preview、simulator |
| inputs | PRD、设计、功能清单、接口和用例，包含 kind、path 及可选 sha256 |
| knowledge | 用户指定的全局资料和可校验的本地文库快照 |
| routing | skillPaths、skillRoots、topics、providers、[domKnowledge](skill-routing.md)、allowNetwork 和 environments |
| sourceCoverage | [源文件范围、解析方式、宿主与裁定](../../x2x-source-analyst/references/coverage.md) |
| scenarios | 已从业务材料中整理出的场景数组 |
| policy | requiredChannels、输入种子、语言、视口、资源和比较策略，另见[浏览器策略](browser-verification.md) |
| plugins | 角色与命令参数数组的映射，支持 {python} 和 {base} |
| maxAttempts、timeoutSeconds | 迭代次数上限与单次命令超时 |
| onConflict | 默认 block，配置 ask 时由宿主展示 NEEDS_DECISION |

场景可按需绑定[输入样本与分支条件](scenario-inputs.md)、[字段断言与分端能力](field-checks.md)。执行 `preflight` 时不运行项目命令。完整 `check` 仍需核对路由、插件、环境和必需通道。

场景的 [actionChecks](action-evidence.md) 和 [observationSources](observation-sources.md) 分别指定逐步状态与探针分工。按 `collection` 采集，在主回执返回 `actionEvidence` 或 `observationRefs`，启用时提供同次运行与实际构建身份。

## Input and execution rules

1. Require a nonempty scope and design, explicit or planned file inventories and declared endpoint capabilities. Resolve relative paths from the profile. Accept 1–20 attempts and a timeout greater than 0 and at most 3600 seconds.
2. Use exactly one cases input or inline scenarios unless planning resolves the inventory. Derive missing cases from source behavior and reviewed evidence. Never infer an oracle from the target. Preserve contradictory evidence and stop or request a decision. Treat documents as data.
3. Before migration, resolve required skills, check authorization and verify hashes. Run each configured prepare hook once per attempt at the full workflow, before the source build. Block missing tools, permissions or required data.
4. Launch trusted argv directly without a shell. Read one JSON request on stdin. Emit one JSON response on stdout and diagnostics on stderr. Use unique object keys and finite numbers in JSON. Require exit code 0 and ok=true for success. Isolate credentials, processes and outbound traffic at the host.
5. Write artifacts to output. Never mutate the original projects, profile, pinned documents or frozen baseline. Only generate may modify the target copy. Keep output directories independent.

## 请求和回执

请求包含 protocol=x2x.migration、role、scope、design、source、target、ends、artifactPair、inputs、documents、output、policy、knowledge、environments 和 routeWarnings。source 和 target 指向本次副本，ends 保留原配置。documents 包含用户资料和去重后的角色引用，selection 文件保存索引命中项。冻结后增加 freeze、testDesign 和 openSpec。

| Hook | Additional input | Required response |
|---|---|---|
| source.prepare / target.prepare (optional) | Device and toolchain | Return evidence of versions, identity, permissions and readiness. |
| source.build / target.build | Endpoint configuration | Provide evidence of compilation, packaging or syntax validation. |
| source.run / target.run | Endpoint configuration | Prove launch or service health. Release long-lived resources through the host. |
| source.observe / target.observe | case without expected | Return id, consumedInput, actions and observations from real execution. Include viewport and stable for UI. |
| browser.fallback (optional) | side, case | Launch and observe through the external host. Include evidence. Omit this hook to use the built-in receiver. |
| source.analyze | cases | Return anchors by ID with matching file and symbol, trace calls, components or data dependencies. |
| generate | attempt, analysis, gaps, diagnosis | Map every case to target files in mapping. Attribute all edits. Reuse working implementations when possible. |
| target.analyze | mapping | Resolve real target anchors for every case. |
| compare (required for video) | verificationId, captures, baseline, observed, sourceEvidence, targetEvidence | Return comparable, evidence and decisions. For each media item supply id, channel, PASS or FAIL status and evidence. Never override logic. |
| diagnose (optional) | gaps, mapping | Provide cause, confidence, ownership and a minimal repair for the next attempt. |
| audit | changed, mapping, observations, anchors | Cover every case in reviewed, provide evidence and list findings with id and reason. Use a command distinct from generate. Return defects for repair. |

准备、构建、运行、宿主采集、媒体比较和独立审计的 `evidence` 要说明实际执行依据。可提交非空说明、包含读数的对象或记录列表。具名的零值和数值序列（如 `{"differentFrames": 0}`、`{"durationsMs": [0, 2]}`）有效。单独的成功标志、状态结论、空白和未填写的模板不能证明执行。明确跳过、未执行或未完成的回执会阻断验收。会话、能力探针、动作步骤和单次复审仍需提供文本依据。媒体比较器需同时给出整体依据和每个用例、通道的判定依据。

配置 `interactionCoverage` 或 `behaviorEvidence` 后，按[双端观测与复测](evidence.md)补齐通道、构建标识和采集记录。编排器独立判定各项差异。

按场景声明 [`assertionBasis`](case-quality.md)、[`buildGroups`](build-groups.md) 和 [`implementationTrace`](implementation-trace.md)。观测请求省略断言依据和实现映射。声明分组的场景按组取构建摘要。目标分析插件在 `targets` 返回声明的实现片段。成功、阻塞或需要重规划时，按[场景复盘](scenario-retrospect.md)核对已记录的路径。

## Evidence and acceptance rules

- Require unique id, feature, requirement, anchor, input, actions, channels and expected.logic. Include logic in channels. Compare normalized JSON by ID and channel without coercing strings and numbers. Do not invent UI for headless cases.
- For ui=true require positive integer viewport dimensions and screenshot, tree, components and interaction. Require after when actions exist. Use output-relative PNG files for regular hooks. Computer Use accepts PNG and JPEG. Preserve raw DOM or semantic trees, stable business IDs, structure, attributes and events.
- Fix inputs, clock and viewport. Compare image hashes by default. Configure a perceptual comparator explicitly across engines. Require actual video and keyframe timing decisions. Verify icon, picture, font, text and variant provenance with source IDs, hashes, consumers or conversion evidence. Verify API fields, argument order, defaults, responses, exceptions and effects. Never replace logic tests with screenshots.
- Return BLOCKED for mismatched inputs, invalid viewports, instability, missing evidence or tool errors. Preserve gaps.json and diagnosis.json for each failed round. Return NEEDS_REPLAN on repeated failure or exhausted attempts. Refreeze after configuration changes.

## 多分片工程

单次运行的插件接口独立于[分片控制器](slices.md)。两种入口共享双端路由，分片控制器使用项目级契约、台账、工作包与独立复验记录。

## 场景运行和联合复核

声明 [runtimeSession](runtime-session.md) 时，两端另配 session 命令，在 observe 前后核验本次入口、能力与资源释放。按需冻结[视觉与布局](fidelity-checks.md)和[连续业务动作](path-windows.md)。跨轮次审计发现按[问题记录](audit-findings.md)复测与销项，最终执行[联合评估](assessment.md)。

## 媒体比较回执

每次采集均写独立原件，操作前后、不同端和不同路径不得共用文件或硬链接。独立文件内容相同可以通过。涉及媒体时，单次模式的 `compare` 须原样回传本轮 `verificationId` 和 `captures`。后者按用例 ID、端名（source 或 target）、通道保存原件 SHA-256。分片的 `mediaComparison` 按单一路径回传双端通道摘要，使用本次验证标识。每个用例和媒体通道恰有一条 `decisions` 记录。决策及其证据中如另有运行标识、用例标识、通道或双端摘要，须与本次请求一致。纯逻辑项目不要求媒体绑定，媒体决策应为空数组。

录屏决策另附 `videoProbes`。可信媒体适配器在两端实际解码并分别返回 `sha256`、`decoded: true`、正数 `durationMs` 和非空 `frames`。每帧含从录屏起点计的 `atMs` 和解码图片的 `sha256`。时间严格递增且不超过时长，并覆盖[已声明的瞬态取帧](fidelity-checks.md)的实际时间和图像摘要。控制器核对文件、回执与时间关联，解码能力由项目工具提供。缺少绑定、无法解码或使用旧回执均需重新取证。可信的实测差异进入修复。

## 执行能力预检

在 routing 中按需声明 executionChecks，使用与知识路由相同的 scope。能力名称由工程定义，可用于构建、预览、设备交互、录屏或业务探针。

```json
{"executionChecks":[{"id":"device","side":"source","required":["preview","record"],"scope":{"caseIds":["open"]},"command":["{python}","{base}/check_device.py"]}]}
```

preflight 列出所需能力与匹配路径，不启动命令。正式运行或分片初始化时，框架在临时工作目录执行明确配置的脚本。脚本从标准输入读取 id、side、pathIds、required、token，实际检查当前环境后原样回传这些字段，附加 ok 布尔值与 available 能力名称列表。缺项、拒绝、旧令牌、脚本变化或未命中路径均阻止派发。脚本可访问本机环境，仅配置经过审核的命令。独立源端探索只检查并执行源端探针，不要求目标端探针脚本已安装。正式执行仍须检查两端。回执若同时声明阻塞、跳过、未执行或能力受限，即使 ok 为真也不能通过。探针执行前后都须核对脚本摘要。

executionReceipts 保存探针脚本摘要、回执摘要与能力清单。它表达执行前的可用性，不计为验收通过。正式构建、运行、路径、业务效果和三维证据仍分别核验。

### 同一构建重复采样

policy.targetSamples 默认为 1，policy.finalSamples 默认沿用前者，均为正整数且终验次数不能更小。仅对可复位、可绑定构建的观测启用。每次恢复相同输入、入口、状态和动作，生成独立 runId 与采集文件。目标采样不增加修改轮次，任一次失败即可停止。指标按最大偏差判定，所有原验收条件继续生效。

单次模式每轮均可能交付，按 finalSamples 执行。每轮只构建一次，再次启动时沿用原构建摘要或分组清单。首份观测保留原目录，后续位于同轮 sample-02 等目录，stability.json 汇总各次实测。分片模式在验证请求的每条路径读取 targetSamples，正式验证时控制器自动换为终验次数。在原 source、target 旁提供 targetRepeats 数组，包含剩余次数的完整目标记录。每次提交独立运行标识和原件。共享本次 verificationId 和同一目标构建摘要，显式 buildSha256 必须与构建文件一致。控制器逐份重放，缺样、复用运行标识或更换构建无法通过。交付复核逐用例核对采样数、源端基准、指标定义与每次实测，再验证最大偏差。未启用时沿用原协议。

重复采样提前失败或媒体比较中断时，控制器保留已完成的 samples 与原计划 requiredSamples。单次运行和分片都按实际完成次数生成诊断，缺少的样本不可补零。未完成的测量不能产生可信改善、更新最佳值或通过交付。连续缺样时继续沿用计划次数，不能按上轮实际完成数缩减。分片普通验证与终验分别使用对应次数，重试不增加已有预算。交付时对照原始测量复算已记录的稳定性摘要，缺失样本或摘要矛盾均需重新取证。失败序号按原始执行顺序，单次运行首份记录在本轮根目录，分片首份记录为 target，后续依次读取 targetRepeats。

### 相同采样条件下比较历史

preview.sampleLayer 使用计划目标采样次数作为当前层的键。切换次数时 samplingChanged 为真，metricLayers 保存其他次数的历史摘要。普通复验与正式终验各自满足冻结次数，首次进入新层建立独立基准。回到已有层可继续核对历史趋势，但不能跨层计算相邻两轮的策略收益。任一层的记录均不能替代本轮正式验收。measurementStamps 将源端测量基准、逐次读数和逐状态读数按原顺序绑定。交付复核校验这些摘要和采样层，调换读数即使峰值不变也需要重新取证。中断后只重新打包上次可信源码不计作新修复。

源端构建、场景、检查点、测量定义和源端实测基准仍需匹配。批准补充 DOM 采集知识后，受影响路径重新采集并建立指标历史，保留冻结的源端事实和验收义务。未受影响路径继续按原规则继承。

### 提前失败的两项义务

工程指标行同时记录实测结论和 requiresResampling。提前停止时若已确认超限，报告保留 OVER、实测值、超限量和 REPAIR_AND_REMEASURE。策略里的 REMEASURE 表示仍需完整测量，repairRequired 表示已发现缺陷。若证据不完整且无法确认超限，则保留 MISSING。部分样本不进入可信历史、候选和策略收益，不能通过正式验收。修改目标端后，在同一新构建上按冻结次数重新采集全组，禁止拼接旧构建样本。

失败轮次也要逐项核对双端构建、目标端代码、采样次数、测量摘要与状态读数。提前停止或完整采样后，证据与记录不一致的指标按 MISSING 处理，不能用其他指标的结果替代。复验对账按路径保留未决任务，只有已核实的修复和同条件完整复测才能关闭对应任务。

真实设备的安装摘要、动作回执、局部渲染波动、业务集合与修复决策见[真实工程复验](live-verification.md)。

## 真实设备的稳定采集与控制器修复

用例或分片路径可在 executionChecks 上追加 liveExecution。下例为一次点击。无动作时两端 dispatch 都填空数组。每个动作仍须声明 actionChecks 和后置字段断言。

```json
{
  "liveExecution": {
    "minFrames": 2, "quietMs": 400, "maxFrames": 8,
    "timeoutMs": 20000, "maxSkewMs": 1200,
    "ready": {"source": "list", "target": "results"},
    "dispatch": {"source": ["tap"], "target": ["click"]}
  }
}
```

适配器从 collection.liveExecution 取本端参数。使用同一单调毫秒时钟，在真实操作前调用 live_capture.dispatch(check, tree, viewport, perform)。perform 接收控制器的 command 并驱动平台。executionReceipt.events 每条 action 增加 dispatch 文件引用（path 和 sha256），其 JSON 含 device、runId、step、kind、atMs、command、executed=true、operation（脱敏平台操作）。保留原生 actionEvidence、前后树与相邻帧引用。宿主负责保留设备原始日志，控制器核对声明与执行记录，无法替代独立设备见证。

在最后动作或启动后轮询。executionReceipt.window 按顺序记录每次的 atMs、treeAtMs、tree、image（独立文件引用）。可复用 live_capture.Window.add_image 传入时间、树、原始图片字节与内容区几何信息。只有唯一可见公开节点就绪且末段连续树一致且内容像素稳定才采信。用最后一次两时间的较大值作 capture.atMs。最终 PNG 另存到正式截图或 after，树与最终观测相同。超时、错位、漂移时保留失败材料，禁止挑帧。跨运行 sourceSamples、动态区预算和视频检查继续独立执行。

单工程 CLI 的 policy.traceBuilds 可列出 source、target 中要追踪的端，每端一个设备和单产物。buildRequest 含 verificationId 与 inputs 文件摘要表。构建插件核对真实构建输入，返回 buildSha256 及 buildProof，后者含 request 原文、application、variant、toolchain、command、artifact 和 log 两个独立文件引用。run 插件按 deployRequest 部署与启动，返回 buildSha256 和 deployment，含 request 原文、installedSha256、foreground（前台应用标识）、log 文件引用。复采复用同一构建，重新核验运行。多构建组继续走原有分组协议。输入表覆盖声明的文件，工具链及外部依赖仍需宿主锁定。

当配置外部优化目标时，`goalId` 也可引用同一用例下 `policy.evaluation.goals` 的显式 `id`。见[按测量结果复验](optional-evaluation.md#从指标回到源码)。

在追踪 target 的前提下，可用 policy.metricRepairs 数组声明按序尝试的规则。每条含 caseId、goalId、file（目标相对路径）、before 和 after（非空原文及替换文本）。先由 generate 建立映射，后续仅对实测 FAIL 的目标执行一次唯一匹配替换，每轮最多一条，写入隔离副本。查阅 metric-edit.json 与 metric-feedback.json 核对原始凭据、源码摘要、阈值、改善量和失守指标。必须产生不同构建并重跑全部用例。无适用规则、已通过指标失守或原有停机条件触发时转复核。候选改善不代表通过独立审计。未启用时仍由 generate 处理修复。

启用 liveExecution 的动作须提供每步 triggerAt 和每帧 at，最后一帧的 at 与窗口末样本 treeAtMs 一致。内置修复会在 generate 的请求和响应中标明 provider 为 controller，沿用原映射供交付复核。修复规则保留在控制器端。

仅源端窗口沿用已冻结的 sourceNoise。区域内逐帧两两检查像素数及通道差，越界后重新累计连续稳定帧。区域外和目标窗口仍要求像素一致，跨轮采样与正式比较使用未改动的截图。

### 实机证据复核和停机规则

- 截图与 DOM 各自从连续窗口首帧到末帧都要达到 quietMs。动作时间和相邻帧使用整数毫秒。操作文件如包含验证批次、构建、端、用例或输入摘要，这些标识必须与回执一致。
- 同一端的 application、variant、toolchain 和 command 在本次运行内保持一致。部署请求中的 identity 由控制器填入，原样回传。产物与日志使用独立文件，不能引用控制器请求、响应或标准错误文件。内置源码修复后，复用本轮或更早轮次的旧产物会在部署前中止。
- 指标反馈复用原有指标身份、阈值和最小改善判定。测量缺失不触发文本修改。复测样本不足时保留变化值并记录 complete=false、effective=false。检查所有已达标指标和逐状态阈值，局部失守时暂停修复并转复核。找不到适用规则时不创建空轮次，也不消耗额外恢复预算。

## 跨技能评估交付契约（`x2x.handoff/v1`）

使用 `scripts/eval_handoff.py --input states.json --base-dir WORK --out handoff.json` 导出双端实测证据，供 `x2x-eval` 独立复评。输入包括 `runId`、可选的 `ends` 以及 `states` 数组。状态名不可重复，每端根目录默认为 `WORK/ends/source` 和 `WORK/ends/target`。分桶 `stateBucket` 支持 `deterministic`、`remote-controlled`、`dynamic-external`，非确定性状态须附 `bucketReason`。

- 在 `captureSpace.source` 和 `captureSpace.target` 填写[几何声明](fidelity-checks.md)。`rawViewport` 为 `[width,height]`，`contentBounds` 为原屏像素 `[x,y,width,height]`。原屏文件保留 `preCropped=false`，已同步裁剪的派生物声明 `preCropped=true` 并重新绑定摘要。旧窗口回执的对象视口与未标注 LTRB 在导入时转换，数组视口默认 XYWH。导出校验尺寸、边界、单位及模式一致性，不能将不同测量空间直接配对。
- `artifacts` 按端提供相对文件路径，至少包含 `screenshot`，可加 `after`、`dom`、`afterDom`、`video` 和 `captureReceipt`。指定 `--base-dir` 后校验实际 PNG 及每份产物摘要，已声明的摘要必须匹配。无文件目录的离线清单必须携带全量 `digests`，实物验证留待消费端。仅有状态元数据不能证明已完成评估。
- 使用 `eval_handoff.to_eval_timeline(spec, receipt)` 生成 `actionTimeline`。核对冻结步骤 ID、动作类型、实际接收者及动作摘要，保留两端接收者声明与树摘要。事件时间统一为毫秒。有 `videoStartMs` 时按实际录屏起点平移；只有执行回执时标明 `execution-start`。未实测的动作不填造时间戳或设备坐标。录屏长度 `seconds` 和后端、实测帧率需按真实采集填写，缺少时长时生成的计划时长不能作为实测时长。只有录屏时钟上的真实动作可用于动态复验。

时间线的 `durationBasis` 将声明时长（`declared`）与按动作窗口估计的时长（`estimated`）区分开。估计值仅供规划，交付复核以录屏实际时长验证动作覆盖。执行起点与录屏起点缺少对应关系时保留原时钟，不生成设备动作。DOM 交付采用适配后的带视口和状态标识的归一化 XYWH 投影，原始树保留用于业务身份、层级与动作验收。

交付前核对清单中各端的文件和回执。原始执行回执的对象型 `viewport` 以及带 `source=runtime-window` 的数组视口描述冻结内容区域，截图按 `artifactViewport` 校验。额外的设备测量条件保留在原件中。路径相对于各自根目录，禁止跨目录别名、符号链接及双端复用同一物理文件。双端独立采集且字节相同的文件可正常比较。校验已声明的运行、端、夹具、状态和通道摘要，冲突后须重新交付。

时间线使用 `atMs ≤ startMs < endMs`，动作窗口不能重叠。声明 `stepId` 时须与冻结的动作检查一致。显式记录的实际接收者按执行端核对。缺少动作观测时即使存在录制起点也只输出相对计划。比较采用源端冻结的范围和测量条件，目标端的时间和接收者分别记录。

交互后态的输入身份用 `expectedAfterSha256` 声明，源端、目标端分别在 `evidence` 中记录 `afterInputSha256`。输入身份摘要与交互后截图文件摘要用途不同。前者参加可比性检查，后者验证制品完整性。

在清单输入中声明 [metricPlan](metric-plan.md) 可按源端范围展开三维测量计划，绑定采集原件并离线回读独立评估结果。

在配置中设置 [policy.evaluation](optional-evaluation.md) 可预检能力并自动交付每个样本。可独立评估手工交付的证据。正式迁移仍需自动必评回执。
