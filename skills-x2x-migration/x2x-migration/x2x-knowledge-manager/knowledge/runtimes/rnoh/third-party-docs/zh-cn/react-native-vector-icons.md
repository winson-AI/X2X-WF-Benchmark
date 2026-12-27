# vector-icons 适配要点

本地整理摘要，非官方全文；字体显示不代表原生取图等能力均已验证。

- 复用路径：RN 0.77 文档使用原包 `react-native-vector-icons@10.2.0`，不是改成臆测的 `@react-native-ohos/*` 包。
- 按实际使用的字体族复制 TTF 到 `rawfile/fonts`，在 RNApp 的 `fontResourceByFontFamily` 注册。
- 注册键须匹配 JS 的 fontFamily；文件名、字体族名、glyph map 必须配套。
- 保留原图标名称、颜色、大小及按钮行为，不用普通文本或空白替代图标。

WorkNotes 样本为界面组件保留 MaterialCommunityIcons 字体；不能由此推广为全库字体和原生方法均已验证。
检查最终 HAP 中字体路径与字节，并覆盖组件库间接使用的字体族。
快照中 RN 0.82+ 已拆成 `@react-native-vector-icons/*` 子包；不能直接套用 10.x 目录与注册键。
没有证据时不预置额外原生补丁。

来源：CPF-RN/usage-docs，提交 `37f91b68838de71dbe58911734f245b093f1a4ac`。
原文路径：`zh-cn/react-native-vector-icons.md`；字体接入另据 WorkNotes 穿刺记录。
