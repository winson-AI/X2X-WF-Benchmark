# 项目适配器参考

本目录的脚本仅支持两个小型示范工程。组装器 [prepare.py](prepare.py) 将参考脚本与 tests/fixtures 下的输入复制到新目录，输出完整 profile.json 路径。命令见[示例入口](../README.md)。

| 示例 | 适配器职责 | 观察点 |
|---|---|---|
| price | Python 源端与 Node 目标端执行、受限算术表达式转换、独立审计 | 首轮超额优惠影响运费，下一轮按源表达式修复 |
| counter | 浏览器采集、内联按钮事件转换、独立审计 | 计数轨迹、图标、视口与前后画面，可由宿主接管采集 |

## Integration rules

Use [the public protocol](../../x2x-migration/x2x-migration-orchestrator/references/protocol.md) to replace project commands and data. Never point real projects at these restricted converters. Pass only reviewed project-local hooks and verify actual code, tests and evidence.
