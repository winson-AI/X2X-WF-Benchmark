# 界面与行为映射契约

本页说明 Android 到 React Native 的迁移约束。

|源语义|目标候选|验收|
|---|---|---|
|EditText 与输入过滤|TextInput 与受控状态|组合输入、选择区、粘贴、错误提示及键盘关闭|
|RecyclerView 稳定 ID|FlatList 和稳定 key|分页、复用、滚动恢复及空态|
|Activity 返回和恢复|项目导航栈与生命周期监听|硬件返回、重复进入、清理和深链|
|drawable / selector|原图资源、密度变体与交互状态|尺寸、着色、禁用态、点击热区|
|同步 SDK 调用|平台适配器或已注册原生模块|错误、取消、幂等、卸载后回调与实际 bundle 版本|
