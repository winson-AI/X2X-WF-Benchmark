# 移动端专项适配器

适用于 Android Views → KMP/CMP 迁移。编排、任务分派、证据回执、变更、恢复与审计共用[分片控制器](../../references/slices.md)。本适配器保留 XML 布局闭包、Compose 资源、平台依赖、宿主接线和权限等专项校验。

```json
{
  "source":{"root":"Telegram","platform":"Android","language":["Java","Kotlin"],"framework":"Views"},
  "target":{"root":"KuiklyUI","framework":["KMP","CMP"],"platform":"HarmonyOS"},
  "sliceAdapter":"mobile"
}
```

平台与模块以实际构建目标为准。上述配置的控制根为 `KuiklyUI/.a2k/`，程序入口位于编排技能的 scripts 目录。

## 台账核对

使用[台账规范化工具](upgrade_implementation_ledger.py)将报告中的目标文件、符号、测试和日志对应到验收项。运行 `python3 -B upgrade_implementation_ledger.py REPORT CONTRACT --output LEDGER`，保留报告原件。若存在额外报告字段，必须指定独立输出。按实测逐项填写 `coveredAcceptanceIds`，不得按契约范围推断实际覆盖。规范化后仍需检查接线、真实运行证据和独立验收结果。

## Adapter rules

1. Activate only for a confirmed compatible stack. Resolve SCRIPTS from the installed orchestrator and use --profile for every controller and validator call. Resolve knowledge through the matching route and installed index.
2. Follow [source analysis](source-analyst/guide.md), [planning](migration-orchestrator/guide.md), [implementation](target-implementer/guide.md) and [verification](test-validator/guide.md). Use these [contract](assets/migration_contract.schema.json), [ledger](assets/implementation_ledger.schema.json) and [result](assets/validation_result.schema.json) schemas. Keep the shared state, packet and slice-result formats.
3. Use the [visual adapter](../../../x2x-visual-aligner/adapters/mobile/guide.md) only for authorized environments. Preserve source assets, component parameters, code bindings and real host evidence. Require independent full regression before acceptance.
