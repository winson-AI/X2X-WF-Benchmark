# X2X 迁移实例

所有目录均为可选实例，互不依赖。项目的源端、目标端、生成策略、知识和验收条件都从本次选择的配置取得。通用入口见[运行指南](../GUIDANCE.md)。

| 实例 | 适用范围 | 执行方式 |
|---|---|---|
| [业务计算](adapters/price/generate.py) | Python → JavaScript，验证超额优惠、边界值和接口参数 | 通用运行器，读取 PRD、用例、映射规则 |
| [交互控件](adapters/counter/generate.py) | HTML → Web Components，验证图标、组件参数、计数和前后画面 | 通用运行器，支持[浏览器自动降级](../x2x-migration/x2x-migration-orchestrator/references/browser-verification.md) |
| [路由预览](mobile/route.json) | Android → ArkTS | 仅预览知识、运行环境与方向，不生成代码 |
| [分片迁移](mobile/GUIDANCE.md) | Android → KMP，保留既有工程的状态机和平台知识 | 正式技能中的通用控制器与可选适配器，需准备真实工程、SDK 和设备 |
| [Telegram 用户登录](mobile/telegram-login/README.md) | Android → KMP，将 Telegram 登录模块迁移到 KuiklyUI CMP | 说明型示例，提供实验目录准备步骤、[初始化脚本](mobile/telegram-login/ini_env.sh)和可复制的迁移提示词，不自动执行 |

前两例的脚本位于 [adapters](adapters/README.md)，输入位于 tests/fixtures。下列命令从完整包根目录组装一次性项目。已安装技能可直接使用自己的项目配置，运行时不需要这些文件。

```bash
X=x2x-migration/x2x-migration-orchestrator/scripts/x2x.py
D=$(mktemp -d)
PROFILE=$(python3 -B examples/adapters/prepare.py price "$D/project")
python3 -B "$X" route "$PROFILE"
python3 -B "$X" check "$PROFILE"
python3 -B "$X" run "$PROFILE" --workspace "$D/runs"
```

## 双端目录对照

| 源端 | 目标端 | 方向目录 | 说明 |
|---|---|---|---|
| Android | KMP 或 CMP | .a2k/ | 共享同一多平台工程的迁移资料 |
| Android | React Native | .a2rn/ | 包含部署到 HarmonyOS 的 RN 工程 |
| Android | ArkUI 与 ArkTS | .a2arkts/ | 按 ArkTS 语言绑定选择 |
| Android | ArkUI 与仓颉 | .a2cj/ | 按仓颉语言绑定选择 |
| Android | ArkUI，语言未确定 | .a2arkui/ | 未推断具体语言 |
| iOS | KMP | .ios2k/ | 源端不同，证据独立 |
| React Native | Android 原生 | .rn2a/ | 反向迁移单独分组 |
| Python | Node.js | .python2nodejs/ | 金额示例 |
| HTML | Web Components | .html2webcomponents/ | 计数器示例 |

通用入口的 --workspace 在以上目录下生成独立运行 ID。正式分片控制器按双端身份生成持久化根目录。Android → KMP 对应目标工程的 .a2k/，内部以 revision 和 events/ 记录状态变更。保留已有目录，避免跨方向自动接续。可在 source 和 target 中分别指定 artifactId。
