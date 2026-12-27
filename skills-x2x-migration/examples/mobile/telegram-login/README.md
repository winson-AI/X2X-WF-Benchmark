# 迁移示例 · Telegram 用户登录模块

本例演示如何向 X2X 描述一次 Android → KMP 迁移。源端是 Telegram 安卓版，目标端是 KuiklyUI 的 Compose Multiplatform（CMP）框架。以下命令和提示词仅供参考，阅读或加载技能时不要自动执行。

## 第一步　准备独立实验目录

在 `skills-x2x-migration` 包根目录打开终端。示例使用 Git 和 GitHub SSH，需要有权读取[初始化脚本](ini_env.sh)中的两个仓库。脚本会向当前工作目录克隆项目，因此先记录脚本路径，再进入新建的实验目录。

```bash
(
  set -e
  script="$PWD/examples/mobile/telegram-login/ini_env.sh"
  test -f "$script"
  lab=$(mktemp -d "$HOME/x2x-telegram-login.XXXXXX")
  printf '实验目录：%s\n' "$lab"
  cd "$lab"
  sh -e "$script"
)
```

准备完成后，用编辑器打开终端输出的实验目录。两个项目应位于同一层级。

| 相对路径 | 角色 | 用途 |
|---|---|---|
| `./Telegram/` | 源端，只读 | 定位登录入口、流程分支、界面资源、接口和已有测试 |
| `./KuiklyUI/` | 目标端 | 确认 CMP 模块、组件复用点和运行入口，在此实现登录功能 |

脚本只负责克隆，未固定分支或提交。需要复现实验时，记录两个仓库实际检出的提交号。

## 第二步　提交迁移提示词

以实验目录为工作区，确保执行助手能访问已安装的 [X2X 编排入口](../../../x2x-migration/x2x-migration-orchestrator/SKILL.md)。可以直接复制以下提示词。

> 使用 x2x-migration skill，将 `./Telegram/` 中安卓版本 Telegram 的用户登录模块迁移到 `./KuiklyUI/` 的 CMP 框架中，完整还原 Telegram 的登录界面、交互和业务逻辑。保持源工程只读，先识别目标工程中合适的 CMP 模块与运行入口。
>
> 优先读取已有 PRD、设计稿、功能清单和测试用例。运行源端，从登录入口追踪到登录成功后的跳转。核实国家和区号选择、手机号输入与校验、验证码输入与重发、二步验证、错误恢复和返回等路径，按当前版本源码与实测补齐其他分支。先用 OpenSpec 和 TestDesigner 固定范围、操作及预期，再开始生成。
>
> 优先复用原图标、图片、文案和 API，逐项核对组件参数、请求字段、状态变化与会话处理。构建并运行目标端，使用相同测试条件回放双端，比较截图、语义树、交互轨迹和逻辑断言。根据差异修复并复测，最后由 Auditor 复核。
>
> 交付目标端代码、用例映射、双端证据及未验证项。使用授权测试账号，对手机号、验证码和会话凭据脱敏。缺少设备、构建依赖或测试条件时，列出具体阻塞和可继续验证的范围。

如需按功能分片推进，参见[分片迁移操作手册](../../../x2x-migration/x2x-migration-orchestrator/references/slices.md)。本例没有预设目标模块路径，也不包含已完成的迁移或验收结果。
