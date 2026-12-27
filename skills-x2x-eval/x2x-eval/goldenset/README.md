# 黄金集（预留）

本目录是人工标注黄金集的预留位。当前为空，主评估照常产出诊断值，但不得声称「人工验证通过」。

## 标注口径
- 条目级：每条真值必须有稳定 id 与源码/证据锚；状态枚举与主流程一致。
- 对齐级：old→new 的 decision ∈ match / split / merge / unmatch，并附证据；ID-only 对齐不得标 match。

## warmup 待办（TODO）
1. 抽取分层样本（至少覆盖 part/none/翻转边界，稳定态可抽样）。
2. 双人独立标注 + 分歧仲裁，记录标注者与仲裁结论。
3. 把 meta.json 的 status 改为 ready，并填 labeler/scope。
4. 运行 `goldenset.py score` 得到 precision/recall/F1/κ，与自动指标并排披露。
