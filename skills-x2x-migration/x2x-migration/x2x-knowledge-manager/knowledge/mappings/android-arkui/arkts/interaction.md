# Android → ArkUI · 交互 · ArkTS 差异

候选映射。逐项验证当前 SDK 的语言绑定、可用版本、参数、事件和副作用。

结合[共用语义](../interaction.md)查阅。相同概念在不同语言中的构造与回调写法可能不同。

## 1.1 基础触摸事件

| Android 事件 | HarmonyOS 事件 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `onTouchEvent(MotionEvent)` | `onTouch(event: TouchEvent)` | 直接映射 | Android: `view.onTouchEvent(event)`<br/>HarmonyOS: `Component().onTouch((event) => {})` |
| `onInterceptTouchEvent(MotionEvent)` | `onTouchIntercept(event: TouchEvent)` | 直接映射 | Android: `viewGroup.onInterceptTouchEvent(event)`<br/>HarmonyOS: `Container().onTouchIntercept((event) => {})` |

## 1.3 触摸事件属性映射（API 20/21）

| Android 属性 | HarmonyOS 属性 | 映射说明 |
|---|---|---|
| `event.getX()` / `event.getY()` | `event.touches[0].x` / `event.touches[0].y` | 获取坐标 |
| `event.getRawX()` / `event.getRawY()` | `event.touches[0].screenX` / `event.touches[0].screenY` | 获取屏幕坐标 |
| `event.getPointerCount()` | `event.touches.length` | 触摸点数量 |
| `event.getPointerId(index)` | `event.touches[index].id` | 触摸点 ID |
| `event.getPressure()` | `event.touches[0].pressure` | 压力值 |
| `event.getSize()` | `event.touches[0].toolType` | 触摸工具类型 |
| `event.getEventTime()` | `event.timestamp` | 事件时间戳 |
| `event.getSource()` | 无直接对应 | 输入源判断需自定义 |

## 1.4 响应热区设置（API 20/21 新增）

| Android 功能 | HarmonyOS 功能 | 映射说明 | 代码示例 |
|---|---|---|---|
| `setTouchDelegate()` | `responseRegion` | 扩展响应热区 | `Component().responseRegion({ x: '10%', y: '10%', width: '80%', height: '80%' })` |
| 无直接对应 | `responseRegion` | 热区可配置多个区域 | 支持设置一个或多个热区范围 |
| 无直接对应 | `responseRegion` | 百分比偏移 | x/y 可设置正负值百分比 |

## 1.5 触摸测试控制（API 20/21 新增）

| Android 功能 | HarmonyOS 功能 | 映射说明 | 代码示例 |
|---|---|---|---|
| `onInterceptTouchEvent()` | `onTouchIntercept()` | 事件拦截（动态回调） | `Container().onTouchIntercept((event) => { /* 返回 HitTestMode */ })` |
| 无直接对应 | `HitTestMode.Default` | 默认：自身命中会阻塞兄弟组件 | API 7+ |
| 无直接对应 | `HitTestMode.None` | 自身不接收事件，不阻塞 | API 7+ |
| 无直接对应 | `HitTestMode.Block` | 阻塞子组件的触摸测试 | API 7+ |
| 无直接对应 | `HitTestMode.Transparent` | 自身触摸测试，不阻塞 | API 7+ |
| 无直接对应 | `HitTestMode.BLOCK_HIERARCHY`（API 20 新增）| 自身和子节点响应，阻止祖先 | API 20+ |
| 无直接对应 | `HitTestMode.BLOCK_DESCENDANTS`（API 20 新增）| 自身不响应，后代也不响应 | API 20+ |

## 1.6 事件冒泡与阻止（API 20/21 增强）

| Android 机制 | HarmonyOS 机制 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| 无直接 API | `stopPropagation()` | 停止事件冒泡 | HarmonyOS: `event.stopPropagation()`（API 21+） |
| 手势和事件独立 | 手势事件冒泡不影响基础事件 | stopPropagation 只停止 Touch 事件，不影响手势 | 需要注意 |

## 2.1 基础点击事件

| Android 事件 | HarmonyOS 事件 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `OnClickListener.onClick(View)` | `onClick(() => {})` | 直接映射 | Android: `button.setOnClickListener { }`<br/>HarmonyOS: `Button().onClick(() => {})` |
| `OnLongClickListener.onLongClick(View)` | `onLongPress()` 手势 | 手势识别 | Android: `button.setOnLongClickListener { }`<br/>HarmonyOS: `Button().gesture(LongPressGesture().onAction(() => {}))` |
| `OnDoubleClickListener` | `TapGesture({count: 2})` | 手势识别 | Android: 自定义实现<br/>HarmonyOS: `Component().gesture(TapGesture({count: 2}).onAction(() => {}))` |
| `OnContextClickListener` | `BindContextMenu` | 上下文菜单 | Android: `view.setOnContextClickListener { }`<br/>HarmonyOS: `Component().bindContextMenu(this.menuBuilder)` |

## 3.1 点击手势

| Android 手势 | HarmonyOS 手势 | 映射说明 | 参数映射 |
|---|---|---|---|
| `GestureDetector.OnSingleTapUpListener` | `TapGesture({count: 1})` | 单击 | count: 1 |
| `GestureDetector.OnDoubleTapListener` | `TapGesture({count: 2})` | 双击 | count: 2 |
| 手指按下 | `TapGesture` onAction | 动作回调 | `onAction(() => {})` |

## 3.2 长按手势

| Android 手势 | HarmonyOS 手势 | 映射说明 | 代码示例 |
|---|---|---|---|
| `GestureDetector.OnLongPressListener` | `LongPressGesture` | 长按 | `Component().gesture(LongPressGesture().onAction(() => {}))` |
| `onLongPress(MotionEvent)` | `LongPressGesture` onAction | 长按动作 | `onAction(() => { /* 长按触发 */ })` |

## 3.3 拖动手势

| Android 手势 | HarmonyOS 手势 | 映射说明 | 参数映射 |
|---|---|---|---|
| `onScroll(MotionEvent e1, MotionEvent e2, float distanceX, float distanceY)` | `PanGesture` onAction | 滑动动作 | `onAction((event: GestureEvent) => { /* 处理滑动 */ })` |
| `onFling(MotionEvent e1, MotionEvent e2, float velocityX, float velocityY)` | `SwipeGesture` | 快速滑动 | 需要速度阈值判断 |

## 3.4 缩放手势

| Android 手势 | HarmonyOS 手势 | 映射说明 | 参数映射 |
|---|---|---|---|
| `onScale(ScaleGestureDetector detector)` | `PinchGesture` onAction | 缩放动作 | `onAction((event: GestureEvent) => { /* 处理缩放 */ })` |
| `onScaleBegin(ScaleGestureDetector detector)` | `PinchGesture` onActionStart | 缩放开始 | `onActionStart(() => {})` |
| `onScaleEnd(ScaleGestureDetector detector)` | `PinchGesture` onActionEnd | 缩放结束 | `onActionEnd(() => {})` |

## 3.5 旋转手势

| Android 手势 | HarmonyOS 手势 | 映射说明 | 代码示例 |
|---|---|---|---|
| 无直接对应（需自定义） | `RotationGesture` | 双指旋转 | `Component().gesture(RotationGesture().onAction(() => {}))` |

## 3.6 手势组合与冲突处理

| Android 机制 | HarmonyOS 机制 | 映射说明 |
|---|---|---|
| 手势冲突处理 | `GestureMask` | 手势响应模式控制 |
| 事件拦截 onInterceptTouchEvent | `onTouchIntercept` | 触摸事件拦截 |

## 4.1 滑动手势

| Android 事件 | HarmonyOS 手势 | 映射说明 | 代码示例 |
|---|---|---|---|
| `OnPageChangeListener` | `SwiperController` + onChange | 页面滑动 | `Swiper().onChange((index) => {})` |
| `OnScrollChangeListener` | `Scroll` onScroll | 滚动监听 | `Scroll().onScroll((xOffset, yOffset) => {})` |
| `RecyclerView.OnScrollListener` | `List` onScroll | 列表滚动 | `List().onScroll((scrollOffset, scrollState) => {})` |

## 4.2 拖拽功能

| Android 功能 | HarmonyOS 功能 | 映射说明 | 代码示例 |
|---|---|---|---|
| View.OnDragListener | `Drag` 装饰器 | 拖拽功能 | `Component().gesture(Drag())` |
| `onDrag(View v, DragEvent event)` | `Drag` onActionStart/onAction/onActionEnd | 拖拽事件 | `onActionStart(() => {})`<br/>`onAction((event) => {})`<br/>`onActionEnd(() => {})` |

## 4.3 滑动删除

| Android 功能 | HarmonyOS 功能 | 映射说明 | 代码示例 |
|---|---|---|---|
| ItemTouchHelper Swipe | `SwipeGesture` + 状态 | 滑动删除 | `ListItem().gesture(SwipeGesture().onAction(() => { /* 删除逻辑 */ }))` |

## 5.1 焦点获取与失去

| Android 事件 | HarmonyOS 事件 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `OnFocusChangeListener.onFocusChange(View v, boolean hasFocus)` | `onFocus()` / `onBlur()` | 分离为两个事件 | Android: `view.onFocusChange { _, hasFocus -> }`<br/>HarmonyOS: `Component().onFocus(() => {}).onBlur(() => {})` |
| `setOnFocusChangeListener()` | `onFocus()` / `onBlur()` | 焦点变化监听 | `Component().onFocus(() => { /* 获得焦点 */ }).onBlur(() => { /* 失去焦点 */ })` |

## 5.2 焦点请求与管理

| Android 功能 | HarmonyOS 功能 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `requestFocus()` | `focusControl.requestFocus()` | 请求焦点 | Android: `editText.requestFocus()`<br/>HarmonyOS: `focusControl.requestFocus(this.input)` |
| `clearFocus()` | `focusControl.requestFocus(null)` | 清除焦点 | Android: `editText.clearFocus()`<br/>HarmonyOS: `focusControl.requestFocus(null)` |
| `isFocused()` | 组件属性 `focused` | 检查焦点状态 | Android: `view.isFocused()`<br/>HarmonyOS: 组件内部状态判断 |
| `findFocus()` | `focusControl.requestFocus()` | 查找焦点组件 | 功能相似，API不同 |

## 5.4 焦点触发方式

| Android 特性 | HarmonyOS 特性 | 映射说明 |
|---|---|---|
| 触摸自动获取焦点 | 默认不自动 | HarmonyOS 需设置 `focusOnTouch` 属性 |

## 6.1 键盘输入事件

| Android 事件 | HarmonyOS 事件 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `OnKeyListener.onKey(View v, int keyCode, KeyEvent event)` | `onKeyEvent(event: KeyEvent)` | 键盘事件 | Android: `view.setOnKeyListener { _, keyCode, _ -> }`<br/>HarmonyOS: `Component().onKeyEvent((event) => { /* 处理按键 */ })` |

## 7.1 事件分发机制（API 20/21）

| Android 机制 | HarmonyOS 机制 | 映射说明 | 架构差异 |
|---|---|---|---|
| `onInterceptTouchEvent()` | `onTouchIntercept()` | 事件拦截 | 功能类似，API不同 |
| 事件响应链机制 | 事件响应链机制 | 事件传播 | HarmonyOS 基于触摸测试构建响应链（API 20/21） |

## 7.2 事件冒泡与阻止（API 20/21）

| Android 机制 | HarmonyOS 机制 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `requestDisallowInterceptTouchEvent(true)` | `onTouchIntercept` 返回 false | 阻止拦截 | Android: `parent.requestDisallowInterceptTouchEvent(true)`<br/>HarmonyOS: `Container().onTouchIntercept(() => false)` |
| `stopPropagation()` | `event.stopPropagation()` | 停止事件冒泡 | HarmonyOS: `event.stopPropagation()`（API 21+） |

## 7.3 手势拦截增强（API 20 新增）

| Android 功能 | HarmonyOS 功能 | 映射说明 | 代码示例 |
|---|---|---|---|
| 无直接对应 | `onGestureRecognizerJudgeBegin()` | 手势判断拦截 | `Component().onGestureRecognizerJudgeBegin(() => { /* 拦截手势判断 */ })` |
| 无直接对应 | `parallelGesture()` | 并行手势绑定 | 支持系统手势和自定义手势并行处理 |
| 无直接对应 | `手势拦截` | 动态控制手势触发 | 从 API 20 开始支持手势拦截能力 |

## 7.4 事件响应链（API 20/21 核心特性）

| 概念 | Android | HarmonyOS | 说明 |
|---|---|---|---|
| 触摸测试 | 手动实现 | 自动基于坐标测试 | API 20/21 自动进行 |

## 7.3 触摸冲突处理

| Android 问题 | HarmonyOS 解决方案 | 映射说明 | 参考文档 |
|---|---|---|---|
| Button onClick 父组件 onTouch 冲突 | `stopPropagation()` 或配置 | 事件优先级处理 | [onTouch与onClick事件冲突 FAQ](https://developer.huawei.com/consumer/cn/doc/harmonyos-faqs/faqs-arkui-174) |

## 8.1 组件生命周期

| Android 生命周期 | HarmonyOS 生命周期 | 映射说明 | 调用时机 |
|---|---|---|---|
| `View.onAttachedToWindow()` | `aboutToAppear()` | 组件即将出现 | 组件挂载到 DOM 时 |
| `View.onDetachedFromWindow()` | `aboutToDisappear()` | 组件即将消失 | 组件从 DOM 卸载时 |

## 8.3 页面显示与隐藏

| Android 事件 | HarmonyOS 事件 | 映射说明 | 代码示例 |
|---|---|---|---|
| `onWindowFocusChanged(boolean hasFocus)` | `onPageShow()` / `onPageHide()` | 窗口焦点变化 | `@Entry struct Page { onPageShow() { /* 页面显示 */ } onPageHide() { /* 页面隐藏 */ } }` |
| `onConfigurationChanged(Configuration newConfig)` | `onConfigurationUpdated(newConfig)` | 配置变化 | 配置（如屏幕方向）变化时调用 |

## 9.1 属性动画

| Android 动画 | HarmonyOS 动画 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `ObjectAnimator.ofFloat(view, "translationX", 0, 100)` | `animateTo({ duration: 1000 }, () => { this.x = 100 })` | 属性动画 | Android: `ObjectAnimator.ofFloat(view, "translationX", 0, 100).start()`<br/>HarmonyOS: `animateTo({ duration: 1000 }, () => { this.x = 100 })` |
| `ValueAnimator.ofFloat(0, 100)` | `animateTo()` | 值动画 | Android: `ValueAnimator.ofFloat(0, 100)`<br/>HarmonyOS: `animateTo({ duration: 1000 }, () => { this.value = 100 })` |
| `AnimatorSet` | 组合 `animateTo` 调用 | 动画集合 | Android: `AnimatorSet.playTogether(animator1, animator2)`<br/>HarmonyOS: `animateTo({ duration: 1000 }, () => { this.x = 100; this.y = 200; })` |

## 9.2 补间动画

| Android 动画 | HarmonyOS 动画 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `TranslateAnimation` | `animateTo` + `translate` | 平移动画 | Android: `TranslateAnimation(0, 100, 0, 0)`<br/>HarmonyOS: `Component().translate({ x: this.x }).animation({ duration: 1000 })` |
| `ScaleAnimation` | `animateTo` + `scale` | 缩放动画 | Android: `ScaleAnimation(1, 1.5f, 1, 1.5f)`<br/>HarmonyOS: `Component().scale({ x: this.scale }).animation({ duration: 1000 })` |
| `RotateAnimation` | `animateTo` + `rotate` | 旋转动画 | Android: `RotateAnimation(0, 360)`<br/>HarmonyOS: `Component().rotate({ angle: this.angle }).animation({ duration: 1000 })` |
| `AlphaAnimation` | `animateTo` + `opacity` | 透明度动画 | Android: `AlphaAnimation(1, 0)`<br/>HarmonyOS: `Component().opacity(this.opacity).animation({ duration: 1000 })` |

## 9.3 转场动画

| Android 转场 | HarmonyOS 转场 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `ActivityOptions.makeCustomAnimation()` | `pageTransition()` | 页面转场 | Android: `startActivity(intent, options.toBundle())`<br/>HarmonyOS: `@Entry @Component struct Page { pageTransition() { PageTransitionEnter({ type: RouteType.None, duration: 1000 }).slide({ type: SlideEffect.Right }) } }` |
| `SharedElementCallback` | `sharedTransition()` | 共享元素转场 | Android: `ActivityOptions.makeSceneTransitionAnimation()`<br/>HarmonyOS: `Component().sharedTransition('id', { duration: 1000 })` |
| `Transition` | `transition` | 组件转场 | Android: `TransitionSet`<br/>HarmonyOS: `if (this.show) { Component().transition({ type: TransitionType.All, opacity: 0 }) }` |

## 9.4 动画监听器

| Android 监听器 | HarmonyOS 监听器 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `Animator.AnimatorListener` | `AnimatorResult` 回调 | 动画生命周期 | Android: `animator.addListener(object: Animator.AnimatorListener { override fun onAnimationStart(animation: Animator) {} override fun onAnimationEnd(animation: Animator) {} })`<br/>HarmonyOS: `animateTo({ duration: 1000, onFinish: () => { /* 动画结束 */ } }, () => { /* 动画内容 */ })` |
| `ValueAnimator.AnimatorUpdateListener` | `AnimatorResult` 回调 | 动画更新 | Android: `valueAnimator.addUpdateListener { animation -> val value = animation.animatedValue as Float }`<br/>HarmonyOS: 状态自动更新，无需回调 |

## 9.5 动画控制

| Android 功能 | HarmonyOS 功能 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `animator.start()` | `animateTo()` 自动执行 | 启动动画 | Android: `animator.start()`<br/>HarmonyOS: `animateTo({}, () => { /* 状态变化即启动 */ })` |

## 10.1 拖拽系统

| Android 功能 | HarmonyOS 功能 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `View.startDragAndDrop()` | `Drag` 装饰器 | 拖拽启动 | Android: `view.startDragAndDrop(clipData, myShadow, null, 0)`<br/>HarmonyOS: `Component().gesture(Drag())` |
| `OnDragListener` | `Drag` 回调 | 拖拽监听 | Android: `view.setOnDragListener { _, event -> when (event.action) { DragEvent.ACTION_DROP -> } }`<br/>HarmonyOS: `Component().gesture(Drag().onActionStart(() => {}).onAction((event) => {}).onActionEnd(() => {}))` |
| `DragEvent.ACTION_DRAG_STARTED` | `Drag` onActionStart | 拖拽开始 | `onActionStart(() => { /* 拖拽开始 */ })` |
| `DragEvent.ACTION_DRAG_LOCATION` | `Drag` onAction | 拖拽进行中 | `onAction((event: GestureEvent) => { /* 拖拽位置 */ })` |
| `DragEvent.ACTION_DROP` | `Drop` 装饰器 | 放置 | `Component().gesture(Drop().onDrop((event) => { /* 处理放置 */ }))` |

## 10.2 放置目标

| Android 功能 | HarmonyOS 功能 | 映射说明 | 代码示例 |
|---|---|---|---|
| `DragEvent.ACTION_DROP` | `Drop` onDrop | 放置目标 | `DropContainer().gesture(Drop().onDrop((event) => { /* 处理数据放置 */ }))` |
| `ClipData` 传递 | `Drop` event 参数 | 数据传递 | 通过 gesture event 传递数据 |

## 11.1 无障碍属性

| Android 属性 | HarmonyOS 属性 | 映射说明 | 代码示例对比 |
|---|---|---|---|
| `setImportantForAccessibility(int)` | `accessibilityLevel` | 无障碍重要性 | Android: `view.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_YES)`<br/>HarmonyOS: `Component().accessibilityLevel(AccessibilityLevel.AUTO)` |

## 十二、未找到直接对应方案的 UI 交互功能（API 20/21 更新）

| Android 功能 | HarmonyOS 替代方案 | 难度等级 | 说明 |
|---|---|---|---|
| `DragEvent.ACTION_DRAG_ENTERED/EXITED` | 自定义边界检测 | 中等 | 需手动判断拖拽进入/离开区域 |
| `FocusFinder` 查找算法 | `focusControl` API | 中等 | 系统自动处理，无手动查找需求 |
| `MotionEvent.getToolType()` | `toolType` 属性 | 简单 | 部分支持，工具类型有限 |
| `MotionEvent.getAxisValue()` | 无直接对应 | 中等 | 手柄、滚轮等高级输入暂不支持 |
| `MotionEvent.getSource()` | 无直接对应 | 中等 | 输入源判断需自定义 |
| `onInterceptTouchEvent()` 嵌套拦截 | `onTouchIntercept` 级联 | 简单 | API 20/21 提供了更强大的拦截机制 |
