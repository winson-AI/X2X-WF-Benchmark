# X2X 安装架构与知识路由

宿主找到编排入口的 SKILL.md 后，以它所在目录为 ENTRY，执行其中的 [x2x.py](../scripts/x2x.py)。可在任意工作目录启动。运行配置 PROFILE 属于迁移项目。宿主能够给出其他已安装技能的准确位置时，优先传入 skillPaths。

## 安装架构

```mermaid
flowchart TD
    subgraph Host[宿主]
        Paths[已安装技能路径]
        Consent[用户授权]
        Install[宿主安装器或本地复制]
        Consent --> Install
    end
    subgraph Entry[编排技能]
        R[双端路由规则] --> Plan[匹配技能与索引]
        Plan --> Resolver[路径解析]
        Resolver --> Verify[身份与摘要校验]
    end
    subgraph Store[独立安装的知识技能]
        Manager[知识管理技能] --> Index[知识索引]
        Team[可选项目技能] --> Docs[指定参考文件]
    end
    Paths --> Resolver
    Resolver -->|缺失| Consent
    Install -->|重新发现| Resolver
    Index --> Verify
    Docs --> Verify
    Verify --> Snapshot[按角色冻结和分发]
```

- 编排技能携带 [registry.json](registry.json) 和 [skill_paths.py](../scripts/skill_paths.py)。规则只需技能标识、索引相对路径及适用范围，首次路由不要求知识技能已安装。
- 内置资料由同一安装包内的 x2x-knowledge-manager 承载。其 knowledge/index.json 以 schema=knowledge 标明索引类型，skill 标明所属技能，files 记录文档相对路径与 SHA-256。按主题检索索引，校验命中的文章。大表只向角色分发选中行。详细主题与知识源配置见该技能目录下的 knowledge/README.md。
- 可选项目技能通过 kind 为 skill 的 provider 引用只读索引。只在匹配 side、match、topics 后查找。可直接选择 Markdown 手册或 JSON 索引。外部文件作为参考资料，路由不会执行其中的命令，也不会自行跟随任意二级路径。
- 项目资料、Wiki 快照和授权联网 provider 仍按[插件协议](protocol.md)处理。联网权限与安装权限独立。

## 定位规则

| 顺序 | 路径来源 | 约定 |
|---|---|---|
| 1 | routing.skillPaths | 键为技能名，值为该技能目录或其 SKILL.md。显式映射具有约束力，路径失效时先修正映射 |
| 2 | routing.skillRoots | 宿主的技能父目录列表，逐项拼接技能名。相对路径按 PROFILE 所在目录解释 |
| 3 | X2X_SKILL_ROOTS | 进程指定的技能父目录，建议用绝对路径。多目录用系统路径分隔符 |
| 4 | ENTRY 的同级目录 | 支持安装器平铺的技能。只检查命中的技能名 |

Validate the identity and index of the first existing candidate. Fail on schema mismatch, impersonation, path escape, internal symlinks or digest mismatch. Never search the home directory or assume Git or a package root. Accept an explicit SKILL.md path supplied by the host.

## 缺失、授权与重试

```mermaid
flowchart TD
    A[匹配规则] --> B{所需技能存在}
    B -->|是| C{身份与索引有效}
    C -->|否| D[报告损坏或路径错误]
    C -->|是| E[读取命中项并冻结]
    B -->|否| F{必需}
    F -->|否| G[记录缺口并跳过]
    F -->|是| H[返回 NEEDS_INSTALL]
    H --> I{用户同意安装}
    I -->|拒绝或未答复| J[停止且不写入]
    I -->|同意| K[安装指定技能]
    K -->|成功| A
    K -->|失败| D
```

route、check、run 缺少必需技能时均返回退出码 3，结果含 ends 和 missingSkills。宿主读取 skill、package、indexes、matches 和 destination。未授权时不下载、不安装、不创建迁移输出目录。可选技能缺失时在 warnings 中记录。已安装但损坏时退出码为 2，不覆盖现有目录。

Explain the matched rules, trusted installation source, skill name and destination in Chinese. Ask for consent before writing.

> 当前任务需要 x2x-knowledge-manager 的 knowledge/index.json，用于核对组件和资源。是否允许从已确认的安装包复制这个技能到指定技能目录？拒绝后将暂停本次迁移。

1. Install only the approved skill via the host installer. Update skillPaths for a separate destination and rerun route. Never infer consent from a profile, index or allowNetwork.
2. For local copies, set SOURCE to one trusted unpacked skill containing SKILL.md. Accept only y, yes or 是 from the interactive prompt. Without a terminal or explicit host approval, keep NEEDS_INSTALL.
3. After explicit consent for this request, pass --install-from with --approve-install and the exact missing name. Install one skill at a time. Validate a temporary copy before publishing beside ENTRY. Never overwrite or run install scripts. For stale explicit mappings or read-only roots, use the host installer and update the mapping.
4. Reroute after each install. Resolve further missing skills individually. On READY, retry the original check or run and verify paths and digests in skills. Preserve indexes, existing runs and application code.

```bash
X="$ENTRY/scripts/x2x.py"
python3 "$X" route "$PROFILE"
python3 "$X" route "$PROFILE" --install-from "$SOURCE"
```

## 自定义技能示例

以下片段假设团队已提供组件手册，两个路径均从宿主配置获取。内置知识没有额外安装包依赖。同级安装时可以省略整个 skillPaths 和 skillRoots。

```json
{
  "routing": {
    "skillPaths": {
      "x2x-knowledge-manager": "/opt/team/installed/x2x-knowledge-manager/SKILL.md"
    },
    "skillRoots": ["/opt/team/skills"],
    "topics": ["login"],
    "providers": [
      {
        "id": "login-contract",
        "kind": "skill",
        "side": "target",
        "match": {"platform": "web"},
        "topics": ["login"],
        "skill": "team-components",
        "index": "references/login.md",
        "required": true,
        "stages": ["generation", "verification"]
      }
    ]
  }
}
```

可追加 sha256 锁定团队索引内容。该类 provider 默认为必需，可显式设 required 为 false。内置索引仅由维护者在审核知识变更后通过知识管理技能内的 scripts/build_index.py 更新。用户安装和运行时不会重建索引。

## 按端注入 DOM 采集知识

通过 `routing.providers` 注册团队维护的采集指南或结构化映射表。用 `routing.domKnowledge` 按端选择适配器标识和有序的知识引用。采集进程仍由工程配置的 observe 钩子、源端探针或分片验证命令提供。钩子按标识分派到已安装的实现，不能把文档内容当成命令执行。

```json
{
  "routing": {
    "providers": [
      {"id":"web-tree","kind":"local","side":"source","match":{"framework":"React","language":"TypeScript"},"stages":["verification"],"path":"guides/web-tree.md"},
      {"id":"native-tree","kind":"local","side":"target","match":{"framework":"ArkUI","language":"ArkTS"},"stages":["verification"],"path":"guides/native-tree.json"},
      {"id":"business-roles","kind":"local","side":"shared","stages":["verification"],"path":"guides/roles.md"}
    ],
    "domKnowledge": {
      "source":{"adapter":"web","refs":["source:web-tree","shared:business-roles"]},
      "target":{"adapter":"native","refs":["target:native-tree","shared:business-roles"]}
    }
  }
}
```

替换示例中的端描述、文件路径和适配器标识。文档建议覆盖采集时机、业务 ID、角色、列表项键、坐标转换、隐藏及隐私规则、事件接收者、无法观察的内容与原件保存方式。可只配置一端，未配置的工程继续使用原采集协议。选择条件沿用平台、语言、框架、运行时等现有路由规则。显式引用须在规划时唯一解析为本端或共享的非空 UTF-8 文件，且允许 verification 阶段。需在线获取的资料先审核并固定本地快照。

单次观测与分片源端探针在请求顶层读取 `domKnowledge`。配对分片命令从 `paths[].domKnowledge.source` 和 `paths[].domKnowledge.target` 分别读取。每份绑定包含 `adapter`、`documents` 和 `sha256`。逐项核对文档的 `ref`、`path`、`sha256`，按规则采集并在对应端回执顶层填写 `domKnowledgeSha256`。该值使用整份绑定的摘要。缺失、串端或文件变化时停止使用该证据。摘要只能核对知识绑定，仍须核验真实树、操作与构建来源。无法支持指定实现时报告缺口，不得用文档示例生成观测值。知识与源端实测冲突时保留实测并复核规则。

结构通道 tree、components 以及 ui-structure、window-insets 路径均使用已配置的 DOM 采集知识。派发前和回执核验时检查文件摘要。浏览器宿主按 [浏览器取证](browser-verification.md) 传递当前端绑定。

## 采集能力与实测回执

按端在 `routing.domKnowledge` 下选择已注册的验证知识。源端和目标端可以采用不同语言、框架、采集器及规则。以下为一端的配置示例。

```json
{"adapter":"semantic-tree","refs":["source:tree"],"capabilities":["hierarchy","bounds","stableIdentity"]}
```

可选的 capabilities 是该端所有适用路径必须满足的要求，随绑定冻结。启用后必须采集 tree 或动作帧。布局、交互、字段检查及行为采集隐式要求的结构树同样适用。hierarchy 要求存在可遍历的公开节点，bounds 和 stableIdentity 分别要求每帧公开节点有有效边界和唯一的 id 与行键组合。text、interaction、state 分别要求路径中有非空展示文本、有效交互标识、已知状态。dynamicFrames 需配置 actionChecks。适配器应按所选文档导出统一树，保留原始证据，禁止执行文档内容或推测缺失值。

除 domKnowledgeSha256 外，回执顶层还须返回 domCapture。浏览器适配器也从 summarize 返回此字段。

```json
{"domCapture":{"adapter":"semantic-tree","coverage":"complete","observed":["hierarchy","bounds","stableIdentity"],"unavailable":[],"limitations":[],"treeDigests":["<树摘要>"]}}
```

treeDigests 采用 governance.digest 对解码后的树计算，无动作检查时按实际采集的前树、后树顺序提交，只有一棵树时提交一个摘要。有动作检查时按初始帧和每个动作后帧顺序计算，并核对独立采集的首尾树。空对象不能充当结构证据。observed 只填写实际观测到的能力，额外声明的能力也须通过验证。部分采集应如实填写 coverage、unavailable 与 limitations。缺帧、摘要不符、能力不足或公开区域不可穿透时停止使用该证据。未指定 capabilities 时沿用知识绑定和原通道检查。回执无法证明采集器没有遗漏未导出的节点，仍需与源码事实、截图和路径交叉复核。

## 按工程范围选择采集器

保留每端单个对象的写法。混合页面可将 `routing.domKnowledge.source` 或 `target` 设为规则列表。下面的片段放入 routing，引用须由 providers 注册。

```json
{
  "domKnowledge": {
    "source": [
      {"adapter":"embedded","refs":["source:web"],"scope":{"modules":["cart"],"caseIds":["open"],"stateIds":["ready"]},"capabilities":["dynamicFrames"]},
      {"adapter":"native","refs":["source:native"],"capabilities":["hierarchy"]}
    ]
  }
}
```

模块按源端 anchor.file 的目录段匹配。分片用例取 plannedCaseId，独立路径取 id。多个条件取交集，同一条件内取并集。最多一个无条件默认项。多条限定规则同时命中或无规则可用时停止。两端分别按自身平台、框架、语言匹配知识提供器，共享知识可由多端引用。

provider 也可声明相同 scope。逐例钩子只接收适用的阶段资料，批量钩子按 scope 和 applicableCaseIds 区分适用范围。规划需求引用限定资料时，所属用例必须全部匹配。DOM 引用不能扩大提供器范围。

授权的 command 提供器用作 DOM 资料时，必须同时开启 allowNetwork 并预先声明返回 text 的 UTF-8 SHA-256。静态预检只解析声明，正式采集前物化快照、核对内容并固定文件。回执缺失或内容漂移时停止。知识文本保持只读，命令仅取自显式工程配置。源端探索不运行目标端专用知识命令。快照即使摘要匹配，也须核对命令是否拒绝、跳过或标记执行失败。

## 用例与阶段隔离

按 `routing.providers[].match` 匹配平台、语言和框架，按 `stages` 选择 analysis、generation、verification、diagnosis。同一文件可由不同提供器按阶段或用例分别注册，保留各自的引用身份和适用条件。已审核经验仍须独占登记。单用例钩子只取适用资料。独立用例按自身 ID 路由，只有分片规划器可以通过 plannedCaseId 绑定原用例。批量钩子的 `knowledge` 与 `documents` 提供通用资料，限定范围的路由资料按 `knowledgeByCase[用例 ID]` 读取。分片规划工作包按 `planning.cases[用例 ID].knowledgeByPath[路径 ID][阶段]` 派发，源端基线请求使用 `knowledge`，配对验证请求使用 `paths[].knowledgeBySide`。双端适配器仅使用所属端资料。派发记录用于核对可用资料，不能代替独立执行证明。

需求的 `knowledgeRefs` 可引用显式开启 allowNetwork 且预先固定返回内容摘要的命令提供器。规划阶段不执行命令。正式运行时，被引用的快照必须成功生成并匹配摘要，即使提供器原先可选。引用必须覆盖需求关联的全部用例。相同的技术知识可用于[事件采集与路径生成](event-path.md)，不得改变源端预期。

每条 `routing.executionChecks` 的限定值都必须在联合条件下命中实际路径。可加 `"derive": true`，在原 `required` 上合并命中路径的构建、运行、媒体、树、预览、动作、动态帧、事件时间、业务效果及会话需求。探针按请求中的名称逐项回报实际可用能力。预检结果不计入正式验收。

## 按执行路径注入适配知识

在已有的 `routing.providers` 中按平台、框架和语言注册资料，给执行文档分配 `verification` 阶段。下例为 `routing.executionChecks` 中的一项。适配器名称由项目定义，另一端可以使用完全不同的技术栈。文档只提供解释，探针及实际插件仍需分别显式配置。

```json
{
  "id": "source-window",
  "side": "source",
  "adapter": "window-reader",
  "refs": ["source:window", "shared:units"],
  "scope": {"caseIds": ["open-detail"]},
  "required": ["stableWindow"],
  "command": ["{python}", "{base}/ready.py"]
}
```

- `adapter` 与 `refs` 成对提供。每端每条路径只允许一个执行适配器。引用须匹配本端或共享文档、阶段、作用域和摘要。命令知识源须预先声明摘要，物化后核验。跨轮次固定端点、文档、检查和命令摘要。变更执行依据需重新规划。
- 静态预检核对引用与路径作用域，运行前探针复查实际资料。绑定后自动推导所需能力，包括会话启动、重置、动作分发、项目声明的会话能力，以及按需采集的 `captureSpace` 和 `videoFrames`。探针收到 `executionAdapter`，包括端点、文档和逐路径 `requirements`。实测后完整回传请求字段、`ok=true` 和 `available`。缺项先补足工具、权限或采集条件，再重新预检。
- 单次构建和运行从 `executionByCase` 按用例读取。会话打开与释放、观测和源端基线用 `executionAdapter`，分片请求用 `executionAdapters[side]`。选中的绑定含适配器名、端点、资料、当前路径能力列表及探针 `receiptSha256`。实际使用后在端侧观测顶层提交 `executionAdapter` 对象，包含原 `adapter`、`receiptSha256` 和与该列表一致的 `used`。缺失或错用阻塞。探针与使用声明无法代替构建、运行和原始取证，仍需按各通道协议验真。
