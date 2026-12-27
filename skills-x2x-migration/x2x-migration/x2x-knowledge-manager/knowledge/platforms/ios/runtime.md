# iOS 运行核对

按实际 workspace、scheme、Configuration 和 destination 选择构建。分别记录 SDK、模拟器 runtime、UDID、语言、字号和安全区。用 xcrun simctl list devices available 核对可用设备，按 UDID 启动测试包并以 simctl io 截图或录屏。真机签名、Keychain、推送与生物认证单独核验。

从 Scene、导航栈、SwiftUI 状态与 UIKit target/action 定位事件。通过 XCTest 可访问性标识核验顺序、焦点、禁用态和返回后的副作用。
