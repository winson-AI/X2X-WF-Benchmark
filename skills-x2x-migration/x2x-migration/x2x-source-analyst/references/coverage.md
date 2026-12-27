# 源码事实与遗漏检查

先从用户圈定的真实入口查找行为，再与已有场景对账。原工程始终作为 source.root。若有裁剪的调试宿主，用 against 单独对照。检查只读取本地文件，不执行工程或外部解析器。

## 配置与发现

将下列字段加入工程配置。files 相对源工程根，against 与 inventories 中的路径相对配置目录。路径须在各自目录内。使用原工程验证时省略 against。

```json
{
  "sourceCoverage": {
    "extractor": "web",
    "files": ["pages/order.html"],
    "against": "debug-host",
    "requiredKinds": ["network", "storage"]
  }
}
```

```bash
python3 -B "$ENTRY/scripts/x2x.py" coverage "$PROFILE" --discover
python3 -B "$ENTRY/scripts/x2x.py" coverage "$PROFILE"
```

ENTRY 指向[编排技能目录](../../x2x-migration-orchestrator/SKILL.md)。发现命令独立于现有用例。对照 sources、edges、facts 和 gaps 补查未解析依赖。candidates 列出缺少归属的关键事实和建议动作。补齐触发前置、定位依据、可区分的输入、独立预期和实测证据，再纳入规格。

| 解析方式 | 扫描范围 |
|---|---|
| web | 页面标签事件、本地脚本、显式 addEventListener 注册，以及请求、导航、存储和副作用线索 |
| mobile | 控制器监听、回调、菜单、布局与变体、常见生命周期和数据操作，沿资源引用与同名本地类构造继续追踪 |
| none | 仅使用工程提供的事实清单，未指定解析方式时采用此项 |

解析器按文件去重。交互始终需要核对，其他线索可由 requiredKinds 或清单中的 required 标明。静态发现受显式入口、框架、命名和动态注册限制。别名、反射、运行时生成、重名类和多模块资源需独立核实。未发现候选时也应从路由、运行树、调用方与状态落点反查。

## 从目录确定入口

可在 `sourceCoverage` 中用 `"entries":[{"directory":"pages","extensions":[".html"]}]` 递归选择入口，与显式 `files` 取并集。目录相对原工程，`.` 表示整个源根。选择时排除控制目录和常见依赖目录，拒绝链接与空匹配。裁剪宿主按原工程的入口核对，防止宿主漏页使分母缩小。其他语言可用同一范围接入事实清单。

通过[迁移规划](../../x2x-migration-orchestrator/references/planning.md)查看每片的源文件、动作与依赖。`unassignedFiles` 提示盘点中尚未归属任何分片的文件，逐项核实支持文件、漏测业务和排除依据。静态归属与业务通过分开判断。

## 关联和裁定

在普通用例或[分片计划](../../x2x-migration-orchestrator/references/slices.md)的任务中填写 factRefs。任务沿用已有 acceptanceId，关联契约中的验收项和源证据。每个交互的动作单独标明 factRef，type 与 target 对应事实的 action 与 receiver。将示例中的标识换为发现结果中的真实值，保留执行器需要的其他参数。

```json
{
  "factRefs": ["save-entry"],
  "actions": [{"factRef":"save-entry","type":"click","target":"save"}]
}
```

对误报或确认不可达的入口，在 sourceCoverage.decisions 数组登记 factRef、sourceSha256、reason 和 status。摘要取事实所指文件的 sha256。status 用 false_positive 或 unreachable，理由要能由源码位置、分支条件和实际调用方复核。设备缺失不能证明不可达。

排除有效业务行为时使用 excluded，并给出 evidence 引用，包含 path 与 sha256。所引文件须有 approved 状态、questionId、humanReply、replyEvidence 和 subjectSha256。subjectSha256 由[治理工具](../../x2x-migration-orchestrator/scripts/governance.py)的 digest 对去掉 evidence 的裁定对象计算。宿主核实用户实际答复与授权范围。同一事实不能同时映射和排除。

## 接入其他分析器

在 sourceCoverage.inventories 中提供清单引用，如 [{"path":"facts.json","sha256":"实测文件摘要"}]。每份文件包含 facts 数组。file 相对源根，sha256 取原文件字节摘要。line 从首行起计，symbol 必须出现在该行。id 可由分析器提供，须在本次范围内唯一。

```json
{
  "facts": [
    {"file":"order.rule","sha256":"文件摘要","line":2,"kind":"dependency","symbol":"toolbar","path":"ui/toolbar.rule"},
    {"file":"ui/toolbar.rule","sha256":"文件摘要","line":5,"kind":"interaction","symbol":"submit","id":"save-entry","receiver":"save","action":"click"}
  ]
}
```

依赖 path 相对源根。清单只能引用入口和沿依赖可达的文件。可给非交互事实设置 required 为 true。源码变化后重新生成并核对清单。自动标识按文件、种类、符号、交互信息和同类出现顺序派生，重命名或重排后复核原映射。

## 复核与验收

- GAPS 表示仍有缺失依赖、未分配行为、动作错配、宿主丢失关键事实等问题。检查 hostComparison 的 changedFiles、lostFacts 和 gaps。宿主改变了外部清单涉及的文件时，需要重新核实其行为。不能把原工程的分析直接套到裁剪后的代码。
- ACCOUNTED 仅表示本次扫描范围的静态归属已核对。交给审计者重查原工程及排除依据，核对动作与真实触发者。运行结果仍由双端实测、冻结的验收项和独立审计决定。
