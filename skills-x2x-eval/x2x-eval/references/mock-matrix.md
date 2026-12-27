# 隔离输入矩阵

以组件、组合、页面为不同单元。分别列出正常、空、边界、异常、异步与交互后状态，按适用性选取，固定计划分母。每个样本绑定唯一 ID、代码位置、输入、上下文、预期变化和取证方式。

- `fixtures/<id>.json` 包含同名 `id` 与 `dto`。两端读取同一份内容，保留原始字节摘要与规范化内容摘要。
- `manifest.json` 记录 `fixtures`，每项提供 `id`、`unit`、`kind`、`fileSha256` 及适用的映射信息。需要变化后输入时，`after/<id>.json` 提供 `dto`、`afterInputSha256` 和 `afterProvenance`，并登记在清单的 `after` 中。
- 区分真实采集和合成输入。对外部请求、时间、随机源和用户状态明确控制方式。不得用替代 UI 模拟待测实现。
- 校准量保存在 `calibration.json`，不写入业务 DTO。按[采集准备](live-capture-preparation.md)同步，先小范围验证绑定和渲染，再扩大采集。

无法独立运行时按[升层规则](unit-escalation-triggers.md)记录原因、承载单元和覆盖关系，防止重复计分或遗漏。
