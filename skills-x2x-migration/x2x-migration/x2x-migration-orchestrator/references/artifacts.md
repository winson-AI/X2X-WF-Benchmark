# 双端迁移产物目录

每次迁移都有明确的源端与目标端。路由结果的 artifactPair 保存两个短名和目录名。目录名由点号、源端短名、数字 2 和目标端短名组成。方向反转会生成另一个目录。这里的短名只标识产物分组，具体设备、SDK、语言与框架仍记录在 ends 中。

```mermaid
flowchart TD
    A[route 解析双端与方向目录名] --> B{执行模式}
    B -->|单次| C{选择输出位置}
    C -->|workspace| D[在方向目录下创建独立运行目录]
    C -->|out| E[使用指定的新目录]
    D --> F[读取运行结果]
    E --> F
    F --> G[定位实际证据目录]
    B -->|分片| H[目标工作副本下的方向目录]
    H --> I[按修订号定位契约、计划、事件和回执]
    G --> J[交付复核与联合评估]
    I --> J
    J --> K[按需导出到独立的新目录]
```

## 单次运行

ENTRY 为编排技能目录，PROFILE 为项目配置，WORK 为输入工程之外的工作区。使用 `--workspace` 时，结果中的 `runRoot` 给出本次实际位置。使用 `--out` 时，指定的新目录就是运行根目录。

```bash
python3 "$ENTRY/scripts/x2x.py" route "$PROFILE"
python3 "$ENTRY/scripts/x2x.py" run "$PROFILE" --workspace "$WORK"
```

先读取运行根目录下的 `result.json`。切换浏览器后，按 `evidenceRoot` 查找实际使用的证据。没有切换时沿用运行根目录。各项按配置和实际到达阶段生成。

| 单次运行产物 | 用途 |
|---|---|
| route.json、inputs.json | 双端标识、知识索引、工具与文件摘要 |
| source/、baseline/source/、analysis-source/ | 源端副本、实测基线、代码锚点 |
| planning.json、source-coverage.json | 双端规划、源码事实与覆盖核对 |
| openspec/、test-design.json、freeze.json | 已冻结的规格、场景与证据 |
| target/、attempt-NN/target/ | 目标副本和每轮运行证据 |
| attempt-NN/、attempt-NN/audit-findings.json | 逐轮比对、审计和退回追踪 |
| result.json、delivery.json、verification-history.json | 运行结论、交付清单与复核修复过程的历史记录 |

若只补采了目标端证据，最新轮次可能沿用之前的生成结果。此时从 `result.json` 的 `generationAttempt` 回查生产代码生成记录，并核对本轮重放证据。

## Path contract

1. Resolve each endpoint independently. Honor an explicit source.artifactId or target.artifactId first. Accept only lowercase ASCII letters, digits and hyphens, starting with a letter, up to 40 characters. Reject invalid values before any output write.
2. Otherwise, select the first matching alias from artifactIds in [the registry](registry.json). Fall back to normalized framework, language, runtime or platform, in that order. Hash unsupported names. Override ambiguous combinations with explicit IDs. Keep the complete endpoint profiles in the run record.
3. For run, use exactly one output mode. With --workspace, write to `WORK/.<source>2<target>/<run-id>/` using a new random ID. With --out, use that exact new directory. Never write a run inside the profile directory or either input tree. Reject symlinks at the generated pair directory.
4. Keep fallback evidence under the same run. Follow evidenceRoot in result.json when switching browser providers. Never mix attempts, directions or working copies.
5. Do not rename, merge or silently resume existing control directories. An adapter with a persistent controller must bind one direction to its own target-local root and preserve its revision history.

## 持久分片目录

[分片控制器](slices.md)在目标工作副本下使用同一方向短名。目录由 route 返回的 artifactPair.directory 确定，内部以 revision 标识每次事件提交。分片控制器不接受 --workspace 或 --out。源端始终只读。

从 `migration_contract.json`、`plan.json` 和 `frozen/` 查阅冻结范围，从 `events/` 和 `execution_state.json` 追溯派发。保留项目命令产生的日志、原始回执、`validation_result.json` 和 `audit.json`。恢复控制状态时仍需保有源码、测试资产和取证原件。

## 评估报告

单次按运行根目录、分片按原配置调用 [assess](assessment.md)。指定 `--out` 时，在工程与证据目录外的新目录读取 `assessment.json` 和 `assessment.md`。若需再次评估，另选新目录，保留上次报告和原始证据。
