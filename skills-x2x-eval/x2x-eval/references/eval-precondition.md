# UI 评估前置检查

固定版本、范围、入口和数据。需要注入探针时，先声明可修改的隔离副本、目录和文件。使用 `target_source_gate.py --config eval-config.json` 核对 `alignment.targetSourceGate`。未配置或检查失败须明确阻塞项，不得把检查缺失视作通过。

| 检查 | 核验内容 |
|---|---|
| G1–G4 | 基线产品代码保持不变，待评副本分支符合约束，改动均在白名单，生产页面未改动 |
| G5–G7 | 路由只增加必要入口，探针文件存在且非空，内容符合各文件的标记和清单约束 |
| G7b | 按 `nativeNavInvariant` 核验启动参数。无原生导航时可用 `enabled: false` 声明豁免并记录理由 |
| G8–G9 | 静态绑定与输入摘要一致，注入产物未进入产品仓库 |
| G10–G11 | 构建保留回执，隔离宿主不产生影响判定的附加行为 |
| G12–G13 | 使用 `eval_claim_gate.py` 核对[渲染与交互声明](render-fidelity-and-interaction-sample-gates.md) |

`sourceImmutable` 和 `target` 可分别指定项目。`target.probeFiles` 为项目相对路径数组，`target.probeContract.requiredTokens` 按相对文件路径映射至非空字符串数组。根据接入形式提供清单、导航和组件注册约束。`target.injectionArtifacts.repoMustNotContain` 声明禁止入库的产物。实际项目与检查器适用条件不同，应提供等价检查与证据并披露适用范围。

通过后再核对[输入身份](data-contract.md)、[宿主条件](engine-fix-preconditions.md)和[起点](start-alignment.md)。保存检查回执、失败条件及豁免依据。

## 项目接入字段

在 `alignment.targetSourceGate.target` 下用 `appConfigPath` 指定 JSON 路由清单，`routesKey` 指向路由字符串数组，缺省为 `pages`。`probePage` 与 `probePageDir` 分别指定新增入口和目录。`staticBinding.fixturesPath` 支持 JSON 和导出 `FIXTURES` 的模块，`fixturesSha256` 指定文件摘要。所有条目均需包含 `inputSha256` 和 `provenance`。仅在声明 `expectedBg` 时检查背景色。用 `buildReceiptPreservation` 声明构建规则与回执标记。
