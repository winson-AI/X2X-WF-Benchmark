# 双端浏览器验证与自动降级

启用 [App Content 比较](fidelity-checks.md)时，宿主在 `summarize` 的上下文后传入实际截图集合，供适配器核对原件摘要。即使未开启业务截图绑定，也要提交窗口实测和 `captureSpace`。浏览器只截取应用视口时，系统状态栏高度为 0。

本方案适用于可在浏览器重放的界面。运行器负责选择采集方式、冻结证据、验收与重试。命令行 Playwright 和 Computer Use 内置浏览器分别提供采集能力。

## 选择执行方式

```mermaid
flowchart TD
    A[读取场景和模式] --> B{浏览器模式}
    B -->|cli 或 auto| C[命令行 Playwright]
    B -->|computer-use| G[宿主采集]
    C --> D{执行结果}
    D -->|运行成功| J[双端证据校验]
    D -->|页面或用例错误| X[保留真实失败]
    D -->|启动环境不可用| E{允许自动切换}
    E -->|否| X
    E -->|是| F[记录原因并从源端重新执行]
    F --> G
    G --> H{宿主返回完整证据}
    H -->|超时或缺失| I[BLOCKED]
    H -->|是| J
    J --> K{业务与视觉一致}
    K -->|否| L[差异诊断与修复]
    L -->|同一方案复验| J
    K -->|是| M[独立审计]
```

| policy.browserVerification.mode | 行为 |
|---|---|
| cli | 只执行原始钩子。省略该项时默认使用此模式 |
| auto | 优先 CLI。浏览器环境不可用时自动切换一次，源端与目标端都重新采集 |
| computer-use | 直接使用宿主。仍执行两端构建、代码分析、生成和独立审计 |

以下配置展示两端各自的预览入口与文件白名单。目标端白名单也包含生成的静态资源。

```json
{
  "policy": {
    "viewport": [440, 260],
    "browserVerification": {
      "mode": "auto",
      "timeoutSeconds": 180,
      "adapter": "computer_use.js"
    }
  },
  "source": {"preview": {"entry": "index.html", "files": ["index.html", "plus.svg"]}},
  "target": {"preview": {"entry": "index.html", "files": ["index.html", "plus.svg"]}}
}
```

timeoutSeconds 为宿主单场景预算，默认 180 秒，可选 1–1800。顶层 timeoutSeconds 控制普通命令。adapter 相对配置目录，供宿主读取，其内容与通用采集脚本均校验摘要。混合工程可将 UI 用例单独分组，逻辑用例照常走通用验证。

## 命令行插件约定

Use the same provider on both sides. In auto mode, switch only for a missing executable in source.run, source.observe, target.run or target.observe, or when one of those hooks returns exit 75 with this JSON before opening a page. Accept only module or launch as phase.

```json
{"ok":false,"code":"BROWSER_UNAVAILABLE","phase":"launch","reason":"Browser executable missing"}
```

Signal unavailable modules, missing browsers or OS launch denial only. Block on build errors, selector failures, page exceptions, ordinary timeouts or malformed responses. Route business and visual differences to gaps and repair. Never infer availability from stderr text or switch providers to hide differences.

Preserve the original run, stderr.log and fallback.json. Restart both sides in fresh copies under computer-use/ and freeze a new baseline even on target failure. Never mix screenshots. Require replayable generation and preparation with isolated data. Pin a mode before actions with non-repeatable side effects.

## 宿主如何接管

```mermaid
sequenceDiagram
    participant R as X2X 运行器
    participant H as Computer Use 宿主
    participant B as 内置浏览器
    loop 源端及每轮目标端的每个场景
        R->>H: X2X_BROWSER_REQUEST
        H->>B: 打开临时预览并固定视口
        B-->>H: 组件与初始帧
        H->>B: 按用例回放操作
        B-->>H: 逐步状态与结束帧
        H->>R: 本机表单提交证据
        alt 标识与证据有效
            R-->>H: Evidence received
        else 证据缺失或超时
            R-->>H: BLOCKED
        end
    end
```

由具备 Computer Use 权限的执行宿主执行以下步骤。普通终端无法自行调用聊天客户端的浏览器工具。用户无需切换全局权限，也不需要手工复制截图。

1. Load the [capture functions](../scripts/computer_use.js) and trusted profile adapter in the host JavaScript session. Use only public host APIs. Do not inject scripts or execute arbitrary page or case data.
2. Keep x2x.py running and monitor stderr. Parse the single JSON line following X2X_BROWSER_REQUEST as job. Verify the side, case and allowed actions. Use only the current preview, form, actions and credentials. Do not supply expected answers.
3. Open job.preview in an isolated temporary browser tab. Verify visible controls, roles, names, bindings and host viewport support. Call captureCase. Fix the viewport and initial pointer position, read actual values after each step, check two frames before and after for stability and restore the viewport in finally.
4. Open job.form for this job. Verify Browser evidence and Submit evidence, call submitCase and check Evidence received. Close temporary tabs and continue monitoring the original process. Follow host permissions and never fake a receipt.
5. Inspect result.json and evidenceRoot. Report the final status only after input, action, business, media, asset and audit checks. Never treat receipt as acceptance.

以下代码展示支持 cua 接口的宿主如何响应采集请求。

Select the browser in a separate first call. Follow the host interaction protocol and inspect each page before acting.

```js
const tab = await cua.createBrowserTab("iab", job.preview, {visible:false})
// 确认控件后，使用当前浏览器的 viewport 能力和已核验的适配器。
const browser = await cua.getBrowser({id:"iab"})
const viewport = await browser.capabilities.get("viewport")
const payload = await captureCase(tab, viewport, job, counterAdapter)
await tab.goto(job.form)
await tab.getAXState()
// 确认表单后提交。失败时也应关闭自建标签页。
await submitCase(tab, job, payload)
await tab.close()
```

## 替换采集器
- Implement read(tab), act(tab, action) and summarize(states). Each method may return a value or a promise. Read actual viewport, component DOM and business state. Validate each action before execution and return the executed action in the same format, including identifiers for structured actions. Return consumedInput, observations and optional assets. Use relative filenames referenced by rendered controls for allowlist hashing. Verify locale, theme, fonts and data parity.
- For a custom host, configure `"browser.fallback": ["{python}", "{base}/host.py"]` in plugins to replace the local form. Read side, case, output and [context](protocol.md) from stdin. Launch and observe every case. Return the standard observe response with nonempty evidence. Write genuine PNG or JPEG screenshots relative to output at the declared size. Handle isolation, cleanup, devices and raw evidence.
- Serve trusted static previews only. Bind to 127.0.0.1 with a random port and one-time paths. Check Host, Origin, job and case IDs. Limit each form to 16 MiB. Never share temporary URLs, raw DOM or screenshots externally. Use a dedicated host for remote services, recording, devices or authenticated sessions.
- 内置接收器仅提供可信静态预览。使用随机端口和一次性路径，仅绑定 127.0.0.1，校验 Host、Origin、任务及用例标识。单次表单上限 16 MiB。不要外发临时 URL、未脱敏 DOM 或截图。依赖远程服务、录屏、设备驱动或登录态的场景应使用专用宿主。

启用[业务观测](evidence.md)后，宿主调用 `read(tab, context)`、`act(tab, action, context)` 和 `summarize(states, context)`。其中 `context` 只包含本次的 `evidenceContext` 和 `collection`。用前者核对执行身份、构建和输入，按后者启用探针。汇总结果在 `observations` 同级提供本次实测的 `behaviorEvidence`。只有 `collection.capture` 为真时，汇总方法还会收到第三个参数 `frames`。其 `before` 和 `after` 是两次截图的 Base64 字符串。用 `before` 解码后的原始字节计算 `screenshot` 摘要，用同帧的 `observations.tree` 计算树摘要。缺少实际触发或探针记录时保留阻塞，禁止按请求拼造观测。

启用[字段断言](field-checks.md)时，按 `collection.fieldChecks` 采集运行树，保留各端当前执行身份。若同时开启业务同帧采集且存在操作，请求会带 `collection.afterTree=true`。此时 `observations.tree` 仍与操作前截图绑定，另把操作后的实测树放在回执顶层的 `afterTree`。如还提交 `beforeTree`，必须与操作前树一致。外层 `runId`、字段身份及业务记录中的运行标识必须一致。命令行和宿主降级重采遵循相同约束。

宿主回传须遵守[执行记录要求](case-quality.md)。启用[构建分组](build-groups.md)且未声明字段或业务观测时，汇总结果需在顶层提供 `buildContext`。接收器会核对执行状态，并保留输入摘要、触发记录及构建身份，供编排器按当前场景验证。

## 结果与排查

从 result.json 读取 browserProvider、fallback 和 evidenceRoot。未切换时证据根为原输出目录。切换时以 evidenceRoot 指向的目录为准。检查 baseline/source/cases 和 attempt-NN/target/cases 下的 job.json、response.json、before/after 图片与 DOM 文件。PNG 与 JPEG 原样保存，比较默认按文件摘要执行。

| 现象 | 处理 |
|---|---|
| 终端停在 X2X_BROWSER_REQUEST | 运行器正在等待宿主处理本次采集。没有宿主时到期返回 BLOCKED |
| 页面缺少组件或图标 | 核对入口、白名单、资源路径和实际控件，不能用空图占位 |
| 截图不稳定或尺寸不符 | 检查动画、字体、视口、缩放及设备像素比，重新采集 |
| 两端交互结果不同 | 查看 gaps.json，按场景修复后用同一采集方式复验 |
| 采集超时或缺少证据 | 返回 BLOCKED，保留已完成的记录。修复环境后换新目录重跑 |

## 检查点与录屏

开启逐步动作检查时，宿主必须提交首尾和每个中间边界的稳定截图及原始 DOM。双帧一致后按操作序号保存为 `step-1`、`step-2` 等文件。即使没有业务窗口或录屏，中间边界仍须完整。使用[连续窗口](path-windows.md)、[事件时序](event-path.md)、动态帧或运行会话时，`read` 和 `act` 分别返回同一时间轴的 `at` 和 `triggerAt`。

宿主将采样树、触发记录和时间与 `summarize` 返回的动作帧和派发回执逐项核对。若 `read` 提供帧 `id`，或 `act` 提供 `before`、`after`，汇总记录也须一致。执行身份冲突、采样跳过或计划被改写时立即停止派发。启用[运行会话](runtime-session.md)后使用 `collection.runtimeSession.runId` 并回传 `captureSession`，打开和清理由独立钩子记录。计算 `observationsSha256` 时使用接收器写入的相对文件名（如 `before.png`、`after.png`、`capture.video`）以及白名单资源的实际摘要。中间截图与 DOM 单独保存，不加入 `observations`。

需要录屏时由具备录制能力的适配器提供 videoBase64。定时提取的 visualFrames 每项遵循[动态帧约束](fidelity-checks.md)，传输时用 imageBase64 替代 image。接收端比对 videoSha256 并生成相对文件引用。采集器须提供真实录屏及对应帧，整份表单上限为 16 MiB。更大原件可使用项目采集钩子和文件回执。缺失录制能力时保持阻塞。

启用 DOM 采集知识时，本机宿主从 job.json 的 domKnowledge 读取当前端绑定。适配器通过 read、guard、act、summarize 的上下文接收该绑定，核对并使用采集指南后由 summarize 返回 domKnowledgeSha256。禁止向预览页面注入文件路径、文档或绑定。缺失或串端回执须重新采集。
