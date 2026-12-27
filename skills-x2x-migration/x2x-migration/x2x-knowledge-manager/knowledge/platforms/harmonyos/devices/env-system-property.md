# @Env 响应式环境变量指南

## 目录

1. [@Env 是什么](#env-是什么)
2. [支持参数与类型对应表](#支持参数与类型对应表)
3. [使用限制](#使用限制)
4. [初始化流程与窗口绑定](#初始化流程与窗口绑定)
5. [向子组件传参规则](#向子组件传参规则)
6. [监听 @Env 变量变化](#监听-env-变量变化)
7. [@Env 与手动 windowSizeChange 方案对比](#env-与手动-windowsizechange-方案对比)
8. [选型决策](#选型决策)

---

## @Env 是什么

`@Env` 是响应式系统环境变量装饰器（API 22+），声明在 `@Component` 或 `@ComponentV2` 中，直接读取系统环境变量，**当环境变量变化时自动通知关联组件刷新**。

与手动方案（`windowSizeChange` 监听 + `AppStorage` 同步 + `@StorageProp` 消费）相比，`@Env` 无需注册监听、无需手动同步、无需在 Ability 中编写样板代码，是多设备窗口尺寸适配的**首选声明式方案**。

```typescript
import { uiObserver } from '@kit.ArkUI';

@Entry
@Component
struct Index {
  // 一行声明：断点随窗口变化自动响应，无需任何监听代码
  @Env(SystemProperties.BREAK_POINT) breakpoint: uiObserver.WindowSizeLayoutBreakpointInfo;

  build() {
    Column() {
      Text(`width: ${this.breakpoint.widthBreakpoint}`)
      Text(`height: ${this.breakpoint.heightBreakpoint}`)
    }
  }
}
```

---

## 支持参数与类型对应表

> **核心参数集**：本技能仅收录以下参数。更多参数（`ReadonlyEnvKey` / `WritableEnvKey` / `WithEnv`，API 26）请查阅官方文档，未收录前禁止使用。

| 参数 | 起始版本 | 装饰的变量类型 | 说明 |
|------|---------|---------------|------|
| `SystemProperties.BREAK_POINT` | API 22 | `uiObserver.WindowSizeLayoutBreakpointInfo` | 窗口宽高阈值对应的断点信息（横向 + 纵向断点） |
| `SystemProperties.WINDOW_SIZE` | API 23 | `window.SizeInVP` | 窗口大小，单位为 vp |
| `SystemProperties.WINDOW_SIZE_PX` | API 23 | `window.Size` | 窗口大小，单位为 px |
| `SystemProperties.WINDOW_AVOID_AREA` | API 23 | `window.UIEnvWindowAvoidAreaInfoVP` | 窗口避让区域（状态栏/导航栏/键盘等），单位为 vp |
| `SystemProperties.WINDOW_AVOID_AREA_PX` | API 23 | `window.UIEnvWindowAvoidAreaInfoPX` | 窗口避让区域，单位为 px |

`uiObserver.WindowSizeLayoutBreakpointInfo` 的属性：

| 属性 | 类型 | 说明 |
|------|------|------|
| `widthBreakpoint` | `WidthBreakpoint` | 横向断点枚举：`WIDTH_XS` / `WIDTH_SM` / `WIDTH_MD` / `WIDTH_LG` / `WIDTH_XL` |
| `heightBreakpoint` | `HeightBreakpoint` | 纵向断点枚举：`HEIGHT_SM` / `HEIGHT_MD` / `HEIGHT_LG` |

```typescript
import { uiObserver, window } from '@kit.ArkUI';

@Entry
@Component
struct Index {
  @Env(SystemProperties.BREAK_POINT) breakpoint: uiObserver.WindowSizeLayoutBreakpointInfo;
  @Env(SystemProperties.WINDOW_SIZE) windowSize: window.SizeInVP;
  @Env(SystemProperties.WINDOW_AVOID_AREA) avoidArea: window.UIEnvWindowAvoidAreaInfoVP;
  @Env(SystemProperties.WINDOW_AVOID_AREA_PX) avoidAreaPx: window.UIEnvWindowAvoidAreaInfoPX;

  build() {
    Column() {
      Text(`断点: ${this.breakpoint.widthBreakpoint} / ${this.breakpoint.heightBreakpoint}`)
      Text(`窗口: ${this.windowSize.width} x ${this.windowSize.height} vp`)
    }
  }
}
```

---

## 使用限制

### 限制一：仅支持在 @Component 和 @ComponentV2 中使用

声明在其他位置（普通 class、@Entry 外等）会编译时报错。

```typescript
// ❌ 错误：编译时报错
class Info {
  @Env(SystemProperties.BREAK_POINT) breakpoint: uiObserver.WindowSizeLayoutBreakpointInfo;
}

// ✅ 正确：声明在组件内
@Component
struct Index {
  @Env(SystemProperties.BREAK_POINT) breakpoint: uiObserver.WindowSizeLayoutBreakpointInfo;
}
```

### 限制二：变量只读，禁止初始化或赋值

`@Env` 装饰的变量由框架自动提供初值，不允许开发者初始化或赋值，否则编译时报错。

```typescript
// ❌ 错误：初始化赋值
@Env(SystemProperties.BREAK_POINT) breakpoint: uiObserver.WindowSizeLayoutBreakpointInfo =
  new uiObserver.WindowSizeLayoutBreakpointInfo();

// ❌ 错误：运行时赋值
this.breakpoint = new uiObserver.WindowSizeLayoutBreakpointInfo();
```

### 限制三：key 与变量类型必须一一对应

`@Env` 参数与装饰的变量类型不对应会编译时报错，对照关系见[支持参数与类型对应表](#支持参数与类型对应表)。

```typescript
// ❌ 错误：BREAK_POINT 只能装饰 WindowSizeLayoutBreakpointInfo 类型
@Env(SystemProperties.BREAK_POINT) breakpoint: string;
```

### 限制四：不能与其他 V1/V2 状态变量装饰器联用

`@Env` 只能单独使用，与 `@State`、`@Local`、`@Require` 等联用会编译时报错。

```typescript
// ❌ 错误：联用装饰器
@State @Env(SystemProperties.BREAK_POINT) breakpoint: uiObserver.WindowSizeLayoutBreakpointInfo;
@Require @Env(SystemProperties.BREAK_POINT) breakpoint: uiObserver.WindowSizeLayoutBreakpointInfo;
```

---

## 初始化流程与窗口绑定

`@Env` 变量不允许开发者初始化，其值由框架根据当前窗口自动提供，首次读值时触发初始化：

1. **查找父组件实例**：向上递归查找父组件；若父组件在同一窗口中已初始化相同 key 的 `@Env` 变量，直接复用该实例。向上查找会被 `BuilderNode` 打断。
2. **查找当前窗口实例**：父组件中未找到时，检查当前窗口是否已有相同 key 的 `@Env` 实例，存在则复用。
3. **首次请求创建**：以上均无，框架创建新的可观察环境变量实例并与当前窗口绑定。

**要点**：

- `@Env` 返回的对象是 `@ObservedV2` 装饰的对象（属性由 `@Trace` 装饰），其**属性变化可被框架追踪**，直接在 `build()` 中读取属性即可驱动 UI 刷新。
- 通过 `BuilderNode` 将组件切换到新窗口时，`@Env` 会依据新窗口重新获取环境变量并触发刷新；但向下传递给 V1 常规变量的方式不会触发刷新，见[传参规则](#向子组件传参规则)。

---

## 向子组件传参规则

`@Env` 装饰的变量向下传递时类型受限，违反规则会编译时报错：

| 目标组件 | 允许的接收方式 | 不允许的方式 |
|---------|--------------|-------------|
| `@ComponentV2` 子组件 | 初始化 `@Param` 装饰的变量 | 初始化普通变量、`@Local` 等 |
| `@Component` 子组件 | 初始化**常规变量**（无装饰器） | 初始化 `@State`、`@Prop`、`@ObjectLink` 等装饰变量 |

```typescript
@ComponentV2
struct CompV2 {
  @Require @Param breakpoint: uiObserver.WindowSizeLayoutBreakpointInfo; // ✅
}

@Component
struct Comp {
  @Require breakpoint: uiObserver.WindowSizeLayoutBreakpointInfo; // ✅ 常规变量（@Require 用于必传校验，可省略）
}

// ❌ 错误示例
@ComponentV2
struct CompV2Invalid {
  @Require breakpoint: uiObserver.WindowSizeLayoutBreakpointInfo; // V2 中必须用 @Param
}

@Component
struct CompInvalid {
  @ObjectLink breakpoint: uiObserver.WindowSizeLayoutBreakpointInfo; // V1 中不能用装饰变量接收
}
```

> **BuilderNode 切换窗口注意**：切换窗口后 `@Env` 重新获取环境变量，能通知 V2 `@Param` 刷新，**不能**通知 V1 常规变量刷新。跨窗口场景建议通过 lambda 闭包传参（`Comp({ getEnv: () => this.breakpoint })`），使 `@Env` 能关联到子组件内部的 UI 依赖。

---

## 监听 @Env 变量变化

### 属性级监听（推荐，适用于对象类型）

`@Env` 返回的对象属性由 `@Trace` 装饰，使用 `UIUtils.addMonitor` 监听属性变化（`@Component` 与 `@ComponentV2` 均适用）：

```typescript
import { uiObserver, UIUtils } from '@kit.ArkUI';

@Entry
@Component
struct Index {
  @Env(SystemProperties.BREAK_POINT) breakpoint: uiObserver.WindowSizeLayoutBreakpointInfo;

  aboutToAppear(): void {
    UIUtils.addMonitor(this.breakpoint, ['widthBreakpoint', 'heightBreakpoint'], (mon: IMonitor) => {
      mon.dirty.forEach((path: string) => {
        console.info(`${path}: ${mon.value(path)?.before} -> ${mon.value(path)?.now}`);
      });
    });
  }
}
```

### 整体赋值监听（@Watch / @Monitor）

仅在 `@Env` 变量**被整体赋值**时触发（复杂类型对象的属性变化不触发）：

- `@Component` 中：API 26+ 可用 `@Watch`
- `@ComponentV2` 中：可用 `@Monitor`

### build() 中直接绑定（最常用）

大多数场景无需显式监听，直接在 `build()` 中读取 `@Env` 变量或其属性，框架自动建立依赖并刷新：

```typescript
build() {
  if (this.breakpoint.widthBreakpoint === WidthBreakpoint.WIDTH_LG) {
    // 宽屏布局，断点变化时自动切换
  } else {
    // 窄屏布局
  }
}
```

---

## @Env 与手动 windowSizeChange 方案对比

| 对比项 | @Env 声明式方案 | 手动 windowSizeChange + AppStorage |
|-------|----------------|-----------------------------------|
| 起始 API | API 22（`WINDOW_SIZE`/`WINDOW_AVOID_AREA` 需 API 23） | API 7+ |
| 监听注册 | 无需注册，框架内置 | 需在 `loadContent` 回调中手动注册 |
| 状态同步 | 自动，随窗口变化刷新 | 需手动 `AppStorage.setOrCreate` |
| 取消监听 | 无需处理 | 必须在 `onWindowStageDestroy` 中 `off`，否则泄漏 |
| 样板代码 | 一行声明 | Ability 侧初始化 + 监听 + 销毁，组件侧 `@StorageProp` |
| 类型安全 | key 与类型编译期校验，错配编译报错 | key 为字符串，类型错配运行时才暴露 |
| 初始化时机风险 | 无（首次读值自动初始化） | `getMainWindowSync` 在 `loadContent` 前调用会拿到 0×0 |
| 复杂环境变量 | 原生支持（断点、避让区等结构化对象） | 需自行计算封装 |
| 响应式粒度 | 属性级（`@Trace` 追踪） | 依赖 AppStorage key 整体更新 |

---

## 选型决策

```
需求是否涉及窗口断点 / 窗口尺寸 / 避让区域的响应式消费？
  ├─ 是 → 项目 compileSdkVersion ≥ API 22（且所需参数版本满足）？
  │        ├─ 是 → 首选 @Env 声明式方案
  │        │        - 断点 → @Env(SystemProperties.BREAK_POINT)
  │        │        - 窗口尺寸(vp) → @Env(SystemProperties.WINDOW_SIZE)
  │        │        - 窗口尺寸(px) → @Env(SystemProperties.WINDOW_SIZE_PX)
  │        │        - 避让区域(vp) → @Env(SystemProperties.WINDOW_AVOID_AREA)
  │        │        - 避让区域(px) → @Env(SystemProperties.WINDOW_AVOID_AREA_PX)
  │        └─ 否 → 回退手动方案（windowSizeChange + AppStorage + @StorageProp）
  └─ 否 → 不涉及 @Env 选型
```

**强制回退条件**（命中任一必须使用手动方案）：

- 项目 `compileSdkVersion` / 目标设备系统版本低于 API 22（或低于 API 23，当需要 `WINDOW_SIZE` / `WINDOW_SIZE_PX` / `WINDOW_AVOID_AREA` / `WINDOW_AVOID_AREA_PX` 时）
- 需要在 Ability / 非组件代码中消费窗口尺寸（`@Env` 仅支持组件内）
- 需要消费 `@Env` 未收录的环境变量（如 API 26 的 `ReadonlyEnvKey` / `WritableEnvKey`，未收录前禁止使用）
- 需要对回调做自定义防抖、节流或聚合处理（`@Env` 由框架驱动，不支持自定义回调策略）

完整断点驱动布局示例见 EnvBreakpointExample.ets。
