# 轮次执行轨道（round_runner）

`scripts/round_runner.py` 把「一轮评测」从若干可单独运行的脚本，收敛为一份可落盘、
可复核、可复现的执行契约。它不替代各阶段脚本，只负责**顺序、失败即停、产物只追加、
输入/输出哈希链与双跑确定性**。

## 1. 一轮的定义

一份 round 配置（JSON）声明阶段与产物；轨道按声明顺序串行执行：

```json
{
  "roundId": "round-YYYYMMDD-01",
  "description": "可选说明",
  "source": {"root": "/path/to/source",
             "db": ".homegraph/homegraph.db", "moduleMap": "module-map-source.json"},
  "target": {"root": "/path/to/target",
             "db": ".homegraph/homegraph.db", "moduleMap": "module-map-target.json"},
  "inputs": ["/path/to/extra/input"],
  "stages": [
    {"name": "census", "cmd": ["python3", "scripts/symbol_census.py", "..."],
     "required": true, "outputs": ["{out}/census/symbols.stable.jsonl"]},
    {"name": "rejudge", "cmd": ["python3", "scripts/intra_round_rejudge.py", "..."],
     "required": true, "outputs": ["{out}/rejudge/report.json"]}
  ]
}
```

占位符：`{out}`（轮次输出目录）、`{round}`（roundId）、`{configDir}`（round 文件目录）、
`{stage}`（阶段名）。命令以 **argv 数组**执行，不经 shell；需要 shell 语义时显式写
`["bash", "-lc", "..."]`。

## 2. 命令

| 命令 | 作用 |
| --- | --- |
| `plan --round R --out O` | 解析占位符，打印执行计划（不落盘） |
| `run --round R --out O` | 执行阶段并写 `O/run-manifest.json`（append-only） |
| `double-run --round R --work W` | 在 `W/a`、`W/b` 两个隔离目录各跑一次，比较 digest |
| `verify --out O` | 重算清单与产物哈希，任何漂移非零退出 |

## 3. 清单契约

`run-manifest.json` 记录：

- `roundId` / `description` / `configDir`
- `inputs`：`sourceTreeHash`/`targetTreeHash`（规范键）、`sourceTree`/`targetTree`
  （兼容别名）、`sourceGraph`/`targetGraph`（代码图谱契约摘要，含 `contractDigest`、
  `analyzerProfileSha256`、`snapshotDigest`、`consistent`）、`extra[]` 的树哈希
- `planDigest`：**未解析模板**的计划摘要（不含输出目录绝对路径，故双跑可比）
- `stages[]`：`name` / `cmd`（`{out}` 归一）/ `required` / `status` / `exitCode` /
  `log` / `outputs[]`（相对路径 + sha256）
- `summary`：`total/ok/failed/planned/aborted`
- `manifestDigest`：对除自身外全部字段的哈希

## 4. 纪律

- **fail-closed**：`required` 阶段非零退出即中断，后续阶段不执行；非必需阶段失败只记录。
- **append-only**：`run-manifest.json` 已存在时默认拒绝再跑；只有 `--allow-manifest-rewrite`
  才覆盖（用于本地排障，正式轮次换 `roundId`）。阶段日志/产物内容不一致即失败，不静默覆盖。
- **双跑同摘要**：`double-run` 证明同一配置在隔离目录下产出相同 `manifestDigest`；
  出现差异说明有墙钟/绝对路径/随机源泄入产物，必须先消除。
- **不伪造阶段**：轨道只执行声明的命令；某阶段真实受阻时，保留 `failed`/`aborted`
  与日志，不用空产物冒充完成。

## 5. 与五把锁的关系

轨道负责**运行**这把锁（阶段顺序与产物哈希链），`measurement_lock.py` 负责**口径**这把锁
（分母/公式/身份/证据/协议）。两者独立：轨道可以重跑，但锁漂移仍由锁校验裁决。
一轮正式产物应同时通过 `round_runner.py verify` 与 `measurement_lock.py verify`。

## 6. 枚举门作为独立阶段

枚举收敛是**判定前的分母门**，不是 P3 的内部步骤。推荐把它声明成 `required` 阶段，
产物 `{out}/enum/gate.json`，再把同一路径写进 P3 配置
`measurement.enumeration` + `measurement.requireEnumeration=true`：

```json
{"name": "enumeration", "required": true,
 "cmd": ["python3", "scripts/enumeration_gate.py", "--contracts",
         "{out}/enum/p1.jsonl", "{out}/enum/p2.jsonl", "{out}/enum/p3.jsonl",
         "--labels", "p1,p2,p3", "--out", "{out}/enum/gate.json"],
 "outputs": ["{out}/enum/gate.json"]}
```

轨道只保证 gate 产物存在且哈希入链；`WARN`/`BLOCK` 是否阻断发布由 P3 的
`measurement.mode` 与 `requireEnumeration` 裁决。不要在轨道里把 BLOCK 改写成 PASS。

## 7. 严格默认（acceptance）下的最小阶段序列

`functional_migration_eval.py` 默认按最严格档执行，因此一轮正式评估至少要有：

1. **跨轮独立采样 ≥3 轮**（P1+P2 全流程各一轮，同基线、轮间禁读互判）→
   `multi_run_align.py --fp r1 r2 r3 --tc … --trk … --min-runs 3`
   → `aligned/alignment-summary.json`（final 进 P3，unresolved 进仲裁桶）。
2. **冻结分母/公式/身份/证据**：`measurement_lock.py build …` → `measurement.lock.json`；
   `feature_identity.py build …` → `feature-contract.jsonl`。
3. **轮内盲复判 K≥3**：`intra_round_rejudge.py --passes 3 --min-runs 3 …`
   → `rejudge/report.json`（pass 元数据须证明独立性，否则 `effectiveK=1` 被严格档拦截）。
4. **枚举收敛**：`enumeration_gate.py …` → `enum/gate.json`（`verdict=PASS` 才可验收）。
5. **抽取/测量门禁**：`eval_extraction_gate.py check` C1-C17（P3 内也会机械重跑一次，
   产物 `functional/extraction-gate.json`）。
6. **P3 指标**：`functional_migration_eval.py --config eval-config.json`；
   默认 `measurement.mode=acceptance`，上述任一产物缺失即非零退出；6 对指标 CI 缺任一
   也判不可验证。仅显式 `mode=diagnostic` 可只出诊断值。
7. **发布前验证**：`round_runner.py verify` 与 `measurement_lock.py verify` 均须通过。

把这些阶段声明进 round 配置时，全部标 `required: true`；失败即停，不写空产物冒充完成。

