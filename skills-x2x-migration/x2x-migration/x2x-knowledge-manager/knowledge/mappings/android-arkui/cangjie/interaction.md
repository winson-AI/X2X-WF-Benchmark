# Android → ArkUI · 交互 · 仓颉差异

候选映射。逐项验证当前 SDK 的语言绑定、可用版本、参数、事件和副作用。

结合[共用语义](../interaction.md)查阅。相同概念在不同语言中的构造与回调写法可能不同。

## 1.1 基础触摸事件

| Android 事件 | HarmonyOS 事件 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `onTouchEvent(MotionEvent)` | `onTouch(event: TouchEvent)` | 直接映射 | Android: `view.onTouchEvent(event)`<br/>HarmonyOS: `Component().onTouch({event => ...})` |
| `onInterceptTouchEvent(MotionEvent)` | 无直接对应 | Cangjie 无 onTouchIntercept | Android: `viewGroup.onInterceptTouchEvent(event)`<br/>HarmonyOS: 使用 `onChildTouchTest` + `hitTestBehavior` 替代 |

## 1.3 触摸事件属性映射

| Android 属性 | HarmonyOS 属性 | 映射说明 |
|---|---|---|
| `event.getX()` / `event.getY()` | `event.touches[0].x` / `event.touches[0].y` | 获取坐标（Float64 类型） |
| `event.getRawX()` / `event.getRawY()` | `event.touches[0].screenX` / `event.touches[0].screenY` | 获取屏幕坐标（Float64 类型） |
| `event.getPointerCount()` | `event.touches.size` | 触摸点数量（Int64 类型） |
| `event.getPointerId(index)` | `event.touches[index].id` | 触摸点 ID（Int32 类型） |
| `event.getPressure()` | `event.pressure` | 压力值（BaseEvent 中，Float64 类型） |
| `event.getSize()` | `event.sourceTool` | 触摸工具类型（SourceTool 枚举） |
| `event.getEventTime()` | `event.timestamp` | 事件时间戳（Int64 类型） |
| `event.getSource()` | `event.source` | 输入源判断（SourceType 枚举） |

## 1.4 响应热区设置

| Android 功能 | HarmonyOS 功能 | 映射说明 | 代码示例 |
|---|---|---|---|
| `setTouchDelegate()` | `responseRegion` | 扩展响应热区 | `Component().responseRegion(Rectangle(x: 0.vp, y: 0.vp, width: 80.percent, height: 80.percent))` |
| 无直接对应 | `responseRegionArray` | 热区可配置多个区域 | 支持设置多个 Rectangle 组成的 Array |
| 无直接对应 | `Rectangle` 百分比偏移 | 百分比偏移 | x/y 可设置正负值百分比 |

## 1.5 触摸测试控制

| Android 功能 | HarmonyOS 功能 | 映射说明 | 代码示例 |
|---|---|---|---|
| `onInterceptTouchEvent()` | 无直接对应 | 事件拦截（需用其他方式） | 使用 `onChildTouchTest` 自定义事件分发 |
| 无直接对应 | `HitTestMode.Default` | 默认：自身命中会阻塞兄弟组件 | |
| 无直接对应 | `HitTestMode.None` | 自身不接收事件，不阻塞 | |
| 无直接对应 | `HitTestMode.Block` | 阻塞子组件的触摸测试 | |
| 无直接对应 | `HitTestMode.Transparent` | 自身触摸测试，不阻塞 | |
| 无直接对应 | `HitTestMode.BLOCK_HIERARCHY` | 自身和子节点响应，阻止祖先 | |
| 无直接对应 | `HitTestMode.BLOCK_DESCENDANTS` | 自身不响应，后代也不响应 | |

## 1.6 事件冒泡与阻止

| Android 机制 | HarmonyOS 机制 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| 无直接 API | `event.isStopPropagation = true` | 停止事件冒泡（属性赋值） | HarmonyOS: `event.isStopPropagation = true` |
| 手势和事件独立 | 手势事件冒泡不影响基础事件 | isStopPropagation 只停止 Touch 事件，不影响手势 | 需要注意 |

## 2.1 基础点击事件

| Android 事件 | HarmonyOS 事件 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `OnClickListener.onClick(View)` | `onClick(event: ClickEvent)` | 直接映射 | Android: `button.setOnClickListener { }`<br/>HarmonyOS: `Button().onClick({event => ...})` |
| `OnLongClickListener.onLongClick(View)` | `LongPressGesture` + `onAction` | 手势识别 | Android: `button.setOnLongClickListener { }`<br/>HarmonyOS: `Button().gesture(LongPressGesture().onAction({event => ...}))` |
| `OnDoubleClickListener` | `TapGesture(count: 2)` | 手势识别（命名参数） | Android: 自定义实现<br/>HarmonyOS: `Component().gesture(TapGesture(count: 2).onAction({event => ...}))` |
| `OnContextClickListener` | `bindContextMenu` | 上下文菜单 | Android: `view.setOnContextClickListener { }`<br/>HarmonyOS: `Component().bindContextMenu(builder: { => /* 菜单内容 */ })` |

## 3.1 点击手势

| Android 手势 | HarmonyOS 手势 | 映射说明 | 参数映射 |
|---|---|---|---|
| `GestureDetector.OnSingleTapUpListener` | `TapGesture(count: 1)` | 单击 | count: 1 |
| `GestureDetector.OnDoubleTapListener` | `TapGesture(count: 2)` | 双击 | count: 2（命名参数） |
| 手指按下 | `TapGesture` onAction | 动作回调 | `onAction({event: GestureEvent => ...})` |

## 3.2 长按手势

| Android 手势 | HarmonyOS 手势 | 映射说明 | 代码示例 |
|---|---|---|---|
| `GestureDetector.OnLongPressListener` | `LongPressGesture` | 长按 | `Component().gesture(LongPressGesture().onAction({event => ...}))` |
| `onLongPress(MotionEvent)` | `LongPressGesture` onAction | 长按动作 | `onAction({event: GestureEvent => /* 长按触发 */})` |

## 3.3 拖动手势

| Android 手势 | HarmonyOS 手势 | 映射说明 | 参数映射 |
|---|---|---|---|
| `onScroll(MotionEvent e1, MotionEvent e2, float distanceX, float distanceY)` | `PanGesture` onActionStart/onActionUpdate/onActionEnd | 滑动动作 | `onActionStart({event: GestureEvent => /* 处理滑动 */})` |
| `onFling(MotionEvent e1, MotionEvent e2, float velocityX, float velocityY)` | `SwipeGesture` | 快速滑动 | 需要速度阈值判断，speed 默认 100.0 (vp/s) |

## 3.4 缩放手势

| Android 手势 | HarmonyOS 手势 | 映射说明 | 参数映射 |
|---|---|---|---|
| `onScale(ScaleGestureDetector detector)` | `PinchGesture` onActionUpdate | 缩放动作 | `onActionUpdate({event: GestureEvent => /* 处理缩放 */})` |
| `onScaleBegin(ScaleGestureDetector detector)` | `PinchGesture` onActionStart | 缩放开始 | `onActionStart({event: GestureEvent => ...})` |
| `onScaleEnd(ScaleGestureDetector detector)` | `PinchGesture` onActionEnd | 缩放结束 | `onActionEnd({event: GestureEvent => ...})` |

## 3.5 旋转手势

| Android 手势 | HarmonyOS 手势 | 映射说明 | 代码示例 |
|---|---|---|---|
| 无直接对应（需自定义） | `RotationGesture` | 双指旋转 | `Component().gesture(RotationGesture().onActionStart({event => ...}))` |

## 3.6 手势组合与冲突处理

| Android 机制 | HarmonyOS 机制 | 映射说明 |
|---|---|---|
| 手势冲突处理 | `GestureMask` | 手势响应模式控制（Normal / IgnoreInternal） |
| 事件拦截 onInterceptTouchEvent | `onChildTouchTest` + `hitTestBehavior` | 触摸事件拦截（Cangjie 无 onTouchIntercept） |

## 4.1 滑动手势

| Android 事件 | HarmonyOS 手势 | 映射说明 | 代码示例 |
|---|---|---|---|
| `OnPageChangeListener` | `Swiper` + `onChange` | 页面滑动 | `Swiper().onChange({index => ...})` |
| `OnScrollChangeListener` | `Scroll` onScroll | 滚动监听 | `Scroll().onScroll({event => /* xOffset, yOffset */})` |
| `RecyclerView.OnScrollListener` | `List` onScroll | 列表滚动 | `List().onScroll({offset, state => ...})` |

## 4.2 拖拽功能

| Android 功能 | HarmonyOS 功能 | 映射说明 | 代码示例 |
|---|---|---|---|
| View.OnDragListener | 拖拽事件 | 拖拽功能 | `Component().draggable(true).onDragStart({event => ...})` |
| `onDrag(View v, DragEvent event)` | `onDragStart` / `onDragEnter` / `onDragLeave` / `onDrop` | 拖拽事件 | `onDragStart({event => /* 拖拽开始 */})`<br/>`onDrop({event => /* 接收放置 */})` |

## 4.3 滑动删除

| Android 功能 | HarmonyOS 功能 | 映射说明 | 代码示例 |
|---|---|---|---|
| ItemTouchHelper Swipe | `SwipeGesture` + 状态 | 滑动删除 | `ListItem().gesture(SwipeGesture().onAction({event => /* 删除逻辑 */}))` |

## 5.1 焦点获取与失去

| Android 事件 | HarmonyOS 事件 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `OnFocusChangeListener.onFocusChange(View v, boolean hasFocus)` | `onFocus()` / `onBlur()` | 分离为两个事件 | Android: `view.onFocusChange { _, hasFocus -> }`<br/>HarmonyOS: `Component().onFocus({ => ...}).onBlur({ => ...})` |
| `setOnFocusChangeListener()` | `onFocus()` / `onBlur()` | 焦点变化监听 | `Component().onFocus({ => /* 获得焦点 */ }).onBlur({ => /* 失去焦点 */ })` |

## 5.2 焦点请求与管理

| Android 功能 | HarmonyOS 功能 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `requestFocus()` | `focusControl.requestFocus()` | 请求焦点 | Android: `editText.requestFocus()`<br/>HarmonyOS: 通过 `focusable(true)` + `defaultFocus(true)` 设置默认焦点 |
| `clearFocus()` | 无直接对应的 clear 方法 | 清除焦点 | Android: `editText.clearFocus()`<br/>HarmonyOS: 将焦点移至其他可获焦组件 |
| `isFocused()` | 组件状态判断 | 检查焦点状态 | Android: `view.isFocused()`<br/>HarmonyOS: 通过 `onFocus`/`onBlur` 回调维护内部状态 |
| `findFocus()` | 系统自动管理 | 查找焦点组件 | 功能由系统自动处理 |

## 5.4 焦点触发方式

| Android 特性 | HarmonyOS 特性 | 映射说明 |
|---|---|---|
| 触摸自动获取焦点 | `focusOnTouch` 属性 | HarmonyOS 需设置 `focusOnTouch(true)` |

## 6.1 键盘输入事件

| Android 事件 | HarmonyOS 事件 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `OnKeyListener.onKey(View v, int keyCode, KeyEvent event)` | `onKeyEvent(event: KeyEvent)` | 键盘事件 | Android: `view.setOnKeyListener { _, keyCode, _ -> }`<br/>HarmonyOS: `Component().onKeyEvent({event => /* 处理按键 */ })` |

## 7.1 事件分发机制

| Android 机制 | HarmonyOS 机制 | 映射说明 | 架构差异 |
|---|---|---|---|
| `onInterceptTouchEvent()` | 无直接对应 | 事件拦截 | Cangjie 使用 `onChildTouchTest` 自定义事件分发 + `hitTestBehavior` |
| 事件响应链机制 | 事件响应链机制 | 事件传播 | HarmonyOS 基于触摸测试构建响应链 |

## 7.2 事件冒泡与阻止

| Android 机制 | HarmonyOS 机制 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `requestDisallowInterceptTouchEvent(true)` | `hitTestBehavior(HitTestMode.None)` | 阻止拦截 | Android: `parent.requestDisallowInterceptTouchEvent(true)`<br/>HarmonyOS: `Component().hitTestBehavior(HitTestMode.None)` |
| `stopPropagation()` | `event.isStopPropagation = true` | 停止事件冒泡（属性赋值） | HarmonyOS: `event.isStopPropagation = true` |

## 7.3 手势拦截增强

| Android 功能 | HarmonyOS 功能 | 映射说明 | 代码示例 |
|---|---|---|---|
| 无直接对应 | `onGestureJudgeBegin` | 自定义手势判定 | `Component().onGestureJudgeBegin({info, event => /* 返回 GestureJudgeResult */})` |
| 无直接对应 | `onGestureRecognizerJudgeBegin` | 手势识别器拦截 | `Component().onGestureRecognizerJudgeBegin({event, recognizer, others => /* 返回 GestureJudgeResult */})` |
| 无直接对应 | `parallelGesture` | 并行手势绑定 | 支持系统手势和自定义手势并行处理 |
| 无直接对应 | `shouldBuiltInRecognizerParallelWith` | 系统内置手势并行化 | 从 API 20 开始支持手势拦截增强能力 |

## 7.4 事件响应链

| 概念 | Android | HarmonyOS | 说明 |
|---|---|---|---|
| 触摸测试 | 手动实现 | 自动基于坐标测试 | 自动进行 |
| 自定义事件分发 | 手动 | `onChildTouchTest` | 从 API 19 开始支持 |

## 7.5 触摸冲突处理

| Android 问题 | HarmonyOS 解决方案 | 映射说明 | 参考文档 |
|---|---|---|---|
| Button onClick 父组件 onTouch 冲突 | `event.isStopPropagation = true` 或配置 | 事件优先级处理 | [onTouch与onClick事件冲突 FAQ](https://developer.huawei.com/consumer/cn/doc/harmonyos-faqs/faqs-arkui-174) |

## 8.1 组件生命周期

| Android 生命周期 | HarmonyOS 生命周期 | 映射说明 | 调用时机 |
|---|---|---|---|
| `View.onAttachedToWindow()` | `aboutToAppear()` | 组件即将出现 | 组件挂载到组件树时（build 前） |
| `View.onDetachedFromWindow()` | `aboutToDisappear()` | 组件即将消失 | 组件从组件树卸载时 |

## 8.3 页面显示与隐藏

| Android 事件 | HarmonyOS 事件 | 映射说明 | 代码示例 |
|---|---|---|---|
| `onWindowFocusChanged(boolean hasFocus)` | `onPageShow()` / `onPageHide()` | 窗口焦点变化 | `@Entry @Component class Page { protected override func onPageShow() { /* 页面显示 */ } protected override func onPageHide() { /* 页面隐藏 */ } }` |
| `onConfigurationChanged(Configuration newConfig)` | 配置更新回调 | 配置变化 | 配置（如屏幕方向）变化时调用 |

## 9.1 属性动画

| Android 动画 | HarmonyOS 动画 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `ObjectAnimator.ofFloat(view, "translationX", 0, 100)` | `animateTo(AnimateParam(duration: 1000), { => this.x = 100.vp })` | 属性动画 | Android: `ObjectAnimator.ofFloat(view, "translationX", 0, 100).start()`<br/>HarmonyOS: `animateTo(AnimateParam(duration: 1000), { => this.x = 100.vp })` |
| `ValueAnimator.ofFloat(0, 100)` | `animateTo` | 值动画 | Android: `ValueAnimator.ofFloat(0, 100)`<br/>HarmonyOS: `animateTo(AnimateParam(duration: 1000), { => this.value = 100.0 })` |
| `AnimatorSet` | 组合 `animateTo` 调用 | 动画集合 | Android: `AnimatorSet.playTogether(animator1, animator2)`<br/>HarmonyOS: `animateTo(AnimateParam(duration: 1000), { => this.x = 100.vp; this.y = 200.vp })` |

## 9.2 补间动画

| Android 动画 | HarmonyOS 动画 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `TranslateAnimation` | `animationStart` + `translate` | 平移动画 | Android: `TranslateAnimation(0, 100, 0, 0)`<br/>HarmonyOS: `Component().translate(x: this.x).animationStart(AnimateParam(duration: 1000))` |
| `ScaleAnimation` | `animationStart` + `scale` | 缩放动画 | Android: `ScaleAnimation(1, 1.5f, 1, 1.5f)`<br/>HarmonyOS: `Component().scale(x: this.scale).animationStart(AnimateParam(duration: 1000))` |
| `RotateAnimation` | `animationStart` + `rotate` | 旋转动画 | Android: `RotateAnimation(0, 360)`<br/>HarmonyOS: `Component().rotate(angle: this.angle).animationStart(AnimateParam(duration: 1000))` |
| `AlphaAnimation` | `animationStart` + `opacity` | 透明度动画 | Android: `AlphaAnimation(1, 0)`<br/>HarmonyOS: `Component().opacity(this.opacity).animationStart(AnimateParam(duration: 1000))` |

## 9.3 转场动画

| Android 转场 | HarmonyOS 转场 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `ActivityOptions.makeCustomAnimation()` | `pageTransition` | 页面转场 | Android: `startActivity(intent, options.toBundle())`<br/>HarmonyOS: `pageTransition().slide(value: SlideEffect.Right)` |
| `SharedElementCallback` | `sharedTransition` | 共享元素转场 | Android: `ActivityOptions.makeSceneTransitionAnimation()`<br/>HarmonyOS: `Component().sharedTransition("id", options: SharedTransitionOptions(duration: 1000))` |
| `Transition` | `transition` | 组件转场 | Android: `TransitionSet`<br/>HarmonyOS: `if (this.show) { Component().transition(TransitionEffect.OPACITY) }` |

## 9.4 动画监听器

| Android 监听器 | HarmonyOS 监听器 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `Animator.AnimatorListener` | `AnimateParam` onFinish 回调 | 动画生命周期 | Android: `animator.addListener(object: Animator.AnimatorListener { override fun onAnimationStart(animation: Animator) {} override fun onAnimationEnd(animation: Animator) {} })`<br/>HarmonyOS: `animateTo(AnimateParam(duration: 1000, onFinish: { => /* 动画结束 */ }), { => /* 动画内容 */ })` |
| `ValueAnimator.AnimatorUpdateListener` | 状态自动更新 | 动画更新 | Android: `valueAnimator.addUpdateListener { animation -> val value = animation.animatedValue as Float }`<br/>HarmonyOS: 状态自动更新，无需回调 |

## 9.5 动画控制

| Android 功能 | HarmonyOS 功能 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `animator.start()` | `animateTo` 自动执行 | 启动动画 | Android: `animator.start()`<br/>HarmonyOS: `animateTo(AnimateParam(), { => /* 状态变化即启动 */ })` |

## 10.1 拖拽系统

| Android 功能 | HarmonyOS 功能 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `View.startDragAndDrop()` | `draggable` + `onDragStart` | 拖拽启动 | Android: `view.startDragAndDrop(clipData, myShadow, null, 0)`<br/>HarmonyOS: `Component().draggable(true).onDragStart({event => /* 返回拖拽信息 */})` |
| `OnDragListener` | 拖拽事件回调 | 拖拽监听 | Android: `view.setOnDragListener { _, event -> when (event.action) { DragEvent.ACTION_DROP -> } }`<br/>HarmonyOS: `Component().onDragStart({event => ...}).onDragEnter({event => ...}).onDrop({event => ...})` |
| `DragEvent.ACTION_DRAG_STARTED` | `onDragStart` | 拖拽开始 | `onDragStart({event: DragInfo => /* 拖拽开始，返回 DragItemInfo */})` |
| `DragEvent.ACTION_DRAG_LOCATION` | `onDragMove` | 拖拽进行中 | `onDragMove({event => /* 拖拽位置 */})` |
| `DragEvent.ACTION_DROP` | `onDrop` | 放置 | `Component().onDrop({event => /* 处理放置 */})` |

## 10.2 放置目标

| Android 功能 | HarmonyOS 功能 | 映射说明 | 代码示例 |
|---|---|---|---|
| `DragEvent.ACTION_DROP` | `onDrop` | 放置目标 | `Component().onDrop({event => /* 处理数据放置 */})` |
| `ClipData` 传递 | `DragInfo` 参数传递 | 数据传递 | 通过拖拽事件参数传递数据 |

## 11.1 无障碍属性

| Android 属性 | HarmonyOS 属性 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `setImportantForAccessibility(int)` | `accessibilityGroup` | 无障碍重要性 | Android: `view.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_YES)`<br/>HarmonyOS: `Component().accessibilityGroup(true)` |

## 十二、未找到直接对应方案的 UI 交互功能

| Android 功能 | HarmonyOS 替代方案 | 难度等级 | 说明 |
|---|---|---|---|
| `DragEvent.ACTION_DRAG_ENTERED/EXITED` | `onDragEnter` / `onDragLeave` | 中等 | 需手动判断拖拽进入/离开区域 |
| `FocusFinder` 查找算法 | 系统自动处理 | 中等 | 系统自动处理，无手动查找需求 |
| `MotionEvent.getToolType()` | `sourceTool` 属性 | 简单 | 部分支持，工具类型有限 |
| `MotionEvent.getAxisValue()` | `axisHorizontal` / `axisVertical` | 中等 | 手柄、滚轮等高级输入在 BaseEvent 中支持 |
| `MotionEvent.getSource()` | `source` 属性 | 简单 | 通过 SourceType 枚举支持 |
| `onInterceptTouchEvent()` 嵌套拦截 | `onChildTouchTest` 级联 | 中等 | Cangjie 无 onTouchIntercept，使用 onChildTouchTest 代替 |
