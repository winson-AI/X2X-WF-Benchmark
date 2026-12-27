# X2X 知识路由手册

从宿主提供的编排技能目录启动。先查阅[技能安装与路由](../../x2x-migration-orchestrator/references/skill-routing.md)。以下命令中 ENTRY 为已安装编排技能所在目录，PROFILE 为用户项目的配置文件。预览不会构建、访问网络或连接设备。

```bash
X="$ENTRY/scripts/x2x.py"
python3 "$X" route "$PROFILE" --query Button.labelStyle
python3 "$X" check "$PROFILE"
python3 "$X" run "$PROFILE" --out "$(mktemp -d)/result"
```

route 预览匹配理由所需的技术栈、文档 ID、命中条目、环境与缺口。READY 在此仅表示生成了计划。check 还校验完整运行配置、固定输入、必需工具及插件命令。两者均不运行插件。run 自动完成同一选路、补查与冻结，输出 route.json、inputs.json、选中片段、各插件的 request.json 和最终结果。缺少必需技能返回 NEEDS_INSTALL 和退出码 3，其他静态校验错误退出码为 2。

```mermaid
flowchart TD
    A[双端声明与白名单文件] --> B[归一化各端技术栈]
    B --> C[语言和框架]
    B --> D[平台和运行时]
    B --> E[方向与场景]
    C --> F[本地规则和精确条目]
    D --> F
    E --> F
    D --> G[选择双端环境]
    F --> H{命中外部配置}
    H -->|是| I[读取快照或授权查询]
    H -->|否| J[汇总证据]
    I --> J
    G --> J
    J --> K{必需条件齐备}
    K -->|否| L[报告缺口]
    K -->|是| M[冻结并按阶段分发]
```

## 选型与范围

编排入口的 registry.json 是包内唯一规则入口。所有路径相对本目录。新语言和框架先增加独立正文，再登记别名、匹配条件、主题、阶段和工具。不要在通用流程追加平台分支。

| 条件 | 用法 |
|---|---|
| source / target | 独立声明 platform、language、framework、runtime、buildSystem、variant、sdk、dependencies。可用数组声明混合语言或框架。优先显式值，缺省字段才从 files 中的扩展名和项目标记推断。多端共享工程按实际部署目标分次运行 |
| match | 不同字段须同时满足，字段内多个值满足任一即可。忽略大小写和常用分隔符。pair 要求 source 与 target 同时匹配，反向迁移不沿用正向规则 |
| routing.topics | 建议传组件名、属性、方案、权限全名、错误码、依赖坐标或行为名。与 scope、design、用例和端侧 dependencies 一起匹配。--query 仅临时预览，正式运行需将查询词写回 topics |
| paths / search | 直接命中文档或按文件主题查找。表格与大索引用 table / catalog，仅分发匹配项，每条规则最多 16 行，截断有警告。查询更具体的属性可缩小结果 |
| 业务材料 | inputs 中的 PRD、设计、测试与源端实测定义验收范围。knowledge 是保留给所有角色的用户指定文件。仅供一端或阶段的文件请放入 providers |
| 角色 | source.* 接收源端和共用资料，target.* 接收目标端、方向和共用资料。generate、compare、audit、diagnose 跨端读取。各自再按 analysis、generation、verification、diagnosis 过滤，构建与执行属于 verification |

## 本地知识边界

| 维度 | 可复用内容与典型检索词 |
|---|---|
| languages | Java、Kotlin 的空值和协程，Swift 的生命周期，脚本类型边界，ArkTS 编译限制和仓颉语法。可查 flow、retry、协程、stdlib |
| frameworks | React 与 React Native 分开。KMP 的共享代码与 CMP 组件分开，CMP 继承 KMP。KuilyUI 按项目别名归到 Kuikly，须验证工程实际依赖，组合使用时显式声明 CMP |
| ArkUI | art-ui 在本包映射到 ArkUI。配合 language 选择 ArkTS 或仓颉，未确认绑定时不填入专属语法。variant 取 v1 或 v2 选择状态管理，示例主题为 @Local、TextInput、keyboard、safe-area |
| platforms / runtimes | Android、iOS、Web、HarmonyOS 的构建运行与证据。RN 在 HarmonyOS 上才加载 RNOH 及其[三方库目录](runtimes/rnoh/third-party-docs/index.md)。依赖名如 react-native-svg。保留[上游许可](runtimes/rnoh/third-party-docs/LICENSE)及[快照来源](runtimes/rnoh/third-party-docs/SOURCE.json) |
| mappings | Android 到 ArkUI 的组件、布局和交互共用语义各保留一份，另查语言差异。Android 到 RN、CMP，React 到 ArkUI 及移动资源转换按方向选择。drawable、svg、resources 分别启用转换与验收规则 |
| common / testing | 资源原件、组件参数、请求协议、真实入口和覆盖率。交互前后树与截图必须可比，video 额外要求录屏与比较器 |

平台资料保留 2026-03-11 快照的 1,422 条 API、333 条指南、35 组错误码和 12 组权限的来源与检索信息。输入整数 sdk 可按最低 API 级别和成员覆盖表过滤，示例为 Button.labelStyle。12 组冲突只保留两份原文的来源标记及 SHA-256，并警告跳过。摘要不保证签名、弃用状态或运行可用性。若是必需接口，先从项目 SDK 或已授权来源复核。

KMP 与 HarmonyOS 同时命中时，按依赖查询[84 条版本坐标](frameworks/kmp/references/foundation-api-knowledge/index.json)，如 io.ktor:ktor-client-core。只保留元数据和符号样本。需要刷新时在 frameworks/kmp 下显式执行 scripts/build_foundation_api_knowledge.py 并指定独立 --out-dir。网络探测、设备操作与辅助脚本均不由路由自动执行。RNOH 辅助命令从 runtimes/rnoh 运行，资源冻结辅助命令从 common 运行并需要 Pillow。可比性由项目比较器按 testing 中的规则验证。

## 接入 Wiki、项目文库及联网资料

将下列字段合入 profile。路径相对配置文件。示意路径需替换为项目已审核文件和命令。

```json
{
  "routing": {
    "topics": ["login", "Button", "resources"],
    "allowNetwork": false,
    "providers": [
      {"id":"team","kind":"wiki","path":"docs/login.md","side":"target","match":{"framework":"ArkUI"},"topics":["login"],"required":true,"priority":10},
      {"id":"sdk-doc","kind":"third-party","path":"docs/dependencies.json","side":"target","stages":["generation","diagnosis"],"priority":20},
      {"id":"remote","kind":"web","command":["{python}","{base}/query.py"],"version":"1.0","side":"target","topics":["login"],"priority":90}
    ],
    "environments": [
      {"id":"local","side":"both","match":{"platform":"web"},"tools":["node"],"device":"desktop","hooks":{"build":["node","{base}/build.cjs"]}}
    ]
  }
}
```

- Assign a unique id per provider. For kind=skill, specify skill and index and request installation consent if missing. For local, sdk, wiki, third-party, mcp and web, supply exactly one of path or command. Optionally pin path with sha256. Sort by ascending priority (bundled default 50). Never resolve factual conflicts by priority. Warn on optional misses and block unavailable required providers.
- Keep command disabled until the command and outbound queries are approved. Set allowNetwork=true only after approval. Execute only during run. Send normalized ends, side and explicit topics per matching side, never source or project documents. Restrict process credentials, hosts and file access. Emit a single JSON object on stdout, e.g. `{"text":"版本说明","citation":"wiki://login/revision/7","version":"1.0"}`. Exclude secrets and logs. Match any pinned version. Limit time to the lesser of 60 seconds and the run budget. Cap responses at 1 MiB. Reuse the snapshot on fallback.
- Select the most specific environment per side. Reject ties. Prefer explicit plugins and fill analyze, prepare, build, run and observe from environments. Require tools. Treat built-in probes and device hints as advisory. Verify device, app version, permissions, network and recording in prepare. Apply the [browser protocol](../../x2x-migration-orchestrator/references/browser-verification.md) for web fallback.
证据等级依次为 E0 候选、E1 文档、E2 目标 SDK 核验、E3 编译、E4 运行、E5 同输入双端等价。路由只提供 E1。

Preserve higher-level evidence per case. Isolate conflicts. Publish reviewed findings as separate snapshots. Never update shared knowledge automatically.
