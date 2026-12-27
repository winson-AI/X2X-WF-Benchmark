# 编包证据检查

在最终修改完成后采集一次真实构建记录，再运行 `scripts/check_build.py`。脚本只读记录、源码、日志和 HAP，写一个新的 JSON 结果；不会构建、签名、连接设备或解压文件。

```bash
python3 scripts/check_build.py --spec <本次记录>/build-spec.json --output <新文件>/build-result.json
```

输出目录需已存在。所有输入相对路径以 **spec 文件所在目录** 为基准，不以当前工作目录或 `project` 为基准。输出不能覆盖现有文件或任何输入。

## 先采集，再检查

1. 最后一次修复后、打包开始前，对本次业务及构建输入计算 SHA256，保存 `source_snapshot`。至少覆盖 AppRegistry 入口、实际业务根组件和相关页面、依赖声明/锁文件、Metro/Babel 配置、鸿蒙宿主和构建配置。按项目扩展；不能仅记录一个入口就视为覆盖业务。生成目录和本次 bundle/HAP 不属于输入快照。
2. 记录时区明确的构建起止时间，执行项目真实的 bundle 与完整 Hvigor/HAP 构建命令，保存完整 stdout/stderr 和实际进程退出码。使用 `tee` 时启用 `pipefail` 或直接采集子进程返回码，不能记录 `tee` 的成功代替构建成功。
3. `commands` 仅放用于该产物的最终尝试，包括必要的 bundle 和 HAP 两阶段；历史失败保留在另外的日志/历史记录里。若一个命令执行两阶段，可用相同命令、时间和日志分别记录两阶段，但必须核实它实际执行了两阶段。
4. 根据业务入口与 bundle provider 路径设置 `app` 和 `bundle`；根据当前业务实际依赖设置资源及每个目标 ABI 必要 `.so` 清单。不能照抄其他应用清单。
5. 输入实际解析/安装的版本与 SDK 信息，运行检查器，处理明确失败项，缺证据保留 `needs_review`。

退出码是采集记录，不是密码学执行证明；脚本不会通过日志中某一行 “CMake Finished” 推断完整构建成功。不得为已有历史 HAP 填写猜测的退出码或把当前时间当作过去构建时间；旧样本证据不足就标未核验，或在另有构建授权时重新真实构建。

## Spec 字段

下面使用示意路径和一组历史版本帮助理解结构，**不是推荐版本或可直接使用的成功证据**。替换为本项目实际值；示意哈希必须由文件计算。

```json
{
  "artifact_kind": "build_spec",
  "project": "project",
  "app": {"app_key": "ExistingApp", "business_entry": "project/index.js"},
  "versions": {
    "react": "18.3.1", "react_native": "0.77.1", "rnoh": "0.77.71",
    "harmony_cli": "0.77.71", "har": "0.77.71", "hvigor_plugin": "0.77.71"
  },
  "sdk": {"version": "6.0.0.112", "api_level": 20},
  "abi": ["arm64-v8a"],
  "build_window": {"started_at": "2026-11-05T08:00:00+08:00", "finished_at": "2026-11-05T08:04:00+08:00"},
  "source_snapshot": {
    "captured_at": "2026-11-05T07:59:59+08:00",
    "files": [
      {"path": "project/index.js", "sha256": "REPLACE_WITH_ACTUAL_64_HEX_SHA256"},
      {"path": "project/App.tsx", "sha256": "REPLACE_WITH_ACTUAL_64_HEX_SHA256"},
      {"path": "project/package-lock.json", "sha256": "REPLACE_WITH_ACTUAL_64_HEX_SHA256"}
    ]
  },
  "commands": [
    {
      "stage": "bundle", "command": "npm run bundle:harmony", "cwd": "project",
      "completion_scope": "full_command", "exit_code": 0, "log": "bundle.log",
      "started_at": "2026-11-05T08:00:00+08:00", "finished_at": "2026-11-05T08:01:00+08:00"
    },
    {
      "stage": "hap", "command": "hvigorw assembleHap --mode module -p module=entry -p product=default",
      "cwd": "project/harmony", "completion_scope": "full_command", "exit_code": 0, "log": "hap.log",
      "started_at": "2026-11-05T08:01:01+08:00", "finished_at": "2026-11-05T08:04:00+08:00"
    }
  ],
  "artifact": {"path": "project/harmony/entry/build/default/outputs/default/entry-default-unsigned.hap", "signing": "unsigned"},
  "bundle": {
    "source": "project/harmony/entry/src/main/resources/rawfile/bundle.harmony.js",
    "entry": "resources/rawfile/bundle.harmony.js"
  },
  "resources": [
    {"source": "project/harmony/entry/src/main/resources/rawfile/fonts/Custom.ttf", "entry": "resources/rawfile/fonts/Custom.ttf"}
  ],
  "native_libraries": [{"abi": "arm64-v8a", "entry": "libs/arm64-v8a/librnoh_app.so"}],
  "changes": ["本次版本、依赖及宿主修改摘要"],
  "unresolved_gaps": ["业务功能和设备运行尚未验证"]
}
```

- `versions` 是精确版本字符串，不接受范围、`latest` 或仅分支名。`har` 专指 **框架 HAR**；不意味着所有三方 HAR 都应使用框架版本。三方包/HAR 的版本、来源和哈希继续在迁移计划记录，也可扩充 `versions`。
- `sdk.version` 填 SDK 实际数字版本，`api_level` 为整数；SDK 路径、DevEco 等信息可作为额外字段保留。检查器不替代版本配套审查。
- `source_snapshot.files` 仅是显式清单，不会自动推断依赖图、扫描未列入的文件或证明覆盖完整。路径、源码哈希和必须保留的业务入口由 Agent 审核。
- `app_key` 必须由 Agent 对照 AppRegistry 和鸿蒙宿主核实；`business_entry` 的存在及哈希会被检查，但它是否真正加载完整业务不能靠文件名判断。
- `bundle.entry` 和资源 `entry` 必须是 HAP 的实际 ZIP 成员路径，区分大小写。若打入 Hermes 字节码，`source` 应指向本次真正打包的字节码文件，同时在快照与构建记录中保留其 JS 源和编译链。
- `resources` 必须显式提供，没有额外必要资源时可为 `[]`。对于编译时转换的资源，`source` 指与 HAP 成员对应的构建暂存输出；不能拿源 PNG/JSON 与已转换字节直接比较。必要资源选取是否完整仍需人工核对。
- `native_libraries` 按目标 ABI 列出框架和业务所需原生库，至少覆盖每个 `abi`。脚本检查成员存在、ELF 标识、class 和 `e_machine`；不证明链接符号或库功能正确。
- `artifact.signing` 为 `signed` 或 `unsigned` 的构建声明；输出固定 `signing_verified: false`，不做签名真实性验证。

## 结果与续作

| 状态 / 退出码 | 含义 |
|---|---|
| `passed` / 0 | 提供的完整记录、源码哈希、HAP 时间/内容检查通过；可作为编包证据，仍须 Agent 确认业务入口和输入覆盖 |
| `failed` / 1 | 明确冲突或产物失败，如完整命令退出非零、HAP 缺失/过旧、源码改动、ZIP 损坏、资源或 ABI 缺失、字节不一致 |
| `needs_review` / 2 | 缺少记录/日志/精确版本、未知 ABI、增量 bundle 来源待确认等，不能自动宣称通过 |

HAP mtime 必须处于所记录的本次构建窗口，避免捡到旧包；不要通过 `touch` 修饰证据。由于原样复制可能改变时间，时间仅是辅证，还要看命令、源码和内容哈希。

无源修改时可能合法复用旧 bundle。本脚本不追踪跨构建的 bundle 来源链，bundle mtime 在本次窗口外会给 `bundle_reuse_needs_provenance` / `needs_review`，不会断言它错误。可提供此前真实 bundle 成功记录、相同输入快照、对应哈希及复用依据由 Agent 补审，或在已有授权范围内重新打包；不要篡改 mtime/伪填新退出码。重新运行仍缺该链自动判定时，保留检查器状态，另附人工补证结论。

检查结果保留源码快照、版本、SDK、ABI、修改和未解决项，记录日志 SHA256、HAP SHA256/大小/mtime，以及成员内容哈希。`findings` 统一为 `{code, severity, evidence}`；`severity` 为 `failed` 或 `review`，明确失败优先。`runtime_validation` 固定为 `not_run`。

HAP 仅流式读取，不解压。为避免异常 ZIP 消耗过多资源，超过 10,000 个成员或声明解压总大小 2 GiB 时暂停内容检查并标 `needs_review`；不自动放宽。通过后也不意味着签名可安装、应用能启动、功能一致或三方原生模块已实测。
