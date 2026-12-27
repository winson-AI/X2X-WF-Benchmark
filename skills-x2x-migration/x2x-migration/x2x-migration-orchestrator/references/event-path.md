# 从源端事件生成路径并复验修复

源端源码中的监听器、可点击节点和人工说明用于寻找候选路径。由适配器实际运行源端，采集相邻 DOM 帧和已执行事件。浏览器、原生组件树和其他框架都可使用同一协议。按[知识路由](skill-routing.md)提供端侧采集、时间单位转换与字段映射。先在适配器中去除敏感数据。只导出获准重放的参数和可公开核对的属性。

## 生成草案

运行 `python3 -B "$ENTRY/scripts/x2x.py" event-path "$RECORD"`，标准输出包含 `status=DRAFT`、原始观测的规范 JSON 摘要 `sourceSha256` 和 `case`。命令只读，不调用目标端。下面是输入结构示意，尖括号处需换成实际记录。

```json
{
  "id": "open-detail",
  "input": {"list": "recent"},
  "interactionCoverage": {"idMap": {"open": "show"}},
  "toleranceMs": 80,
  "observation": {
    "domEvents": {
      "caseId": "open-detail", "side": "source",
      "runId": "run-a", "verificationId": "capture-a",
      "buildSha256": "<源端构建摘要>", "inputSha256": "<input 摘要>",
      "frames": [
        {"runId": "run-a", "verificationId": "capture-a", "id": "f0", "at": 0,
         "tree": {"id": "open", "clickable": true}},
        {"runId": "run-a", "verificationId": "capture-a", "id": "f1", "at": 60,
         "tree": {"id": "detail", "expanded": true}}
      ],
      "events": [
        {"runId": "run-a", "verificationId": "capture-a", "id": "expand",
         "type": "click", "receiver": {"id": "open"}, "parameters": {},
         "triggerId": "trigger-a", "at": 10, "executed": true,
         "before": {"id": "f0", "sha256": "<f0 的 tree 摘要>"},
         "after": {"id": "f1", "sha256": "<f1 的 tree 摘要>"}}
      ]
    }
  },
  "checkpoints": {
    "expand": {"after": {"expanded": {
      "source": {"id": "detail"}, "target": {"id": "detail"}, "attribute": "expanded"
    }}}
  }
}
```

也可在 `observation` 中直接提供源端[逐步实测回执](action-evidence.md) `actionEvidence`，两种格式只能选一个。输入和树的摘要用 `governance.digest`。事件 ID 对应检查点，重复操作使用不同 ID。接收者可带 `itemKey`。框架按记录顺序生成 `actions`，将参数写入对应动作，并从每步后帧读取 `after` 的预期。检查点使用[字段选择器](field-checks.md)，不接受手填的 `expected`。隐私节点、不可观测表面、歧义接收者、未执行操作、错帧、跨运行或源端事实冲突都会阻止生成。整份观测、轨迹、单步或帧标明采集不完整、存在限制或未稳定时，先重新采集。草案和正式复验使用同一套事件完整性检查。

将审核后的片段与源端源码锚点、需求、独立逻辑预期和通道合并到用例。界面场景保留 `ui` 和所需媒体、结构、交互检查。声明了 `interactionCoverage` 时仍需双端树。通过正式源端实测才可冻结。事件草案本身不能证明采集器的真实性、覆盖完整性或目标端还原效果。

## 时间和业务对象

每步 `actionChecks[].event` 要求记录同一单调时钟上的帧时间 `at` 与触发时间 `triggerAt`，以毫秒计，前帧时间 ≤ 触发时间 < 后帧时间。首步填空对象。未配置容差时只检查顺序和相邻帧。设置非负 `toleranceMs` 后，从第二步开始生成 `{"intervalMs":350,"toleranceMs":80}` 这样的约束。适配器读取请求中的 `event.intervalMs` 安排重放，按真实触发时间回报。两端各自核对冻结间隔，配对复验还会将目标端间隔与本次源端实测间隔直接比对，避免容差叠加。无需对齐绝对时钟。缺时间阻塞，超差在对应步骤报告。设备差异需在冻结前确定容差。

可选的业务核对使用[逐步业务窗口](path-windows.md)。在输入顶层声明 `behaviorEvidence.windows`，在 `observation.behaviorEvidence` 提交同一运行的真实回执。将以下字段放在检查点的 `after` 同级，或直接放入有业务窗口的 `actionChecks` 步骤。

```json
{"effectLinks":[{"source":"sku","target":"productKey","effect":0,"payload":["args","id"]}]}
```

控制器从操作前接收者读取源端 sku 或目标端 productKey，与本步窗口第一个实际事件的 payload.args.id 严格比对。支持非空字符串和整数身份，数组下标从零开始。请求只告诉采集器需读取的本端属性。窗口仍独立核对运行、触发、时序、数量、通道与载荷。触发或运行归属冲突时阻塞该证据。已测到事件但载荷缺少约定业务身份时，记录业务差异。此处证明同次触发的对象一致性。跨调用的数据传递继续由 [dataLinks](planning.md) 及调用回执验证。

## 从评估差异回到目标代码

单次运行在失败轮的 `repair-tasks.json` 按用例记录差异、输入摘要、双端锚点、目标文件摘要、源端基准和双端原始回执位置。通过 `repairTasks` 传给诊断和下一轮生成。对照源码、同状态截图、DOM 帧和事件，先核实差异归属，再修改目标实现、重新构建、运行并以原输入复验。缺少媒体时保留未测项。不得用窗口通过推断画面通过。

分片从工作包的 `repairGroups[].paths[].eventRepair` 查失败证据、目标写集和构建信息，沿用冻结路径、预算与整体验收。使用 `event` 或 `effectLinks` 的路径发生实现失败后，需在同一源端基准、同一实现文件集合上证明代码及构建均发生变化。仅更改探针输出、重新标注源码位置、沿用旧构建或跳过原路径均不能销项。涉及范围和文件集合变化时重新规划。采集失败先补证，不能认定为目标实现错误。

原路径可追加时序检查、业务关联和后帧断言。保留既有接收者、触发条件、间隔、容差及关联，禁止替换或删除。分片复验核对源端逐帧结构，忽略录制时钟和执行 ID。连续失败不能用变化后的源端覆盖先前基准。同一批复验中只要仍有路径未证实修复，就保留该批待办。诊断中断或同一事件路径同时出现采集缺口和独立测得的目标差异时，恢复执行仍需核对原目标实现与新构建。

## 将源端实测与迁移计划对账

```bash
python3 -B "$ENTRY/scripts/x2x.py" event-path "$RECORD" --plan "$PLAN" --coverage "$COVERAGE"
```

`--plan` 接受用例数组或含 `paths` 与 `tasks` 的分片计划。`--coverage` 读取相同源端快照的源码覆盖报告，包含 `facts`、`mappings` 和已复核的 `decisions`。在记录顶层带上已核实的 `stateId`。回执中的状态和视口须与声明一致。已有样本固定了源端构建摘要时，录制构建须与其一致。原用例含运行会话时，在事件记录内提交实测的 `entry`、`initialState`。缺少匹配的上下文时复核绑定，不能直接复用。先验证源端真实事件、接收者、相邻帧及业务效果，随后按状态、输入、动作顺序、参数和源端检查点对账。用例改名和目标端控件别名不会单独生成新行为。

| `reconciliation.action` | 复核与后续处理 |
|---|---|
| `ADD_PATH` | 新路径。确认源端事实、需求、输入和预期，补入用例和任务。 |
| `STRENGTHEN` | 已有相同操作，核实缺失或冲突的源端检查点，保留旧义务并补测。 |
| `REVIEW_BINDING` | 复核重复路径、事实归属、排除决定或缺失的映射。 |
| `REPLAY` | 找到唯一对应路径和动作事实，按原样本复跑。 |

`steps` 给出逐步事实与归属，`candidates` 列出仍需判读的可见控件观测，包含在后续帧重复出现的入口。根据 `relatedPathIds`、`taskIds` 和 `sliceIds` 核对既有工作和沿任务、规划分组和用例依赖受影响的下游工作。报告保留计划与覆盖输入摘要。对账始终输出草案，不赋予验收覆盖，也不会改写冻结计划。获批后走原补测或重规划流程，重新执行源端、目标端和独立审计。
