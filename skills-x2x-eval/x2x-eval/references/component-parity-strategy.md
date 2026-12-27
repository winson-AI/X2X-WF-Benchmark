# 组件对齐策略（card / group / page 由小到大 · 同数据同起点）

> 本文是「组件 → 楼层 → 页面」三粒度评估的**执行策略层**：评估对象排序、对齐方式、
> 分诊原则。指标公式见 methodology §8.2，起点对齐硬条件见 start-alignment
> 「fixture 级起点对齐」节，宿主通道见 engine-fix-preconditions §9。

## 1. 评估对象：card / group / page（由小到大）

| 序 | 对象 | 粒度 | 说明 |
|---|---|---|---|
| ① | **card** 卡片 | 最小 | 信息流卡族（feedsContainer：graphic/video/topic/ranking/review/…） |
| ② | **group** 楼层 | 组合 | 楼层/组合组件（rankingGroup 家族、SignInFloor 分区、cardRow 子件） |
| ③ | **page** 页面 | 最大 | 页面编排（页面容器/导航/Tab + 页面级回放） |

**由小到大**的推进理由：
- card 粒度最可控（单一组件 + 单一 dto， props 接线可枚举），先打通；
- group 复用 card 的数据契约与宿主机制，验证组合与楼层路由（floorVm kind 链）；
- page 才引入编排、事件链与多数据源，任何 card/group 层问题都会在 page 层放大。

## 2. 对齐方式：同一份 mock 数据 + 同一组件（with attributes）+ 双端同起点

三同原则：

1. **同一份 mock 数据**：同一 fixture（inputSha256 文件哈希三方对账：mock-set 规范源 ≡
   双端 binding 文件），before/after 两态（交互刷新态 afterInputSha256 同口径）。
2. **同一组件 with attributes**：双端各自隔离宿主内渲染**同一真实组件**，props/attributes
   按组件真实接口接线（componentTag 路由；props 形状错配=渲染空白，见 engine-fix §9.2）。
   禁止整页截图裁剪冒充、禁止数据面板兜底冒充组件渲染。
3. **双端同起点**：alignPad（design px 标定）+ position:relative，双端组件顶边偏差 ≤8px
   （start-alignment「fixture 级起点对齐」节）；起点未对齐的 fixture 判 blocked 留分母，不进评分。
4. **交互 = 数据真实变化**：宿主级下拉/刷新事件流触发 before↔after 数据交换
   （after 派生标准见 mock-matrix §3.1b），回执带 before/after 双数据身份；只做
   "回执 + 可视状态条"不构成真实交互（状态条属 debug 层，干净预览不可用）。

## 3. 分诊原则：细节 vs 大面（框架/容器/数据问题）

**初步预期：组件评估只应有细节上的差异（字体渲染/圆角/局部留白/个别字段排版）；
大面（布局结构/内容集合/颜色基调/起点/尺寸量级）应基本一致。**

| 观测 | 判定 | 归因去向 |
|---|---|---|
| 细节差异（局部像素/个别字形/边距 ±几 px） | 正常 | 组件级 diff 清单，进修复轮 |
| 大面不一致：内容缺失/空白/占位 | **异常** | **数据问题**（dto 形状/字段缺失/props 断链） |
| 大面不一致：起点漂移/整卡偏移 | **异常** | **容器问题**（design px 缩放/起点对齐/定位锚丢失） |
| 大面不一致：结构族缺失（整类卡不渲染） | **异常** | **框架问题**（组件通道/usingComponents/构建产物） |

执行纪律：
- 大面异常先归因**框架/容器/数据**三选一，修复后再进组件细节评分；不得在框架性
  偏差上计算逐像素分（分数无意义，如实标 blocked + 归因）。
- **触摸消费组件**：内部含 swiper/scroll 等手势容器的组件会消费宿主级下拉手势
  （交互回执丢失）——该类 fixture 如实披露"页面级手势被组件消费"，不以回执缺失
  判失败；必要时启用组件内原生刷新通道或框架级下拉作为备用事件源。
- 细节层用 S_pixel/SSIM + 差异图（pixel-with-tree-diagnostics-v1）；
  大面层用「双端均正确 render」颜色分档 + 结构性探测器（深色占比/内容段分布）。

## 4. 指标计算状态（如实披露，本策略的验收账面）

| 指标通道 | 状态 |
|---|---|
| 截图（静态 + before/after 四图） | ✅ 逐 fixture 双端采集 |
| UI 像素指标（SSIM/MAE/PSNR，诊断层） | ✅ 逐 fixture 计算 |
| 交互回执/录屏/换数据差分 | ✅ 逐 fixture |
| **DOM 指标（dom_metrics.py 统一 schema 通道）** | ⚠️ 树已采集（uiautomator XML）但未归一化进
  统一 schema——fixture 级 DOM 一致率未按 v2 通道计算，如实披露；树文本以可达性证据留档 |
| 结构分 S1-S6 | ❌ 不适用（跨框架树不可直接比，仅诊断） |

## 5. 与既有口径的关系

- 不取代 methodology §8（三粒度公式与分母）；本文是执行策略与分诊层的补充。
- 与 mock-matrix §2 采集分型（static/interactive）正交：分型决定采什么，
  本文决定按什么顺序评、大面异常先归因再评分。
EOF
