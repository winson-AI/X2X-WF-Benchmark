# Android 功能提取表

以下映射表定义了Android源代码中各类结构化内容如何转换为功能树节点。`source_section` 使用 Android UI 交互原语命名，不依赖任何特定 App 的类名约定。**层级**列使用"父深度+1"而非固定值，确保挂载深度与骨架树一致。

| 源码内容 | 提取为 | source_section | 层级 | 示例 |
|---------|-------|---------------|-----|------|
| Preference XML项（SwitchPreference） | 开关配置功能 | preference | 父深度+1 | prefPauseOnHeadsetDisconnect → "耳机断开暂停" |
| Preference XML项（ListPreference） | 选项配置功能 | preference | 父深度+1 | prefTheme → "主题" |
| Preference XML项（EditTextPreference） | 输入配置功能 | preference | 父深度+1 | prefQuickDicDir → "QuickDic目录" |
| Preference XML项（SeekBarPreference） | 数值配置功能 | preference | 父深度+1 | prefFontSize → "字体大小" |
| Preference XML分类（PreferenceCategory） | 功能分组 | preference | 父深度+1 | PreferenceCategory title → 组名（仅作分组容器，不独立提取） |
| Preference XML嵌套（PreferenceScreen） | 子设置页入口 | preference | 父深度+1 | PreferenceScreen key → 子设置页名 |
| ListPreference entryValues/entries | 枚举选项 | enum_options | 父深度+1 | speed_options数组 → "0.5倍速"/"1倍速"等 |
| Menu XML项（showAsAction="always/ifRoom"） | 可见操作入口 | menu_xml | 父深度+1 | menu item title → 主操作名 |
| Menu XML项（showAsAction="never"） | 溢出操作入口 | menu_xml | 父深度+1 | menu item title → 溢出操作名 |
| Menu XML groups（overflow项集合） | 溢出容器 | menu_xml | 父深度+1 | menu group → "更多"容器 |
| onCreateOptionsMenu 编程式菜单项 | 编程式操作入口 | menu_programmatic | 父深度+1 | menu.add() 调用中的标题 → 语义名 |
| onCreateContextMenu 上下文菜单项 | 长按操作项 | context_menu | 父深度+1 | 长按列表项触发的菜单，如"复制"/"删除"/"分享" |
| FloatingActionButton | 浮动操作按钮 | fab | 父深度+1 | FAB控件，如搜索/添加/切换按钮 |
| ToggleButton/Switch/Button | 开关/按钮控件 | toggle | 父深度+1 | 二态切换或独立按钮 |
| AlertDialog/DialogFragment 按钮组 | 弹窗操作选项 | dialog | 父深度+1 | 确认/取消/重置等按钮 |
| AlertDialog 选项列表 | 弹窗选项 | dialog | 父深度+1 | setSingleChoiceItems 中的每个选项 |
| BottomSheetBehavior/BottomSheetDialog | 底部弹出面板 | bottom_sheet | 父深度+1 | 底部弹出操作区 |
| DrawerLayout/NavigationView | 侧滑导航入口 | drawer | 父深度+1 | 侧滑菜单中的每个导航项 |
| TabLayout/ViewPager | 标签导航 | tab_pager | 父深度+1 | TabLayout中的每个Tab |
| SurfaceView/TextureView/onDraw 自定义绘制 | 自定义交互控件 | custom_view | 父深度+1 | 相机预览、画板、手势识别。**标准 Android 控件（Button/ImageButton/TextView/ToggleButton）不归入此类** |
| @Composable/NavHost/composable() | 声明式UI组件 | compose | 父深度+1 | Compose声明的页面和导航目标 |
| Enum类值 | 离散选项 | enum_options | 父深度+1 | SortOrder.ASC → "升序" |
| Intent filter actions | 外部触发入口（blocked） | intent_filter | 标注 blocked | 不进入意图生成，仅作 App 能力描述 |
| BroadcastReceiver | 系统事件响应 | intent_filter | 父深度+1 | RECEIVE_BOOT_COMPLETED → "开机自启" |
| SearchView/queryTextListener | 搜索功能 | search | 父深度+1 | 搜索入口和搜索结果操作 |
| fragmentTransaction/startActivity | 导航跳转 | navigation | 父深度+1 | Fragment/Activity间的导航路径 |
| strings.xml 字符串项 | 用户可见标签 | （用于命名） | — | R.string.xxx → 语义标签，不独立提取为功能点 |
| strings.xml string-array项 | 选项列表 | enum_options | 父深度+1 | 与ListPreference关联时提取 |
| Spinner 下拉选择 | 选项配置功能 | spinner | 父深度+1 | layout XML 中 Spinner 的 entries/adapter 选项，每个选项 = 独立子节点 |
| SeekBar（layout XML 中，非 Preference） | 数值调节功能 | seekbar | 父深度+1 | 相机曝光补偿、焦距、音量滑块等。有 max/min/progress 属性 |
| BottomSheet 内操作项 | 弹出操作选项 | bottom_sheet | 父深度+1 | BottomSheet/MenuBottomSheet 中的每个按钮/菜单项 = 独立功能点。BottomSheet 既是容器，其内部每个操作项也要提取 |
| 自定义弹出菜单（非标准 Android PopupMenu/menu.add） | 编程式弹出选项 | menu_programmatic | 父深度+1 | 自定义 View 的弹出选择面板（如 PopupMenuModel/DataBinding 弹出选择），提取每个选项 |
| 代码级动态参数键（SettingKeys/ParameterManager） | 动态配置功能 | custom_view | 父深度+1 | Java/Kotlin 代码中定义的参数键（ISO/快门速度/对焦模式等），有离散选项时每个选项 = 子节点 |
