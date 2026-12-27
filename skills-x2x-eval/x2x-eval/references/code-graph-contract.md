# 代码图谱契约（code_graph_contract）

多轮评测指向同一棵 `src` 树，不等于用了同一套代码分析逻辑。图谱库可能由不同
版本的分析器重建，节点/边规则、跳过目录、词法补齐开关、模块映射任意一项变化，
都会把「同一份代码」解析成不同的符号集合；下游 FP/TC/TRK 指标随之漂移，却被
误读成「实现变了」。

`scripts/code_graph_contract.py` 把 code graph 的构造条件与产物固化为可复核契约，
让「独立重复时是否用同一套逻辑」成为机械判定，而不是口头声明。

## 1. 契约结构

```json
{
  "schema": "code-graph-contract-1",
  "graphSchemaVersion": "hg-1",
  "analyzerProfile": {
    "analyzer": "symbol_census",
    "analyzerVersion": "sc-1",
    "graphSchemaVersion": "hg-1",
    "dbRelPath": ".homegraph/homegraph.db",
    "requiredTables": ["nodes", "edges", "files"],
    "nodeKinds": ["function", "method", "class", "constant"],
    "edgeKinds": ["calls", "references", "instantiates", "imports"],
    "skipDirs": ["..."],
    "lexicalFallback": true,
    "moduleMapSha256": "...",
    "moduleMapEntries": 9,
    "graphToolVersion": "x.y.z",
    "graphExtractionVersion": "n",
    "indexState": "complete",
    "dbSchemaMigrations": [1, 2],
    "graphBuildMetadataSha256": "...",
    "profileSha256": "..."
  },
  "graphBuild": {
    "available": true,
    "graphToolVersion": "x.y.z",
    "graphExtractionVersion": "n",
    "indexState": "complete",
    "dbSchemaMigrations": [1, 2],
    "indexFilesDiscovered": "0",
    "indexFilesAccounted": "0",
    "metadataSha256": "..."
  },
  "analyzerProfileSha256": "...",
  "snapshot": {
    "files": 0, "nodes": 0, "edges": 0,
    "filesDigest": "...", "nodesDigest": "...", "edgesDigest": "...",
    "contentHashAlgo": "sha1|sha256|mixed|unknown",
    "snapshotDigest": "..."
  },
  "source": {"root": "...", "treeHash": "...", "fileCount": 0},
  "consistency": {
    "scope": "module-map|all-source",
    "sameFileSet": true,
    "missingInGraph": [], "missingInGraphCount": 0,
    "extraInGraph": [], "extraInGraphCount": 0,
    "staleFiles": [], "staleFilesCount": 0,
    "unverifiedFilesCount": 0,
    "contentHashAlgo": "sha1",
    "outOfScopeSourceFiles": 0,
    "ok": true
  },
  "analysis": {
    "available": true, "symbolCount": 0, "rowsDigest": "...",
    "graphFingerprint": {"files": 0, "nodes": 0, "edges": 0},
    "lexicalOnly": 0, "outOfScope": 0
  },
  "contractDigest": "..."
}
```

- **analyzerProfile** 是「用什么逻辑」：分析器名/版本、图谱 schema、必需表、
  使用的节点/边类型、跳过目录、词法补齐、模块映射摘要，以及图谱库自带的
  `graphToolVersion`/`graphExtractionVersion`/`dbSchemaMigrations`/`indexState`
  （来自 `project_metadata` 与 `schema_versions`）。任何一项变化都会改变
  `profileSha256`——换了索引器版本重建同一棵树也会被判为画像漂移。
  `indexFilesDiscovered/indexFilesAccounted` 只在 `graphBuild` 中展示，
  属于产物信息，不进入 `metadataSha256`（文件集差异由 `snapshot`/`consistency` 负责）。
- **snapshot** 是「图谱产物」：三表计数与各自的内容摘要，`snapshotDigest` 覆盖
  全部字段。文件表摘要按路径排序，节点/边按稳定键排序，保证同库同摘要。
- **source** 是「真实源码树」：路径 + 字节 `sha256`，排除点目录与非源码扩展名；
  `treeHash` 独立于图谱库。
- **consistency** 是「图谱 vs 源码树」：提供模块映射时只比较映射前缀覆盖的范围；
  分析器主动跳过的目录（如 `probe`）不算「图谱多出文件」；尽可能按
  `content_hash` 算法（sha1/sha256）逐文件复核，内容不一致即 `staleFiles`。
- **analysis** 可选：给 `--module-map` 时跑一遍符号分析，记录行数与 `rowsDigest`，
  证明同一套逻辑产出同一批符号。

## 2. 裁决

`compare` 对两份契约按固定优先级给出唯一裁决：

| 裁决 | 触发条件 | 含义 |
|---|---|---|
| `GRAPH_SCHEMA_DRIFT` | 图谱 schema 版本不同 | 库结构不可比 |
| `SOURCE_TREE_DRIFT` | 源码树 `treeHash` 不同 | 不是同一基线 |
| `ANALYZER_PROFILE_DRIFT` | 分析器画像不同 | 版本/规则/跳过目录/模块映射变了 |
| `GRAPH_STALE` | 任一方图谱与源码树不一致 | 图谱库过期，指标不可信 |
| `GRAPH_SNAPSHOT_DRIFT` | 同源码树 + 同逻辑，快照不同 | 图谱重建非确定性 |
| `ANALYSIS_DRIFT` | 图谱相同，符号 `rowsDigest` 不同 | 下游分析逻辑漂移 |
| `GRAPH_STABLE` | 全部一致 | 才允许当作同基线重复 |

只有 `GRAPH_STABLE` 的 `comparableForMetrics=true`。其余裁决默认非零退出；
在门禁/报告中必须显式降级为诊断，不得继续当作「独立重复」。

## 3. 使用

```bash
# 生成源/目标契约（图谱缺失或缺表即硬失败）
code_graph_contract.py build --root PROJ \
    --db .homegraph/homegraph.db \
    --module-map module-map.json \
    --out functional/code-graph-source.json

# 独立重复：重建契约并核对
code_graph_contract.py verify --contract functional/code-graph-source.json \
    --root PROJ --module-map module-map.json

# 两轮/两工程契约比对（非零退出表示不可比）
code_graph_contract.py compare --a roundA/graph.json --b roundB/graph.json
```

`round_runner.py` 在 `source`/`target` 中支持 `db`、`moduleMap`、`noLexical`，
输入哈希会写入 `sourceGraph`/`targetGraph` 摘要；`functional_migration_eval.py`
把源/目标契约写入 `functional/code-graph-{source,target}.json` 与
`run-manifest.json` 的 `codeGraph` 段；`stability_envelope.py` 用
`(sourceContractDigest, targetContractDigest)` 作为分层键的一部分；
`eval_extraction_gate.py` 的 C16 复核契约自洽、画像未被改写、图谱与源码树对齐。

配置项（`functional.migrationEval.measurement`）：

| 键 | 默认 | 作用 |
|---|---|---|
| `graphDb` | `.homegraph/homegraph.db` | 图谱库相对路径 |
| `moduleMap` / `moduleMapTarget` | — | 分析范围与模块映射 |
| `noLexical` | `false` | 关闭词法补齐（改变分析逻辑，必须写进画像） |
| `graphAnalysisRows` | `false` | 契约中附带符号行摘要 |
| `requireCodeGraph` | `false` | 图谱与源码树不一致时硬失败 |
| `graphContract` / `requireGraphContract` | — / `false` | 与预注册契约比对，缺失或不同按配置告警/失败 |

## 4. 边界

- 契约证明「构造条件与产物一致」，不证明图谱本身语义正确；分析器规则仍需
  由黄金集/人工抽检校准。
- 图谱库没有 `project_metadata` / `schema_versions` 时，`graphBuild.available=false`，
  画像只能比较脚本参数与模块映射；此时不能声称「索引器版本一致」，须在报告中披露。
- `contentHashAlgo=unknown` 时只做文件集对齐，不做逐文件内容复核，必须在报告中
  披露 `unverifiedFilesCount`。
- 源码树摘要只覆盖源码扩展名；构建配置、资源文件变化不进入 `treeHash`，如需
  覆盖请用 `round_runner` 的显式 `inputs`。
- 图谱库与源码树是双源：任一变化都可能使 `consistency.ok=false`。不要用
  「重建图谱」来掩盖源码漂移，应先确认基线。
