# 功能身份与枚举收敛（feature identity · content-addressed featureKey）

> 定位：P1 枚举 → P2 判定 → P3 测量的**身份前置**。它回答两个问题：
> 「两次说的『同一个功能』是不是同一个东西」与「K 次独立枚举得到的是不是同一个分母」。
> 本文与执行器均为通用机制：不含具体评估轮次、项目、路径或数据。
> 测量契约见 [measurement-contract.md](measurement-contract.md)；跨轮映射见
> [rejudge-and-crosswalk.md](rejudge-and-crosswalk.md)。

## 1. 为什么 ID 不能当身份

功能点常被编号为 `FP-{module}-{seq}`。这类 ID 有三个问题：

1. **位置性**：序号取决于枚举顺序/提示词/批次。同一功能在不同轮可能拿到不同 ID；同一 ID 也可能
   指向另一条功能。
2. **不可验证**：ID 相同不代表内容相同。跨轮沿用 ID 时，标题、符号、验收标准可能已经变了。
3. **掩盖分母变化**：只对齐 ID 集合，会把「功能没迁移」与「编号换了」混在一起，也会把「一个
   功能拆成两条」误读成「新增一条」。

因此身份必须是**内容寻址**的：由功能内容计算 `featureKey`，ID 只作人类标签。

### 冻结前检查

对每份非空清单按类别执行 `python3 scripts/feature_identity.py build --kind tc --input tc.jsonl --out tc-contract.jsonl --require-unique`。发现重复身份时，命令列出关联 ID 并以非零状态退出，不写入或覆盖契约。未指定该参数时保留原来的导出行为并报告冲突。

同一动作有多个前置条件时，在 `acceptance` 写清「条件、动作、可观察结果」。没有显式验收文本时会回退到标题，单列 `precondition`、`expected` 或类型无法保证身份不同。使用可核实的事实区分分支，不得靠改编号、插入无意义字符或删样本消除冲突。已冻结后发现冲突时保留原契约，按变更流程处理。

## 2. featureKey 定义

```text
featureKey = sha256(canonical({
  featureKeyVersion, kind, module, symbolId, anchorPaths,
  triggerType, observableType, normalizedAcceptance
}))
```

| 字段 | 来源 | 规则 |
| --- | --- | --- |
| `featureKeyVersion` | 常量 `fk-1` | 任何字段语义变化都必须升版本 |
| `kind` | `fp` / `tc` / `trk` | 不同类别不共享身份 |
| `module` | `module` / `group` | 模块归属属于身份；归属变化是真实差异 |
| `symbolId` | `symbolId` / `symbol` / `qualified` | 缺失时为空，不编造 |
| `anchorPaths` | 证据中的文件路径 | **只保留路径，不含行号**；排序去重 |
| `triggerType` | 受控词表 | `mount/click/route/state/network/timer/lifecycle/other` |
| `observableType` | 受控词表 | `ui/state/request/tracking/navigation/storage/other` |
| `normalizedAcceptance` | 显式 `acceptance`，否则 `title/name` | 小写、去标点/空白，保留字母数字与 CJK |

纪律：

- **行号不进入身份**：同一功能在文件中整体下移，不应改变身份。
- **ID 不进入身份**：同内容换 ID 仍是同一功能；同 ID 换内容必须得到不同 `featureKey`。
- **不推断未给出的内容**：缺少 `symbolId` 时留空，不要用模块名或标题拼接冒充符号。
- **确定性**：相同输入必得相同键；输出按 `id` 排序，便于 diff 与冻结。

### 2.1 softKey

`softKey` 是去掉 `module` 的弱身份，用于：

- 枚举收敛里的**拆分/合并**探测（同一内容在一份枚举中出现多条）；
- **模块归属分歧**探测（同一内容在不同枚举落到不同模块）。

`softKey` 不用于冻结分母，只用于诊断。

## 3. 冻结契约（feature-contract.jsonl）

`feature_identity.py build` 把输入行转成冻结身份，每行：

```jsonc
{
  "id": "FP-M-001",
  "kind": "fp",
  "featureKey": "…",
  "featureKeyVersion": "fk-1",
  "softKey": "…",
  "module": "M",
  "symbolId": "…",
  "anchors": ["src/a.ts", "src/b.ts"],
  "trigger": "click",
  "observable": "request",
  "acceptance": "…"
}
```

命令：

```bash
# 生成（按 id 排序、确定性）；每类分别 build 后合并为一个契约文件
python3 scripts/feature_identity.py build --kind fp --input fp.jsonl \
    --out fp.feature-contract.jsonl
python3 scripts/feature_identity.py build --kind tc --input tc.jsonl \
    --out tc.feature-contract.jsonl
cat fp.feature-contract.jsonl tc.feature-contract.jsonl trk.feature-contract.jsonl \
    > feature-contract.jsonl

# 校验：featureKey 全覆盖、无重复、ID→featureKey 未变
python3 scripts/feature_identity.py verify --contract feature-contract.jsonl \
    --fp fp.jsonl --tc tc.jsonl --trk trk.jsonl

# 跨轮身份差异（Jaccard / 同 ID 换内容 / 同内容换 ID）
python3 scripts/feature_identity.py diff --a old.jsonl --b new.jsonl \
    --out identity-diff.json
```

`verify` 的漂移码：

| 漂移 | 含义 | 处理 |
| --- | --- | --- |
| `IDENTITY_SET_DRIFT` | 身份集合变化 | 先解释新增/消失，再决定分母 |
| `ID_REASSIGNED` | 同一 ID 映射到不同 `featureKey` | 该 ID 不得用于跨轮对齐 |
| `DUPLICATE_FEATUREKEY` | 同轮多条共用身份 | 分母粒度未拆开，先拆条目 |
| `FEATUREKEY_COVERAGE` | 存在无 `featureKey` 的输入行 | 身份不可证明，不得进验收 |
| `CONTRACT_COUNT_DRIFT` | 契约与输入条数不同 | 契约过期或输入换了 |

`diff` 只做机械分类，不裁决「应不应该合并」；合并/拆分需要人工或上游契约确认。

## 4. 枚举收敛门（enumeration_gate.py）

### 4.1 问题

轮内复判回答「冻结后的每一条判成什么」。它默认分母已经确定。但若 K 次独立枚举得到不同条目集，
复判只是在复判不同分母。**先证明分母收敛，再谈逐条判定**。

### 4.2 指标

| 指标 | 定义 | 默认门槛 |
| --- | --- | --- |
| `featureKeyJaccard` | K 份身份集合两两 Jaccard 的均值 | ≥ 0.85 |
| `moduleCountCV` | 各模块条目数的跨枚举变异系数均值 | ≤ 0.15 |
| `unmatchedMass` | 只在单份枚举出现的条目数 / 并集 | ≤ 0.10 |
| `mergeSplitRate` | 同一 `softKey` 在某份枚举中出现多条的组数 / 组数 | ≤ 0.05 |
| `moduleDisagreement` | 同一 `softKey` 跨枚举落在不同模块的组数 / 组数 | ≤ 0.05 |

裁决：

- `PASS`：全部在门槛内；
- `WARN`：只有接近门槛的告警，或结构上可解释；
- `BLOCK`：任一门槛被突破。默认只告警；`--strict` 时 BLOCK 非零退出。

阈值是**预注册默认值**：前 2–3 轮只告警，观察分布并校准后再转 release 硬门禁。校准必须写入
协议/台账，不能看到结果后临时改门槛。

### 4.3 纪律

- BLOCK 时的正确动作：裁决条目差异（谁漏了/谁重复了）、追加独立枚举、补采；
- **不得**把并集、估计值或「取最大轮」当分母；
- 枚举者必须相互独立（不同执行者/不同时间/不同提示词），否则收敛只是自我复制；
- 收敛报告与 `feature-contract` 一起冻结，供 P3 与门禁复验。

## 5. 与 crosswalk 的关系

跨轮映射优先级（`common_core_crosswalk.py`，`cw-2`）：

1. `featureKey` 精确（内容身份）；
2. 稳定 ID **+ 内容证据**（标题/符号/锚至少一项）；
3. census 符号 + 内容证据；
4. 同文件行区间 IoU ≥ 0.25；
5. 同模块 + 归一化标题（精确或模糊下界）。

ID-only / symbol-only 不再单独成边。不满足内容证据的候选进入 `mapping.weakMappings`，并计入
`weakMappingMass`；覆盖率分级同时看 old/new 条目覆盖、**component 覆盖**与弱映射质量。
详见 [rejudge-and-crosswalk.md §4](rejudge-and-crosswalk.md)。

## 6. 与锁/门禁/报告的关系

- `measurement_lock.py build --feature-contract …`：锁内保存契约 sha256 与按类
  `featureKeySetSha256` / `idToFeatureKeySha256`；`verify` 复算并报 `IDENTITY_CONTRACT_DRIFT`。
- `eval_extraction_gate.py check --feature-contract …`（C12）：身份不一致即 fail-closed。
- `eval_extraction_gate.py check --enumeration-report …`（C13）：BLOCK 即 fail-closed，WARN 披露。
- `functional_migration_eval.py`：`measurement.identity` 记录每类覆盖率/集合摘要/契约校验；
  `measurement.mode=acceptance|release`（默认严格档）时身份不通过即 fail-closed，仅显式 `diagnostic` 时只披露。
- 报告必须显示「诊断值」徽章与未满足原因，不能把缺身份/缺复判的数字写成验收通过。

## 7. 失败模式

| 失败模式 | 错误做法 | 正确做法 |
| --- | --- | --- |
| 沿用 ID 当身份 | 「ID 一样就是同一功能」 | 比 `featureKey`；同 ID 换内容报 `ID_REASSIGNED` |
| 行号进身份 | 文件整体移动后全部判「新功能」 | 只用文件路径，不用行号 |
| 枚举未收敛就复判 | 直接在 K 个不同分母上算一致率 | 先过枚举收敛门，再冻结分母 |
| 用并集凑分母 | BLOCK 后取并集继续算 | 保留各轮分母，先裁决差异或补采 |
| 身份缺失仍验收 | 缺少 `featureKey` 也当通过 | 覆盖率 <1 即不得进 release |
| 偷偷改门槛 | 看到结果后放宽阈值 | 阈值预注册；校准走协议/台账 |

## 8. 自检

```bash
python3 scripts/feature_identity.py --self-test
python3 scripts/enumeration_gate.py --self-test
```

自检覆盖：同内容换 ID 仍同键、同 ID 换内容必换键、行号不进入身份、重复键识别、跨轮 diff、
Jaccard/模块 CV/拆分合并/模块归属分歧、PASS/WARN/BLOCK 裁决与确定性摘要。
