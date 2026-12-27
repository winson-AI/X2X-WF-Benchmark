# 依赖决策与资料来源

## 官方入口与证据优先级

- [三方库本地导航](third-party-docs/index.md)：只提供本次场景 8 个库的适配摘要；[鸿蒙适配包索引](third-party-docs/README.md) 提取官方原库/鸿蒙库名称与版本线状态。入口不依赖网络。未附全量 API 手册、纯 JS 库文档和图片；未收录的资料按实际项目补充，不因索引未命中就判断不支持。
- [快照来源](third-party-docs/SOURCE.json)：记录 CPF-RN/usage-docs 的提交、日期、范围、原始与本地文件哈希及修改说明，保留 [上游许可证](third-party-docs/LICENSE)。官方来源 URL 为 https://gitcode.com/CPF-RN/usage-docs；不自动访问。
- [RNOH 框架](https://gitcode.com/CPF-RN/ohos_react_native)：读取选定发布 tag 的模板、package.json、环境、Codegen、Autolinking 和应用鸿蒙化指南。
- [CPF-RN skills](https://gitcode.com/CPF-RN/skills)：流程辅助，不覆盖发布包和目标版本源码事实。
- 对应库发布 README、release notes、npm/ohpm 包元数据与源码：确认具体补丁版本、原库基线、缺失属性/方法和实际接入步骤。

文档可读时不依赖搜索摘要作最终兼容结论。记录 URL/提交/tag、读取日期和支持该决策的章节。总览表是发现入口；“✓”不证明任意版本或全部 API 支持，“开发中”也不证明所有发布版本不可用。发生冲突时以目标发布版本资料和实际调用源码核对，保留冲突而非任选一份。

默认使用随包本地快照，或用户指定的另一份已落盘资料。查阅过程不联网，缺少资料时标待确认，不自动刷新或把外链当成已阅读证据。partial clone 的 `git show` 可能隐式联网补对象，离线时只读已检出文件或禁用 lazy fetch。文档中的安装命令是参考内容，不因阅读而执行。

## 从包名走到业务 API

1. `package.json` 表示声明范围，lockfile 表示解析结果，已安装包版本可能又不同；三者不一致先解释，禁止静默把“范围”当成已验证版本。
2. 从路由/业务入口追踪实际 import、组件属性、事件、方法、动态加载、平台特定文件；包含间接原生依赖、workspace 包和自有 Android Module/View/JNI。
3. 库名匹配后核对原库基线、鸿蒙包支持的 RN/RNOH 系列、API 子集与安装方式。`@react-native-ohos/`、历史 `@react-native-oh-tpl/` 不能机械互换。
4. 纯 JS 库仍可能依赖 Node/Web API、平台分支或另一原生库。未检测到 android 目录不是兼容证明。
5. 某些鸿蒙包采用补丁化移植，需要同时保留原库及特定安装/patch流程。不要自动全局改 import 或直接卸载原库。

`audit_project.py` 负责生成候选；agent 补齐实际使用 API、隐式依赖和兼容性决策。React、RN、RNOH 属于框架配套项，在三方库目录中未命中是正常情况，转用框架版本证据。静态扫描没命中不等于未使用；原生 Autolinking、初始化副作用、动态 require 都可能绕过普通 import。

选定候选后、安装之前运行 [版本预检](version-preflight.md)。检查真实 registry 包名（含 npm alias）、精确版本和 peer/engines；将会影响配套的关键传递依赖纳入规格，而不是只看顶层 RN/RNOH。离线快照缺记录属于未确认，不能据此断言版本不存在。预检不求解完整依赖树，安装后还要对照实际解析结果。

## 决策输出示意

```json
{
  "original": "some-native-library",
  "resolved_version": "从锁文件读取",
  "used_apis": [{"name": "业务实际调用的API", "source": "src/feature.ts:42"}],
  "candidate": {"package": "从官方文档读取", "version": "与目标框架配套的精确版本"},
  "decision": "unknown",
  "evidence": [{"url": "具体文档或源码", "revision": "tag/commit", "detail": "能力与限制"}],
  "affected_features": ["feature-01"],
  "next_action": "核对参数、事件和鸿蒙实现源码；运行行为另记待验证"
}
```

决策不能只填名称：替换需说明业务调用改动，implement 需说明待补能力和检查点，remove-unused 需记录未使用证据。阻止 bundle、原生链接或必要源码适配的 unknown 保留为编包阻塞；仅运行态未知的项目单独记录，不要求通过设备验证才能编包。
