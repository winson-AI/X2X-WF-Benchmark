# UI 评估流程

按状态主动取证时使用[采集 Hook](capture-hook.md)。先核对每个状态所需的证据通道，再准备应用环境。复核已有证据时跳过设备操作。

1. 确定比较边界。锁定版本、页面、入口、主题、语言、字体、视口、权限及允许差异。记录不可验证的前置条件。
2. 分析实现。用 `component_map.py` 或同等清单建立两端对应关系。为组件、组合和页面分别记录唯一 ID、代码位置、依赖、交互和动态效果。由 `ui_analysis_gate.py` 检查[分析摘要](ui-analysis-precondition.md)。
3. 构造[输入矩阵](mock-matrix.md)。把共享输入绑定到可复现状态。无法隔离的单元按[升层规则](unit-escalation-triggers.md)处理。需要探针时先核验[源码边界](eval-precondition.md)。
4. 采集或导入证据。核对[请求身份](data-contract.md)、[起点](start-alignment.md)、环境与稳定帧。交互需要操作前后证据，动态效果按[时序协议](video-channel-transient-protocol.md)取证。
5. 运行 `comparability_gate.py` 与 `render_fidelity.py`。保留所有计划样本与失败原因。仅对可比样本计算适用的像素、布局、结构、时序和交互指标。用 `ui_scores.py` 汇总。
6. 按[报告流程](reporting.md)展示证据、有效覆盖率、诊断和未测项。渲染结果仅覆盖被测状态，不能据此认定完整业务等价。
