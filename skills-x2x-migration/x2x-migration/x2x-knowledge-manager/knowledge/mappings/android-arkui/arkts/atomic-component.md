# Android → ArkUI · 组件 · ArkTS 差异

候选映射。逐项验证当前 SDK 的语言绑定、可用版本、参数、事件和副作用。

结合[共用语义](../atomic-component.md)查阅。相同概念在不同语言中的构造与回调写法可能不同。

## 1.1.1 TextView → Text 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:hint` | `.placeholder()` | String | Android: `android:hint="Enter text"`<br/>HarmonyOS: `Text('').placeholder('Enter text')` |
| `android:textColor` | `.fontColor()` | Color → ResourceColor | Android: `android:textColor="#FF0000"`<br/>HarmonyOS: `Text('Hello').fontColor('#FF0000')` |
| `android:textColorHint` | `.placeholderColor()` | Color → ResourceColor | Android: `android:textColorHint="#AAAAAA"`<br/>HarmonyOS: `Text('').placeholderColor('#AAAAAA')` |
| `android:textColorHighlight` | `.selectionBackgroundColor()` | Color → ResourceColor | Android: `android:textColorHighlight="#FFFF00"`<br/>HarmonyOS: `Text('Hello').selectionBackgroundColor('#FFFF00')` |
| `android:textSize` | `.fontSize()` | sp → fp | Android: `android:textSize="16sp"`<br/>HarmonyOS: `Text('Hello').fontSize(16)` |
| `android:textScaleX` | `.letterSpacing()` | float (不同行为) | Android: `android:textScaleX="1.2"`<br/>HarmonyOS: `Text('Hello').letterSpacing(0.2)` |
| `android:lineSpacingExtra` | `.lineHeight()` | dp → vp | Android: `android:lineSpacingExtra="8dp"`<br/>HarmonyOS: `Text('Hello').lineHeight({ extra: 8 })` |
| `android:lineSpacingMultiplier` | `.lineHeight()` | float (需转换) | Android: `android:lineSpacingMultiplier="1.5"`<br/>HarmonyOS: `Text('Hello').lineHeight({ multiplier: 1.5 })` |
| `android:maxEms` | `.constraintSize()` | 需计算宽度 | Android: `android:maxEms="10"`<br/>HarmonyOS: `Text('Hello').constraintSize({ maxWidth: 200 })` |
| `android:minEms` | `.constraintSize()` | 需计算宽度 | Android: `android:minEms="5"`<br/>HarmonyOS: `Text('Hello').constraintSize({ minWidth: 100 })` |
| `android:textStyle` | `.fontWeight()` / `.fontStyle()` | enum → enum | Android: `android:textStyle="bold"`<br/>HarmonyOS: `Text('Hello').fontWeight(FontWeight.Bold)` |
| `android:textAllCaps` | `.textCase()` 或手动转换 | boolean → TextCase | Android: `android:textAllCaps="true"`<br/>HarmonyOS: `Text('hello').textCase(TextCase.Upper)` |
| `android:lineHeight` | `.lineHeight()` | dp → vp | Android: `android:lineHeight="24dp"`<br/>HarmonyOS: `Text('Hello').lineHeight(24)` |
| `android:maxLines` | `.maxLines()` | int → int | Android: `android:maxLines="2"`<br/>HarmonyOS: `Text('Hello').maxLines(2)` |
| `android:singleLine` | 使用 TextInput | boolean → 组件选择 | Android: `android:singleLine="true"`<br/>HarmonyOS: 使用 TextInput 而非 TextArea |
| `android:ellipsize` | `.textOverflow()` | TruncateAt → TextOverflow | Android: `android:ellipsize="end"`<br/>HarmonyOS: `Text('Hello').textOverflow({ overflow: TextOverflow.Ellipsis })` |
| `android:marqueeRepeatLimit` | `.textOverflow()` | int → Marquee | Android: `android:marqueeRepeatLimit="3"`<br/>HarmonyOS: `Text('Hello').textOverflow({ overflow: TextOverflow.Marquee })` |
| `android:selectAllOnFocus` | `.selectAll()` | boolean → 方法调用 | Android: `android:selectAllOnFocus="true"`<br/>HarmonyOS: `TextInput().onFocus(() => { textInput.selectAll() })` |
| `android:shadowColor` | `.shadow()` | Color → shadow | Android: `android:shadowColor="#80000000"`<br/>HarmonyOS: `Text('Hello').shadow({ color: '#80000000', radius: 4 })` |
| `android:shadowDx` | `.shadow()` | float → shadow.offsetX | Android: `android:shadowDx="2"`<br/>HarmonyOS: `Text('Hello').shadow({ offsetX: 2, offsetY: 2, radius: 4 })` |
| `android:shadowDy` | `.shadow()` | float → shadow.offsetY | Android: `android:shadowDy="2"`<br/>HarmonyOS: `Text('Hello').shadow({ offsetX: 2, offsetY: 2, radius: 4 })` |
| `android:shadowRadius` | `.shadow()` | float → shadow.radius | Android: `android:shadowRadius="4"`<br/>HarmonyOS: `Text('Hello').shadow({ radius: 4 })` |

## 1.1.2 EditText → TextInput/TextArea 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:inputType` | `.type()` | InputType → InputType | Android: `android:inputType="text"`<br/>HarmonyOS: `TextInput().type(InputType.Normal)` |
| `android:inputType="textPassword"` | `.type()` | password → Password | Android: `android:inputType="textPassword"`<br/>HarmonyOS: `TextInput().type(InputType.Password)` |
| `android:inputType="number"` | `.type()` | number → Number | Android: `android:inputType="number"`<br/>HarmonyOS: `TextInput().type(InputType.Number)` |
| `android:inputType="phone"` | `.type()` | phone → PhoneNumber | Android: `android:inputType="phone"`<br/>HarmonyOS: `TextInput().type(InputType.PhoneNumber)` |
| `android:inputType="email"` | `.type()` | email → Email | Android: `android:inputType="textEmailAddress"`<br/>HarmonyOS: `TextInput().type(InputType.Email)` |
| `android:maxLength` | `.maxLength()` | int → int | Android: `android:maxLength="100"`<br/>HarmonyOS: `TextInput().maxLength(100)` |
| `android:password` | `.type()` | boolean → InputType | Android: `android:password="true"`<br/>HarmonyOS: `TextInput().type(InputType.Password)` |
| `android:phoneNumber` | `.type()` | boolean → InputType | Android: `android:phoneNumber="true"`<br/>HarmonyOS: `TextInput().type(InputType.PhoneNumber)` |
| `android:numeric` | `.type()` | enum → InputType | Android: `android:numeric="integer"`<br/>HarmonyOS: `TextInput().type(InputType.Number)` |
| `android:editable` | `.enabled()` | boolean → boolean | Android: `android:editable="false"`<br/>HarmonyOS: `TextInput().enabled(false)` |
| `android:textColorHint` | `.placeholderColor()` | Color → ResourceColor | Android: `android:textColorHint="#AAAAAA"`<br/>HarmonyOS: `TextInput().placeholderColor('#AAAAAA')` |

## 1.1.4 文本组件通用布局属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:layout_width` | `.width()` | dp → vp / match_parent → '100%' | Android: `android:layout_width="100dp"`<br/>HarmonyOS: `Text('Hello').width(100)` |
| `android:layout_width="match_parent"` | `.width()` | match_parent → '100%' | Android: `android:layout_width="match_parent"`<br/>HarmonyOS: `Text('Hello').width('100%')` |
| `android:layout_height` | `.height()` | dp → vp / match_parent → '100%' | Android: `android:layout_height="50dp"`<br/>HarmonyOS: `Text('Hello').height(50)` |
| `android:minWidth` | `.constraintSize()` | dp → vp | Android: `android:minWidth="100dp"`<br/>HarmonyOS: `Text('Hello').constraintSize({ minWidth: 100 })` |
| `android:maxWidth` | `.constraintSize()` | dp → vp | Android: `android:maxWidth="200dp"`<br/>HarmonyOS: `Text('Hello').constraintSize({ maxWidth: 200 })` |
| `android:minHeight` | `.constraintSize()` | dp → vp | Android: `android:minHeight="30dp"`<br/>HarmonyOS: `Text('Hello').constraintSize({ minHeight: 30 })` |
| `android:maxHeight` | `.constraintSize()` | dp → vp | Android: `android:maxHeight="100dp"`<br/>HarmonyOS: `Text('Hello').constraintSize({ maxHeight: 100 })` |
| `android:layout_margin` | `.margin()` | dp → vp | Android: `android:layout_margin="10dp"`<br/>HarmonyOS: `Text('Hello').margin(10)` |
| `android:layout_marginTop` | `.margin({ top })` | dp → vp | Android: `android:layout_marginTop="10dp"`<br/>HarmonyOS: `Text('Hello').margin({ top: 10 })` |
| `android:layout_marginBottom` | `.margin({ bottom })` | dp → vp | Android: `android:layout_marginBottom="10dp"`<br/>HarmonyOS: `Text('Hello').margin({ bottom: 10 })` |
| `android:layout_marginLeft` | `.margin({ left })` | dp → vp | Android: `android:layout_marginLeft="10dp"`<br/>HarmonyOS: `Text('Hello').margin({ left: 10 })` |
| `android:layout_marginRight` | `.margin({ right })` | dp → vp | Android: `android:layout_marginRight="10dp"`<br/>HarmonyOS: `Text('Hello').margin({ right: 10 })` |
| `android:layout_marginStart` | `.margin({ start })` | dp → vp | Android: `android:layout_marginStart="10dp"`<br/>HarmonyOS: `Text('Hello').margin({ start: 10 })` |
| `android:layout_marginEnd` | `.margin({ end })` | dp → vp | Android: `android:layout_marginEnd="10dp"`<br/>HarmonyOS: `Text('Hello').margin({ end: 10 })` |
| `android:padding` | `.padding()` | dp → vp | Android: `android:padding="10dp"`<br/>HarmonyOS: `Text('Hello').padding(10)` |
| `android:paddingTop` | `.padding({ top })` | dp → vp | Android: `android:paddingTop="10dp"`<br/>HarmonyOS: `Text('Hello').padding({ top: 10 })` |
| `android:paddingBottom` | `.padding({ bottom })` | dp → vp | Android: `android:paddingBottom="10dp"`<br/>HarmonyOS: `Text('Hello').padding({ bottom: 10 })` |
| `android:paddingLeft` | `.padding({ left })` | dp → vp | Android: `android:paddingLeft="10dp"`<br/>HarmonyOS: `Text('Hello').padding({ left: 10 })` |
| `android:paddingRight` | `.padding({ right })` | dp → vp | Android: `android:paddingRight="10dp"`<br/>HarmonyOS: `Text('Hello').padding({ right: 10 })` |
| `android:paddingStart` | `.padding({ start })` | dp → vp | Android: `android:paddingStart="10dp"`<br/>HarmonyOS: `Text('Hello').padding({ start: 10 })` |
| `android:paddingEnd` | `.padding({ end })` | dp → vp | Android: `android:paddingEnd="10dp"`<br/>HarmonyOS: `Text('Hello').padding({ end: 10 })` |
| `android:layout_weight` | `.layoutWeight()` | float → number | Android: `android:layout_weight="1"`<br/>HarmonyOS: `Text('Hello').layoutWeight(1)` |
| `android:alpha` | `.opacity()` | float (0-1) → number (0-1) | Android: `android:alpha="0.5"`<br/>HarmonyOS: `Text('Hello').opacity(0.5)` |
| `android:background` | `.backgroundColor()` | Color → ResourceColor | Android: `android:background="#FF0000"`<br/>HarmonyOS: `Text('Hello').backgroundColor('#FF0000')` |
| `android:background` | `.backgroundImage()` | Drawable → Resource | Android: `android:background="@drawable/bg"`<br/>HarmonyOS: `Text('Hello').backgroundImage($r('app.media.bg'))` |
| `android:enabled` | `.enabled()` | boolean → boolean | Android: `android:enabled="false"`<br/>HarmonyOS: `Text('Hello').enabled(false)` |
| `android:clickable` | `.onClick()` | boolean → 事件回调 | Android: `android:clickable="true"`<br/>HarmonyOS: `Text('Hello').onClick(() => { ... })` |
| `android:focusable` | `.focusable()` | boolean → boolean | Android: `android:focusable="true"`<br/>HarmonyOS: `Text('Hello').focusable(true)` |
| `android:rotation` | `.rotate()` | float → { angle: number } | Android: `android:rotation="90"`<br/>HarmonyOS: `Text('Hello').rotate({ angle: 90 })` |
| `android:scaleX` | `.scale()` | float → { x: number } | Android: `android:scaleX="1.5"`<br/>HarmonyOS: `Text('Hello').scale({ x: 1.5 })` |
| `android:scaleY` | `.scale()` | float → { y: number } | Android: `android:scaleY="1.5"`<br/>HarmonyOS: `Text('Hello').scale({ y: 1.5 })` |
| `android:translationX` | `.translate()` | float → { x: number } | Android: `android:translationX="100"`<br/>HarmonyOS: `Text('Hello').translate({ x: 100 })` |
| `android:translationY` | `.translate()` | float → { y: number } | Android: `android:translationY="100"`<br/>HarmonyOS: `Text('Hello').translate({ y: 100 })` |
| `android:elevation` | `.shadow()` | dp → shadow | Android: `android:elevation="8dp"`<br/>HarmonyOS: `Text('Hello').shadow({ radius: 8, color: '#30000000', offsetY: 4 })` |
| `android:clipToOutline` | `.clip()` | boolean → boolean | Android: `android:clipToOutline="true"`<br/>HarmonyOS: `Text('Hello').clip(true)` |

## 1.2 按钮类组件

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| RadioButton | `android.widget.RadioButton` | `Radio` + `RadioContainer` | 需容器 | 单选按钮 |
| RadioGroup | `android.widget.RadioGroup` | `RadioContainer` | 直接映射 | 单选按钮组 |
| ToggleButton | `android.widget.ToggleButton` | `Toggle` (ButtonType: Button) | 直接映射 | 开关按钮（文字切换） |
| Switch | `android.widget.Switch` | `Toggle` (ButtonType: Switch) | 直接映射 | 开关控件（滑动式） |

## 1.2.1 Button → Button 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:textColor` | `.fontColor()` | Color → ResourceColor | Android: `android:textColor="#FFFFFF"`<br/>HarmonyOS: `Button('Click').fontColor('#FFFFFF')` |
| `android:textSize` | `.fontSize()` | sp → fp | Android: `android:textSize="16sp"`<br/>HarmonyOS: `Button('Click').fontSize(16)` |
| `android:background` | `.type()` + `.backgroundColor()` | Drawable → ButtonType | Android: `android:background="@drawable/bg"`<br/>HarmonyOS: `Button('Click').type(ButtonType.Normal)` |
| `android:elevation` | `.shadow()` | dp → shadow | Android: `android:elevation="4dp"`<br/>HarmonyOS: `Button('Click').shadow({ radius: 4 })` |
| `app:strokeColor` | `.border()` | Color → borderColor | Android: `app:strokeColor="#FF0000"`<br/>HarmonyOS: `Button('Click').border({ color: '#FF0000' })` |
| `app:strokeWidth` | `.border()` | dp → borderWidth | Android: `app:strokeWidth="2dp"`<br/>HarmonyOS: `Button('Click').border({ width: 2 })` |
| `android:enabled` | `.enabled()` | boolean → boolean | Android: `android:enabled="false"`<br/>HarmonyOS: `Button('Click').enabled(false)` |
| `android:clickable` | `.onClick()` | boolean → 事件回调 | Android: `android:clickable="true"`<br/>HarmonyOS: `Button('Click').onClick(() => { ... })` |
| `android:focusable` | `.focusable()` | boolean → boolean | Android: `android:focusable="true"`<br/>HarmonyOS: `Button('Click').focusable(true)` |
| `android:onClick` | `.onClick()` | 方法引用 → 回调函数 | Android: `android:onClick="onClick"`<br/>HarmonyOS: `Button('Click').onClick(() => { ... })` |
| `android:longClickable` | `.onLongPress()` | boolean → 回调函数 | Android: `android:longClickable="true"`<br/>HarmonyOS: `Button('Click').onLongPress(() => { ... })` |

## 1.2.2 ImageButton → Button + Image 组合实现

| Android XML | HarmonyOS 实现 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:src` | `Image` 组件 | Drawable → Resource | Android: `android:src="@drawable/icon"`<br/>HarmonyOS: `Button() { Image($r('app.media.icon')) }` |
| `android:scaleType` | `Image.objectFit()` | ScaleType → ImageFit | Android: `android:scaleType="centerCrop"`<br/>HarmonyOS: `Image($r('app.media.icon')).objectFit(ImageFit.Cover)` |
| `android:tint` | `Image.renderMode()` | Color → RenderMode | Android: `android:tint="#FF0000"`<br/>HarmonyOS: `Image($r('app.media.icon')).renderMode(ImageRenderMode.Template)` |

## 1.2.3 CheckBox → Checkbox 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:checked` | `.select()` | boolean → boolean | Android: `android:checked="true"`<br/>HarmonyOS: `Checkbox().select(true)` |
| `android:OnCheckedChangeListener` | `.onChange()` | 监听器 → 回调函数 | Android: `setOnCheckedChangeListener(...)`<br/>HarmonyOS: `Checkbox().onChange((isSelected: boolean) => { ... })` |

## 1.2.4 RadioButton + RadioGroup → Radio + RadioContainer 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:checked` | 无直接对应 | 由 RadioContainer 管理 | 使用 RadioContainer 的默认值 |
| `android:checkedButton` | 无直接对应 | 需状态管理 | 使用 `@State` 变量管理选中项 |

## 1.2.5 Switch/ToggleButton → Toggle 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:checked` | `.select()` | boolean → boolean | Android: `android:checked="true"`<br/>HarmonyOS: `Toggle().select(true)` |

## 1.2.5 Switch/ToggleButton → Toggle 属性映射

| Android 组件 | HarmonyOS 类型 | 代码示例 |
|---|---|---|
| `Switch` | `ToggleType.Switch` | `Toggle({ type: ToggleType.Switch })` |
| `ToggleButton` | `ToggleType.Button` | `Toggle({ type: ToggleType.Button })` |

## 1.2.5 Switch/ToggleButton → Toggle 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:OnCheckedChangeListener` | `.onChange()` | 监听器 → 回调函数 | Android: `setOnCheckedChangeListener(...)`<br/>HarmonyOS: `Toggle().onChange((isOn: boolean) => { ... })` |

## 1.2.6 按钮组件通用布局属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:minWidth` | `.constraintSize()` | dp → vp | Android: `android:minWidth="88dp"`<br/>HarmonyOS: `Button('Click').constraintSize({ minWidth: 88 })` |
| `android:minHeight` | `.constraintSize()` | dp → vp | Android: `android:minHeight="48dp"`<br/>HarmonyOS: `Button('Click').constraintSize({ minHeight: 48 })` |
| `android:paddingStart` | `.padding({ start })` | dp → vp | Android: `android:paddingStart="16dp"`<br/>HarmonyOS: `Button('Click').padding({ start: 16 })` |
| `android:paddingEnd` | `.padding({ end })` | dp → vp | Android: `android:paddingEnd="16dp"`<br/>HarmonyOS: `Button('Click').padding({ end: 16 })` |

## 1.3.1 ImageView → Image 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:src` | 构造函数参数 | Drawable → Resource | Android: `android:src="@drawable/image"`<br/>HarmonyOS: `Image($r('app.media.image'))` |
| `android:srcCompat` | 构造函数参数 | Drawable → Resource | Android: `android:srcCompat="@drawable/image"`<br/>HarmonyOS: `Image($r('app.media.image'))` |
| `android:scaleType` | `.objectFit()` | ScaleType → ImageFit | Android: `android:scaleType="centerCrop"`<br/>HarmonyOS: `Image($r('app.media.image')).objectFit(ImageFit.Cover)` |
| `android:scaleType="center"` | `.objectFit()` | center → ImageFit.None | Android: `android:scaleType="center"`<br/>HarmonyOS: `Image($r('app.media.image')).objectFit(ImageFit.None)` |
| `android:scaleType="centerCrop"` | `.objectFit()` | centerCrop → ImageFit.Cover | Android: `android:scaleType="centerCrop"`<br/>HarmonyOS: `Image($r('app.media.image')).objectFit(ImageFit.Cover)` |
| `android:scaleType="centerInside"` | `.objectFit()` | centerInside → ImageFit.Contain | Android: `android:scaleType="centerInside"`<br/>HarmonyOS: `Image($r('app.media.image')).objectFit(ImageFit.Contain)` |
| `android:scaleType="fitCenter"` | `.objectFit()` | fitCenter → ImageFit.Contain | Android: `android:scaleType="fitCenter"`<br/>HarmonyOS: `Image($r('app.media.image')).objectFit(ImageFit.Contain)` |
| `android:scaleType="fitXY"` | `.objectFit()` | fitXY → ImageFit.Fill | Android: `android:scaleType="fitXY"`<br/>HarmonyOS: `Image($r('app.media.image')).objectFit(ImageFit.Fill)` |
| `android:scaleType="fitStart"` | `.objectFit()` | fitStart → ImageFit.Contain | Android: `android:scaleType="fitStart"`<br/>HarmonyOS: `Image($r('app.media.image')).objectFit(ImageFit.Contain)` |
| `android:scaleType="fitEnd"` | `.objectFit()` | fitEnd → ImageFit.Contain | Android: `android:scaleType="fitEnd"`<br/>HarmonyOS: `Image($r('app.media.image')).objectFit(ImageFit.Contain)` |
| `android:maxWidth` | `.constraintSize()` | dp → vp | Android: `android:maxWidth="200dp"`<br/>HarmonyOS: `Image($r('app.media.image')).constraintSize({ maxWidth: 200 })` |
| `android:maxHeight` | `.constraintSize()` | dp → vp | Android: `android:maxHeight="200dp"`<br/>HarmonyOS: `Image($r('app.media.image')).constraintSize({ maxHeight: 200 })` |
| `android:tint` | `.renderMode()` + `.colorFilter()` | Color → RenderMode | Android: `android:tint="#FF0000"`<br/>HarmonyOS: `Image($r('app.media.image')).renderMode(ImageRenderMode.Template)` |
| `android:contentDescription` | `.alt()` | String → String | Android: `android:contentDescription="Image description"`<br/>HarmonyOS: `Image($r('app.media.image')).alt('Image description')` |

## 1.3.2 Image 组件加载属性

| Android 方法 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `setImageResource()` | 构造函数参数 | int → Resource | Android: `imageView.setImageResource(R.drawable.image)`<br/>HarmonyOS: `Image($r('app.media.image'))` |

## 1.3.2 Image 组件加载属性

| Android 监听器 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `OnLoadCompleteListener` | `.onComplete()` | 监听器 → 回调函数 | Android: `setOnLoadCompleteListener(...)`<br/>HarmonyOS: `Image($r('app.media.image')).onComplete(() => { ... })` |
| `OnLoadFailedListener` | `.onError()` | 监听器 → 回调函数 | Android: `setOnLoadFailedListener(...)`<br/>HarmonyOS: `Image($r('app.media.image')).onError(() => { ... })` |

## 1.3.3 Image 组件高级属性

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:alpha` | `.opacity()` | float (0-1) → number (0-1) | Android: `android:alpha="0.5"`<br/>HarmonyOS: `Image($r('app.media.image')).opacity(0.5)` |
| `android:rotation` | `.rotate()` | float → { angle: number } | Android: `android:rotation="90"`<br/>HarmonyOS: `Image($r('app.media.image')).rotate({ angle: 90 })` |
| `android:scaleX` | `.scale()` | float → { x: number } | Android: `android:scaleX="1.5"`<br/>HarmonyOS: `Image($r('app.media.image')).scale({ x: 1.5 })` |
| `android:scaleY` | `.scale()` | float → { y: number } | Android: `android:scaleY="1.5"`<br/>HarmonyOS: `Image($r('app.media.image')).scale({ y: 1.5 })` |
| 无直接对应 | `.borderRadius()` | 需自定义实现 | Android: 使用 ShapeDrawable<br/>HarmonyOS: `Image($r('app.media.image')).borderRadius(8)` |
| 无直接对应 | `.objectRepeat()` | 需自定义实现 | Android: `android:tileMode="repeat"`<br/>HarmonyOS: `Image($r('app.media.image')).objectRepeat(ImageRepeat.XY)` |

## 1.4.1 Spinner → Select 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:entries` | 构造函数参数 | reference → array | Android: `android:entries="@array/items"`<br/>HarmonyOS: `Select({ options: ['item1', 'item2'] })` |
| `android:prompt` | `.placeholder()` | string → string | Android: `android:prompt="Select an item"`<br/>HarmonyOS: `Select({ placeholder: 'Select an item' })` |
| 无直接对应 | `selected` | 无 → number | Android: `setSelection(0)`<br/>HarmonyOS: `Select({ selected: 0 })` |

## 1.4.1 Spinner → Select 属性映射

| Android XML | HarmonyOS 属性 | 类型转换器 | 代码示例 |
|---|---|---|---|
| `android:spinnerMode` | 无直接对应 | enum → 无 | Android: `android:spinnerMode="dropdown"`<br/>HarmonyOS: Select 始终是下拉式 |
| `android:spinnerMode="dialog"` | 无直接对应 | enum → 无 | Android: `android:spinnerMode="dialog"`<br/>HarmonyOS: 需自定义实现 |

## 1.4.1 Spinner → Select 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:dropDownSelector` | 无直接对应 | reference → stateStyles | Android: `android:dropDownSelector="@drawable/selector"`<br/>HarmonyOS: `Select().stateStyles({ ... })` |
| `android:popupBackground` | `.backgroundColor()` | reference/color → ResourceColor | Android: `android:popupBackground="@drawable/popup_bg"`<br/>HarmonyOS: `Select().backgroundColor('#FFFFFF')` |
| `android:gravity` | 无直接对应 | enum → 无 | Android: `android:gravity="center"`<br/>HarmonyOS: 使用 `.textAlign()` |

## 1.4.1 Spinner → Select 属性映射

| Android 方法 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `setAdapter()` | 构造函数参数 | SpinnerAdapter → array | Android: `spinner.setAdapter(adapter)`<br/>HarmonyOS: `Select({ options: [...] })` |
| `setOnItemSelectedListener()` | `.onSelect()` | listener → callback | Android: `setOnItemSelectedListener(...)`<br/>HarmonyOS: `Select().onSelect((index: number, value?: string) => { ... })` |
| `setSelection(int)` | `selected` | int → number | Android: `setSelection(0)`<br/>HarmonyOS: 更新状态变量 `this.selectedIndex = 0` |
| `setPrompt()` | `.placeholder()` | CharSequence → string | Android: `setPrompt("Select")`<br/>HarmonyOS: `Select().placeholder('Select')` |
| `setEnabled()` | `.enabled()` | boolean → boolean | Android: `setEnabled(false)`<br/>HarmonyOS: `Select().enabled(false)` |

## 1.4.2 DatePicker → DatePicker 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:year` | 构造函数参数 | int → Date | Android: `android:year="2024"`<br/>HarmonyOS: `DatePicker({ selected: new Date(2024, 0, 1) })` |
| `android:month` | 构造函数参数 | int → Date | Android: `android:month="0"`<br/>HarmonyOS: `DatePicker({ selected: new Date(2024, 0, 1) })` |
| `android:day` | 构造函数参数 | int → Date | Android: `android:day="1"`<br/>HarmonyOS: `DatePicker({ selected: new Date(2024, 0, 1) })` |
| `android:minDate` | `.minDate()` | long → Date | Android: `android:minDate="946684800000"`<br/>HarmonyOS: `DatePicker({ minDate: new Date(2000, 0, 1) })` |
| `android:maxDate` | `.maxDate()` | long → Date | Android: `android:maxDate="2524608000000"`<br/>HarmonyOS: `DatePicker({ maxDate: new Date(2050, 11, 31) })` |
| `android:datePickerMode` | 无直接对应 | enum → 无 | Android: `android:datePickerMode="spinner"`<br/>HarmonyOS: 需自定义实现 |

## 1.4.2 DatePicker → DatePicker 属性映射

| Android 方法 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `init()` | 构造函数参数 | (int, int, int) → Date | Android: `init(2024, 0, 1, listener)`<br/>HarmonyOS: `DatePicker({ selected: new Date(2024, 0, 1) })` |
| `updateDate()` | 更新状态变量 | (int, int, int) → Date | Android: `updateDate(2024, 0, 1)`<br/>HarmonyOS: `this.selectedDate = new Date(2024, 0, 1)` |
| `getYear()` | 无直接对应 | 无 → 状态变量 | Android: `getYear()`<br/>HarmonyOS: `this.selectedDate.getFullYear()` |
| `getMonth()` | 无直接对应 | 无 → 状态变量 | Android: `getMonth()`<br/>HarmonyOS: `this.selectedDate.getMonth()` |
| `getDayOfMonth()` | 无直接对应 | 无 → 状态变量 | Android: `getDayOfMonth()`<br/>HarmonyOS: `this.selectedDate.getDate()` |
| `setOnDateChangedListener()` | `.onChange()` | listener → callback | Android: `setOnDateChangedListener(...)`<br/>HarmonyOS: `DatePicker().onChange((value: Date) => { ... })` |

## 1.4.3 TimePicker → TimePicker 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:hour` | 构造函数参数 | int → number | Android: `android:hour="12"`<br/>HarmonyOS: `TimePicker({ selected: new Date(2024, 0, 1, 12, 0, 0) })` |
| `android:minute` | 构造函数参数 | int → number | Android: `android:minute="30"`<br/>HarmonyOS: `TimePicker({ selected: new Date(2024, 0, 1, 12, 30, 0) })` |
| `android:second` | 构造函数参数 | int → number | Android: `android:second="0"`<br/>HarmonyOS: `TimePicker({ selected: new Date(2024, 0, 1, 12, 30, 0) })` |

## 1.4.3 TimePicker → TimePicker 属性映射

| Android 方法 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `setOnTimeChangedListener()` | `.onChange()` | listener → callback | Android: `setOnTimeChangedListener(...)`<br/>HarmonyOS: `TimePicker().onChange((value: Date) => { ... })` |
| `getHour()` | 无直接对应 | 无 → 状态变量 | Android: `getHour()`<br/>HarmonyOS: `this.selectedDate.getHours()` |
| `getMinute()` | 无直接对应 | 无 → 状态变量 | Android: `getMinute()`<br/>HarmonyOS: `this.selectedDate.getMinutes()` |
| `getSecond()` | 无直接对应 | 无 → 状态变量 | Android: `getSecond()`<br/>HarmonyOS: `this.selectedDate.getSeconds()` |

## 1.4.4 CalendarView → CalendarPicker 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:minDate` | `.minDate()` | long → Date | Android: `android:minDate="946684800000"`<br/>HarmonyOS: `CalendarPicker({ minDate: new Date(2000, 0, 1) })` |
| `android:maxDate` | `.maxDate()` | long → Date | Android: `android:maxDate="2524608000000"`<br/>HarmonyOS: `CalendarPicker({ maxDate: new Date(2050, 11, 31) })` |
| `android:firstDayOfWeek` | 无直接对应 | int → 无 | Android: `android:firstDayOfWeek="1"`<br/>HarmonyOS: 需自定义实现 |
| `android:shownWeekCount` | 无直接对应 | int → 无 | Android: `android:shownWeekCount="4"`<br/>HarmonyOS: 需自定义实现 |

## 1.4.4 CalendarView → CalendarPicker 属性映射

| Android 方法 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `setOnDateChangeListener()` | `.onChange()` | listener → callback | Android: `setOnDateChangeListener(...)`<br/>HarmonyOS: `CalendarPicker().onChange((value: Date) => { ... })` |
| `setDate()` | 更新状态变量 | Calendar → Date | Android: `setDate(calendar)`<br/>HarmonyOS: `this.selectedDate = calendar.getTime()` |

## 1.4.5 NumberPicker → TextPicker 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:minValue` | `range` | int → [number, number] | Android: `android:minValue="0"`<br/>HarmonyOS: `TextPicker({ range: [0, 100] })` |
| `android:maxValue` | `range` | int → [number, number] | Android: `android:maxValue="100"`<br/>HarmonyOS: `TextPicker({ range: [0, 100] })` |
| `android:displayedValues` | 构造函数参数 | array → array | Android: `android:displayedValues="@array/numbers"`<br/>HarmonyOS: `TextPicker({ range: [1, 2, 3, 4, 5] })` |

## 1.4.5 NumberPicker → TextPicker 属性映射

| Android 方法 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `setDisplayedValues()` | 构造函数参数 | array → array | Android: `setDisplayedValues(values)`<br/>HarmonyOS: `TextPicker({ range: values })` |
| `setOnValueChangedListener()` | `.onChange()` | listener → callback | Android: `setOnValueChangedListener(...)`<br/>HarmonyOS: `TextPicker().onChange((value: string) => { ... })` |
| `setValue()` | 更新状态变量 | int → number | Android: `setValue(50)`<br/>HarmonyOS: `this.selectedValue = 50` |

## 1.5.1 ProgressBar → Progress 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:max` | 构造函数参数 | int → number | Android: `android:max="100"`<br/>HarmonyOS: `Progress({ value: 50, total: 100 })` |
| `android:progress` | 构造函数参数 | int → number | Android: `android:progress="50"`<br/>HarmonyOS: `Progress({ value: 50, total: 100 })` |
| `android:secondaryProgress` | 无直接对应 | int → 无 | Android: `android:secondaryProgress="75"`<br/>HarmonyOS: 需自定义实现 |
| `android:indeterminate` | 构造函数参数 | boolean → boolean | Android: `android:indeterminate="true"`<br/>HarmonyOS: `Progress({ value: 0, total: 100, type: ProgressType.Ring })` |
| `android:indeterminateDuration` | 无直接对应 | int → 无 | Android: `android:indeterminateDuration="2000"`<br/>HarmonyOS: 需自定义实现 |
| `android:indeterminateBehavior` | 无直接对应 | enum → 无 | Android: `android:indeterminateBehavior="repeat"`<br/>HarmonyOS: 需自定义实现 |
| `android:progressTint` | `.color()` | color → ResourceColor | Android: `android:progressTint="#FF6200"`<br/>HarmonyOS: `Progress({ value: 50, total: 100 }).color('#FF6200')` |
| `android:progressTintMode` | 无直接对应 | enum → 无 | Android: `android:progressTintMode="src_in"`<br/>HarmonyOS: 需自定义实现 |
| `android:progressBackgroundTint` | `.backgroundColor()` | color → ResourceColor | Android: `android:progressBackgroundTint="#E0E0E0"`<br/>HarmonyOS: `Progress({ value: 50, total: 100 }).backgroundColor('#E0E0E0')` |

## 1.5.1 ProgressBar → Progress 属性映射

| Android 方法 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `setMax(int max)` | 构造函数参数 | int → number | Android: `progressBar.setMax(100)`<br/>HarmonyOS: `Progress({ value: this.progress, total: 100 })` |
| `getMax()` | 无直接对应 | void → number | Android: `int max = progressBar.getMax()`<br/>HarmonyOS: 使用状态变量 `this.total` |
| `setProgress(int progress)` | 构造函数参数 | int → number | Android: `progressBar.setProgress(50)`<br/>HarmonyOS: 更新状态变量 `this.progress = 50` |
| `getProgress()` | 无直接对应 | void → number | Android: `int progress = progressBar.getProgress()`<br/>HarmonyOS: 使用状态变量 `this.progress` |
| `incrementProgressBy(int delta)` | 无直接对应 | int → 无 | Android: `progressBar.incrementProgressBy(5)`<br/>HarmonyOS: `this.progress += 5` |
| `setSecondaryProgress(int)` | 无直接对应 | int → 无 | Android: `progressBar.setSecondaryProgress(75)`<br/>HarmonyOS: 需自定义实现 |
| `getSecondaryProgress()` | 无直接对应 | void → int | Android: `int sec = progressBar.getSecondaryProgress()`<br/>HarmonyOS: 需自定义实现 |
| `setIndeterminate(boolean)` | 构造函数参数 | boolean → ProgressType | Android: `progressBar.setIndeterminate(true)`<br/>HarmonyOS: `Progress({ type: ProgressType.Ring })` |

## 1.5.2 SeekBar → Slider 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:max` | 构造函数参数 | int → number | Android: `android:max="100"`<br/>HarmonyOS: `Slider({ value: 50, min: 0, max: 100 })` |
| `android:progress` | 构造函数参数 | int → number | Android: `android:progress="50"`<br/>HarmonyOS: `Slider({ value: 50, min: 0, max: 100 })` |
| `android:min` | 构造函数参数 | int → number | Android: `android:min="0"`<br/>HarmonyOS: `Slider({ value: 50, min: 0, max: 100 })` |
| `android:thumbTintMode` | 无直接对应 | enum → 无 | Android: `android:thumbTintMode="src_in"`<br/>HarmonyOS: 需自定义实现 |
| `android:thumbOffset` | 无直接对应 | int → 无 | Android: `android:thumbOffset="10"`<br/>HarmonyOS: 需自定义实现 |
| `android:track` | `.trackColor()` | drawable → ResourceColor | Android: `android:track="@drawable/track"`<br/>HarmonyOS: `Slider({ value: 50 }).trackColor('#CCCCCC')` |
| `android:progressTint` | `.selectedColor()` | color → ResourceColor | Android: `android:progressTint="#FF6200"`<br/>HarmonyOS: `Slider({ value: 50 }).selectedColor('#FF6200')` |
| `android:progressBackgroundTint` | `.trackColor()` | color → ResourceColor | Android: `android:progressBackgroundTint="#E0E0E0"`<br/>HarmonyOS: `Slider({ value: 50 }).trackColor('#E0E0E0')` |

## 1.5.2 SeekBar → Slider 属性映射

| Android 方法 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `getMax()` | 无直接对应 | void → number | Android: `int max = seekBar.getMax()`<br/>HarmonyOS: 使用状态变量 `this.max` |
| `setMax(int max)` | 构造函数参数 | int → number | Android: `seekBar.setMax(100)`<br/>HarmonyOS: 更新状态变量 `this.max = 100` |
| `getProgress()` | 无直接对应 | void → number | Android: `int progress = seekBar.getProgress()`<br/>HarmonyOS: 使用状态变量 `this.progress` |
| `setProgress(int progress)` | 构造函数参数 | int → number | Android: `seekBar.setProgress(50)`<br/>HarmonyOS: 更新状态变量 `this.progress = 50` |
| `incrementProgressBy(int delta)` | 无直接对应 | int → 无 | Android: `seekBar.incrementProgressBy(5)`<br/>HarmonyOS: `this.progress += 5` |
| `getMin()` | 无直接对应 | void → number | Android: `int min = seekBar.getMin()`<br/>HarmonyOS: 使用状态变量 `this.min` |
| `setMin(int min)` | 构造函数参数 | int → number | Android: `seekBar.setMin(0)`<br/>HarmonyOS: 更新状态变量 `this.min = 0` |

## 1.5.2 SeekBar → Slider 属性映射

| Android 监听器 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `setOnSeekBarChangeListener()` | `.onChange()` | listener → callback | Android: `setOnSeekBarChangeListener(...)`<br/>HarmonyOS: `Slider().onChange((value: number) => { ... })` |

## 1.5.3 RatingBar → Rating 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:numStars` | 构造函数参数 | int → number | Android: `android:numStars="5"`<br/>HarmonyOS: `Rating({ rating: 3.5, starNum: 5 })` |
| `android:rating` | 构造函数参数 | float → number | Android: `android:rating="3.5"`<br/>HarmonyOS: `Rating({ rating: 3.5, starNum: 5 })` |
| `android:stepSize` | 构造函数参数 | float → number | Android: `android:stepSize="0.5"`<br/>HarmonyOS: `Rating({ rating: 3.5, stepSize: 0.5 })` |

## 1.5.3 RatingBar → Rating 属性映射

| Android 方法 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `setNumStars(int numStars)` | 构造函数参数 | int → number | Android: `ratingBar.setNumStars(5)`<br/>HarmonyOS: `Rating({ rating: this.rating, starNum: 5 })` |
| `getNumStars()` | 无直接对应 | void → int | Android: `int numStars = ratingBar.getNumStars()`<br/>HarmonyOS: 使用状态变量 `this.starNum` |
| `setRating(float rating)` | 构造函数参数 | float → number | Android: `ratingBar.setRating(3.5f)`<br/>HarmonyOS: 更新状态变量 `this.rating = 3.5` |
| `getRating()` | 无直接对应 | void → float | Android: `float rating = ratingBar.getRating()`<br/>HarmonyOS: 使用状态变量 `this.rating` |
| `setStepSize(float stepSize)` | 构造函数参数 | float → number | Android: `ratingBar.setStepSize(0.5f)`<br/>HarmonyOS: `Rating({ rating: this.rating, stepSize: 0.5 })` |
| `getStepSize()` | 无直接对应 | void → float | Android: `float stepSize = ratingBar.getStepSize()`<br/>HarmonyOS: 使用状态变量 `this.stepSize` |

## 1.5.3 RatingBar → Rating 属性映射

| Android 监听器 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `setOnRatingBarChangeListener()` | `.onChange()` | listener → callback | Android: `setOnRatingBarChangeListener(...)`<br/>HarmonyOS: `Rating().onChange((value: number) => { ... })` |

## 1.5.4 ContentLoadingProgressBar → Progress + LoadingProgress 组合实现

| Android 功能 | HarmonyOS 实现 | 代码示例 |
|---|---|---|
| 进度显示 | `Progress` 组件 | Android: `ProgressBar`<br/>HarmonyOS: `Progress({ value: this.progress, total: 100 })` |

## 1.6.1 SearchView/SearchBar → Search 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:queryHint` | `.placeholder()` | string → string | Android: `android:queryHint="Search..."`<br/>HarmonyOS: `Search({ value: '' }).placeholder('Search...')` |
| `android:query` | 构造函数参数 | string → string | Android: `android:query="search"`<br/>HarmonyOS: `Search({ value: 'search' })` |

## 1.6.1 SearchView/SearchBar → Search 属性映射

| Android 方法 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `setQuery()` | 更新状态变量 | string → string | Android: `searchView.setQuery("search")`<br/>HarmonyOS: 更新状态变量 `this.searchValue = "search"` |
| `setOnQueryTextListener()` | `.onChange()` | listener → callback | Android: `setOnQueryTextListener(...)`<br/>HarmonyOS: `Search().onChange((value: string) => { ... })` |

## 1.6.1 SearchView/SearchBar → Search 属性映射

| Android 监听器 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `OnQueryTextListener` | `.onChange()` | listener → callback | Android: `setOnQueryTextListener(...)`<br/>HarmonyOS: `Search().onChange((value: string) => { ... })` |

## 1.7.1 VideoView → Video 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:videoPath` | 构造函数参数 | String → string | Android: `android:videoPath="/sdcard/video.mp4"`<br/>HarmonyOS: `Video({ src: '/sdcard/video.mp4' })` |
| 无直接对应 | `previewUri` | 无 → Resource | Android: 无<br/>HarmonyOS: `Video({ previewUri: $r('app.media.preview') })` |
| 无直接对应 | `autoPlay` | 无 → boolean | Android: 需手动调用 start()<br/>HarmonyOS: `Video({ src: 'video.mp4' }).autoPlay(true)` |
| 无直接对应 | `loop` | 无 → boolean | Android: `setLooping(true)`<br/>HarmonyOS: `Video({ src: 'video.mp4' }).loop(true)` |
| 无直接对应 | `muted`` | 无 → boolean | Android: `setVolume(0)`<br/>HarmonyOS: `Video({ src: 'video.mp4' }).muted(true)` |
| 无直接对应 | `controls` | 无 → boolean | Android: 使用 MediaController<br/>HarmonyOS: `Video({ src: 'video.mp4' }).controls(true)` |
| 无直接对应 | `objectFit` | 无 → ImageFit | Android: `setScaleType(ScaleType.FIT_CENTER)`<br/>HarmonyOS: `Video({ src: 'video.mp4' }).objectFit(ImageFit.Contain)` |

## 1.7.1 VideoView → Video 属性映射

| Android 监听器 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `OnPreparedListener` | `.onPrepared()` | 监听器 → 回调函数 | Android: `setOnPreparedListener(...)`<br/>HarmonyOS: `Video({ src: 'video.mp4' }).onPrepared((event) => { ... })` |
| `OnCompletionListener` | `.onFinish()` | 监听器 → 回调函数 | Android: `setOnCompletionListener(...)`<br/>HarmonyOS: `Video({ src: 'video.mp4' }).onFinish(() => { ... })` |
| `OnErrorListener` | `.onError()` | 监听器 → 回调函数 | Android: `setOnErrorListener(...)`<br/>HarmonyOS: `Video({ src: 'video.mp4' }).onError(() => { ... })` |
| `OnInfoListener` | `.onUpdate()` | 监听器 → 回调函数 | Android: `setOnInfoListener(...)`<br/>HarmonyOS: `Video({ src: 'video.mp4' }).onUpdate((event) => { ... })` |
| 无直接对应 | `.onStart()` | 无 → 回调函数 | Android: 无<br/>HarmonyOS: `Video({ src: 'video.mp4' }).onStart(() => { ... })` |
| 无直接对应 | `.onPause()` | 无 → 回调函数 | Android: 无<br/>HarmonyOS: `Video({ src: 'video.mp4' }).onPause(() => { ... })` |

## 1.7.1 VideoView → Video 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:layout_width` | `.width()` | dp → vp | Android: `android:layout_width="match_parent"`<br/>HarmonyOS: `Video({ src: 'video.mp4' }).width('100%')` |
| `android:layout_height` | `.height()` | dp → vp | Android: `android:layout_height="200dp"`<br/>HarmonyOS: `Video({ src: 'video.mp4' }).height(200)` |
| 无直接对应 | `controller` | 无 → VideoController | Android: 无<br/>HarmonyOS: `Video({ src: 'video.mp4', controller: this.controller })` |

## 1.8.1 ScrollView → Scroll 属性映射

| Android 监听器 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `OnScrollListener.onScrollChanged()` | `.onScroll()` | 监听器 → 回调函数 | Android: `setOnScrollChangeListener(...)`<br/>HarmonyOS: `Scroll() { ... }.onScroll((xOffset: number, yOffset: number) => { ... })` |
| `OnScrollListener.onScrollStateChanged()` | `.onScrollStart()` / `.onScrollEnd()` | 监听器 → 回调函数 | Android: `setOnScrollChangeListener(...)`<br/>HarmonyOS: `Scroll() { ... }.onScrollStart(() => { ... }).onScrollEnd(() => { ... })` |
| 无直接对应 | `.onScrollEdge()` | 无 → 回调函数 | Android: 无<br/>HarmonyOS: `Scroll() { ... }.onScrollEdge((side: Edge) => { ... })` |

## 1.8.1 ScrollView → Scroll 属性映射

| Android 方法 | HarmonyOS 方法 | 类型转换 | 代码示例 |
|---|---|---|---|
| `scrollTo(int x, int y)` | `scroller.scrollTo()` | (int, int) → ({ xOffset, yOffset, animation }) | Android: `scrollView.scrollTo(100, 200)`<br/>HarmonyOS: `this.scroller.scrollTo({ xOffset: 100, yOffset: 200 })` |
| `getScrollX()` | `scroller.current()().xOffset` | void → number | Android: `scrollView.getScrollX()`<br/>HarmonyOS: `this.scroller.currentOffset().xOffset` |
| `getScrollY()` | `scroller.currentOffset().yOffset` | void → number | Android: `scrollView.getScrollY()`<br/>HarmonyOS: `this.scroller.currentOffset().yOffset` |

## 1.8.1 ScrollView → Scroll 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| 无直接对应 | `animation` | 无 → ScrollAnimateOptions | Android: 使用 ObjectAnimator<br/>HarmonyOS: `this.scroller.scrollTo({ xOffset: 100, yOffset: 200, animation: { duration: 500, curve: Curve.EaseInOut } })` |

## 2.1.1 LinearLayout → Column/Row 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:dividerPadding` | 无直接对应 | dimension → Divider padding | Android: `android:dividerPadding="8dp"`<br/>HarmonyOS: `Divider().padding(8)` |

## 2.1.2 LinearLayout 子组件布局属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:layout_weight` | `.layoutWeight()` | float → number | Android: `android:layout_weight="1"`<br/>HarmonyOS: `.layoutWeight(1)` |

## 2.1.3 LinearLayout 程序化方法映射属性

| Android 方法 | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `setDividerPadding(int)` | 无直接对应 | int → Divider padding | Android: `linearLayout.setDividerPadding(8)`<br/>HarmonyOS: `Divider().padding(8)` |

## 2.2.1 RelativeLayout → RelativeContainer 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:layout_alignParentTop` | `.alignRules()` | boolean → alignRules | Android: `android:layout_alignParentTop="true"`<br/>HarmonyOS: `.alignRules({ anchor: '__container__', align: VerticalAlign.Top })` |
| `android:layout_alignParentBottom` | `.alignRules()` | boolean → alignRules | Android: `android:layout_alignParentBottom="true"`<br/>HarmonyOS: `.alignRules({ anchor: '__container__', align: VerticalAlign.Bottom })` |
| `android:layout_alignParentLeft` | `.alignRules()` | boolean → alignRules | Android: `android:layout_alignParentLeft="true"`<br/>HarmonyOS: `.alignRules({ anchor: '__container__', align: HorizontalAlign.Start })` |
| `android:layout_alignParentRight` | `.alignRules()` | boolean → alignRules | Android: `android:layout_alignParentRight="true"`<br/>HarmonyOS: `.alignRules({ anchor: '__container__', align: HorizontalAlign.End })` |
| `android:layout_alignParentStart` | `.alignRules()` | boolean → alignRules | Android: `android:layout_alignParentStart="true"`<br/>HarmonyOS: `.alignRules({ anchor: '__container__', align: HorizontalAlign.Start })` |
| `android:layout_alignParentEnd` | `.alignRules()` | boolean → alignRules | Android: `android:layout_alignParentEnd="true"`<br/>HarmonyOS: `.alignRules({ anchor: '__container__', align: HorizontalAlign.End })` |
| `android:layout_centerHorizontal` | `.alignRules()` | boolean → alignRules | Android: `android:layout_centerHorizontal="true"`<br/>HarmonyOS: `.alignRules({ anchor: '__container__', align: HorizontalAlign.Center })` |
| `android:layout_centerVertical` | `.alignRules()` | boolean → alignRules | Android: `android:layout_centerVertical="true"`<br/>HarmonyOS: `.alignRules({ anchor: '__container__', align: VerticalAlign.Center })` |
| `android:layout_centerInParent` | `.alignRules()` | boolean → alignRules | Android: `android:layout_centerInParent="true"`<br/>HarmonyOS: `.alignRules({ anchor: '__container__', align: Alignment.Center })` |
| `android:layout_above` | `.alignRules()` | reference → alignRules | Android: `android:layout_above="@id/sibling"`<br/>HarmonyOS: `.alignRules({ anchor: 'sibling', align: VerticalAlign.Top })` |
| `android:layout_below` | `.alignRules()` | reference → alignRules | Android: `android:layout_below="@id/sibling"`<br/>HarmonyOS: `.alignRules({ anchor: 'sibling', align: VerticalAlign.Bottom })` |
| `android:layout_toLeftOf` | `.alignRules()` | reference → alignRules | Android: `android:layout_toLeftOf="@id/sibling"`<br/>HarmonyOS: `.alignRules({ anchor: 'sibling', align: HorizontalAlign.Start })` |
| `android:layout_toRightOf` | `.alignRules()` | reference → alignRules | Android: `android:layout_toRightOf="@id/sibling"`<br/>HarmonyOS: `.alignRules({ anchor: 'sibling', align: HorizontalAlign.End })` |
| `android:layout_toStartOf` | `.alignRules()` | reference → alignRules | Android: `android:layout_toStartOf="@id/sibling"`<br/>HarmonyOS: `.alignRules({ anchor: 'sibling', align: HorizontalAlign.Start })` |
| `android:layout_toEndOf` | `.alignRules()` | reference → alignRules | Android: `android:layout_toEndOf="@id/sibling"`<br/>HarmonyOS: `.alignRules({ anchor: 'sibling', align: HorizontalAlign.End })` |
| `android:layout_alignTop` | `.alignRules()` | reference → alignRules | Android: `android:layout_alignTop="@id/sibling"`<br/>HarmonyOS: `.alignRules({ anchor: 'sibling', align: VerticalAlign.Top })` |
| `android:layout_alignBottom` | `.alignRules()` | reference → alignRules | Android: `android:layout_alignBottom="@id/sibling"`<br/>HarmonyOS: `.alignRules({ anchor: 'sibling', align: VerticalAlign.Bottom })` |
| `android:layout_alignLeft` | `.alignRules()` | reference → alignRules | Android: `android:layout_alignLeft="@id/sibling"`<br/>HarmonyOS: `.alignRules({ anchor: 'sibling', align: HorizontalAlign.Start })` |
| `android:layout_alignRight` | `.alignRules()` | reference → alignRules | Android: `android:layout_alignRight="@id/sibling"`<br/>HarmonyOS: `.alignRules({ anchor: 'sibling', align: HorizontalAlign.End })` |
| `android:layout_alignStart` | `.alignRules()` | reference → alignRules | Android: `android:layout_alignStart="@id/sibling"`<br/>HarmonyOS: `.alignRules({ anchor: 'sibling', align: HorizontalAlign.Start })` |
| `android:layout_alignEnd` | `.alignRules()` | reference → alignRules | Android: `android:layout_alignEnd="@id/sibling"`<br/>HarmonyOS:: `.alignRules({ anchor: 'sibling', align: HorizontalAlign.End })` |
| `android:layout_alignBaseline` | `.alignRules()` | reference → alignRules | Android: `android:layout_alignBaseline="@id/sibling"`<br/>HarmonyOS: `.alignRules({ anchor: 'sibling', align: VerticalAlign.Center })` |

## 2.3.1 FrameLayout → Stack 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:foregroundGravity` | `.alignContent()` | flags → Alignment | Android: `android:foregroundGravity="center"`<br/>HarmonyOS: `Stack({ alignContent: Alignment.Center })` |

## 2.4.1 GridLayout → GridRow/GridCol 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:columnCount` | `columnsTemplate` | int → template string | Android: `android:columnCount="3"`<br/>HarmonyOS: `GridRow({ columnsTemplate: '1fr 1fr 1fr' })` |
| `android:layout_columnSpan` | `span` | int → number | Android: `android:layout_columnSpan="2"`<br/>HarmonyOS: `GridCol({ span: 2 })` |
| `android:layout_columnWeight` | 无直接对应 | float → 百分比 | Android: `android:layout_columnWeight="1"`<br/>HarmonyOS: `GridCol().width('33.3%')` |
| `android:layout_rowWeight` | 无直接对应 | float → 百分比 | Android: `android:layout_rowWeight="1"`<br/>HarmonyOS: `GridRow().height('50%')` |

## 2.5.1 ConstraintLayout → RelativeContainer 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:layout_constraintTop_toTopOf` | `.alignRules()` | reference → alignRules | Android: `android:layout_constraintTop_toTopOf="@id/sibling"`<br/>HarmonyOS: `.alignRules({ anchor: 'sibling', align: VerticalAlign.Top })` |
| `android:layout_constraintBottom_toBottomOf` | `.alignRules()` | reference → alignRules | Android: `android:layout_constraintBottom_toBottomOf="@id/sibling"`<br/>HarmonyOS: `.alignRules({ anchor: 'sibling', align: VerticalAlign.Bottom })` |
| `android:layout_constraintStart_toStartOf` | `.alignRules()` | reference → alignRules | Android: `android:layout_constraintStart_toStartOf="@id/sibling"`<br/>HarmonyOS: `.alignRules({ anchor: 'sibling', align: HorizontalAlign.Start })` |
| `android:layout_constraintEnd_toEndOf` | `.alignRules()` | reference → alignRules | Android: `android:layout_constraintEnd_toEndOf="@id/sibling"`<br/>HarmonyOS: `.alignRules({ anchor: 'sibling', align: HorizontalAlign.End })` |
| `android:layout_constraintLeft_toLeftOf` | `.alignRules()`()` | reference → alignRules | Android: `android:layout_constraintLeft_toLeftOf="@id/sibling"`<br/>HarmonyOS: `.alignRules({ anchor: 'sibling', align: HorizontalAlign.Start })` |
| `android:layout_constraintRight_toRightOf` | `.alignRules()` | reference → alignRules | Android: `android:layout_constraintRight_toRightOf="@id/sibling"`<br/>HarmonyOS: `.alignRules({ anchor: 'sibling', align: HorizontalAlign.End })` |
| `android:layout_constraintTop_toTopOf="parent"` | `.alignRules()` | parent → __container__ | Android: `android:layout_constraintTop_toTopOf="parent"`<br/>HarmonyOS: `.alignRules({ anchor: '__container__', align: VerticalAlign.Top })` |
| `android:layout_constraintBottom_toBottomOf="parent"` | `.alignRules()` | parent → __container__ | Android: `android:layout_constraintBottom_toBottomOf="parent"`<br/>HarmonyOS: `.alignRules({ anchor: '__container__', align: VerticalAlign.Bottom })` |
| `android:layout_constraintStart_toStartOf="parent"` | `.alignRules()` | parent → __container__ | Android: `android:layout_constraintStart_toStartOf="parent"`<br/>HarmonyOS: `.alignRules({ anchor: '__container__', align: HorizontalAlign.Start })` |
| `android:layout_constraintEnd_toEndOf="parent"` | `.alignRules()` | parent → __container__ | Android: `android:layout_constraintEnd_toEndOf="parent"`<br/>HarmonyOS: `.alignRules({ anchor: '__container__', align: HorizontalAlign.End })` |
| `android:layout_constraintLeft_toLeftOf="parent"` | `.alignRules()` | parent → __container__ | Android: `android:layout_constraintLeft_toLeftOf="parent"`<br/>HarmonyOS: `.alignRules({ anchor: '__container__', align: HorizontalAlign.Start })` |
| `android:layout_constraintRight_toRightOf="parent"` | `.alignRules()` | parent → __container__ | Android: `android:layout_constraintRight_toRightOf="parent"`<br/>HarmonyOS: `.alignRules({ anchor: '__container__', align: HorizontalAlign.End })` |
| `android:layout_constraintStart_toStartOf="parent"` + `android:layout_constraintEnd_toEndOf="parent"` | `.alignRules()` | 双约束 → 居中 | Android: 双边约束<br/>HarmonyOS: `.alignRules({ anchor: '__container__', align: HorizontalAlign.Center })` |
| `android:layout_constraintTop_toTopOf="parent"` + `android:layout_constraintBottom_toBottomOf="parent"` | `.alignRules()` | 双约束 → 居中 | Android: 双边约束<br/>HarmonyOS: `.alignRules({ anchor: '__container__', align: VerticalAlign.Center })` |
| `android:layout_centerInParent="true"` | `.alignRules()` | boolean → 居中 | Android: `android:layout_centerInParent="true"`<br/>HarmonyOS: `.alignRules({ anchor: '__container__', align: Alignment.Center })` |
| `android:layout_constraintWidth_min` | `.constraintSize()` | dimension → minWidth | Android: `android:layout_constraintWidth_min="100dp"`<br/>HarmonyOS: `.constraintSize({ minWidth: 100 })` |
| `android:layout_constraintHeight_min` | `.constraintSize()` | dimension → minHeight | Android: `android:layout_constraintHeight_min="100dp"`<br/>HarmonyOS: `.constraintSize({ minHeight: 100 })` |
| `android:layout_constraintWidth_max` | `.constraintSize()` | dimension → maxWidth | Android: `android:layout_constraintWidth_max="200dp"`<br/>HarmonyOS: `.constraintSize({ maxWidth: 200 })` |
| `android:layout_constraintHeight_max` | `.constraintSize()` | dimension → maxHeight | Android: `android:layout_constraintHeight_max="200dp"`<br/>HarmonyOS: `.constraintSize({ maxHeight: 200 })` |
| `android:layout_constraintWidth_percent` | `.width()` | float → 百分比 | Android: `android:layout_constraintWidth_percent="0.5"`<br/>HarmonyOS: `.width('50%')` |
| `android:layout_constraintHeight_percent` | `.height()` | float → 百分比 | Android: `android:layout_constraintHeight_percent="0.5"`<br/>HarmonyOS: `.height('50%')` |
| `android:layout_constraintHorizontal_weight` | `.layoutWeight()` | float → number | Android: `android:layout_constraintHorizontal_weight="1"`<br/>HarmonyOS: `.layoutWeight(1)` |
| `android:layout_constraintVertical_weight` | `.layoutWeight()` | float → number | Android: `android:layout_constraintVertical_weight="1"`<br/>HarmonyOS: `.layoutWeight(1)` |

## 2.5.2 ConstraintLayout 辅助组件属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `android:elevation` | `.shadow()` | dimension → shadow | Android: `android:elevation="8dp"`<br/>HarmonyOS: `.shadow({ radius: 8 })` |
| `android:rotation` | `.rotate()` | float → { angle: number } | Android: `android:rotation="45"`<br/>HarmonyOS: `.rotate({ angle: 45 })` |
| `android:scaleX` | `.scale()` | float → { x: number } | Android: `android:scaleX="1.5"`<br/>HarmonyOS: `.scale({ x: 1.5 })` |
| `android:scaleY` | `.scale()` | float → { y: number } | Android: `android:scaleY="1.5"`<br/>HarmonyOS: `.scale({ y: 1.5 })` |
| `android:translationX` | `.translate()` | float → { x: number } | Android: `android:translationX="100"`<br/>HarmonyOS: `.translate({ x: 100 })` |
| `android:translationY` | `.translate()` | float → { y: number } | Android: `android:translationY="100"`<br/>HarmonyOS: `.translate({ y: 100 })` |

## 2.6.1 FlexboxLayout → Flex 属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `app:flexDirection` | `.direction()` | enum → FlexDirection | Android: `app:flexDirection="row"`<br/>HarmonyOS: `Flex({ direction: FlexDirection.Row })` |
| `app:flexDirection="column"` | `.direction()` | enum → FlexDirection | Android: `app:flexDirection="column"`<br/>HarmonyOS: `Flex({ direction: FlexDirection.Column })` |
| `app:flexDirection="row_reverse"` | `.direction()` | enum → FlexDirection | Android: `app:flexDirection="row_reverse"`<br/>HarmonyOS: `Flex({ direction: FlexDirection.RowReverse })` |
| `app:flexDirection="column_reverse"` | `.direction()` | enum → {direction: FlexDirection.ColumnReverse}` | Android: `app:flexDirection="column_reverse"`<br/>HarmonyOS: `Flex({ direction: FlexDirection.ColumnReverse })` |
| `app:justifyContent` | `.justifyContent()` | flags → FlexAlign | Android: `app:justifyContent="flex_start"`<br/>HarmonyOS: `Flex({ justifyContent: FlexAlign.Start })` |
| `app:justifyContent="flex_end"` | `.justifyContent()` | flags → FlexAlign | Android: `app:justifyContent="flex_end"`<br/>HarmonyOS: `Flex({ justifyContent: FlexAlign.End })` |
| `app:justifyContent="center"` | `.justifyContent()` | flags → FlexAlign | Android: `app:justifyContent="center"`<br/>HarmonyOS: `Flex({ justifyContent: FlexAlign.Center })` |
| `app:justifyContent="space_between"` | `.justifyContent()` | flags → FlexAlign | Android: `app:justifyContent="space_between"`<br/>HarmonyOS: `Flex({ justifyContent: FlexAlign.SpaceBetween })` |
| `app:justifyContent="space_around"` | `.justifyContent()` | flags → FlexAlign | Android: `app:justifyContent="space_around"`<br/>HarmonyOS: `Flex({ justifyContent: FlexAlign.SpaceAround })` |
| `app:justifyContent="space_evenly"` | `.justifyContent()` | flags → FlexAlign | Android: `app:justifyContent="space_evenly"`<br/>HarmonyOS: `Flex({ justifyContent: FlexAlign.SpaceEvenly })` |
| `app:alignItems` | `.alignItems()` | enum → ItemAlign | Android: `app:alignItems="flex_start"`<br/>HarmonyOS: `Flex({ alignItems: ItemAlign.Start })` |
| `app:alignItems="flex_end"` | `.alignItems()` | enum → ItemAlign | Android: `app:alignItems="flex_end"`<br/>HarmonyOS: `Flex({ alignItems: ItemAlign.End })` |
| `app:alignItems="center"` | `.alignItems()` | flags → ItemAlign | Android: `app:alignItems="center"`<br/>HarmonyOS: `Flex({ alignItems: ItemAlign.Center })` |
| `app:alignItems="baseline"` | `.alignItems()` | enum → ItemAlign | Android: `app:alignItems="baseline"`<br/>HarmonyOS: `Flex({ alignItems: ItemAlign.Baseline })` |
| `app:alignItems="stretch"` | `.alignItems()` | flags → ItemAlign | Android: `app:alignItems="stretch"`<br/>HarmonyOS: `Flex({ alignItems: ItemAlign.Stretch })` |
| `app:alignContent` | `.alignContent()` | flags → FlexAlign | Android: `app:alignContent="flex_start"`<br/>HarmonyOS: `Flex({ alignContent: FlexAlign.Start })` |
| `app:alignContent="flex_end"` | `.alignContent()` | flags → FlexAlign | Android: `app:alignContent="flex_end"`<br/>HarmonyOS: `Flex({ alignContent: FlexAlign.End })` |
| `app:alignContent="center"` | `.alignContent()` | flags → FlexAlign | Android: `app:alignContent="center"`<br/>HarmonyOS: `Flex({ alignContent: FlexAlign.Center })` |
| `app:alignContent="space_between"` | `.alignContent()` | flags → FlexAlign | Android: `app:alignContent="space_between"`<br/>HarmonyOS: `Flex({ alignContent: FlexAlign.SpaceBetween })` |
| `app:alignContent="space_around"` | `.alignContent()` | flags → FlexAlign | Android: `app:alignContent="space_around"`<br/>HarmonyOS: `Flex({ alignContent: FlexAlign.SpaceAround })` |
| `app:alignContent="space_evenly"` | `.alignContent()` | flags → FlexAlign | Android: `app:alignContent="space_evenly"`<br/>HarmonyOS: `Flex({ alignContent: FlexAlign.SpaceEvenly })` |
| `app:flexWrap` | `.wrap()` | enum → FlexWrap | Android: `app:flexWrap="nowrap"`<br/>HarmonyOS: `Flex({ wrap: FlexWrap.NoWrap })` |
| `app:flexWrap="wrap"` | `.wrap()` | enum → FlexWrap | Android: `app:flexWrap="wrap"`<br/>HarmonyOS: `Flex({ wrap: FlexWrap.Wrap })` |
| `app:flexWrap="wrap_reverse"` | `.wrap()` | enum → FlexWrap | Android: `app:flexWrap="wrap_reverse"`<br/>HarmonyOS: `Flex({ wrap: FlexWrap.WrapReverse })` |

## 2.6.2 FlexboxLayout 子组件布局属性映射

| Android XML | HarmonyOS 属性 | 类型转换 | 代码示例 |
|---|---|---|---|
| `app:layout_flexGrow` | `.flexGrow()` | float → number | Android: `app:layout_flexGrow="1"`<br/>HarmonyOS: `.flexGrow(1)` |
| `app:layout_flexShrink` | `.flexShrink()` | float → number | Android: `app:layout_flexShrink="1"`<br/>HarmonyOS: `.flexShrink(1)` |
| `app:layout_flexBasisPercent` | `.flexBasis()` | float → 百分比 | Android: `app:layout_flexBasisPercent="50%"`<br/>HarmonyOS: `.flexBasis('50%')` |
| `app:layout_flexBasis` | dimension | 固定大小 | Android: `app:layout_flexBasis="100dp"`<br/>HarmonyOS: `.flexBasis(100)` |

## 5.1 Material 按钮

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| ToggleButton | `com.google.android.material.button.MaterialButtonToggleGroup` | `RadioContainer` | 配合 Radio | 切换按钮组 |

## 5.10 Material 进度指示器

| Android 组件 | 类名 | HarmonyOS 组件 | 替代方案 | 说明 |
|---|---|---|---|---|
| CircularProgressIndicator | `com.google.android.material.progressindicator.CircularProgressIndicator` | `Progress` (type: CircularProgressType) | 配置类型 | 圆形进度指示器 |
| LinearProgressIndicator | `com.google.android.material.progressindicator.LinearProgressIndicator` | `Progress` | 配置类型 | 线性进度指示器 |

## 9.1 尺寸属性

| Android XML | HarmonyOS | 说明 | 代码示例对比 |
|---|---|---|---|
| layout_width | width | 宽度 | Android: `android:layout_width="100dp"`<br/>HarmonyOS: `Component().width(100)` |
| layout_height | height | 高度 | Android: `android:layout_height="match_parent"`<br/>HarmonyOS: `Component().height('100%')` |
| minWidth | constraintSize({ minWidth: value }) | 最小宽度 | Android: `android:minWidth="100dp"`<br/>HarmonyOS: `Component().constraintSize({ minWidth: 100 })` |
| maxWidth | constraintSize({ maxWidth: value }) | 最大宽度 | Android: `android:maxWidth="200dp"`<br/>HarmonyOS: `Component().constraintSize({ maxWidth: 200 })` |
| minHeight | constraintSize({ minHeight: value }) | 最小高度 | Android: `android:minHeight="50dp"`<br/>HarmonyOS: `Component().constraintSize({ minHeight: 50 })` |
| maxHeight | constraintSize({ maxHeight: value }) | 最大高度 | Android: `android:maxHeight="300dp"`<br/>HarmonyOS: `Component().constraintSize({ maxHeight: 300 })` |

## 9.2 边距与内边距

| Android XML | HarmonyOS | 说明 | 代码示例对比 |
|---|---|---|---|
| layout_margin | margin | 外边距 | Android: `android:layout_margin="10dp"`<br/>HarmonyOS: `Component().margin(10)` |
| layout_marginTop | margin({ top: value }) | 上边距 | Android: `android:layout_marginTop="10dp"`<br/>HarmonyOS: `Component().margin({ top: 10 })` |
| layout_marginBottom | margin({ bottom: value }) | 下边距 | Android: `android:layout_marginBottom="10dp"`<br/>HarmonyOS: `Component().margin({ bottom: 10 })` |
| layout_marginLeft | margin({ left: value }) | 左边距 | Android: `android:layout_marginLeft="10dp"`<br/>HarmonyOS: `Component().margin({ left: 10 })` |
| layout_marginRight | margin({ right: value }) | 右边距 | Android: `android:layout_marginRight="10dp"`<br/>HarmonyOS: `Component().margin({ right: 10 })` |
| layout_marginStart | margin({ start: value }) | 起始边距 | Android: `android:layout_marginStart="10dp"`<br/>HarmonyOS: `Component().margin({ start: 10 })` |
| layout_marginEnd | margin({ end: value }) | 结束边距 | Android: `android:layout_marginEnd="10dp"`<br/>HarmonyOS: `Component().margin({ end: 10 })` |
| padding | padding | 内边距 | Android: `android:padding="10dp"`<br/>HarmonyOS: `Component().padding(10)` |
| paddingTop | padding({ top: value }) | 上内边距 | Android: `android:paddingTop="10dp"`<br/>HarmonyOS: `Component().padding({ top: 10 })` |
| paddingBottom | padding({ bottom: value }) | 下内边距 | Android: `android:paddingBottom="10dp"`<br/>HarmonyOS: `Component().padding({ bottom: 10 })` |

## 9.4 显示属性

| Android XML | HarmonyOS | 说明 | 代码示例对比 |
|---|---|---|---|
| background | backgroundColor | 背景色 | Android: `android:background="#FF0000FF"`<br/>HarmonyOS: `Component().backgroundColor('#FF0000FF')` |
| background | backgroundImage | 背景图 | Android: `android:background="@drawable/bg"`<br/>HarmonyOS: `Component().backgroundImage($r('app.media.bg'))` |

## 9.5 边框与圆角

| Android XML | HarmonyOS | 说明 | 代码示例对比 |
|---|---|---|---|
| elevation | shadow | 阴影效果 | Android: `android:elevation="10dp"`<br/>HarmonyOS: `Component().shadow({ radius: 10, color: '#80000000', offsetX: 0, offsetY: 5 })` |
| cardElevation | shadow | 卡片阴影 | Android: Material 卡片属性<br/>HarmonyOS: `Column().shadow({ radius: 8, color: '#30000000' })` |

## 9.6 变换属性

| Android XML | HarmonyOS | 说明 | 代码示例对比 |
|---|---|---|---|
| rotation | rotate | 旋转角度 | Android: `android:rotation="90"`<br/>HarmonyOS: `Component().rotate({ angle: 90 })` |
| scaleX / scaleY | scale({ x, y }) | 缩放 | Android: `android:scaleX="1.5"`<br/>HarmonyOS: `Component().scale({ x: 1.5, y: 1 })` |
| translationX / translationY | translate({ x, y }) | 平移 | Android: `android:translationX="100"`<br/>HarmonyOS: `Component().translate({ x: 100 })` |

## 9.8 单位换算（API 20/21）

| Android | HarmonyOS | 换算关系 | 说明 |
|---|---|---|---|
| dp | vp | 密度无关像素 | Android: `16dp` ≈ HarmonyOS: `16vp` |
| sp | fp | 字体像素 | Android: `16sp` ≈ HarmonyOS: `16fp` |
| px | px | 像素 | Android: `16px` = HarmonyOS: `16px` |
