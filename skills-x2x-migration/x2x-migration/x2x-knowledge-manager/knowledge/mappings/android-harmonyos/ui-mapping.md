# Android → ArkUI 属性差异与单位（ArkTS）

## 二、关键属性差异（非显而易见的映射）

### Text(TextView) 差异

| Android 属性 | HarmonyOS | 说明 |
|-------------|-----------|------|
| text | 构造参数 `Text('xxx')` | 非链式属性 |
| hint | .placeholder() | 仅 TextInput 有 |
| textColor | .fontColor() | 名称不同 |
| textColorHint | .placeholderColor() | 仅 TextInput |
| textColorHighlight | .selectionBackgroundColor() | 名称不同 |
| textSize | .fontSize() | sp→fp |
| textStyle(bold) | .fontWeight(FontWeight.Bold) | enum→enum |
| textAllCaps | .textCase(TextCase.Upper) | boolean→enum |
| gravity | .textAlign() | Gravity→TextAlign |
| maxLines | .maxLines() | 直接映射 |
| ellipsize | .textOverflow({ overflow: TextOverflow.Ellipsis }) | TruncateAt→TextOverflow |
| textIsSelectable | .copyOption(CopyOptions.InApp) | boolean→enum |
| textAppearance | @Styles | style→@Styles |
| shadow* | .shadow({ color, radius, offsetX, offsetY }) | 4属性合并1对象 |

### TextInput(EditText) 差异

| Android 属性 | HarmonyOS | 说明 |
|-------------|-----------|------|
| inputType | .type(InputType.*) | Password/Number/PhoneNumber/Email |
| imeOptions | .enterKeyType(EnterKeyType.*) | Done/Next/Search/Send |
| singleLine | 使用 TextInput而非TextArea | 组件选择 |

### Button 差异

| Android 属性 | HarmonyOS | 说明 |
|-------------|-----------|------|
| background | .type(ButtonType.*) + .backgroundColor() | Drawable→ButtonType |
| stateListAnimator | 无直接对应 | 用动画API |
| Material cornerRadius | .borderRadius() | 无Button专属属性 |
| strokeColor/Width | .border({ color, width }) | 边框属性 |

### Image(ImageView) 差异

| Android 属性 | HarmonyOS | 说明 |
|-------------|-----------|------|
| src | 构造参数 `Image($r('app.media.xxx'))` | 非链式 |
| scaleType | .objectFit(ImageFit.*) | 见枚举映射 |
| tint | .renderMode(ImageRenderMode.Template) | 着色 |
| contentDescription | .alt() | 图片描述 |

### Checkbox/Radio/Toggle 差异

| Android 属性 | HarmonyOS | 说明 |
|-------------|-----------|------|
| checked | .select() | boolean |
| OnCheckedChangeListener | .onChange((val) => {}) | 监听器→回调 |

### Progress(ProgressBar) 差异

| Android 属性 | HarmonyOS | 说明 |
|-------------|-----------|------|
| max/progress | 构造参数 `Progress({ value, total })` | 非链式 |
| indeterminate | type: ProgressType.Ring | boolean→enum |
| progressTint | .color() | 名称不同 |

### Slider(SeekBar) 差异

| Android 属性 | HarmonyOS | 说明 |
|-------------|-----------|------|
| min/max/value | 构造参数 `Slider({ value, min, max })` | 非链式 |
| progressTint | .selectedColor() | 名称不同 |
| track | .trackColor() | 名称不同 |
| OnSeekBarChangeListener | .onChange((val) => {}) | 监听器→回调 |

### Scroll(ScrollView) 差异

| Android 属性 | HarmonyOS | 说明 |
|-------------|-----------|------|
| scrollbars | .scrollBar(BarState.On/Off/Auto) | enum→enum |
| overScrollMode | .edgeEffect(EdgeEffect.Spring/None) | 见枚举映射 |
| nestedScrollingEnabled | .nestedScroll({ scrollForward, scrollBackward }) | boolean→对象 |
| fillViewport | 无直接对应 | 用constraintSize |
| scrollTo/scrollBy | scroller.scrollTo()/scrollBy() | 需 Scroller 控制器 |
| smoothScrollTo | scroller.scrollTo({ animation: { duration } }) | 有动画参数 |

### RelativeContainer(RelativeLayout/ConstraintLayout) 差异

| Android 属性 | HarmonyOS | 说明 |
|-------------|-----------|------|
| layout_alignParentTop | .alignRules({ anchor: '__container__', align: VerticalAlign.Top }) | reference→alignRules |
| layout_centerInParent | .alignRules({ anchor: '__container__', align: Alignment.Center }) | 同上 |
| layout_above | .alignRules({ anchor: 'siblingId', align: VerticalAlign.Top }) | 同上 |
| layout_constraintTop_toTopOf | .alignRules({ anchor, align }) | 同上 |
| layout_constraintDimensionRatio | 无直接对应 | 需自定义 |
| layout_constraintHorizontal_bias | 无直接对应 | 需自定义 |
| layout_constraintCircle* | 无直接对应 | 需自定义 |
| Guideline/Barrier/Group | 无直接对应 | 需自定义 |

**ConstraintLayout 摘要**：基础对齐→.alignRules() 可覆盖；Guideline/Barrier/Chain/Bias/Circle/MotionLayout→需自定义实现。

### Flex(FlexboxLayout) 差异

| Android 属性 | HarmonyOS | 说明 |
|-------------|-----------|------|
| flexDirection | .direction(FlexDirection.Row/Column/RowReverse/ColumnReverse) | enum→enum |
| justifyContent | .justifyContent(FlexAlign.Start/End/Center/SpaceBetween/SpaceAround/SpaceEvenly) | enum→enum |
| alignItems | .alignItems(ItemAlign.Start/End/Center/Baseline/Stretch) | enum→enum |
| flexWrap | .wrap(FlexWrap.NoWrap/Wrap/WrapReverse) | enum→enum |
| layout_flexGrow | .flexGrow() | 直接映射 |
| layout_flexShrink | .flexShrink() | 直接映射 |
| layout_alignSelf | .alignSelf(ItemAlign.*) | 同alignItems枚举 |

### Select(Spinner) 差异

| Android 属性 | HarmonyOS | 说明 |
|-------------|-----------|------|
| entries | 构造参数 `Select({ options: [] })` | 非链式 |
| prompt | .placeholder() | 名称不同 |
| setOnItemSelectedListener | .onSelect((index, value) => {}) | 监听器→回调 |

## 三、枚举映射速查

| 类别 | Android → HarmonyOS |
|------|---------------------|
| ScaleType | center→ImageFit.None, centerCrop→Cover, centerInside→Contain, fitCenter→Contain, fitXY→Fill, fitStart→Contain, fitEnd→Contain |
| ProgressType | Horizontal→ProgressType.Linear, Circular→ProgressType.Ring |
| Visibility | visible→Visibility.Visible, invisible→Visibility.Hidden, gone→Visibility.None |
| Gravity→FlexAlign | center→FlexAlign.Center, left/start→Start, right/end→End, top→Start(vertical) |
| Gravity→TextAlign | center→TextAlign.Center, left→TextAlign.Start, right→TextAlign.End |
| InputType | text→Normal, textPassword→Password, number→Number, phone→PhoneNumber, email→Email |
| EnterKeyType | actionDone→Done, actionNext→Next, actionSearch→Search, actionSend→Send |
| EdgeEffect | always/ifContentScrolls→Spring, never→None |
| BarState | scrollbars visible→On, none→Off, auto→Auto |
| TouchType | ACTION_DOWN→Down, ACTION_UP→Up, ACTION_MOVE→Move, ACTION_CANCEL→Cancel |
| ButtonType | Normal/Capsule/Circle |
| FontWeight | bold→FontWeight.Bold, normal→FontWeight.Normal |
| NestedScrollMode | SELF_FIRST, PARENT_FIRST, SELF_ONLY, PARALLEL, AUTO |

## 四、通用布局属性速查

| Android | HarmonyOS | 说明 |
|---------|----------|------|
| layout_width | .width() | dp→vp, match_parent→'100%', wrap_content→自适应 |
| layout_height | .height() | 同上 |
| layout_margin* | .margin({ top/bottom/left/right/start/end }) | 统一对象 |
| padding* | .padding({ top/bottom/left/right/start/end }) | 统一对象 |
| layout_weight | .layoutWeight() | float→number |
| layout_gravity | .align() / .alignSelf() | Gravity→Alignment |
| visibility | .visibility() | 见枚举映射 |
| alpha | .opacity() | 0-1 |
| background | .backgroundColor() / .backgroundImage() | 色值/资源 |
| elevation | .shadow({ radius, color, offsetX, offsetY }) | dp→shadow对象 |
| rotation | .rotate({ angle }) | float→对象 |
| scaleX/Y | .scale({ x, y }) | float→对象 |
| translationX/Y | .translate({ x, y }) | float→对象 |
| clipToOutline | .clip(true) | boolean |
| enabled | .enabled() | boolean |
| focusable | .focusable() | boolean |
| contentDescription | .accessibilityText() | string |

## 五、交互与事件映射

### 触摸与点击

| Android | HarmonyOS | 说明 |
|---------|----------|------|
| onTouchEvent | .onTouch((event) => {}) | TouchType.Down/Up/Move/Cancel |
| onClick | .onClick(() => {}) | 直接映射 |
| onLongClick | .gesture(LongPressGesture().onAction(() => {})) | 手势系统 |
| 双击 | .gesture(TapGesture({ count: 2 }).onAction(() => {})) | 手势系统 |
| 上下文菜单 | .bindContextMenu(this.menuBuilder) | 菜单绑定 |

### 手势识别

| Android | HarmonyOS | 说明 |
|---------|----------|------|
| GestureDetector | .gesture(TapGesture/PanGesture/PinchGesture/RotationGesture) | 装饰器模式 |
| ScaleGestureDetector | .gesture(PinchGesture()) | onActionStart/onAction/onActionEnd |
| 手势组合 | GestureGroup(mode: GestureMask.*) | 组合识别 |
| 手势冲突 | .parallelGesture() / GestureMask | 并行/互斥 |

### 滑动与拖拽

| Android | HarmonyOS | 说明 |
|---------|----------|------|
| OnScrollListener | .onScroll((xOffset, yOffset) => {}) | Scroll/List |
| OnScrollStateChanged | .onScrollStart() / .onScrollEnd() | 分离为两个回调 |
| ItemTouchHelper swipe | ListItem.swipeAction() | 列表项滑动 |
| startDragAndDrop | .gesture(Drag()) | 拖拽装饰器 |
| OnDragListener | .gesture(Drag().onActionStart/onAction/onActionEnd) | 拖拽事件 |
| Drop | .gesture(Drop().onDrop()) | 放置目标 |

### 焦点与键盘

| Android | HarmonyOS | 说明 |
|---------|----------|------|
| onFocusChange | .onFocus() / .onBlur() | 分离为两个事件 |
| requestFocus | focusControl.requestFocus(componentId) | 控制器方法 |
| clearFocus | focusControl.requestFocus(null) | 同上 |
| onKey | .onKeyEvent((event) => {}) | KeyCode映射 |
| KEYCODE_BACK | KeyCode.ESCAPE | 返回键 |
| KEYCODE_ENTER | KeyCode.ENTER | 回车键 |
| InputMethodManager | focusControl.requestFocus() | 显示/隐藏键盘 |

### 事件分发（API 20/21）

| Android | HarmonyOS | 说明 |
|---------|----------|------|
| onInterceptTouchEvent | .onTouchIntercept() | 事件拦截 |
| requestDisallowInterceptTouchEvent | .hitTestBehavior(HitTestMode.*) | 静态配置 |
| 无 | HitTestMode.BLOCK_HIERARCHY (API 20) | 自身+子节点响应 |
| 无 | HitTestMode.BLOCK_DESCENDANTS (API 20) | 自身不响应，后代也不 |
| 无 | event.stopPropagation() (API 21) | 停止冒泡 |
| 无 | .responseRegion() (API 20) | 响应热区扩展 |
| 无 | .onGestureRecognizerJudgeBegin() (API 20) | 手势判断拦截 |

### 生命周期

| Android | HarmonyOS | 说明 |
|---------|----------|------|
| onAttachedToWindow | aboutToAppear() | 组件挂载 |
| onDetachedFromWindow | aboutToDisappear() | 组件卸载 |
| Activity.onCreate | UIAbility.onCreate() | 页面创建 |
| Activity.onResume | UIAbility.onForeground() | 前台 |
| Activity.onPause | UIAbility.onBackground() | 后台 |
| Activity.onDestroy | UIAbility.onDestroy() | 页面销毁 |
| onWindowFocusChanged | onPageShow() / onPageHide() | 页面显示/隐藏 |

## 六、动画映射

| Android | HarmonyOS | 说明 |
|---------|----------|------|
| ObjectAnimator | animateTo({ duration }, () => { this.x = 100 }) | 状态驱动 |
| ValueAnimator | animateTo() | 同上 |
| AnimatorSet | 组合 animateTo 调用 | 多属性同时动画 |
| TranslateAnimation | animateTo + translate | 平移 |
| ScaleAnimation | animateTo + scale | 缩放 |
| RotateAnimation | animateTo + rotate | 旋转 |
| AlphaAnimation | animateTo + opacity | 透明度 |
| Activity转场 | pageTransition() | Slide/Fade/等 |
| 共享元素 | .sharedTransition('id', { duration }) | 共享元素转场 |
| animator.pause/resume | 无直接对应 | 需自定义状态管理 |

## 七、无直接对应（Gap 清单）

| Android | 难度 | 说明 |
|---------|------|------|
| Guideline/Barrier/Group | 中 | 手动计算/批量操作 |
| CoordinatorLayout | 高 | 嵌套滚动协调需自定义 |
| CollapsingToolbarLayout | 高 | 滚动高度计算+动画 |
| MotionLayout | 高 | animateTo+transition组合 |
| DrawerLayout(手势) | 中 | Sheet需自定义手势 |
| RangeSlider | 中 | 自定义双Slider |
| Shimmer/骨架屏 | 低 | animateTo+opacity |
| ClipData系统拖放 | 高 | 需自定义数据传递 |
| LayoutTransition | 高 | 监听组件增删动画 |
| AppWidget | 不可行 | 架构不支持 |
| 画中画 | 不可行 | 架构不支持 |

## 八、单位换算

| Android | HarmonyOS | 关系 |
|---------|-----------|------|
| dp | vp | 1dp≈1vp |
| sp | fp | 1sp≈1fp |
| px | px | 1px=1px |
