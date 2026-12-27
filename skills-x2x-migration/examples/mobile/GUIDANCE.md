# 移动端迁移示例

[Telegram 登录教程](telegram-login/README.md) 展示如何描述需求。源码与目标工程准备好后，分片工作使用已安装的编排技能。工程配置见[移动专项适配器](../../x2x-migration/x2x-migration-orchestrator/adapters/mobile/README.md)，状态机、审计和恢复统一见[分片使用手册](../../x2x-migration/x2x-migration-orchestrator/references/slices.md)。

本目录的 [route.json](route.json) 单独演示 Android → ArkTS 知识路由。它缺少项目根目录和执行插件，仅用于 route。

```bash
python3 -B "$ENTRY/scripts/x2x.py" route examples/mobile/route.json --query Button
```

在真实项目中，PROFILE 指向用户自己的配置。下列命令只展示分片入口。开始规划前，源端分析角色已在目标方向目录写入 migration_contract.json。

```bash
python3 -B "$ENTRY/scripts/x2x.py" route "$PROFILE"
python3 -B "$ENTRY/scripts/x2x.py" slices --profile "$PROFILE" plan
```
