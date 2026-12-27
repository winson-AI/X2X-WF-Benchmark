# Android → ArkUI · 组件 · 共用语义

候选映射。逐项验证当前 SDK 的语言绑定、可用版本、参数、事件和副作用。

## 1.1 文本类组件

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| TextView | `android.widget.TextView` | `Text` | 直接映射 | 文本显示，支持富文本、样式设置 |
| EditText | `android.widget.EditText` | `TextInput` / `TextArea` | 单行用 TextInput，多行用 TextArea | 文本输入框 |
| AutoCompleteTextView | `android.widget.AutoCompleteTextView` | `Search` / `Select` | 组合实现 | 自动完成文本输入 |
| MultiAutoCompleteTextView | `android.widget.MultiAutoCompleteTextView` | 自定义组合 | Select + 标签显示 | 多段自动完成文本输入 |
| CheckedTextView | `android.widget.CheckedTextView` | `Row` + `Checkbox` + `Text` | 组合实现 | 带选中状态的文本视图 |
| TextSwitcher | `android.widget.TextSwitcher` | `Swiper` | 配合文本内容 | 文本切换动画容器 |
| ExtractEditText | `android.widget.ExtractEditText` | `TextArea` | 临时编辑场景 | 输入法提取编辑框 |
| Chronometer | `android.widget.Chronometer` | `Text` + 定时器 | 自定义实现 | 计时器显示 |

## 1.1.1 TextView → Text 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:text` | 构造函数参数 | String | Android: `android:text="Hello"`<br/>HarmonyOS: `Text('Hello')` |
| `android:textColorLink` | 无直接对应 | 需自定义实现 | 使用 SpanString 设置链接颜色 |
| `android:letterSpacing` | `.letterSpacing()` | float | Android: `android:letterSpacing="0.1"`<br/>HarmonyOS: `Text('Hello').letterSpacing(0.1)` |
| `android:ems` | 无直接对应 | 需计算宽度 | 使用 `.width()` 根据字符数计算 |
| `android:fontFamily` | `.fontFamily()` | String → String | Android: `android:fontFamily="sans-serif"`<br/>HarmonyOS: `Text('Hello').fontFamily('sans-serif')` |
| `android:textLocale` | 无直接对应 | 需设置语言环境 | 使用系统语言环境 |
| `android:fontFeatureSettings` | 无直接对应 | 需自定义实现 | 使用字体特性 API |
| `android:fontVariationSettings` | 无直接对应 | 需自定义实现 | 使用字体变体 API |
| `android:textFontWeight` | `.fontWeight()` | int → FontWeight | Android: `android:textFontWeight="700"`<br/>HarmonyOS: `Text('Hello').fontWeight(FontWeight.Bold)` |
| `android:gravity` | `.textAlign()` | Gravity → TextAlign | Android: `android:gravity="center"`<br/>HarmonyOS: `Text('Hello').textAlign(TextAlign.Center)` |
| `android:textAlignment` | `.textAlign()` | TextAlignment → TextAlign | Android: `android:textAlignment="center"`<br/>HarmonyOS: `Text('Hello').textAlign(TextAlign.Center)` |
| `android:textDirection` | 无直接对应 | 需设置布局方向 | 使用 `.direction()` |
| `android:justificationMode` | 无直接对应 | 需自定义实现 | 使用文本对齐 API |
| `android:minLines` | 无直接对应 | 需自定义实现 | 使用高度约束 |
| `android:lines` | 无直接对应 | 需自定义实现 | 使用高度约束 |
| `android:textIsSelectable` | `.copyOption()` | boolean → CopyOptions | Android: `android:textIsSelectable="true"`<br/>HarmonyOS: `Text('Hello').copyOption(CopyOptions.InApp)` |
| `android:selectable` | `.copyOption()` | boolean → CopyOptions | Android: `android:selectable="true"`<br/>HarmonyOS: `Text('Hello').copyOption(CopyOptions.InApp)` |
| `android:textAppearance` | @Styles | @style → @Styles | Android: `android:textAppearance="@style/TextAppearance"`<br/>HarmonyOS: 使用 `@Styles` 装饰器 |
| `android:elegantTextHeight` | 无直接对应 | 需自定义实现 | 使用字体渲染 API |
| `android:fallbackLineSpacing` | 无直接对应 | 需自定义实现 | 使用行高设置 |
| `android:autoLink` | 无直接对应 | 需自定义实现 | 使用 SpanString 或正则表达式 |
| `android:linksClickable` | 无直接对应 | 需自定义实现 | 使用 SpanString 设置点击事件 |
| `android:includeFontPadding` | 无直接对应 | 需自定义实现 | 使用行高调整 |

## 1.1.2 EditText → TextInput/TextArea 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:inputType="textMultiLine"` | 使用 TextArea | multiLine → TextArea | Android: `android:inputType="textMultiLine"`<br/>HarmonyOS: 使用 TextArea 组件 |
| `android:digits` | 无直接对应 | 需自定义实现 | 使用输入过滤器 |
| `android:capitalize` | 无直接对应 | 需自定义实现 | 使用文本转换 |
| `android:autoText` | 无直接对应 | 需自定义实现 | 使用输入法设置 |
| `android:cursorVisible` | 无直接对应 | 需自定义实现 | 使用光标 API |
| `android:imeOptions` | `.enterKeyType()` | ImeOptions → EnterKeyType | Android: `android:imeOptions="actionDone"`<br/>HarmonyOS: `TextInput().enterKeyType(EnterKeyType.Done)` |
| `android:imeOptions="actionNext"` | `.enterKeyType()` | actionNext → Next | Android: `android:imeOptions="actionNext"`<br/>HarmonyOS: `TextInput().enterKeyType(EnterKeyType.Next)` |
| `android:imeOptions="actionSearch"` | `.enterKeyType()` | actionSearch → Search | Android: `android:imeOptions="actionSearch"`<br/>HarmonyOS: `TextInput().enterKeyType(EnterKeyType.Search)` |
| `android:imeOptions="actionSend"` | `.enterKeyType()` | actionSend → Send | Android: `android:imeOptions="actionSend"`<br/>HarmonyOS: `TextInput().enterKeyType(EnterKeyType.Send)` |
| `android:imeActionLabel` | 无直接对应 | 需自定义实现 | 使用键盘类型设置 |
| `android:imeActionId` | 无直接对应 | 需自定义实现 | 使用键盘类型设置 |
| `android:hint` | `.placeholder()` | String → String | Android: `android:hint="Enter name"`<br/>HarmonyOS: `TextInput().placeholder('Enter name')` |

## 1.1.3 其他文本组件属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:completionThreshold` | Search 组件内置 | int → 自动触发 | Android: `android:completionThreshold="1"`<br/>HarmonyOS: Search 组件自动触发 |
| `android:dropDownHeight` | 无直接对应 | 需自定义实现 | 使用 Popup 或 Select |
| `android:dropDownWidth` | 无直接对应 | 需自定义实现 | 使用 Popup 或 Select |
| `android:dropDownHorizontalOffset` | 无直接对应 | 需自定义实现 | 使用 Popup 或 Select |
| `android:dropDownVerticalOffset` | 无直接对应 | 需自定义实现 | 使用 Popup 或 Select |

## 1.1.3 其他文本组件属性映射

| Android XML | HarmonyOS 实现 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:format` | 使用 setInterval | String → 格式化 | Android: `android:format="%s"`<br/>HarmonyOS: 使用 `setInterval` 更新 Text |
| `android:countDown` | 自定义逻辑 | boolean → 计数方向 | Android: `android:countDown="true"`<br/>HarmonyOS: 自定义计数逻辑 |
| `android:base` | 使用 Date | long → Date | Android: `android:base="1000"`<br/>HarmonyOS: 使用 Date 对象 |

## 1.1.4 文本组件通用布局属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:layout_width="wrap_content"` | 无需设置 | wrap_content → 自适应 | Android: `android:layout_width="wrap_content"`<br/>HarmonyOS: 无需设置，自动适应 |
| `android:layout_gravity` | `.align()` / `.alignSelf()` | Gravity → Alignment | Android: `android:layout_gravity="center"`<br/>HarmonyOS: `Text('Hello').align(Alignment.Center)` |
| `android:visibility` | `.visibility()` | enum → Visibility | Android: `android:visibility="gone"`<br/>HarmonyOS: `Text('Hello').visibility(Visibility.None)` |
| `android:visibility="invisible"` | `.visibility()` | invisible → Hidden | Android: `android:visibility="invisible"`<br/>HarmonyOS: `Text('Hello').visibility(Visibility.Hidden)` |
| `android:visibility="visible"` | `.visibility()` | visible → Visible | Android: `android:visibility="visible"`<br/>HarmonyOS: `Text('Hello').visibility(Visibility.Visible)` |
| `android:focusableInTouchMode` | 无直接对应 | 需自定义实现 | 使用焦点 API |
| `android:translationZ` | 无直接对应 | 需自定义实现 | 使用层级和阴影 |
| `android:pivotX` | 无直接对应 | 需自定义实现 | 使用变换中心 API |
| `android:pivotY` | 无直接对应 | 需自定义实现 | 使用变换中心 API |
| `android:outlineProvider` | 无直接对应 | 需自定义实现 | 使用裁剪 API |
| `android:contentDescription` | `.accessibilityText()` | String → String | Android: `android:contentDescription="Button label"`<br/>HarmonyOS: `Text('Hello').accessibilityText('Button label')` |
| `android:labelFor` | 无直接对应 | 需自定义实现 | 使用无障碍组 |
| `android:importantForAccessibility` | `.accessibilityLevel()` | enum → AccessibilityLevel | Android: `android:importantForAccessibility="yes"`<br/>HarmonyOS: `Text('Hello').accessibilityLevel('auto')` |

## 1.1.5 单位换算说明

| Android 单位 | HarmonyOS 单位 | 换算关系 | 说明 |
|---|---|---|---|
| `dp` (Density-independent Pixels) | `vp` (Virtual Pixels) | 1dp ≈ 1vp | 密度无关像素，用于布局尺寸 |
| `sp` (Scale-independent Pixels) | `fp` (Font Pixels) | 1sp ≈ 1fp | 字体像素，用于文本大小，会随系统字体缩放 |
| `px` (Pixels) | `px` (Pixels) | 1px = 1px | 物理像素，不推荐使用 |
| `dip` | `vp` | 1dip ≈ 1vp | dp 的别名 |
| `in` (Inches) | 需转换 | 1in ≈ 160vp | 英寸，1英寸 = 160dp |
| `mm` (Millimeters) | 需转换 | 1mm ≈ 6.33vp | 毫米，1毫米 = 6.33dp |
| `pt` (Points) | 需转换 | 1pt ≈ 2.12vp | 点，1点 = 2.12dp |

## 1.1.6 文本组件属性映射统计

| 映射类型 | 数量 | 占比 |
|---|---|---|
| 直接映射 | 45 | ~50% |
| 需类型转换 | 30 | ~33% |
| 需组合实现 | 10 | ~11% |
| 无直接对应 | 5 | ~6% |
| **总计** | **90** | **100%** |

## 1.2 按钮类组件

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| Button | `android.widget.Button` | `Button` | 直接映射 | 普通按钮 |
| ImageButton | `android.widget.ImageButton` | `Button` + `Image` | 组合实现 | 图片按钮 |
| CompoundButton | `android.widget.CompoundButton` | `Checkbox` / `Radio` / `Toggle` | 根据类型选择 | 复合按钮基类 |
| CheckBox | `android.widget.CheckBox` | `Checkbox` | 直接映射 | 复选框 |

## 1.2.1 Button → Button 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:text` | 构造函数参数 | String | Android: `android:text="Click Me"`<br/>HarmonyOS: `Button('Click Me')` |
| `android:textStyle` | `.fontWeight()` | enum → FontWeight | Android: `android:textStyle="bold"`<br/>HarmonyOS: `Button('Click').fontWeight(FontWeight.Bold)` |
| `android:stateListAnimator` | 无直接对应 | 需自定义实现 | 使用动画 API |
| `app:cornerRadius` | 无直接对应 | 需自定义实现 | 使用 `.borderRadius()` |
| `app:icon` | 无直接对应 | 需组合实现 | 使用 `Button` + `Image` 组合 |
| `app:iconTint` | 无直接对应 | 需组合实现 | 使用 `Image` 的 `.renderMode()` |
| `app:iconGravity` | 无直接对应 | 需组合实现 | 使用 `Row` 布局调整 |
| `app:iconPadding` | 无直接对应 | 需组合实现 | 使用 `.padding()` |
| `app:iconSize` | 无直接对应 | 需组合实现 | 使用 `Image` 的 `.width()` `.height()` |
| `app:rippleColor` | 无直接对应 | 需自定义实现 | 使用状态样式 |
| `android:selected` | 无直接对应 | 需状态管理 | 使用 `@State` 变量 |
| `android:pressed` | 无直接对应 | 需状态管理 | 使用 `.stateEffect()` |

## 1.2.2 ImageButton → Button + Image 组合实现

| Android XML | HarmonyOS 实现 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:adjustViewBounds` | 无直接对应 | 需自定义实现 | 使用尺寸约束 |
| `android:tintMode` | 无直接对应 | 需自定义实现 | 使用渲染模式 |

## 1.2.3 CheckBox → Checkbox 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:button` | 无直接对应 | 需自定义实现 | 使用自定义样式 |
| `android:buttonTint` | 无直接对应 | 需自定义实现 | 使用状态样式 |
| `android:buttonTintMode` | 无直接对应 | 需自定义实现 | 使用状态样式 |

## 1.2.4 RadioButton + RadioGroup → Radio + RadioContainer 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:orientation` | 无直接对应 | 需布局选择 | 垂直用 Column，水平用 Row |

## 1.2.5 Switch/ToggleButton → Toggle 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:textOn` | 无直接对应 | 需组合实现 | 使用 `Toggle` + `Text` 组合 |
| `android:textOff` | 无直接对应 | 需组合实现 | 使用 `Toggle` + `Text` 组合 |
| `android:thumb` | 无直接对应 | 需自定义实现 | 使用自定义样式 |
| `android:thumbTint` | 无直接对应 | 需自定义实现 | 使用状态样式 |
| `android:track` | 无直接对应 | 需自定义实现 | 使用自定义样式 |
| `android:trackTint` | 无直接对应 | 需自定义实现 | 使用状态样式 |
| `android:showText` | 无直接对应 | 需组合实现 | 使用 `Toggle` + `Text` 组合 |
| `android:splitTrack` | 无直接对应 | 需自定义实现 | 使用自定义样式 |

## 1.2.7 按钮组件属性映射统计

| 映射类型 | 数量 | 占比 |
|---|---|---|
| 直接映射 | 20 | ~45% |
| 需类型转换 | 10 | ~23% |
| 需组合实现 | 10 | ~23% |
| 无直接对应 | 4 | ~9% |
| **总计** | **44** | **100%** |

## 1.3 图片类组件

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| ImageView | `android.widget.ImageView` | `Image` | 直接映射 | 图片显示组件 |
| QuickContactBadge | `android.widget.QuickContactBadge` | `Badge` + `Image` | 组合实现 | 快捷联系人徽章 |

## 1.3.1 ImageView → Image 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:colorFilter` | 无直接对应 | 需自定义实现 | 使用颜色滤镜 API |
| `android:cropToPadding` | 无直接对应 | 需自定义实现 | 使用裁剪 API |
| `android:baseline` | 无直接对应 | 需自定义实现 | 使用基线对齐 API |
| `android:layoutDirection` | 无直接对应 | 需自定义实现 | 使用布局方向 API |

## 1.3.2 Image 组件加载属性

| Android 方法 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `setImageURI()` | 构造函数参数 | String → String | Android: `imageView.setImageURI("https://example.com/image.jpg")`<br/>HarmonyOS: `Image('https://example.com/image.jpg')` |
| `setImageBitmap()` | 无直接对应 | 需自定义实现 | 使用 PixelMap |
| `setImageDrawable()` | 无直接对应 | 需自定义实现 | 使用 Drawable |

## 1.3.2 Image 组件加载属性

| Android 监听器 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `OnProgressListener` | 无直接对应 | 需自定义实现 | 使用加载进度 API |

## 1.3.2 Image 组件加载属性

| Android ScaleType | HarmonyOS ImageFit | 说明 |
|---|---|---|
| `center` | `ImageFit.None` | 不缩放，居中显示 |
| `centerCrop` | `ImageFit.Cover` | 等比缩放，填满容器，裁剪超出部分 |
| `centerInside` | `ImageFit.Contain` | 等比缩放，完整显示在容器内 |
| `fitCenter` | `ImageFit.Contain` | 等比缩放，居中显示 |
| `fitXY` | `ImageFit.Fill` | 拉伸填满容器 |
| `fitStart` | `ImageFit.Contain` | 等比缩放，靠上/靠左显示 |
| `fitEnd` | `ImageFit.Contain` | 等比缩放，靠下/靠右显示 |

## 1.3.3 Image 组件高级属性

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:background` | 无直接对应 | 需自定义实现 | 使用 `.border()` 和 `.borderRadius()` |
| `android:tileMode` | 无直接对应 | 需自定义实现 | 使用 `.objectRepeat()` |

## 1.3.5 图片组件属性映射统计

| 映射类型 | 数量 | 占比 |
|---|---|---|
| 直接映射 | 15 | ~40% |
| 需类型转换 | 10 | ~27% |
| 需组合实现 | 8 | ~22% |
| 无直接对应 | 5 | ~13% |
| **总计** | **38** | **100%** |

## 1.4 选择器类组件

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| Spinner | `android.widget.Spinner` | `Select` | 直接映射 | 下拉选择框 |
| DatePicker | `android.widget.DatePicker` | `DatePicker` | 直接映射 | 日期选择器 |
| TimePicker | `android.widget.TimePicker` | `TimePicker` | 直接映射 | 时间选择器 |
| CalendarView | `android.widget.CalendarView` | `CalendarPicker` | 直接映射 | 日历视图 |
| NumberPicker | `android.widget.NumberPicker` | `TextPicker` | 配合数字数组 | 数字选择器 |

## 1.4.1 Spinner → Select 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:dropDownVerticalOffset` | 无直接对应 | dimension → 无 | Android: `android:dropDownVerticalOffset="10dp"`<br/>HarmonyOS: 需自定义实现 |
| `android:dropDownHorizontalOffset` | 无直接对应 | dimension → 无 | Android: `android:dropDownHorizontalOffset="10dp"`<br/>HarmonyOS: 需自定义实现 |
| `android:dropDownWidth` | 无直接对应 | dimension → 无 | Android: `android:dropDownWidth="200dp"`<br/>HarmonyOS: 需自定义实现 |
| `android:dropDownHeight` | 无直接对应 | dimension → 无 | Android: `android:dropDownHeight="300dp"`<br/>HarmonyOS: 需自定义实现 |

## 1.4.1 Spinner → Select 属性映射

| Android 方法 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `getSelectedItem()` | 无直接对应 | 无 → 状态变量 | Android: `getSelectedItem()`<br/>HarmonyOS: `this.options[this.selectedIndex]` |
| `getSelectedItemPosition()` | 无直接对应 | 无 → 状态变量 | Android: `getSelectedItemPosition()`<br/>HarmonyOS: `this.selectedIndex` |

## 1.4.2 DatePicker → DatePicker 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:calendarViewShown` | 无直接对应 | boolean → 无 | Android: `android:calendarViewShown="true"`<br/>HarmonyOS: 需自定义实现 |

## 1.4.3 TimePicker → TimePicker 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:format` | 无直接对应 | string → 无 | Android: `android:format="24"`<br/>HarmonyOS: 需自定义实现 |
| `android:is24HourView` | 无直接对应 | boolean → 无 | Android: `android:is24HourView="true"`<br/>HarmonyOS: 需自定义实现 |

## 1.4.4 CalendarView → CalendarPicker 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:weekNumberColor` | 无直接对应 | color → 无 | Android: `android:weekNumberColor="#FF0000"`<br/>HarmonyOS: 需自定义实现 |

## 1.4.5 NumberPicker → TextPicker 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:wrapSelectorWheel` | 无直接对应 | boolean → 无 | Android: `android:wrapSelectorWheel="true"`<br/>HarmonyOS: 需自定义实现 |

## 1.4.5 NumberPicker → TextPicker 属性映射

| Android 方法 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `getValue()` | 无直接对应 | 无 → 状态变量 | Android: `getValue()`<br/>HarmonyOS: `this.selectedValue` |

## 1.4.6 选择器组件属性映射统计

| 映射类型 | 数量 | 占比 |
|---|---|---|
| 直接映射 | 25 | ~45% |
| 需类型转换 | 15 | ~27% |
| 需组合实现 | 10 | ~18% |
| 无直接对应 | 5 | ~10% |
| **总计** | **55** | **100%** |

## 1.5 进度与评分类组件

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| ProgressBar | `android.widget.ProgressBar` | `Progress` | 直接映射 | 进度条 |
| SeekBar | `android.widget.SeekBar` | `Slider` | 直接映射 | 可拖动进度条 |
| RatingBar | `android.widget.RatingBar` | `Rating` | 直接映射 | 评分条 |
| ContentLoadingProgressBar | `android.widget.ContentLoadingProgressBar` | `Progress` + `LoadingProgress` | 组合实现 | 内容加载进度条 |

## 1.5.1 ProgressBar → Progress 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:indeterminateOnly` | 无直接对应 | boolean → 无 | Android: `android:indeterminateOnly="true"`<br/>HarmonyOS: 需自定义实现 |
| `android:progressDrawable` | 无直接对应 | reference → 无 | Android: `android:progressDrawable="@drawable/progress"`<br/>HarmonyOS: 需自定义实现 |
| `android:indeterminateDrawable` | 无直接对应 | reference → 无 | Android: `android:indeterminateDrawable="@drawable/indeterminate"`<br/>HarmonyOS: 需自定义实现 |
| `android:secondaryProgressTint` | 无直接对应 | color → 无 | Android: `android:secondaryProgressTint="#00FF00"`<br/>HarmonyOS: 需自定义实现 |

## 1.5.1 ProgressBar → Progress 属性映射

| Android 方法 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `isIndeterminate()` | 无直接对应 | void → boolean | Android: `boolean isIndet = progressBar.isIndeterminate()`<br/>HarmonyOS: 使用状态变量 |

## 1.5.1 ProgressBar → Progress 属性映射

| Android Style | HarmonyOS ProgressType | 说明 |
|---|---|---|
| `Widget.ProgressBar` (circular) | `ProgressType.Ring` | 圆形进度条 |
| `Widget.ProgressBar.Horizontal` | `ProgressType.Linear` | 线性进度条 |

## 1.5.2 SeekBar → Slider 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:thumb` | 无直接对应 | drawable → 无 | Android: `android:thumb="@drawable/thumb"`<br/>HarmonyOS: 需自定义实现 |
| `android:thumbTint` | 无直接对应 | color → 无 | Android: `android:thumbTint="#FF0000"`<br/>HarmonyOS: 需自定义实现 |
| `android:splitTrack` | 无直接对应 | boolean → 无 | Android: `android:splitTrack="false"`<br/>HarmonyOS: 需自定义实现 |
| `android:mirrorForRtl` | 无直接对应 | boolean → 无 | Android: `android:mirrorForRtl="true"`<br/>HarmonyOS: 需自定义实现 |
| `android:isIndicator` | 无直接对应 | boolean → 无 | Android: `android:isIndicator="true"`<br/>HarmonyOS: 需自定义实现 |

## 1.5.3 RatingBar → Rating 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:isIndicator` | 无直接对应 | boolean → 无 | Android: `android:isIndicator="true"`<br/>HarmonyOS: 使用 `.enabled(false)` |

## 1.5.3 RatingBar → Rating 属性映射

| Android 方法 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `setIsIndicator(boolean)` | 无直接对应 | boolean → 无 | Android: `ratingBar.setIsIndicator(true)`<br/>HarmonyOS: 使用 `.enabled(false)` |
| `isIndicator()` | 无直接对应 | void → boolean | Android: `boolean isInd = ratingBar.isIndicator()`<br/>HarmonyOS: 使用状态变量 |

## 1.5.4 ContentLoadingProgressBar → Progress + LoadingProgress 组合实现

| Android 功能 | HarmonyOS 实现 | 代码示例 |
|---|---|---|
| 加载动画 | `LoadingProgress` 组件 | Android: `ContentLoadingProgressBar`<br/>HarmonyOS: `LoadingProgress()` |

## 1.5.5 进度与评分类组件属性映射统计

| 映射类型 | 数量 | 占比 |
|---|---|---|
| 直接映射 | 30 | ~40% |
| 需类型转换 | 20 | ~27% |
| 需组合实现 | 15 | ~20% |
| 无直接对应 | 10 | ~13% |
| **总计** | **75** | **100%** |

## 1.6 搜索类组件

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| SearchView | `android.widget.SearchView` | `Search` | 直接映射 | 搜索视图 |
| SearchBar | `android.widget.SearchBar` | `Search` | 直接映射 | 搜索栏 |

## 1.6.1 SearchView/SearchBar → Search 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:iconifiedByDefault` | 无直接对应 | boolean → 无需自定义实现 | Android: `android:iconifiedByDefault="true"`<br/>HarmonyOS: 需自定义实现 |
| `android:searchIcon` | 无直接对应 | drawable → 需自定义实现 | Android: `android:searchIcon="@drawable/ic_search"`<br/>HarmonyOS: 需自定义实现 |
| `android:closeIcon` | 无直接对应 | drawable → 需自定义实现 | Android: `android:closeIcon="@drawable/ic_close"`<br/>HarmonyOS: 需自定义实现 |
| `android:goIcon` | 无直接对应 | drawable → 需自定义实现 | Android: `android:goIcon="@drawable/ic_go"`<br/>HarmonyOS: 需自定义实现 |
| `android:voiceIcon` | 无直接对应 | drawable → 需自定义实现 | Android: `android:voiceIcon="@drawable/ic_mic"`<br/>HarmonyOS: 需自定义实现 |
| `android:commitIcon` | 无直接对应 | drawable → 需自定义实现 | Android: `android:commitIcon="@drawable/ic_commit"`<br/>HarmonyOS: 需自定义实现 |
| `android:searchSuggestAuthority` | 无直接对应 | string → 需自定义实现 | Android: `android:searchSuggestAuthority="com.example"`<br/>HarmonyOS: 需自定义实现 |
| `android:searchSuggestSelection` | 无直接对应 | string → 需自定义实现 | Android: `android:searchSuggestSelection="query"`<br/>HarmonyOS: 需自定义实现 |
| `android:searchSuggestThreshold` | 无直接对应 | int → 需自定义实现 | Android: `android:searchSuggestThreshold="1"`<br/>HarmonyOS: 需自定义实现 |
| `android:imeOptions` | 无直接对应 | enum → 需自定义实现 | Android: `android:imeOptions="actionSearch"`<br/>HarmonyOS: 需自定义实现 |
| `android:inputType` | 无直接对应 | enum → 需自定义实现 | Android: `android:inputType="text"`<br/>HarmonyOS: 需自定义实现 |

## 1.6.1 SearchView/SearchBar → Search 属性映射

| Android 方法 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `getQuery()` | 无直接对应 | void → string | Android: `String query = searchView.getQuery()`<br/>HarmonyOS: 使用状态变量 `this.searchValue` |
| `setOnCloseListener()` | 无直接对应 | listener → 需自定义实现 | Android: `setOnCloseListener(...)`<br/>HarmonyOS: 需自定义实现 |
| `setOnSearchClickListener()` | 无直接对应 | listener → 需自定义实现 | Android: `setOnSearchClickListener(...)`<br/>HarmonyOS: 需自定义实现 |

## 1.6.1 SearchView/SearchBar → Search 属性映射

| Android 监听器 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `OnCloseListener` | 无直接对应 | listener → 需自定义实现 | Android: `setOnCloseListener(...)`<br/>HarmonyOS: 需自定义实现 |
| `OnSuggestionListener` | 无直接对应 | listener → 需自定义实现 | Android: `setOnSuggestionListener(...)`<br/>HarmonyOS: 需自定义实现 |

## 1.6.2 搜索组件属性映射统计

| 映射类型 | 数量 | 占比 |
|---|---|---|
| 直接映射 | 10 | ~35% |
| 需类型转换 | 5 | ~17% |
| 需组合实现 | 8 | ~28% |
| 无直接对应 | 6 | ~20% |
| **总计** | **29** | **100%** |

## 1.7 视频与媒体类组件

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| VideoView | `android.widget.VideoView` | `Video` | 直接映射 | 视频播放视图 |
| MediaController | `android.widget.MediaController` | 自定义组合 | Row + 控制按钮 | 媒体控制器 |
| Space | `android.widget.Space` | `Row`/`Column` 空子项 | 布局技巧 | 空白占位 |

## 1.7.1 VideoView → Video 属性映射

| Android ScaleType | HarmonyOS ImageFit | 说明 |
|---|---|---|
| `FIT_CENTER` | `ImageFit.Contain` | 等比缩放，完整显示 |
| `CENTER_CROP` | `ImageFit.Cover` | 等比缩放，填满容器 |
| `FIT_XY` | `ImageFit.Fill` | 拉伸填满容器 |
| `CENTER` | `ImageFit.None` | 不缩放，居中显示 |

## 1.7.1 VideoView → Video 属性映射

| Android 方法 | HarmonyOS 方法 | 类型转换 | 代码示例 |
|---|---|---|---|
| `start()` | `controller.start()` | void → void | Android: `videoView.start()`<br/>HarmonyOS: `this.controller.start()` |
| `pause()` | `controller.pause()` | void → void | Android: `videoView.pause()`<br/>HarmonyOS: `this.controller.pause()` |
| `stopPlayback()` | `controller.stop()` | void → void | Android: `videoView.stopPlayback()`<br/>HarmonyOS: `this.controller.stop()` |
| `seekTo(int)` | `controller.setCurrentTime()` | int → (number, SeekMode) | Android: `videoView.seekTo(5000)`<br/>HarmonyOS: `this.controller.setCurrentTime(5000, SeekMode.Accurate)` |
| `resume()` | `controller.start()` | void → void | Android: `videoView.resume()`<br/>HarmonyOS: `this.controller.start()` |
| `suspend()` | `controller.pause()` | void → void | Android: `videoView.suspend()`<br/>HarmonyOS: `this.controller.pause()` |
| `isPlaying()` | 无直接对应 | 需状态管理 | 使用 `@State` 变量 |
| `getDuration()` | 无直接对应 | 需状态管理 | 使用 `@State` 变量 |
| `getCurrentPosition()` | 无直接对应 | 需状态管理 | 使用 `@State` 变量 |

## 1.7.1 VideoView → Video 属性映射

| Android SeekMode | HarmonyOS SeekMode | 说明 |
|---|---|---|
| `SEEK_CLOSEST_SYNC` | `SeekMode.Accurate` | 精确定位 |
| `SEEK_PREVIOUS_SYNC` | `SeekMode.PreviousKeyFrame` | 定位到前一个关键帧 |
| `SEEK_NEXT_SYNC` | `SeekMode.NextKeyFrame` | 定位到后一个关键帧 |

## 1.7.2 MediaController → 自定义组合实现

| Android 功能 | HarmonyOS 实现 | 代码示例 |
|---|---|---|
| 播放/暂停按钮 | `Button` + `onClick` | 使用 `controller.start()` / `controller.pause()` |
| 进度条 | `Slider` + `onChange` | 使用 `controller.setCurrentTime()` |
| 时间显示 | `Text` + 状态变量 | 使用 `onUpdate` 事件更新 |
| 全屏按钮 | `Button` + `onClick` | 使用窗口 API 切换全屏 |

## 1.7.3 视频组件属性映射统计

| 映射类型 | 数量 | 占比 |
|---|---|---|
| 直接映射 | 10 | ~40% |
| 需类型转换 | 8 | ~32% |
| 需组合实现 | 5 | ~20% |
| 无直接对应 | 2 | ~8% |
| **总计** | **25** | **100%** |

## 1.8 滚动类组件

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| ScrollView | `android.widget.ScrollView` | `Scroll` | 直接映射 | 垂直滚动视图 |
| HorizontalScrollView | `android.widget.HorizontalScrollView` | `Scroll` (scrollable: ScrollDirection.Horizontal) | 方向配置 | 水平滚动视图 |
| NestedScrollView | `androidx.core.widget.NestedScrollView` | `Scroll` + 嵌套 | 配合 List/Grid | 支持嵌套滚动的滚动视图 |

## 1.8.1 ScrollView → Scroll 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:orientation="vertical"` | `.scrollable()` | enum → ScrollDirection | Android: `android:orientation="vertical"`<br/>HarmonyOS: `Scroll() { ... }.scrollable(ScrollDirection.Vertical)` |
| `android:orientation="horizontal"` | `.scrollable()` | enum → ScrollDirection | Android: `android:orientation="horizontal"`<br/>HarmonyOS: `Scroll() { ... }.scrollable(ScrollDirection.Horizontal)` |
| `android:scrollbars="vertical"` | `.scrollBar()` | enum → BarState | Android: `android:scrollbars="vertical"`<br/>HarmonyOS: `Scroll() { ... }.scrollBar(BarState.On)` |
| `android:scrollbars="horizontal"` | `.scrollBar()` | enum → BarState | Android: `android:scrollbars="horizontal"`<br/>HarmonyOS: `Scroll() { ... }.scrollBar(BarState.On)` |
| `android:scrollbars="none"` | `.scrollBar()` | enum → BarState | Android: `android:scrollbars="none"`<br/>HarmonyOS: `Scroll() { ... }.scrollBar(BarState.Off)` |
| 无直接对应 | `.scrollBarColor()` | 无 → Color | Android: 无<br/>HarmonyOS: `Scroll() { ... }.scrollBarColor(Color.Gray)` |
| 无直接对应 | `.scrollBarWidth()` | 无 → number | Android: 无<br/>HarmonyOS: `Scroll() { ... }.scrollBarWidth(30)` |

## 1.8.1 ScrollView → Scroll 属性映射

| Android scrollbarStyle | HarmonyOS BarState | 说明 |
|---|---|---|
| `insideOverlay` | `BarState.Auto` | 滚动条在内容内，不占用空间 |
| `insideInset` | `BarState.On` | 滚动条在内容内，占用空间 |
| `outsideOverlay` | `BarState.Auto` | 滚动条在内容外，不占用空间 |
| `outsideInset` | `BarState.On` | 滚动条在内容外，占用空间 |

## 1.8.1 ScrollView → Scroll 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:overScrollMode="always"` | `.edgeEffect()` | enum → EdgeEffect | Android: `android:overScrollMode="always"`<br/>Harmony HarmonyOS: `Scroll() { ... }.edgeEffect(EdgeEffect.Spring)` |
| `android:overScrollMode="ifContentScrolls"` | `.edgeEffect()` | enum → EdgeEffect | Android: `android:overScrollMode="ifContentScrolls"`<br/>HarmonyOS: `Scroll() { ... }.edgeEffect(EdgeEffect.Spring)` |
| `android:overScrollMode="never"` | `.edgeEffect()` | enum → EdgeEffect | Android: `android:overScrollMode="never"`<br/>HarmonyOS: `Scroll() { ... }.edgeEffect(EdgeEffect.None)` |
| `android:overScrollHeader` | 无直接对应 | 需自定义实现 | 使用边缘效果 API |

## 1.8.1 ScrollView → Scroll 属性映射

| Android overScrollMode | HarmonyOS EdgeEffect | 说明 |
|---|---|---|
| `always` | `EdgeEffect.Spring` | 始终显示弹性效果 |
| `ifContentScrolls` | `EdgeEffect.Spring` | 内容可滚动时显示效果 |
| `never` | `EdgeEffect.None` | 不显示边缘效果 |

## 1.8.1 ScrollView → Scroll 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:nestedScrollingEnabled="true"` | `.nestedScroll()` | boolean → NestedScrollOptions | Android: `android:nestedScrollingEnabled="true"`<br/>HarmonyOS: `Scroll() { ... }.nestedScroll({ scrollForward: NestedScrollMode.PARENT_FIRST, scrollBackward: NestedScrollMode.SELF_FIRST })` |

## 1.8.1 ScrollView → Scroll 属性映射

| Android 嵌套行为 | HarmonyOS NestedScrollMode | 说明 |
|---|---|---|
| 自身先滚动 | `NestedScrollMode.SELF_FIRST` | 自身先滚动，再滚动父容器 |
| 父容器先滚动 | `NestedScrollMode.PARENT_FIRST` | 父容器先滚动，再滚动自身 |
| 仅自身滚动 | `NestedScrollMode.SELF_ONLY` | 只滚动自身，不传递给父容器 |
| 并行滚动 | `NestedScrollMode.PARALLEL` | 自身和父容器同时滚动 |
| 自动选择 | `NestedScrollMode.AUTO` | 系统自动选择滚动模式 |

## 1.8.1 ScrollView → Scroll 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:fillViewport` | 无直接对应 | 需自定义实现 | 使用尺寸约束 |

## 1.8.1 ScrollView → Scroll 属性映射

| Android 方法 | HarmonyOS 方法 | 类型转换 | 代码示例 |
|---|---|---|---|
| `scrollBy(int dx, int dy)` | `scroller.scrollBy()` | (int, int) → (int, int) | Android: `scrollView.scrollBy(10, 20)`<br/>HarmonyOS: `this.scroller.scrollBy(10, 20)` |
| `smoothScrollTo(int x, int y)` | `scroller.scrollTo()` | (int, int) → ({ xOffset, yOffset, animation }) | Android: `scrollView.smoothScrollTo(100, 200)`<br/>HarmonyOS: `this.scroller.scrollTo({ xOffset: 100, yOffset: 200, animation: { duration: 300 } })` |
| `smoothScrollBy(int dx, int dy)` | `scroller.scrollBy()` | (int, int) → (int, int) | Android: `scrollView.smoothScrollBy(10, 20)`<br/>HarmonyOS: `this.scroller.scrollBy(10, 20)` |
| `fullScroll(int direction)` | `scroller.scrollEdge()` | FOCUS_DOWN/UP → Edge | Android: `scrollView.fullScroll(FOCUS_DOWN)`<br/>HarmonyOS: `this.scroller.scrollEdge(Edge.Bottom)` |
| `pageScroll(int direction)` | 无直接对应 | 需自定义实现 | 使用 `scroller.scrollPage()` |
| `arrowScroll(int direction)` | 无直接对应 | 需自定义实现 | 使用 `scroller.scrollBy()` |
| `canScrollVertically()` | 无直接对应 | 需自定义实现 | 使用内容尺寸计算 |
| `canScrollHorizontally()` | 无直接对应 | 需自定义实现 | 使用内容尺寸计算 |

## 1.8.2 HorizontalScrollView → Scroll 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:orientation` | `.scrollable()` | enum → ScrollDirection | Android: `android:orientation="horizontal"`<br/>HarmonyOS: `Scroll() { ... }.scrollable(ScrollDirection.Horizontal)` |

## 1.8.4 Scroll 组件高级属性

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| 无直接对应 | `.enableScrollInteraction()` | 无 → boolean | Android: 无<br/>HarmonyOS: `Scroll() { ... }.enableScrollInteraction(false)` |

## 1.8.4 Scroll 组件高级属性

| HarmonyOS Edge | 说明 |
|---|---|
| `Top` | 顶部边缘 |
| `Bottom` | 底部边缘 |
| `Start` | 起始边缘（RTL/LTR 感知） |
| `End` | 结束边缘（RTL/LTR 感知） |

## 1.8.5 滚动组件属性映射统计

| 映射类型 | 数量 | 占比 |
|---|---|---|
| 直接映射 | 15 | ~45% |
| 需类型转换 | 10 | ~30% |
| 需组合实现 | 5 | ~15% |
| 无直接对应 | 3 | ~10% |
| **总计** | **33** | **100%** |

## 2.1 线性布局

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| LinearLayout | `android.widget.LinearLayout` | `Column` / `Row` | 垂直用 Column，水平用 Row | 线性布局 |
| TableRow | `android.widget.TableRow` | `Row` | 在 Grid 中使用 | 表格行（水平线性） |

## 2.1.1 LinearLayout → Column/Row 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:orientation` | 无直接对应 | enum → 组件选择 | Android: `android:orientation="vertical"`<br/>HarmonyOS: 使用 `Column` 组件<br/>Android: `android:orientation="horizontal"`<br/>HarmonyOS: 使用 `Row` 组件 |
| `android:gravity` | `.justifyContent()` / `.alignItems()` | flags → FlexAlign | Android: `android:gravity="center"`<br/>HarmonyOS: `Column().justifyContent(FlexAlign.Center)`<br/>Android: `android:gravity="center_horizontal"`<br/>HarmonyOS: `Row().alignItems(HorizontalAlign.Center)`<br/>Android: `android:gravity="center_vertical"`<br/>HarmonyOS: `Column().justifyContent(FlexAlign.Center)`<br/>Android: `android:gravity="left"`<br/>HarmonyOS: `Row().alignItems(HorizontalAlign.Start)`<br/>Android: `android:gravity="right"`<br/>HarmonyOS: `Row().alignItems(HorizontalAlign.End)`<br/>Android: `android:gravity="start"`<br/>HarmonyOS: `Row().alignItems(HorizontalAlign.Start)`<br/>Android: `android:gravity="end"`<br/>HarmonyOS: `Row().alignItems(HorizontalAlign.End)` |
| `android:weightSum` | 无直接对应 | float → 自动处理 | Android: `android:weightSum="1.0"`<br/>HarmonyOS: 自动处理，使用 `.layoutWeight()` |
| `android:baselineAligned` | 无直接对应 | boolean → 需自定义实现 | Android: `android:baselineAligned="true"`<br/>HarmonyOS: 需自定义实现 |
| `android:measureWithLargestChild` | 无直接对应 | boolean → 需自定义实现 | Android: `android:measureWithLargestChild="true"`<br/>HarmonyOS: 需自定义实现 |
| `android:divider` | 无直接对应 | drawable → Divider 组件 | Android: `android:divider="@drawable/divider"`<br/>HarmonyOS: 在子组件间插入 `Divider()` 组件 |
| `android:showDividers` | 无直接对应 | flags → 手动插入 | Android: `android:showDividers="middle"`<br/>HarmonyOS: 需手动插入 Divider 组件 |

## 2.1.2 LinearLayout 子组件布局属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:layout_gravity` | `.align()` | flags → Alignment | Android: `android:layout_gravity="center"`<br/>HarmonyOS: `.align(Alignment.Center)`<br/>Android: `android:layout_gravity="top"`<br/>HarmonyOS: `.align(Alignment.Top)`<br/>Android: `android:layout_gravity="bottom"`<br/>HarmonyOS: `.align(Alignment.Bottom)`<br/>Android: `android:layout_gravity="left"`<br/>HarmonyOS: `.align(Alignment.Start)`<br/>Android: `android:layout_gravity="right"`<br/>HarmonyOS: `.align(Alignment.End)`<br/>Android: `android:layout_gravity="center_horizontal"`<br/>HarmonyOS: `.align(Alignment.Center)`<br/>Android: `android:layout_gravity="start"`<br/>HarmonyOS: `.align(Alignment.Start)`<br/>Android: `android:layout_gravity="end"`<br/>HarmonyOS: `.align(Alignment.End)` |

## 2.1.3 LinearLayout 程序化方法映射属性

| Android 方法 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `setOrientation(int)` | 无直接对应 | int → 组件选择 | Android: `linearLayout.setOrientation(LinearLayout.VERTICAL)`<br/>HarmonyOS: 使用 `Column` 组件 |
| `getOrientation()` | 无直接对应 | void → 组件判断 | Android: `int orientation = linearLayout.getOrientation()`<br/>HarmonyOS: 根据组件类型判断 |
| `setGravity(int)` | `.justifyContent()` / `.alignItems()` | int → FlexAlign | Android: `linearLayout.setGravity(Gravity.CENTER)`<br/>HarmonyOS: `Column().justifyContent(FlexAlign.Center)` |
| `setWeightSum(float)` | 无直接对应 | float → 自动处理 | Android: `linearLayout.setWeightSum(1.0f)`<br/>HarmonyOS: 自动处理 |
| `setBaselineAligned(boolean)` | 无直接对应 | boolean → 需自定义实现 | Android: `linearLayout.setBaselineAligned(true)`<br/>HarmonyOS: 需自定义实现 |
| `setMeasureWithLargestChild(boolean)` | 无直接对应 | boolean → 需自定义实现 | Android: `linearLayout.setMeasureWithLargestChild(true)`<br/>HarmonyOS: 需自定义实现 |
| `setDividerDrawable()` | 无直接对应 | Drawable → Divider 组件 | Android: `linearLayout.setDividerDrawable(divider)`<br/>HarmonyOS: 使用 `Divider()` 组件 |
| `setShowDividers(int)` | 无直接对应 | int → 手动插入 | Android: `linearLayout.setShowDividers(SHOW_DIVIDER_MIDDLE)`<br/>HarmonyOS: 需手动插入 Divider 组件 |

## 2.1.4 LinearLayout 属性映射统计

| 映射类型 | 数量 | 占比 |
|---|---|---|
| 直接映射 | 6 | ~26% |
| 需类型转换 | 4 | ~17% |
| 需组合实现 | 8 | ~35% |
| 无直接对应 | 5 | ~22% |
| **总计** | **23** | **100%** |

## 2.2 相对布局

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| RelativeLayout | `android.widget.RelativeLayout` | `RelativeContainer` | 直接映射 | 相对布局 |
| PercentRelativeLayout | `androidx.percentlayout.widget.PercentRelativeLayout` | `RelativeContainer` + 约束尺寸 | 已废弃 | 百分比相对布局 |

## 2.2.1 RelativeLayout → RelativeContainer 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:gravity` | 无直接对应 | flags → 需自定义实现 | Android: `android:gravity="center"`<br/>HarmonyOS: 需自定义实现 |

## 2.2.2 RelativeLayout 属性映射统计

| 映射类型 | 数量 | 占比 |
|---|---|---|
| 直接映射 | 0 | ~0% |
| 需类型转换 | 0 | ~0% |
| 需组合实现 | 17 | ~100% |
| 无直接对应 | 0 | ~0% |
| **总计** | **17** | **100%** |

## 2.3 帧布局

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| FrameLayout | `android.widget.FrameLayout` | `Stack` | 直接映射 | 帧布局 |
| DialerFilter | `android.widget.DialerFilter` | 自定义组合 | 需业务实现 | 拨号过滤器 |
| TwoLineListItem | `android.widget.TwoLineListItem` | `Column` + 2个 `Text` | 已废弃 | 双行列表项 |

## 2.3.1 FrameLayout → Stack 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:foreground` | 无直接对应 | drawable → 顶层组件 | Android: `android:foreground="@drawable/overlay"`<br/>HarmonyOS: 在 Stack 顶层添加 Image/Color 组件 |
| `android:measureAllChildren` | 无直接对应 | boolean → 需自定义实现 | Android: `android:measureAllChildren="true"`<br/>HarmonyOS: 需自定义实现 |
| `android:layout_gravity` | `.align()` | flags → Alignment | Android: `android:layout_gravity="center"`<br/>HarmonyOS: `.align(Alignment.Center)`<br/>Android: `android:layout_gravity="top"`<br/>HarmonyOS: `.align(Alignment.Top)`<br/>Android: `android:layout_gravity="bottom"`<br/>HarmonyOS: `.align(Alignment.Bottom)`<br/>Android: `android:layout_gravity="left"`<br/>HarmonyOS: `.align(Alignment.Start)`<br/>Android: `android:layout_gravity="right"`<br/>HarmonyOS: `.align(Alignment.End)`<br/>Android: `android:layout_gravity="center_horizontal"`<br/>HarmonyOS: `.align(Alignment.Center)`<br/>Android: `android:layout_gravity="center_vertical"`<br/>HarmonyOS: `.align(Alignment.Center)` |

## 2.3.2 FrameLayout 属性映射统计

| 映射类型 | 数量 | 占比 |
|---|---|---|
| 需类型转换 | 1 | ~6% |
| 需组合实现 | 14 | ~88% |
| 无直接对应 | 1 | ~6% |
| **总计** | **16** | **100%** |

## 2.4 网格与表格布局

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| GridLayout | `android.widget.GridLayout` | `GridRow` + `GridCol` | 栅格系统 | 网格布局 |
| TableLayout | `android.widget.TableLayout` | `Grid` | 自定义表格结构 | 表格布局 |
| GridView | `android.widget.GridView` | `Grid` + `LazyForEach` | 高性能网格 | 网格视图（已废弃） |

## 2.4.1 GridLayout → GridRow/GridCol 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:rowCount` | 无直接对应 | int → 自动计算 | Android: `android:rowCount="2"`<br/>HarmonyOS: 自动根据 GridRow 数量计算 |
| `android:orientation` | 无直接对应 | enum → 布局方向 | Android: `android:orientation="horizontal"`<br/>HarmonyOS: 使用`GridRow/GridCol` 嵌套结构 |
| `android:useDefaultMargins` | 无直接对应 | boolean → 需自定义实现 | Android: `android:useDefaultMargins="true"`<br/>HarmonyOS: 需自定义实现 |
| `android:alignmentMode` | 无直接对应 | enum → 需自定义实现 | Android: `android:alignmentMode="alignBounds"`<br/>HarmonyOS: 需自定义实现 |
| `android:columnOrderPreserved` | 无直接对应 | boolean → 需自定义实现 | Android: `android:columnOrderPreserved="true"`<br/>HarmonyOS: 需自定义实现 |
| `android:rowOrderPreserved` | 无直接对应 | boolean → 需自定义实现 | Android: `android:rowOrderPreserved="true"`<br/>HarmonyOS: 需自定义实现 |
| `android:layout_column` | 无直接对应 | int → GridCol 位置 | Android: `android:layout_column="1"`<br/>HarmonyOS: 通过`GridCol` 位置确定 |
| `android:layout_row` | 无直接对应 | int → GridRow 位置 | Android: `android:layout_row="1"`<br/>HarmonyOS: 通过`GridRow` 位置确定 |
| `android:layout_rowSpan` | 无直接对应 | int → 需嵌套 GridRow | Android: `android:layout_rowSpan="2"`<br/>HarmonyOS: 需嵌套`GridRow` 实现 |
| `android:layout_gravity` | `.align()` / `.justify()` | flags → Alignment | Android: `android:layout_gravity="center"`<br/>HarmonyOS: `.align(Alignment.Center)`<br/>Android: `android:layout_gravity="top"`<br/>HarmonyOS: `.align(Alignment.Top)`<br/>Android: `android:layout_gravity="bottom"`<br/>HarmonyOS: `.align(Alignment.Bottom)`<br/>Android: `android:layout_gravity="left"`<br/>HarmonyOS: `.align(Alignment.Start)`<br/>Android: `android:layout_gravity="right"`<br/>HarmonyOS: `.align(Alignment.End)`<br/>Android: `android:layout_gravity="center_horizontal"`<br/>HarmonyOS: `.align(Alignment.Center)`<br/>Android: `android:layout_gravity="center_vertical"`<br/>HarmonyOS: `.align(Alignment.Center)` |

## 2.4.2 GridLayout 属性映射统计

| 映射类型 | 数量 | 占比 |
|---|---|---|
| 直接映射 | 2 | ~10% |
| 需类型转换 | 4 | ~20% |
| 需组合实现 | 10 | ~50% |
| 无直接对应 | 4 | ~20% |
| **总计** | **20** | **100%** |

## 2.5 约束布局 (ConstraintLayout)

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| ConstraintLayout | `androidx.constraintlayout.widget.ConstraintLayout` | `RelativeContainer` | 部分对应 | 约束布局 |
| ConstraintSet | `androidx.constraintlayout.widget.ConstraintSet` | 自定义状态管理 | 动态配置 | 约束集合 |
| Guideline | `androidx.constraintlayout.widget.Guideline` | 暂无直接对应 | 辅助 Absolute 定位 | 辅助线 |
| Barrier | `androidx.constraintlayout.widget.Barrier` | 暂无直接对应 | 手动计算位置 | 屏障 |
| Group | `androidx.constraintlayout.widget.Group` | 暂无直接对应 | 批量操作 | 组件组 |
| Placeholder | `androidx.constraintlayout.widget.Placeholder` | 暂无直接对应 | 动态替换 | 占位符 |
| Layer | `androidx.constraintlayout.helper.widget.Layer` | `Stack` | 组合其他容器 | 图层 |
| Flow | `androidx.constraintlayout.helper.widget.Flow` | `Flex` | 流式布局 | 流式布局辅助 |
| Grid | `androidx.constraintlayout.helper.widget.Grid` | `GridRow` + `GridCol` | 栅格系统 | 网格辅助 |
| Carousel | `androidx.constraintlayout.helper.widget.Carousel` | `Swiper` | 轮播容器 | 轮播辅助 |
| MotionLayout | `androidx.constraintlayout.motion.motion.widget.MotionLayout` | 动画 API 组合 | animateTo + transition | 动画布局 |

## 2.5.1 ConstraintLayout → RelativeContainer 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:layout_constraintWidth_default` | 无直接对应 | enum → 需自定义实现 | Android: `android:layout_constraintWidth_default="spread"`<br/>HarmonyOS: 需自定义实现 |
| `android:layout_constraintHeight_default` | 无直接对应 | enum → 需自定义实现 | Android: `android:layout_constraintHeight_default="spread"`<br/>HarmonyOS: 需自定义实现 |
| `android:layout_constraintDimensionRatio` | 无直接对应 | string → 需自定义实现 | Android: `android:layout_constraintDimensionRatio="16:9"`<br/>HarmonyOS: 需自定义实现 |
| `android:layout_constraintHorizontal_bias` | 无直接对应 | float → 需自定义实现 | Android: `android:layout_constraintHorizontal_bias="0.5"`<br/>HarmonyOS: 需自定义实现 |
| `android:layout_constraintVertical_bias` | 无直接对应 | float → 需自定义实现 | Android: `android:layout_constraintVertical_bias="0.5"`<br/>HarmonyOS: 需自定义实现 |
| `android:layout_constraintHorizontal_chainStyle` | 无直接对应 | enum → 需自定义实现 | Android: `android:layout_constraintHorizontal_chainStyle="spread"`<br/>HarmonyOS: 需自定义实现 |
| `android:layout_constraintVertical_chainStyle` | 无直接对应 | enum → 需自定义实现 | Android: `android:layout_constraintVertical_chainStyle="spread"`<br/>HarmonyOS: 需自定义实现 |
| `android:layout_constraintCircle` | 无直接对应 | reference → 需自定义实现 | Android: `android:layout_constraintCircle="@id/center"`<br/>HarmonyOS: 需自定义实现 |
| `android:layout_constraintCircleRadius` | 无直接对应 | dimension → 需自定义实现 | Android: `android:layout_constraintCircleRadius="100dp"`<br/>HarmonyOS: 需自定义实现 |
| `android:layout_constraintCircleAngle` | 无直接对应 | float → 需自定义实现 | Android: `android:layout_constraintCircleAngle="45"`<br/>HarmonyOS: 需自定义实现 |

## 2.5.2 ConstraintLayout 辅助组件属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:orientation` | 无直接对应 | enum → 需自定义实现 | Android: `android:orientation="horizontal"`<br/>HarmonyOS: 需自定义实现 |
| `android:layout_constraintGuide_begin` | 无直接对应 | dimension → 需自定义实现 | Android: `android:layout_constraintGuide_begin="100dp"`<br/>HarmonyOS: 需自定义实现 |
| `android:layout_constraintGuide_end` | 无直接对应 | dimension → 需自定义实现 | Android: `android:layout_constraintGuide_end="100dp"`<br/>HarmonyOS: 需自定义实现 |
| `android:layout_constraintGuide_percent` | 无直接对应 | float → 需自定义实现 | Android: `android:layout_constraintGuide_percent="0.5"`<br/>HarmonyOS: 需自定义实现 |
| `android:id` | `.id()` | reference → string | Android: `android:id="@+id/barrier"`<br/>HarmonyOS: `.id('barrier')` |
| `app:barrierDirection` | 无直接对应 | enum → 需自定义实现 | Android: `app:barrierDirection="top"`<br/>HarmonyOS: 需自定义实现 |
| `app:constraint_referenced_ids` | 无直接对应 | id list → 需自定义实现 | Android: `app:constraint_referenced_ids="@id/view1,@id/view2"`<br/>HarmonyOS: 需自定义实现 |
| `android:id` | `.id()` | reference) → string | Android: `android:id="@+id/group"`<br/>HarmonyOS: `.id('group')` |
| `android:visibility` | `.visibility()` | enum → Visibility | Android: `android:visibility="gone"`<br/>HarmonyOS: `.visibility(Visibility.None)` |
| `android:id` | `.id()` | reference → string | Android: `android:id="@+id/placeholder"`<br/>HarmonyOS: `.id('placeholder')` |
| `android:content` | 无直接对应 | reference → 需自定义实现 | Android: `android:content="@id/view"`<br/>HarmonyOS: 需自定义实现 |
| `android:emptyVisibility` | `.visibility()` | enum → Visibility | Android: `android:emptyVisibility="gone"`<br/>HarmonyOS: `.visibility(Visibility.None)` |
| `android:id` | `.id()` | reference → string | Android: `android:id="@+id/layer"`<br/>HarmonyOS: `.id('layer')` |
| `android:id` | `.id()` | reference → string | Android: `android:id="@+id/flow"`<br/>HarmonyOS: `.id('flow')` |
| `app:flow_wrapMode` | 无直接对应 | enum → 需自定义实现 | Android: `app:flow_wrapMode="none"`<br/>HarmonyOS: 需自定义实现 |
| `app:flow_horizontalStyle` | 无直接对应 | enum → 需自定义实现 | Android: `app:flow_horizontalStyle="spread"`<br/>HarmonyOS: 需自定义实现 |
| `app:flow_verticalStyle` | 无直接对应 | enum → 需自定义实现 | Android: `app:flow_verticalStyle="spread"`<br/>HarmonyOS: 需自定义实现 |
| `app`flow_horizontalGap` | 无直接对应 | dimension → 需自定义实现 | Android: `app:flow_horizontalGap="8dp"`<br/>HarmonyOS: 需自定义实现 |
| `app:flow_verticalGap` | 无直接对应 | dimension → 需自定义实现 | Android: `app:flow_verticalGap="8dp"`<br/>HarmonyOS: 需自定义实现 |
| `app:flow_maxElementsWrap` | 无直接对应 | int → 需自定义实现 | Android: `app:flow_maxElementsWrap="3"`<br/>HarmonyOS: 需自定义实现 |
| `app:flow_firstHorizontalStyle` | 无直接对应 | enum → 需自定义实现 | Android: `app:flow_firstHorizontalStyle="spread"`<br/>HarmonyOS: 需自定义实现 |
| `app:flow_firstVerticalStyle` | 无直接对应 | enum → 需自定义实现 | Android: `app:flow_firstVerticalStyle="spread"`<br/>HarmonyOS: 需自定义实现 |
| `app:flow_lastHorizontalStyle` | 无直接对应 | enum → 需自定义实现 | Android: `app:flow_lastHorizontalStyle="spread"`<br/>HarmonyOS: 需自定义实现 |
| `app:flow_lastVerticalStyle` | 无直接对应 | enum → 需自定义实现 | Android: `app:flow_lastVerticalStyle="spread"`<br/>HarmonyOS: 需自定义实现 |
| `android:id` | `.id()` | reference → string | Android: `android:id="@+id/grid"`<br/>HarmonyOS: `.id('grid')` |
| `app:grid_columns` | 无直接对应 | int → 需自定义实现 | Android: `app:grid_columns="3"`<br/>HarmonyOS: 需自定义实现 |
| `app:grid_rows` | 无直接对应 | int → 需自定义实现 | Android: `app:grid_rows="2"`<br/>HarmonyOS: 需自定义实现 |
| `app:grid_columnWeights` | 无直接对应 | string → 需自定义实现 | Android: `app:grid_columnWeights="1,2,1"`<br/>HarmonyOS: 需自定义实现 |
| `app:grid_rowWeights` | 无直接对应 | string → 需自定义实现 | Android: `app:grid_rowWeights="1,2"`<br/>HarmonyOS: 需自定义实现 |
| `app:grid_horizontalGap` | 无直接对应 | dimension → 需自定义实现 | Android: `app:grid_horizontalGap="8dp"`<br/>HarmonyOS: 需自定义实现 |
| `app:grid_verticalGap` | 无直接对应 | dimension → 需自定义实现 | Android: `app:grid_verticalGap="8dp"`<br/>HarmonyOS: 需自定义实现) |
| `app:grid_useAsMeasurer` | 无直接对应 | boolean → 需自定义实现 | Android: `app:grid_useAsMeasurer="true"`<br/>HarmonyOS: 需自定义实现 |
| `android:id` | `.id()` | reference → string | Android: `android:id="@+id/carousel"`<br/>HarmonyOS: `.id('carousel')` |
| `app:carousel_forwardDirection` | 无直接对应 | enum → 需自定义实现 | Android: `app:carousel_forwardDirection="horizontal"`<br/>HarmonyOS: 需自定义实现 |
| `app:carousel_infinite` | 无直接对应 | boolean → 需自定义实现 | Android: `app:carousel_infinite="true"`<br/>HarmonyOS: 需自定义实现 |
| `app:carousel_previousState` | 无直接对应 | enum → 需自定义实现 | Android: `app:carousel_previousState="first"`<br/>HarmonyOS: 需自定义实现 |
| `app:carousel_nextState` | 无直接对应 | enum) → 需自定义实现 | Android: `app:carousel_nextState="last"`<br/>HarmonyOS: 需自定义实现 |
| `android:layoutDescription` | 无直接对应 | reference → 需自定义实现 | Android: `android:layoutDescription="@xml/motion_scene"`<br/>HarmonyOS: 需自定义实现 |
| `app:showPaths` | 无直接对应 | boolean → 需自定义实现 | Android: `app:showPaths="true"`<br/>HarmonyOS: 需自定义实现 |
| `app:progress` | 无直接对应 | float → 需自定义实现 | Android: `app:progress="0.5"`<br/>HarmonyOS: 需自定义实现 |
| `app:applyMotionScene` | 无直接对应 | boolean → 需自定义实现 | Android: `app:applyMotionScene="true"`<br/>HarmonyOS: 需自定义实现 |

## 2.5.3 ConstraintLayout 属性映射统计

| 映射类型 | 数量 | 占比 |
|---|---|---|
| 直接映射 | 5 | ~5% |
| 需类型转换 | 15 | ~15% |
| 需组合实现 | 80 | ~80% |
| **总计** | **100** | **100%** |

## 2.6 弹性布局

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| FlexboxLayout | `com.google.android.flexbox.FlexboxLayout` | `Flex` | 直接映射 | 弹性盒子布局 |

## 2.6.2 FlexboxLayout 子组件布局属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `app:layout_alignSelf` | `.alignSelf()` | enum → ItemAlign | Android: `app:layout_alignSelf="auto"`<br/>HarmonyOS: `.alignSelf(ItemAlign.Auto)` |
| `app:layout_alignSelf="flex_start"` | `.alignSelf()` | enum → ItemAlign | Android: `app:layout_alignSelf="flex_start"`<br/>HarmonyOS: `.alignSelf(ItemAlign.Start)` |
| `app:layout_alignSelf="flex_end"` | `.alignSelf()` | enum → ItemAlign | Android: `app:layout_alignSelf="flex_end"`<br/>HarmonyOS: `.alignSelf(ItemAlign.End)` |
| `app:layout_alignSelf="center"` | `.alignSelf()` | enum → ItemAlign | Android: `app:layout_alignSelf="center"`<br/>HarmonyOS: `.alignSelf(ItemAlign.Center)` |
| `app:layout_alignSelf="baseline"` | `.alignSelf()` | enum → ItemAlign | Android: `app:layout_alignSelf="baseline"`<br/>HarmonyOS: `.alignSelf(ItemAlign.Baseline)` |
| `app:layout_alignSelf="stretch"` | `.alignSelf()` | enum → ItemAlign | Android: `app:layout_alignSelf="stretch"`<br/>HarmonyOS: `.alignSelf(ItemAlign.Stretch)` |
| `android:layout_gravity` | `.align()` / `.justify()` | flags → Alignment | Android: `android:layout_gravity="center"`<br/>HarmonyOS: `.align(Alignment.Center)`<br/>Android: `android:layout_gravity="center_horizontal"`<br/>HarmonyOS: `.alignItems(HorizontalAlign.Center)`<br/>Android: `android:layout_gravity="center_vertical"`<br/>HarmonyOS: `.justifyContent(FlexAlign.Center)`<br/>Android: `android:layout_gravity="left"`<br/>HarmonyOS: `.alignItems(VerticalAlign.Top)`<br/>Android: `android:layout_gravity="right"``<br/>HarmonyOS: `.alignItems(VerticalAlign.Bottom)`<br/>Android: `android:layout_gravity="center_horizontal"`<br/>HarmonyOS: `.alignItems(HorizontalAlign.Center)`<br/>Android: `android:layout_gravity="start"`<br/>HarmonyOS: `.alignItems(HorizontalAlign.Start)`<br/>Android: `android:layout_gravity="end"`<br/>HarmonyOS: `.alignItems(HorizontalAlign.End)`<br/>Android: `android:layout_gravity="center_vertical"`<br/>HarmonyOS: `.justifyContent(FlexAlign.Center)`<br/>Android: `android:layout_gravity="left"`<br/>HarmonyOS: `.alignItems(VerticalAlign.Top)`<br/>Android: `android:layout_gravity="right"`<br/>HarmonyOS: `.alignItems(VerticalAlign.Bottom)`<br/>Android: `android:layout_gravity="center_horizontal"`<br/>HarmonyOS: `.alignItems(HorizontalAlign.Center)`<br/>Android: `android:layout_gravity="start"`<br/>HarmonyOS: `.alignItems(HorizontalAlign.Start)`<br/>Android: `android:layout_gravity="end"`<br/>HarmonyOS: `.alignItems(VerticalAlign.Bottom)`<br/>Android: `android:layout_gravity="center_vertical"`<br/>HarmonyOS: `.align(Alignment.Center)`<br/>Android: `android:layout_gravity="left"`<br/>HarmonyOS: `.alignItems(VerticalAlign.Top)`<br/>Android: `android:layout_gravity="right"`<br/>HarmonyOS: `.alignItems(VerticalAlign.End)`<br/>Android: `android:layout_gravity="start"`<br/>HarmonyOS: `.alignItems(VerticalAlign.Start)`<br/>Android: `android:layout_gravity="end"`<br/>HarmonyOS: `.alignItems(VerticalAlign.End)`<br/>Android: `android:layout_gravity="center_vertical"`<br/>HarmonyOS: `.align(Alignment.Center)`<```

## 2.6.3 FlexboxLayout 程序化方法映射

| Android 方法 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `setFlexDirection(int)` | 无直接对应 | int → 组件选择 | Android: `flexboxLayout.setFlexDirection(LinearLayout.VERTICAL)`<br/>HarmonyOS: 使用 `Column` 或 `Row` 组件 |
| `getFlexDirection()` | 无直接对应 | void → 组件判断 | Android: `int orientation = flexboxLayout.getFlexDirection()`<br/>HarmonyOS: 根据组件类型判断 |
| `setGravity(int)` | `.justifyContent()` / `.alignItems()` | int → FlexAlign | Android: `flexboxLayout.setGravity(Gravity.CENTER)`<br/>HarmonyOS: `Flex().justifyContent(FlexAlign.Center).alignItems(HorizontalAlign.Center)` |

## 2.6.4 FlexboxLayout 属性映射统计

| 映射类型 | 数量 | 占比 |
|---|---|---|
| 直接映射 | 6 | ~15% |
| 需类型转换 | 4 | ~25% |
| 需组合实现 | 8 | ~50% |
| 无直接对应 | 5 | ~14% |

## 2.7 协调布局

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| CoordinatorLayout | `androidx.coordinatorlayout.widget.CoordinatorLayout` | 自定义组合 | 需业务实现 | 协调布局 |
| AppBarLayout | `com.google.android.material.appbar.AppBarLayout` | 自定义组合 | Column + 手势 | 应用栏布局 |
| CollapsingToolbarLayout | `com.google.android.material.appbar.CollapsingToolbarLayout` | 自定义组合 | Column + 动画 | 折叠工具栏布局 |

## 2.8 抽屉布局

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| DrawerLayout | `androidx.drawerlayout.widget.DrawerLayout` | `Sheet` / 自定义 | 侧滑抽屉 | 抽屉布局 |
| SlidingPaneLayout | `androidx.slidingpanelayout.widget.SlidingPaneLayout` | 自定义组合 | Panel + 动画 | 滑动面板布局 |

## 2.9 刷新布局

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| SwipeRefreshLayout | `androidx.swiperefreshlayout.widget.SwipeRefreshLayout` | `Refresh` | 直接映射 | 下拉刷新布局 |

## 3.1 列表视图

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| ListView | `android.widget.ListView` | `List` | 高性能列表 | 列表视图（已废弃） |
| ExpandableListView | `android.widget.ExpandableListView` | `List` + `ListItemGroup` | 配合展开逻辑 | 可展开列表视图 |
| ListPopupWindow | `android.widget.ListPopupWindow` | `Popup` + `List` | 组合实现 | 列表弹出窗口 |

## 3.2 RecyclerView 系列

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| RecyclerView | `androidx.recyclerview.widget.RecyclerView` | `List` | 配合 LazyForEach | 高性能列表视图 |
| RecyclerView.Adapter | `androidx.recyclerview.widget.RecyclerView.Adapter` | `LazyForEach` | 数据源管理 | 列表适配器 |
| RecyclerView.ViewHolder | `androidx.recyclerview.widget.RecyclerView.ViewHolder` | `ListItem` | 列表项组件 | 列表项持有者 |
| LinearLayoutManager | `androidx.recyclerview.widget.LinearLayoutManager` | `List` | listDirection 配置 | 线性布局管理器 |
| GridLayoutManager | `androidx.recyclerview.widget.GridLayoutManager` | `Grid` | 网格布局 | 网格布局管理器 |
| StaggeredGridLayoutManager | `androidx.recyclerview.widget.StaggeredGridLayoutManager` | `WaterFlow` | 瀑布流布局 | 瀑布流布局管理器 |
| ItemTouchHelper | `androidx.recyclerview.widget.ItemTouchHelper` | 拖拽 API | Drag + Drop | 列表项触摸辅助 |
| SnapHelper | `androidx.recyclerview.widget.SnapHelper` | 自定义对齐逻辑 | 手势实现 | 对齐辅助 |
| LinearSnapHelper | `androidx.recyclerview.widget.LinearSnapHelper` | 自定义对齐逻辑 | Swiper 配合 | 线性对齐辅助 |
| PagerSnapHelper | `androidx.recyclerview.widget.PagerSnapHelper` | `Swiper` | 轮播容器 | 分页对齐辅助 |

## 3.3 适配器视图基类

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| AdapterView | `android.widget.AdapterView` | 基础架构概念 | 适配器视图基类 | 适配器视图基类 |
| AdapterViewAnimator | `android.widget.AdapterViewAnimator` | 自定义动画组件 | transition | 适配器视图动画器 |
| AdapterViewFlipper | `android.widget.AdapterViewFlipper` | `Swiper` | 轮播切换 | 适配器视图翻转器 |
| StackView | `android.widget.StackView` | `Stack` | 堆叠布局 | 堆栈视图 |

## 四、切换与翻页组件映射

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| ViewPager | `androidx.viewpager.widget.ViewPager` | `Swiper` | 轮播容器 | 页面切换器（已废弃） |
| ViewPager2 | `androidx.viewpager2.widget.ViewPager2` | `Swiper` | 轮播容器 | 页面切换器 |
| TabHost | `android.widget.TabHost` | `Tabs` + `TabContent` | 已废弃 | 标签页主机（已废弃） |
| TabWidget | `android.widget.TabWidget` | `Tabs` | 已废弃 | 标签页组件（已废弃） |
| ViewFlipper | `android.widget.ViewFlipper` | `Swiper` | 轮播切换 | 视图翻转器 |
| ViewSwitcher | `android.widget.ViewSwitcher` | `Swiper` | 轮播切换 | 视图切换器 |
| ImageSwitcher | `android.widget.ImageSwitcher` | `Swiper` + `Image` | 配合 Image | 图片切换器 |
| TextSwitcher | `android.widget.TextSwitcher` | `Swiper` + `Text` | 配合 Text | 文本切换器 |

## 5.1 Material 按钮

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| MaterialButton | `com.google.android.material.button.MaterialButton` | `Button` | 配置样式 | Material 按钮 |
| IconButton | `com.google.android.material.button.MaterialButton` | `Button` + 图标 | 组合实现 | 图标按钮 |
| SplitButton | `com.google.android.material.button.MaterialButtonGroup` | `Row` + 2个 `Button` | 组合实现 | 分割按钮 |

## 5.2 Material 文本输入

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| TextInputLayout | `com.google.android.material.textfield.TextInputLayout` | `Column` + `TextInput` + 样式 | 组合实现 | 文本输入布局 |
| TextInputEditText | `com.google.android.material.textfield.TextInputEditText` | `TextInput` | 配置样式 | 文本输入框 |
| ExposedDropdownMenu | `com.google.android.material.textfield.MaterialAutoCompleteTextView` | `Select` | 下拉选择 | 暴露下拉菜单 |

## 5.3 Material 卡片

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| CardView | `androidx.cardview.widget.CardView` | `Column` + 样式 | borderRadius + shadow | 卡片视图 |
| MaterialCardView | `com.google.android.material.card.MaterialCardView` | `Column` + 样式 | borderRadius + shadow | Material 卡片 |

## 5.4 Material 底部组件

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| BottomNavigationView | `com.google.android.material.bottomnavigation.BottomNavigationView` | `Tabs` | 配合路由 | 底部导航 |
| BottomSheetDialog | `com.google.android.material.bottomsheet.BottomSheetDialog` | `Sheet` | 底部抽屉 | 底部抽屉对话框 |
| BottomSheetDialogFragment | `com.google.android.material.bottomsheet.BottomSheetDialogFragment` | `Sheet` | 配合路由 | 底部抽屉片段 |
| BottomSheetBehavior | `com.google.android.material.bottomsheet.BottomSheetBehavior` | `Sheet` | 配置行为 | 底部抽屉行为 |

## 5.5 Material 导航组件

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| NavigationView | `com.google.android.material.navigation.NavigationView` | 自定义组合 | Column + 列表 | 导航视图 |
| NavigationRailView | `com.google.android.material.navigationrail.NavigationRailView` | 自定义组合 | Column + 垂直列表 | 导航栏 |
| TabLayout | `com.google.android.material.tabs.TabLayout` | `Tabs` | 直接映射 | 标签页布局 |
| TabItem | `com.google.android.material.tabs.TabItem` | `TabContent` | 配合 Tabs | 标签页项 |

## 5.6 Material 浮动组件

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| FloatingActionButton | `com.google.android.material.floatingactionbutton.FloatingActionButton` | `Button` + 样式 | 圆形 + 阴影 | 浮动操作按钮 |
| ExtendedFloatingActionButton | `com.google.android.material.floatingactionbutton.ExtendedFloatingActionButton` | `Button` + 样式 | 长按钮 | 扩展浮动按钮 |
| SpeedDial | `com.google.android.material.floatingactionbutton.FloatingActionButton` | 自定义组合 | 多个 FAB | 快捷拨号（组合实现） |

## 5.7 Material 对话框

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| AlertDialog | `androidx.appcompat.app.AlertDialog` | `AlertDialog` | 直接映射 | 警告对话框 |
| MaterialAlertDialogBuilder | `com.google.android.material.dialog.MaterialAlertDialogBuilder` | `AlertDialog` | 配置 Material 样式 | Material 对话框构建器 |
| DatePickerDialog | `android.app.DatePickerDialog` | `DatePickerDialog` | 直接映射 | 日期选择对话框 |
| TimePickerDialog | `android.app.TimePickerDialog` | `TimePickerDialog` | 直接映射 | 时间选择对话框 |
| ProgressDialog | `android.app.ProgressDialog` | `LoadingDialog` | 已废弃 | 进度对话框（已废弃） |

## 5.8 Material 提示组件

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| Snackbar | `com.google.android.material.snackbar.Snackbar` | 自定义组合 | Toast + 样式 | 快速提示条 |
| Toast | `android.widget.Toast` | `prompt.showToast()` | API 调用 | 吐司提示 |
| Tooltip | `com.google.android.material.tooltip.TooltipDrawable` | 暂无直接对应 | 自定义 Popup | 工具提示 |

## 5.9 Material 菜单组件

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| PopupMenu | `android.widget.PopupMenu` | `Menu` / `BindMenu` | 直接映射 | 弹出菜单 |
| PopupWindow | `android.widget.PopupWindow` | `Popup` | 直接映射 | 弹出窗口 |
| DropdownMenu | `com.google.android.material.menu.MaterialMenuView` | `Select` | 下拉选择 | 下拉菜单 |

## 5.11 Material 滑块与范围

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| Slider | `com.google.android.material.slider.Slider` | `Slider` | 直接映射 | 滑块 |
| RangeSlider | `com.google.android.material.slider.RangeSlider` | 暂无直接对应 | 自定义双 Slider | 范围滑块 |

## 5.12 Material Chips

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| Chip | `com.google.android.material.chip.Chip` | 自定义组合 | Row + 样式 | 芯片标签 |
| ChipGroup | `com.google.android.material.chip.ChipGroup` | `CheckboxGroup` / `Flex` | 配合 Chip | 芯片组 |
| ChipDrawable | `com.google.android.material.chip.ChipDrawable` | 自定义样式 | @Styles | 芯片绘制 |

## 5.13 Material 顶部应用栏

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| Toolbar | `androidx.appcompat.widget.Toolbar` | 自定义组合 | Row + 按钮 | 工具栏 |
| MaterialToolbar | `com.google.android.material.appbar.MaterialToolbar` | 自定义组合 | Row + 样式 | Material 工具栏 |
| SearchBar | `com.google.android.material.search.SearchBar` | `Search` | 配置样式 | 搜索栏 |
| SearchView | `com.google.android.material.search.SearchView` | `Search` | 配置样式 | 搜索视图 |

## 5.14 Material 骨架屏

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| ShimmerFrameLayout | `com.facebook.shimmer.ShimmerFrameLayout` | 暂无直接对应 | 自定义动画 | 骨架屏动画（Facebook） |
| SkeletonLayout | 第三方库 | 暂无直接对应 | 自定义加载占位 | 骨架屏布局 |

## 6.1 Compose 基础组件

| Android Compose | 函数名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| Text | `Text()` | `Text` | 直接映射 | 文本显示 |
| TextField | `TextField()` / `OutlinedTextField()` | `TextInput` | 配置样式 | 文本输入框 |
| BasicTextField | `BasicTextField()` | `TextInput` | 基础配置 | 基础文本输入 |
| Button | `Button()` | `Button` | 直接映射 | 按钮 |
| IconButton | `IconButton()` | `Button` + 图标 | 组合实现 | 图标按钮 |
| Icon | `Icon()` | `SymbolGlyph` / `Image` | 系统图标或图片 | 图标 |
| Image | `Image()` | `Image` | 直接映射 | 图片 |
| Checkbox | `Checkbox()` | `Checkbox` | 直接映射 | 复选框 |
| RadioButton | `RadioButton()` | `Radio` | 配合容器 | 单选按钮 |
| Switch | `Switch()` | `Toggle` (Switch) | 直接映射 | 开关 |
| Slider | `Slider()` | `Slider` | 直接映射 | 滑块 |
| RangeSlider | `RangeSlider()` | 暂无直接对应 | 自定义双 Slider | 范围滑块 |

## 6.2 Compose 布局组件

| Android Compose | 函数名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| Column | `Column()` | `Column` | 直接映射 | 垂直线性布局 |
| Row | `Row()` | `Row` | 直接映射 | 水平线性布局 |
| Box | `Box()` | `Stack` | 直接映射 | 堆叠布局 |
| ConstraintLayout | `ConstraintLayout()` | `RelativeContainer` | 部分对应 | 约束布局 |
| FlowRow | `FlowRow()` | `Flex` (direction: Row) | 流式行布局 | 流式行布局 |
| FlowColumn | `FlowColumn()` | `Flex` (direction: Column) | 流式列布局 | 流式列布局 |
| LazyColumn | `LazyColumn()` | `List` (listDirection: Axis.Vertical) | 配合 LazyForEach | 懒加载垂直列表 |
| LazyRow | `LazyRow()` | `List` (listDirection: Axis.Horizontal) | 配合 LazyForEach | 懒加载水平列表 |
| LazyVerticalGrid | `LazyVerticalGrid()` | `Grid` + LazyForEach | 网格懒加载 | 懒加载垂直网格 |
| LazyHorizontalGrid | `LazyHorizontalGrid()` | `Grid` + LazyForEach | 网格懒加载 | 懒加载水平网格 |
| GridLayout | `GridLayout()` | `GridRow` + `GridCol` | 栅格系统 | 网格布局 |

## 6.3 Compose Material 3 组件

| Android Compose | 函数名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| Card | `Card()` / `ElevatedCard()` / `OutlinedCard()` | `Column` + 样式 | 卡片 |
| FloatingActionButton | `FloatingActionButton()` / `ExtendedFloatingActionButton()` | `Button` + 样式 | 浮动按钮 |
| Chip | `Chip()` / `InputChip()` / `FilterChip()` / `SuggestionChip()` | 自定义组合 | Row + 样式 | 芯片 |
| NavigationBar | `NavigationBar()` | `Tabs` | 配合路由 | 底部导航栏 |
| NavigationRail | `NavigationRail()` | 自定义组合 | 垂直导航 | 侧边导航栏 |
| NavigationDrawer | `ModalNavigationDrawer()` | `Sheet` / 自定义 | 导航抽屉 | 模态导航抽屉 |
| TabRow | `TabRow()` / `ScrollableTabRow()` | `Tabs` | 直接映射 | 标签页行 |
| BottomSheet | `BottomSheetScaffold()` | `Sheet` | 直接映射 | 底部抽屉 |
| Snackbar | `Snackbar()` / `SnackbarHost()` | 自定义组合 | Toast + 样式 | 快速提示 |
| TopAppBar | `TopAppBar()` / `CenterAlignedTopAppBar()` / `MediumTopAppBar()` / `LargeTopAppBar()` | 自定义组合 | Row + 样式 | 顶部应用栏 |
| AlertDialog | `AlertDialog()` | `AlertDialog` | 直接映射 | 警告对话框 |
| DatePicker | `DatePicker()` | `DatePicker` | 直接映射 | 日期选择器 |
| ProgressIndicator | `CircularProgressIndicator()` / `LinearProgressIndicator()` | `Progress` | 配置类型 | 进度指示器 |
| PullRefresh | `PullRefreshIndicator()` | `Refresh` | 直接映射 | 下拉刷新 |
| SwipeToDismiss | `SwipeToDismiss()` | 暂无直接对应 | 拖拽 API + 状态 | 滑动删除 |

## 6.4 Compose 动画组件

| Android Compose | 函数名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| AnimatedVisibility | `AnimatedVisibility()` | `transition` + `animateTo` | 动画可见性 |
| AnimatedContent | `AnimatedContent()` | `transition` + `animateTo` | 动画内容切换 |
| Crossfade | `Crossfade()` | `animateTo` (opacity) | 淡入淡出 |
| animateAsState | `animate*AsState()` | `animateTo` | 状态动画 |
| AnimatedValue | `animateFloatAsState()` 等 | `animateTo` | 值动画 |

## 7.1 网页视图

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| WebView | `android.webkit.WebView` | `Web` | 直接映射 | 网页视图 |

## 7.2 表面视图

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| SurfaceView | `android.view.SurfaceView` | `XComponent` | OpenGL 渲染 | 表面视图（独立绘图线程） |
| TextureView | `android.view.TextureView` | `XComponent` | 原生渲染 | 纹理视图（支持动画变换） |
| GLSurfaceView | `android.opengl.GLSurfaceView` | `XComponent` | OpenGL 渲染 | OpenGL 表面视图 |

## 7.3 自定义组件

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| View | `android.view.View` | `@Component` | 自定义组件 | 视图基类 |
| ViewGroup | `android.view.ViewGroup` | 容器组件 | Row/Column/Stack 等 | 视图组基类 |

## 7.4 通知组件

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| RemoteViews | `android.widget.RemoteViews` | 暂无直接对应 | 通知 API | 远程视图（用于通知、桌面小部件） |
| AppWidgetHostView | `android.appwidget.AppWidgetHostView` | 暂无直接对应 | 桌面小部件 API | 应用小部件宿主视图 |

## 8.1 视图辅助

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| ViewStub | `android.view.ViewStub` | 暂无直接对应 | 条件渲染 + Lazy | 延迟加载视图 |
| ViewOutlineProvider | `android.view.ViewOutlineProvider` | 暂无直接对应 | clipShape API | 视图轮廓提供者 |

## 8.2 手势组件

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| GestureDetector | `android.view.GestureDetector` | 手势 API 组合 | TapGesture/PanGesture 等 | 手势检测器 |
| ScaleGestureDetector | `android.view.ScaleGestureDetector` | `PinchGesture` | 直接映射 | 缩放手势检测器 |

## 9.1 尺寸属性

| Android XML | HarmonyOS | 说明 | 代码示例对比 |
|---|---|---|---|
| layout_weight | layoutWeight | 布局权重 | Android: `android:layout_weight="1"`<br/>HarmonyOS: `Component().layoutWeight(1)` |

## 9.3 对齐与权重

| Android XML | HarmonyOS | 说明 | 代码示例对比 |
|---|---|---|---|
| layout_gravity | align / alignSelf | 对齐方式 | Android: `android:layout_gravity="center"`<br/>HarmonyOS: `Component().align(Alignment.Center)` |
| gravity | textAlign | 文本对齐 | Android: `android:gravity="center"`<br/>HarmonyOS: `Text().textAlign(TextAlign.Center)` |
| layout_weight | layoutWeight | 权重 | Android: `android:layout_weight="1"`<br/>HarmonyOS: `Component().layoutWeight(1)` |

## 9.4 显示属性

| Android XML | HarmonyOS | 说明 | 代码示例对比 |
|---|---|---|---|
| visibility | visibility | 可见性 | Android: `android:visibility="gone"`<br/>HarmonyOS: `Component().visibility(Visibility.None)` |
| alpha | opacity | 透明度 | Android: `android:alpha="0.5"`<br/>HarmonyOS: `Component().opacity(0.5)` |
| foreground | 无直接对应 | 前景图 | Android: `android:foreground`<br/>HarmonyOS: 无直接对应，需组合实现 |

## 9.6 变换属性

| Android XML | HarmonyOS | 说明 | 代码示例对比 |
|---|---|---|---|
| pivotX / pivotY | 无直接对应 | 旋转中心点 | Android: `android:pivotX="0.5"`<br/>HarmonyOS: 无直接对应 |

## 9.7 交互属性

| Android XML | HarmonyOS | 说明 | 代码示例对比 |
|---|---|---|---|
| clickable | enabled / enabled | 是否可点击 | Android: `android:clickable="true"`<br/>HarmonyOS: `Component().enabled(true)` |
| focusable | focusable | 是否可获取焦点 | Android: `android:focusable="true"`<br/>HarmonyOS: `Component().focusable(true)` |
| clickable | enabled / enabled | 是否可交互 | Android: `android:clickable="true"`<br/>HarmonyOS: `Component().enabled(true)` |

## 十、未找到直接对应方案的 Android 组件

| Android 组件 | 类名 | HarmonyOS 替代方案 | 难度等级 | 说明 |
|---|---|---|---|---|
| **ConstraintLayout 辅助组件** |  |  |  |  |
| Guideline | `androidx.constraintlayout.widget.Guideline` | 借助 Absolute 定位 | 中等 | 需手动计算和约束 |
| Barrier | `androidx.constraintlayout.widget.Barrier` | 手动计算位置 | 中等 | 需监听子组件尺寸变化 |
| Group | `androidx.constraintlayout.widget.Group` | 批量操作逻辑 | 简单 | 需要手动管理引用 |
| Placeholder | `androidx.constraintlayout.widget.Placeholder` | 动态替换 | 中等 | 需要状态管理 |
| **Material 3 特殊组件** |  |  |  |  |
| RangeSlider | `com.google.android.material.slider.RangeSlider` | 自定义双 Slider | 中等 | 需同步两个 Slider 状态 |
| ShimmerFrameLayout | `com.facebook.shimmer.ShimmerFrameLayout` | 自定义动画 | 简单 | 使用 animateTo + opacity |
| Tooltip | `com.google.android.material.tooltip.TooltipDrawable` | 自定义 Popup | 中等 | 长按触发 Popup |
| Chip | `com.google.android.material.chip.Chip` | 自定义组合 | 简单 | Row + 样式 + 点击逻辑 |
| **协调布局组件** |  |  |  |  |
| CoordinatorLayout | `androidx.coordinatorlayout.widget.CoordinatorLayout` | 自定义组合 | 困难 | 需要复杂的嵌套滚动协调 |
| AppBarLayout | `com.google.android.material.appbar.AppBarLayout` | 自定义组合 | 中等 | 需要滚动联动逻辑 |
| CollapsingToolbarLayout | `com.google.android.material.appbar.CollapsingToolbarLayout` | 自定义组合 | 困难 | 需要滚动高度计算 + 动画 |
| **抽屉布局** |  |  |  |  |
| DrawerLayout | `androidx.drawerlayout.widget.DrawerLayout` | Sheet / 自定义 | 中等 | 侧滑手势需要自定义 |
| SlidingPaneLayout | `androidx.slidingpanelayout.widget.SlidingPaneLayout` | 自定义组合 | 中等 | Panel + 动画 + 滑动手势 |
| **通知与小部件** |  |  |  |  |
| RemoteViews | `android.widget.RemoteViews` | 通知 Kit | 困难 | 桌面小部件暂不支持 |
| AppWidgetHostView | `android.appwidget.AppWidgetHostView` | 暂不支持 | 不可行 | HarmonyOS 没有桌面小部件系统 |
| **Jetpack Compose 特有** |  |  |  |  |
| SwipeToDismiss | `SwipeToDismiss()` | 拖拽 API + 状态 | 中等 | 需要配合 PanGesture + 状态管理 |
| **其他特殊组件** |  |  |  |  |
| DialerFilter | `android.widget.DialerFilter` | 自定义业务组件 | 中等 | 需要具体的拨号逻辑 |
| ViewStub | `android.view.ViewStub` | 条件渲染 + Lazy | 简单 | 使用 if/else + LazyForEach |
| ViewOutlineProvider | `android.view.ViewOutlineProvider` | clipShape API | 中等 | 使用通用属性中的裁剪 |
| MotionLayout | `androidx.constraintlayout.motion.widget.MotionLayout` | 动画 API 组合 | 困难 | animateTo + transition + 状态管理 |
