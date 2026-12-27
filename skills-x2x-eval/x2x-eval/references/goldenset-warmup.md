# 黄金集预热（goldenset warmup）

> 当前状态：**预留**。人工标注黄金集为空，主流程照常产出诊断值，但**不得**把
> 「自动判定自洽」当成「人工验证通过」。

`goldenset/` 是人工真值的固定落点，`scripts/goldenset.py` 提供骨架、就绪检查与评分。
黄金集与主评估解耦：没有黄金集时主流程不阻断；就绪后才用于校准自动身份/对齐指标。

## 1. 目录契约

| 文件 | 作用 |
| --- | --- |
| `meta.json` | `{schema:"goldenset-1", version, status, labeler, scope, note}`；`status=ready` 表示可用 |
| `features.jsonl` | 条目级真值：稳定 `id`、`module`、`title`、`status`、`anchors` 等 |
| `pairs.jsonl` | 对齐级真值：`old`/`new`/`decision ∈ match·split·merge·unmatch`/`evidence` |
| `README.md` | 标注口径、边界与仲裁记录 |

## 2. 命令

```bash
# 生成骨架（status=warmup，条目为空）
python3 scripts/goldenset.py init --out goldenset --labeler <标注者> --scope <范围>

# 检查结构/就绪；空集或未就绪返回 WARMUP_NOT_READY
python3 scripts/goldenset.py check --goldenset goldenset
python3 scripts/goldenset.py check --goldenset goldenset --strict   # 未就绪退出 2

# 就绪后：人工真值 vs 自动预测
python3 scripts/goldenset.py score --goldenset goldenset --predictions pred.jsonl
```

`score` 输出条目级 precision/recall/F1（含状态不一致清单）与对齐级 Cohen κ/一致率；
这些必须与自动指标**并列披露**，κ 低说明对齐判定不可信，不能用平均分掩盖。

## 3. warmup 待办（TODO）

1. **分层抽样**：覆盖 `part`/`none`/方向翻转等边界态；稳定态可抽样，但需记录抽样率。
2. **双人独立标注 + 仲裁**：记录标注者、分歧条目、仲裁结论与理由；禁止单人事后回填。
3. **改就绪**：把 `meta.json` 的 `status` 改为 `ready`，补全 `labeler`/`scope`。
4. **跑分对齐**：`goldenset.py score` 得 P/R/F1/κ，与主报告自动指标并排；据此校准
   `config.acceptance` 阈值，再把 `mode` 从 `warn` 转为 `block`。
5. **版本化**：黄金集变更保留既有哈希（`check` 输出 `fileHashes`），不覆盖旧标注。

## 4. 反模式

- 把「K 次判定一致」当人工真值（同模型同提示不是独立证据）。
- 黄金集只挑自动判定容易的样本（选择性标注会抬高分数）。
- 用黄金集分数替换主指标，或反之用主指标掩盖黄金集低 κ。
