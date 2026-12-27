# Android → ArkUI · 交互 · 共用语义

候选映射。逐项验证当前 SDK 的语言绑定、可用版本、参数、事件和副作用。

## 1.1 基础触摸事件

| Android 事件 | HarmonyOS 事件 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `dispatchTouchEvent(MotionEvent)` | 事件分发机制 | 架构差异 | Android: 手动分发<br/>HarmonyOS: 自动分发 + 手势系统 |

## 1.2 MotionEvent 动作映射

| Android Action | HarmonyOS 触摸类型 | 映射说明 |
|---|---|---|
| `ACTION_DOWN` | `TouchType.Down` | 手指按下 |
| `ACTION_UP` | `TouchType.Up` | 手指抬起 |
| `ACTION_MOVE` | `TouchType.Move` | 手指移动 |
| `ACTION_CANCEL` | `TouchType.Cancel` | 事件取消 |
| `ACTION_POINTER_DOWN` | 多点触摸开始 | 新手指按下 |
| `ACTION_POINTER_UP` | 多点触摸结束 | 手指抬起 |
| `ACTION_OUTSIDE` | 触摸区域外 | 触摸在组件外 |

## 1.5 触摸测试控制（API 20/21 新增）

| Android 功能 | HarmonyOS 功能 | 映射说明 | 代码示例 |
|---|---|---|---|
| `requestDisallowInterceptTouchEvent()` | `hitTestBehavior` | 阻止拦截（静态配置） | `Component().hitTestBehavior(HitTestMode.None)` |

## 1.6 事件冒泡与阻止（API 20/21 增强）

| Android 机制 | HarmonyOS 机制 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| 无直接 API | 事件冒泡机制 | 默认冒泡到父组件 | 遵循右子树优先的后序遍历 |

## 3.1 点击手势

| Android 手势 | HarmonyOS 手势 | 映射说明 | 参数映射 |
|---|---|---|---|
| `GestureDetector.OnShowPressListener` | `TapGesture` + 延时 | 长按触发 | 需自定义延时 |

## 3.3 拖动手势

| Android 手势 | HarmonyOS 手势 | 映射说明 | 参数映射 |
|---|---|---|---|
| `GestureDetector.OnScrollListener` | `PanGesture` | 滑动/拖动 | direction: PanDirection |

## 3.4 缩放手势

| Android 手势 | HarmonyOS 手势 | 映射说明 | 参数映射 |
|---|---|---|---|
| `ScaleGestureDetector.OnScaleGestureListener` | `PinchGesture` | 双指缩放 | 需配合手势系统 |

## 3.6 手势组合与冲突处理

| Android 机制 | HarmonyOS 机制 | 映射说明 |
|---|---|---|
| GestureDetector 组合 | `GestureGroup` | 手势组合识别 |

## 4.2 拖拽功能

| Android 功能 | HarmonyOS 功能 | 映射说明 | 代码示例 |
|---|---|---|---|
| `startDragAndDrop()` | 无直接对应 | 系统拖拽 | 需自定义实现 |

## 5.3 焦点遍历

| Android 功能 | HarmonyOS 功能 | 映射说明 |
|---|---|---|
| `FOCUS_DOWN` / `FOCUS_UP` / `FOCUS_LEFT` / `FOCUS_RIGHT` | 键盘方向键 | 方向键移动焦点 |
| `nextFocusDown` 等 XML 属性 | `focusable` 属性 | 焦点可获取性 |
| `FocusFinder.findNextFocus()` | 系统自动处理 | 下一个焦点查找 |

## 5.4 焦点触发方式

| Android 特性 | HarmonyOS 特性 | 映射说明 |
|---|---|---|
| Tab 键切换焦点 | Tab 键切换焦点 | 默认行为一致 |
| 方向键移动焦点 | 方向键移动焦点 | 默认行为一致 |

## 6.1 键盘输入事件

| Android 事件 | HarmonyOS 事件 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `dispatchKeyEvent(KeyEvent event)` | `onKeyEvent()` | 按键分发 | 功能类似 |

## 6.2 键盘操作映射

| Android 键值 | HarmonyOS 键值 | 映射说明 |
|---|---|---|
| `KeyEvent.KEYCODE_ENTER` | `KeyCode.ENTER` | 回车键 |
| `KeyEvent.KEYCODE_BACK` | `KeyCode.ESCAPE` | 返回键 |
| `KeyEvent.KEYCODE_DEL` | `KeyCode.DELETE` | 删除键 |
| `KeyEvent.KEYCODE_TAB` | `KeyCode.TAB` | Tab 键 |
| `KeyEvent.KEYCODE_DPAD_UP/DOWN/LEFT/RIGHT` | 方向键 | 方向键 |

## 6.3 输入法相关

| Android 功能 | HarmonyOS 功能 | 映射说明 |
|---|---|---|
| `InputMethodManager` | `InputMethod` | 输入法管理 |
| `showSoftInput()` / `hideSoftInput()` | `focusControl.requestFocus()` | 显示/隐藏键盘 |
| `IME_ACTION` 配置 | `enterKeyType` 属性 | 输入法操作类型 |

## 7.1 事件分发机制（API 20/21）

| Android 机制 | HarmonyOS 机制 | 映射说明 | 架构差异 |
|---|---|---|---|
| `dispatchTouchEvent()` | 自动分发系统 | Android 手动分发 | HarmonyOS 自动处理 |

## 7.2 事件冒泡与阻止（API 20/21）

| Android 机制 | HarmonyOS 机制 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `return true` / `return false` | 事件消费 | 事件消费控制 | Android: `return true` 消费事件<br/>HarmonyOS: 绑定事件即消费 |

## 7.4 事件响应链（API 20/21 核心特性）

| 概念 | Android | HarmonyOS | 说明 |
|---|---|---|---|
| 响应链收集 | 递归遍历 | 右子树优先后序遍历 | 更高效的事件分发 |
| 事件分发 | dispatchTouchEvent | 自动分发系统 | 减少开发复杂度 |

## 7.3 触摸冲突处理

| Android 问题 | HarmonyOS 解决方案 | 映射说明 | 参考文档 |
|---|---|---|---|
| 父子组件触摸事件冲突 | `onTouch` + `onClick` 冲突解决 | 多层级事件处理 | [多层级手势事件官方文档](https://developer.huawei.com/consumer/cn/doc/HarmonyOS-Guides/arkts-gesture-events-multi-level-gesture) |

## 8.1 组件生命周期

| Android 生命周期 | HarmonyOS 生命周期 | 映射说明 | 调用时机 |
|---|---|---|---|
| `View.onVisibilityChanged()` | `visibility` 属性变化 | 可见性变化 | 组件显示/隐藏时 |

## 8.2 页面生命周期

| Android 生命周期 | HarmonyOS 生命周期 | 映射说明 | 调用时机 |
|---|---|---|---|
| `Activity.onCreate()` | `UIAbility.onCreate()` | 创建 | 页面创建时 |
| `Activity.onStart()` | `UIAbility.onForeground()` | 前台 | 页面进入前台时 |
| `Activity.onResume()` | `UIAbility.onForeground()` 内部处理 | 可交互 | 页面可交互时 |
| `Activity.onPause()` | `UIAbility.onBackground()` | 后台 | 页面进入后台时 |
| `Activity.onStop()` | `UIAbility.onBackground()` | 停止 | 页面停止时 |
| `Activity.onDestroy()` | `UIAbility.onDestroy()` | 销毁 | 页面销毁时 |

## 9.5 动画控制

| Android 功能 | HarmonyOS 功能 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `animator.cancel()` | `AnimatorResult.cancel()` | 取消动画 | Android: `animator.cancel()`<br/>HarmonyOS: `animatorResult.cancel()` |
| `animator.pause()` | 无直接对应 | 暂停动画 | HarmonyOS 需自定义实现 |
| `animator.resume()` | 无直接对应 | 恢复动画 | HarmonyOS 需自定义实现 |

## 11.1 无障碍属性

| Android 属性 | HarmonyOS 属性 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `setContentDescription(CharSequence)` | `accessibilityText` | 无障碍文本 | Android: `view.setContentDescription("描述文本")`<br/>HarmonyOS: `Component().accessibilityText("描述文本")` |
| `setAccessibilityDelegate()` | 无直接对应 | 无障碍代理 | 需自定义实现 |
| `announceForAccessibility(CharSequence)` | 无直接对应 | 公告通知 | 需使用系统 API |

## 十二、未找到直接对应方案的 UI 交互功能（API 20/21 更新）

| Android 功能 | HarmonyOS 替代方案 | 难度等级 | 说明 |
|---|---|---|---|
| **拖放系统** |  |  |  |
| `ClipData` 系统拖放 | 自定义拖拽 | 困难 | HarmonyOS 没有 ClipData 系统，需自定义数据传递 |
| **高级焦点功能** |  |  |  |
| `setOnFocusChangeListener` 的精确时机 | `onFocus` / `onBlur` | 简单 | 时机略有差异，需调整逻辑 |
| **触摸事件细节** |  |  |  |
| **手势冲突高级处理** |  |  |  |
| **动画高级功能** |  |  |  |
| `Animator.pause()` / `resume()` | 自定义状态管理 | 中等 | 需要手动控制动画状态 |
| `AnimatorListener.onAnimationRepeat()` | 自定义重复逻辑 | 中等 | HarmonyOS 无重复回调，需手动实现 |
| `LayoutTransition` | 自定义布局动画 | 困难 | 需要监听组件添加/删除 |
| `ViewPropertyAnimator` 组合 | 链式 `animateTo` | 简单 | 语法不同，功能类似 |
| **键盘事件细节** |  |  |  |
| `KeyEvent` 完整事件体系 | `KeyEvent` 简化版 | 中等 | HarmonyOS 键盘事件较为简化 |
| `dispatchKeyShortcutEvent()` | 无直接对应 | 中等 | 快捷键处理需自定义 |
| `onKeyLongPress()` | 自定义延时判断 | 简单 | 需要计时逻辑 |
| **多窗口交互** |  |  |  |
| `onMultiWindowModeChanged()` | 无直接对应 | 不可行 | HarmonyOS 无多窗口模式 |
| `onPictureInPictureModeChanged()` | 无直接对应 | 不可行 | HarmonyOS 无画中画模式 |
