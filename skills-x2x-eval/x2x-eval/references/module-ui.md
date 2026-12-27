# 模块 UI 诊断分

准备取证时确定基础页、交互页和权重，保留配置摘要。仅在明确启用时计算。示例如下。

```json
{
  "videoScoring": {"version": "video-v2"},
  "moduleUi": {
    "weights": {"static": 0.6, "dynamic": 0.4},
    "interactivePages": ["guide", "picker"]
  },
  "offlineVideo": {
    "configs": ["guide-capture.json", "picker-capture.json"],
    "pageToVideo": {"guide": "guide-round-trip", "picker": "picker-search"}
  }
}
```

- 静态分取可比基础页的 S_pixel 算术平均，每个页面只算一次。排除 #after、缺证据和错页，保留缺失清单。有未计分页时模块标记 PARTIAL。静态全缺不合成。
- 动态分取每个交互页的 videoComposite 等权平均。需要实际动作时间线，禁止遗漏预先声明的交互页或重复使用同一段视频。任一交互页没有得分时只展示覆盖率和可用的单项分，模块分为 N/A。证据摘要不符直接阻止合成。
- 模块分取两个维度均分的加权和，权重均为正且相加等于 1。计算保留页面指标原精度，报告乘以 100 后展示两位小数。示例的 60/40 是可配置权重。COMPLETE 表示计分覆盖完整。验收仍须独立核对功能、绑定和渲染回执。
- [视频公式](video-channel-transient-protocol.md)中的时长和帧数比描述录制规模。不同采集方式不宜直接做跨轮性能比较。步骤标题参与 v2 分页判定。运动时长单列。多步页面只贡献一份动态分。
- 在 `module-ui.json` 核对 `videoScoringVersion`、`dynamic.missingReasons` 和两个分母。动态分缺项时不把权重转给静态。仅有画面变化的导航页可计视觉分，另列未核实的落点。复核时保留历史回执，在独立目录按同一版本重算所有页面。禁止直接比较两个版本的分差来判断实现进退。
- 直接实拍可省略 offlineVideo。合并旧证据时主配置关闭实时采集，configs 指向各次原配置的离线副本。保留原 run.id、设备、动作和回执，副本 outputRoot 指向本轮已核验的同一 ends 目录。每段视频的原状态 ID 必须唯一，新增视频可与同一页的独立静态对照使用不同 ID。不得更名伪造旧回执。核对同项目、版本、主题和起点，再运行 video_metrics.py、ui_scores.py 和报告入口。结果位于 metrics/module-ui.json 和报告首行，B.3.2 列出逐页分数。
