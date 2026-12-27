# Android 功能定位

| 线索 | 追到的实际入口 |
|---|---|
| Gradle 模块和产品变体、合并清单 | 启动 Activity、别名、深链、通知入口和权限 |
| 导航图、FragmentTransaction、NavHost | 起始页、路由参数、条件跳转、返回栈 |
| DrawerLayout、BottomNavigationView、ViewPager、TabLayout | 菜单 ID、选中监听、实际承载内容、隐藏入口 |
| XML、Compose、程序生成和自绘 | 控件绑定、状态来源、手势、渲染分支和事件处理器 |

先用业务文案、资源键和录屏建立可观察的功能清单。容器不单独重复计入子功能。按事件处理器追踪 ViewModel、服务、网络与持久化，标注跨模块共享实现。对照构建变体、登录状态、特性开关、菜单和长按入口反查遗漏。用[功能提取表](features.md)记录触发条件和源符号，并用实际执行证据核对。
