# Android → ArkUI · 布局 · ArkTS 差异

候选映射。逐项验证当前 SDK 的语言绑定、可用版本、参数、事件和副作用。

结合[共用语义](../layout.md)查阅。相同概念在不同语言中的构造与回调写法可能不同。

## 布局容器映射

| 安卓部分UI | 对应鸿蒙部分UI | 其他说明 |
|---|---|---|
| `LinearLayout` (vertical) | `Column` 组件 | 纵向线性布局，支持 `.justifyContent()`、`.alignItems()` |
| `LinearLayout` (horizontal) | `Row` 组件 | 横向线性布局 |
| `FrameLayout` | `Stack` 组件 | 层叠布局，支持 `.alignContent()` |
| `ConstraintLayout` | `RelativeContainer` / 自定义布局 | 约束布局，复杂场景可用自定义 `onMeasureSize`/`onPlaceChildren` |
| `FlexboxLayout` | `Flex` 组件 | 弹性布局，支持 `FlexDirection`/`FlexWrap`/`FlexAlign` 标准 Flexbox |
| `GridLayout` | `Grid` 组件 | 网格布局，通过 `.columnsTemplate('1fr 1fr 1fr')` 定义列 |

## 布局属性映射

| 安卓部分UI | 对应鸿蒙部分UI | 其他说明 |
|---|---|---|
| `padding` / `margin` | `.padding()` / `.margin()` | 支持统一或分别指定 `{ top, right, bottom, left }` |
| `android:id` | `.id('xxx')` / 组件引用变量 | 组件标识 |
| `android:elevation` | `.shadow({ radius, color, offsetX, offsetY })` | 阴影 |
| `android:rotation` | `.rotate({ angle: xxx })` | 旋转 |
| `android:scaleX/Y` | `.scale({ x: xxx, y: xxx })` | 缩放 |
| `android:translationX/Y` | `.translate({ x: xxx, y: xxx })` | 平移 |
| `GradientDrawable.setStroke()` | `.border({ width, color, radius })` | 边框 |
| `android:layout_width` / `android:layout_height` | `.width()` / `.height()` | 宽高设置，支持具体数值、百分比、`'match_parent'`/`'wrap_content'` |

## 页面结构映射

| 安卓部分UI | 对应鸿蒙部分UI | 其他说明 |
|---|---|---|
| `Activity` | `PageAbility` | 主UI容器 |
| `Fragment` | `NavDestination` / `@Component` | 通过 Navigation + NavDestination 实现子页面路由 |
| `Bundle` | `router.push({ params: {} })` | 页面间传递数据 |

## 列表与可滚动组件映射

| 安卓部分UI | 对应鸿蒙部分UI | 其他说明 |
|---|---|---|
| `RecyclerView.ViewHolder` | `@Builder` / `@Component` | 声明式 UI 无需 ViewHolder 模式 |
