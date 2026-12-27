# 安装前的精确版本与 Node 预检

在选定 RN/RNOH 版本线后、修改依赖并安装前读取本节。目标是提前发现“文档支持范围被当成 npm 精确版本”、包版本不存在、关键 peer 不满足，以及安装、bundle、Hvigor 实际选用的 Node 不一致。

`preflight_versions.py` 是显式计划的只读检查，不解析整张依赖图、不安装包、不生成 lockfile、不执行项目脚本，也不自动替换版本。仅在命令显式传入 `--registry` 时联网 GET 元数据；agent 可在已授权迁移任务中主动查询公开 registry。不读取 `.npmrc`、环境中的 token 或认证配置。需要认证的 registry 使用脱敏离线快照。

## 输入与调用

创建 `version-spec.json`，版本填从目标发布资料/registry 核对的**精确发布版本**。以下版本仅示意输入格式，不是推荐配套表：

```json
{
  "packages": [
    {"name": "react", "version": "18.3.1"},
    {"name": "react-native", "version": "0.77.1"},
    {"name": "@react-native-oh/react-native-harmony", "version": "0.77.76"},
    {"name": "some-library", "version": "npm:@example/some-library@1.2.3", "stages": ["install", "bundle"]}
  ],
  "critical_transitives": [
    {"name": "metro", "version": "0.81.5", "stages": ["install", "bundle"]}
  ],
  "nodes": {
    "install": "/absolute/path/to/node",
    "bundle": "/absolute/path/to/node",
    "hvigor": "/absolute/path/to/DevEco/tools/node/bin/node"
  }
}
```

- `packages`：拟在顶层安装的包；包含本次变更项及需要核对的 peer 提供方，例如 React、RN、导航基础包。`name` 是工程里的安装名。
- `version`：完整 `major.minor.patch`，可带合法 prerelease/build 标记；范围、tag、Git/URL spec、`v` 前缀都不能代替精确发布版本。
- 别名支持 `version: "npm:@scope/actual-package@1.2.3"`；等价形式为 `name` 保持安装名、`target` 写实际包名、`version` 写精确版。查询的是实际 target，不能由版本相等推导原包与鸿蒙包 API 等价。
- `critical_transitives`：已从 lockfile、构建日志或包元数据确认需要检查的关键传递包。这里只检查显式列出的版本，不自行解析其余间接依赖。它们不会被冒充成顶层 peer 提供方。
- `stages`：该包 Node engines 应用于哪些构建阶段，默认 `install`、`bundle`。Hvigor/插件元数据应按实际工具链额外列入并设置 `["hvigor"]`，不要把整个应用的 Node 要求机械套到 DevEco 的内置工具上。
- `nodes`：三个阶段都填写**后续命令实际会用到的绝对路径**。脚本探测 `process.versions.node` 和 `process.execPath`，而非只看当前终端 `node -v`。调用构建命令时还要核对 PATH/包装脚本，预检探测本身不证明未来 npm、CLI 或 Hvigor 确实使用了该进程。

```bash
python3 scripts/preflight_versions.py \
  --project <RN项目> --spec <version-spec.json> \
  --output <新报告路径.json> \
  --registry https://registry.npmjs.org
```

检查不读取 registry 凭证，拒绝 URL 中的用户名、密码、query、fragment 和非 HTTPS 地址。不得为通过预检关闭 TLS。报告不包含环境变量、完整 npm 配置、下载认证地址或原始网络异常。

## 离线元数据

`--metadata <registry-snapshot.json>` 可代替联网。结构如下：

```json
{
  "packages": {
    "some-library": {
      "complete": false,
      "versions": {
        "1.2.3": {
          "name": "some-library",
          "version": "1.2.3",
          "engines": {"node": ">=20"},
          "peerDependencies": {"react": "^18.0.0"},
          "peerDependenciesMeta": {}
        }
      }
    }
  }
}
```

快照应来自已保存的 registry 元数据，并在迁移计划记录采集时间和来源；报告记录文件 SHA256。只有确认保存了该包完整的发布版本表，才设置 `complete: true`：此时缺失某个精确版可判不存在。部分快照缺项、没有元数据都为 `needs_review`，不能判定不存在。若同时提供 registry，只有快照未覆盖的查询才联网；完整快照中的“缺失”结论不自动以在线数据覆盖，要主动更新快照。

已安装 `package.json` 可供人工核对 engines/peers，但单凭安装目录不能证明某版本在 registry 发布过。不要把人工补写的包元数据伪装成 registry 快照。

## 如何解释报告

| 字段/结果 | 含义和处理 |
|---|---|
| `packages[].publication` | 精确版本元数据存在、确认不存在，或缺信息；保留 target 和查询来源。 |
| `nodes` | 每个阶段实际探测的路径、版本和进程路径；缺路径/无法执行为待确认。 |
| `engine_checks` | 每个包、每个声明阶段的 Node engines 比较。其他 npm/yarn 等 engines 没有被探测，保留为待确认。 |
| `peer_checks` | 对显式顶层计划比较 peer 范围；未纳入计划的已有安装版本只作当前状态证据，不冒充未来安装解。 |
| `semver_evaluator` | 实际使用的项目 semver 路径、版本、Node，或保守范围子集。 |
| `conflict` | 已知冲突：请求非精确版本、确认发布版不存在、显式 peer/Node 版本不满足。先改计划或解决冲突。 |
| `needs_review` | 元数据、Node、peer 提供方或范围解释不足；补证据后复查，不靠 `--force`/忽略 engines 宣称解决。 |
| `pass_checked_subset` | 已检查的显式子集没有发现冲突；不是完整依赖可安装、原生 ABI 兼容或 HAP 可编译的证明。 |

最外层 `status` 与其他预检一致：`passed` / `failed` / `needs_review`，对应退出码 `0` / `1` / `2`；`overall` 保留上表中的细分结果。输入/输出错误也返回 `2`，此时 stderr 提示输入错误且没有完整报告，不能当作已完成检查。

`findings[].severity` 为 `error` 或 `review`，`classification` 保留 `conflict` / `needs_review`；版本、Node engines、peer 相关条目的 `evidence` 是报告内 JSON Pointer，指向对应声明、`engine_checks` 或 `peer_checks` 证据。输出必须是新 `.json` 文件，脚本不覆盖现有报告或工程配置。

优先使用工程已有 `node_modules/semver`，记录其版本与路径，不自动下载。缺少它时只解释稳定数字版本、精确三段版本、`*` 和保守比较组合，例如 `>=20`、`>=18.18.0 <21`；不近似处理 `^`、`~`、OR、通配、预发布及复杂部分版本，统一保留 unknown。有语法支持缺口时补齐可用 semver 或人工引用准确解析结果，禁止靠字符串/浮点比较。

安装后仍需核对最终 lockfile、实际 peer/engines 诊断及每阶段 Node。新出现的关键传递包加入计划再检；不为凑通过把实际解析版本改成文档中的版本下限。
