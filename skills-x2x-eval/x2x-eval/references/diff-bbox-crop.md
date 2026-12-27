# 差异包围盒对齐裁剪（diff-bbox-aligned-v2）

> 诊断级截图裁剪口径。用于**暴露双端部件在宿主里的真实位置关系**（修正 `scoreAlign=own`
> 各端自身主体框左上角对齐掩盖起点偏移的问题），并在对齐差异区上重算像素指标。
> **不替代** `normalization.cropTo=subject-bbox` 正式验收口径；正式 `report-ui.html` 与回执保持不动。
> 执行器：`scripts/diff_crop_report.py`（`--self-test`）。坑类见 [pitfalls.md](pitfalls.md)
> 「own-subject-box 各端起点不一致致视觉错位」「报告缩略图整图致组件看似空白」。

## 1. 为什么需要它（问题）

正式像素口径 `cropTo=subject-bbox` + `scoreAlign=own`：各端按**自身**主体框裁剪、左上角对齐、比较交集。
当部件在两端宿主里渲染位置不同（如悬浮导航、起点偏移），own 对齐会把两端各自框左上角拼在一起，
**视觉上看似对齐，实则掩盖了真实屏幕位置差**。

同一组件两端的主体框顶边可能存在偏移。
own 裁剪后四列看似对齐；但真实屏幕上两端部件位置不同。评审需要看到这一错位。

## 2. 裁剪策略（左上作为起点·相同屏幕）

对同一状态的双端整图（同坐标系、同分辨率）：

1. **首行对齐**两张截图，做像素差（RGB **逐通道最大绝对差** `max(|ΔR|,|ΔG|,|ΔB|)`，色偏也算差异）；
2. 裁剪**上边** = 像素差**非全 0 的第一行**；
3. 裁剪**下边** = 像素差**非全 0 的最后一行**；
4. 裁剪**左边** = 像素差**非全 0 的第一列**；
5. 裁剪**右边** = 像素差**非全 0 的最后一列**。

围成的包围盒即 `diff-bbox`。**双端裁到同一个 diff-bbox**（同坐标对齐），因此四列里两端部件的
真实相对位置一目了然（错位会同时出现在框内不同高度）。

```
box = {x: 首非零列, y: 首非零行, w: 末非零列-首非零列+1, h: 末非零行-首非零行+1}
```

- 尺寸不一致时先把目标端 resize 到源端尺寸再求差（同屏幕口径）。
- **内容原点前置（content-origin-v1）**：求差前先剔状态栏/导航栏——双端裁到各自 `contentBand`
  （截图操作记录于 capture-manifest，`live_capture_lib.content_band` 树宿主内容带优先）的**交集**，
  像素差与指标仅在该带内计算；返回框为整图坐标（y 加回带起点）。状态栏属 OS chrome 而非项目代码，
  不入比较区。
- **diff 全 0**（双端逐像素一致）→ 无非零行/列 → 回退整图，标注 `identical-full-frame`，S_pixel≈1。
- 差异像素占比 `diffAreaRatio = 非零像素数 / 总像素数` 随回执披露。

## 3. 重算指标

在 diff-bbox（双端同框）上复用 `pixel_metrics.py` 同式重算：
SSIM / MSE / PSNR / LPIPS(alex) / Edge SSIM / MAE / colorDist，
缺省权重下 `S_pixel = 0.40·SSIM + 0.30·nLPIPS + 0.15·nPSNR + 0.15·nMSE`（缺 LPIPS 按可用权重重归一，与 ui_scores 同式）。
LPIPS 要求裁剪区最短边 ≥64px，否则记 N/A。

## 4. 诚实边界（务必随分数披露）

- **诊断口径，不替代正式验收**：diff-bbox 排除完全一致像素、聚焦差异区，比较区域 ≠ subject-bbox，
  分数**不可直接互比**（可能高也可能低——框含匹配白边时偏高，框纯差异区时偏低）。
  逐态并列正式 subject-bbox S_pixel 供参照。
- **不可比态仍 N/A 留分母**：`comparability_gate` 判 N/A 的态（宿主闪屏/空白/过渡帧/缺绑定）
  不以闪屏帧计分，整图仅作证据。stable 干净渲染门与像素判据两道缺一不可（见 pitfalls）。
- **状态栏/导航栏已剔除（content-origin-v1）**：属 OS chrome 而非项目代码，不入比较区；
  带内宿主壳差异（宿主导航/背景等）仍属真实像素差，按策略保留并披露。
  bandless（缺树且像素回退失败）如实披露 provenance，不虚构内容原点。
- **既有保留**：正式 `report-ui.html` 与全部回执 sha 不变；diff-bbox 产物独立命名。

## 5. 用法与产物

```bash
python3 scripts/diff_crop_report.py --config eval-config.json [--viewport <WxH>] \
        [--no-lpips] [--reuse] [--out <html>]
python3 scripts/diff_crop_report.py --self-test
```

- `--reuse`：复用 `receipts/diffcrop-pixel.json` 已算指标，仅重建 HTML（不重跑 LPIPS，迭代版式用）。
- 产物：
  - `report-ui-diffcrop.html`（独立诊断报告，复用 `ui_report_template.html` 主题 + `build_report_ui.cmp4` 四列 + 叠加黄线 JS）；
  - `receipts/diffcrop-pixel.json`（逐态 diff-bbox/指标/正式参照/原图路径 + summary）。
- 路径/端标签/run_id/viewport 全部 config 驱动（`RoundPaths`），无仓库/设备名硬编码。

## 6. 原图佐证链接

每个四列块附**裁剪前原图（源/目标全帧）`file://` 链接 + 完整绝对路径**
（`build_report_ui.cmp4` 统一注入，正式报告与 diff-bbox 报告均含），点击可打开原始截图备佐证查询。
回执 `diffcrop-pixel.json` 逐态亦记录 `sourcePng`/`targetPng` 绝对路径。

## 7. 与正式口径的关系（速查）

| 口径 | 裁剪区 | 对齐 | 用途 |
|---|---|---|---|
| `subject-bbox` + `scoreAlign=own`（正式） | 各端自身主体框 | 各端左上角对齐交集 | 正式验收 S_pixel |
| `subject-bbox` + `scoreAlign=union` | 双端主体外接框并集 | 同坐标 | 既有比对 |
| **`diff-bbox`（本文 v2）** | 双端像素差非零包围盒（**内容带交集内**，剔状态栏/导航栏） | **双端同框同坐标** | 诊断·暴露真实位置差 |
| `subject-bbox` + `crop.scoreAlign=diff-bbox` | 同本文 diff-bbox（首/末非零行/列） | **双端同框同坐标** | 正式像素比较区域（`normalization.crop.scoreAlign=diff-bbox`，指标/回执/报告与正式口径同管线） |
| `cropTo=none` | 整图 | 同坐标 | 旧口径 |