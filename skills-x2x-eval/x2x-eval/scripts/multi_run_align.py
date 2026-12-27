#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""多轮对齐聚合器（multi-run alignment · deterministic-extraction.md L1 的 N 轮执行侧）。

用途：同一源/目标工程重复采样 N 轮（默认 3）→ 跨轮对齐去重 → 共识判定 + 逐条置信度
     → 置信度 ≥ 阈值（默认 0.85）的最终列表 + 低于阈值的仲裁披露桶（不静默删除）。
划分语义规范（对齐/共识/去重依据）见 references/semantic-caliber.md。

置信度规则（多轮共识统计，见 references/semantic-caliber.md）：
  final = 在场 ≥3 轮 且 置信度 ≥ 阈值（默认 0.85）——「保留重复出现 3 次且置信度达标」
  N 轮全采到且判定全一致   → 0.95（双盲一致档，留同源共同错误余量）
  在场 ≥3 轮且多数判定     → 0.85（仲裁档：取多数判定，异见写入 note）
  在场 ≤2 轮（含两轮一致） → 0.50（进仲裁桶：单/双轮枚举不足以入分母，由仲裁按源码置信度裁决）
  在场 ≥3 轮但无稳定多数   → 0.50（进仲裁桶）

对齐键（优先级；均不命中 = 该轮枚举层独立新增）：
  FP ：① census 符号指纹（--symbols，稳定 ID 域：锚→包围符号绑定）
        ② 源码锚：sourceEvidence 同文件且行区间 IoU ≥ 0.25
        ③ 模块 + 归一化标题模糊 ≥ 0.80（下界）
  TC ：① FP 介导键：重映射后的最终 FP 集合 + type（迁移对齐范式的合成用例主键；
        fps 全部可映射时优先，单轮内多条同键为同型变体，见 semantic-caliber §2）
        ② --stable-ids 时相同 id
        ③ 源脚本锚：note 中 scripts/test-*.cjs:行 完全一致
        ④ 归一化标题模糊 ≥ 0.82（fps 无法映射时的兜底）
  TRK：① census 符号指纹（--symbols）
        ② 源调用点锚：source 同文件且行号差 ≤ 10
        ③ 归一化名称一致

输出（--out-dir）：
  fp.all.jsonl / tc.all.jsonl / trk.all.jsonl        全量对齐结果（含 confidence/votes/runs）
  fp.final.jsonl / tc.final.jsonl / trk.final.jsonl  ≥ 阈值最终列表（TC 的 fps 重映射到最终
        FP id 并裁剪到最终 FP 域；裁剪后为空的 TC 归入 unresolved）
  fp.unresolved.jsonl / tc.unresolved.jsonl / trk.unresolved.jsonl   < 阈值仲裁桶
  alignment-summary.json                             对齐/去重/置信度统计（含诚实披露）

用法：
  multi_run_align.py --fp a.jsonl b.jsonl c.jsonl --tc a.jsonl b.jsonl c.jsonl \
      --trk a.jsonl b.jsonl c.jsonl --labels v0,v1,v2 --out-dir <dir> [--min-confidence 0.85]
  multi_run_align.py --self-test
"""
import argparse
import difflib
import json
import os
import re
import sys
from collections import Counter

FP_STATUSES = ('full', 'part', 'none', 'none-platform', 'none-dissolved')
TRK_STATUSES = ('ok', 'part', 'miss')
UNANIMOUS_3 = 0.95
ARBITRATED = 0.85
UNRESOLVED = 0.50
DEFAULT_MIN_CONF = 0.85


def die(msg):
    print(f'[multi-run-align] FAIL {msg}', file=sys.stderr)
    sys.exit(2)


def log(msg):
    print(f'[multi-run-align] {msg}', file=sys.stderr)


def norm_title(t):
    t = re.sub(r'[\s/|()（）：:，,、·—\-—]+', '', (t or '').lower())
    return re.sub(r'[a-z0-9_.]', '', t) or (t or '')


# ---------------------------------------------------------------- 锚解析（启发式，容错）

_LINE_REF = re.compile(r'(?:[Ll]\s?|[:：]\s?)(\d{1,5})(?:\s*[-–~,，]\s*(?:[Ll]\s?)?(\d{1,5}))?')
_LINE_RANGE = re.compile(r'(?<![.\w])(\d{1,5})\s*[-–]\s*(\d{1,5})(?![\w])')
_FILE_TOKEN = re.compile(r'([^\s:：#]+?\.[A-Za-z]{1,5})')
_TC_SCRIPT = re.compile(r'(scripts/[\w./-]+\.cjs)[:：](\d{1,5})')


def parse_lines(section):
    """从 source_section / 证据串提取行区间（L48,55 / L412-486 / :412 / 189-203 等形态）。"""
    if not section:
        return []
    out = []
    for m in _LINE_REF.finditer(str(section)):
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        if 1 <= a <= 100000 and b >= a and b - a < 5000:
            out.append((a, b))
    for m in _LINE_RANGE.finditer(str(section)):
        a, b = int(m.group(1)), int(m.group(2))
        if 1 <= a <= 100000 and b >= a and 200 < b - a < 5000:
            out.append((a, b))
    return out


def file_token(evidence):
    """取证据串中首个文件路径 token（'src/x.tsx:...' → 'src/x.tsx'）。"""
    if not evidence:
        return None
    m = _FILE_TOKEN.match(str(evidence).strip())
    return m.group(1) if m else None


def first_line(evidence):
    lines = parse_lines(evidence)
    return lines[0][0] if lines else None


def iou(a, b):
    """两个 (start,end) 行区间的 IoU；无行区间返回 None。"""
    if not a or not b:
        return None
    inter = max(0, min(a[1], b[1]) - max(a[0], b[0]))
    if inter <= 0:
        return 0.0
    union = (a[1] - a[0]) + (b[1] - b[0]) - inter
    return inter / union if union > 0 else 0.0


# ---------------------------------------------------------------- 加载与校验（fail-closed）

def load_jsonl(path, what, statuses, status_key):
    if not path or not os.path.exists(path):
        die(f'{what} 输入不存在: {path}')
    rows, seen = [], set()
    for ln, line in enumerate(open(path, encoding='utf-8'), 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as e:
            die(f'{what} 第 {ln} 行 JSON 解析失败: {e}')
        if not isinstance(obj, dict) or not obj.get('id'):
            die(f'{what} 第 {ln} 行缺少 id')
        if obj['id'] in seen:
            die(f'{what} 重复 id: {obj["id"]}（单轮分母不可重复）')
        seen.add(obj['id'])
        if obj.get(status_key) not in statuses:
            die(f'{what} {obj["id"]} {status_key} 非法: {obj.get(status_key)!r}')
        if 'confidence' in obj:
            c = obj['confidence']
            if not isinstance(c, (int, float)) or not (0.0 <= c <= 1.0):
                die(f'{what} {obj["id"]} confidence 非法（须为 0-1 数值）: {c!r}')
        rows.append(obj)
    if not rows:
        die(f'{what} 为空（分母为 0 无对齐意义）')
    return rows


# ---------------------------------------------------------------- census 符号绑定（稳定 ID 域）

def load_symbols(path):
    """census symbols.stable.jsonl → {file: [(start_line, stable_id, symbol), …]}（按行排序）。

    输入为 symbol_census 产物（首行 JSON 头跳过）；绑定键=符号指纹（同 HEAD 恒定）。
    """
    if not path or not os.path.exists(path):
        die(f'--symbols 输入不存在: {path}')
    idx = {}
    for line in open(path, encoding='utf-8'):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict) or 'symbol' not in obj or 'id' not in obj:
            continue                     # 头行（无 symbol 键）跳过
        idx.setdefault(obj.get('path', ''), []).append(
            (int(obj.get('line') or 0), obj['id'], obj['symbol']))
    for f in idx:
        idx[f].sort(key=lambda t: t[0])
    if not idx:
        die(f'--symbols 未解析到任何符号行: {path}')
    return idx


def bind_symbol(anchors, sym_idx):
    """规范锚 → 包围符号（同文件内起始行 ≤ 锚行 的最后符号）。

    确定性（同一 symbols 文件与同一锚 → 恒定结果）；无绑定返回 None。
    多锚取首个可绑定的（锚序=证据行序）。
    """
    if not sym_idx or not anchors:
        return None
    for anc in anchors:
        path, _, rest = str(anc).partition(':')
        try:
            lo = int(str(rest).split('-')[0])
        except ValueError:
            continue
        syms = sym_idx.get(path)
        if not syms:
            continue
        best = None
        for line, sid, name in syms:
            if line <= lo:
                best = (sid, name)
            else:
                break
        if best:
            return best
    return None


def evidence_ok(anchors, source_root):
    """规范锚验证（E2/E3）：文件存在 + 行界内。返回 (ok, 失败原因)。"""
    for anc in anchors:
        path, _, rest = str(anc).partition(':')
        parts = str(rest).split('-')
        try:
            lo, hi = int(parts[0]), int(parts[-1])
        except ValueError:
            continue
        f = os.path.join(source_root, path)
        if not os.path.isfile(f):
            return False, f'FILE_MISSING {anc}'
        n = len(open(f, encoding='utf-8', errors='replace').read().splitlines())
        if lo < 1 or hi > n:
            return False, f'LINE_OUT_OF_RANGE {anc}（文件 {n} 行）'
    return True, ''


# ---------------------------------------------------------------- 分组（贪心顺序对齐）

class Groups:
    """按 ①census 符号指纹（--symbols）②锚/标题 把多轮条目聚成组。

    符号键优先级最高：同符号 = 同语义单元（G5 粒度），跨轮直接归组——
    既有语义产物无需重判即可进入稳定 ID 域（指纹绑定，同 HEAD 恒定）。
    """

    def __init__(self, run_labels, stable_ids=False, symbols=None, strip_prefix=None):
        self.groups = []          # 每组: {'entries': [(run_idx, row)], 'key': …, 'symbol': (sid,name)?}
        self.labels = run_labels
        self.stable_ids = stable_ids
        self.symbols = symbols or {}
        self.strip_prefix = strip_prefix

    def _match_key(self, kind, row):
        if kind == 'fp':
            f = file_token(row.get('sourceEvidence') or row.get('source_file', ''))
            return (f, parse_lines(row.get('sourceEvidence') or row.get('source_section', '')))
        if kind == 'trk':
            f = file_token(row.get('source'))
            return (f, first_line(row.get('source')))
        if kind == 'tc':
            m = _TC_SCRIPT.search(str(row.get('note', '')))
            return (m.group(1), int(m.group(2))) if m else (None, None)
        return (None, None)

    def _bind(self, kind, row):
        """条目 → census 符号（经其证据串派生的规范锚；多文件/无行号不绑定）。"""
        if not self.symbols or kind not in ('fp', 'trk'):
            return None
        ev = row.get('sourceEvidence') if kind == 'fp' else row.get('source')
        anchors = canonical_anchors(ev, self.strip_prefix)
        return bind_symbol(anchors, self.symbols)

    def add(self, kind, run_idx, row):
        # ① census 符号指纹直配（稳定 ID 域：同符号=同语义单元，跨轮归组）
        sym = self._bind(kind, row)
        if sym:
            for g in self.groups:
                if g.get('symbol') and g['symbol'][0] == sym[0]:
                    g['entries'].append((run_idx, row))
                    return
            self.groups.append({'key': self._match_key(kind, row),
                                'entries': [(run_idx, row)], 'symbol': sym})
            return
        # ② 稳定 ID 直配（输入已携带 census 稳定 ID 时）
        key = self._match_key(kind, row)
        if self.stable_ids:
            for g in self.groups:
                if g['entries'][0][1]['id'] == row['id']:
                    g['entries'].append((run_idx, row))
                    return
        best, best_score = None, 0.0
        for g in self.groups:
            head_key = g['key']
            score = self._score(kind, key, head_key, row, g['entries'][0][1])
            if score > best_score:
                best, best_score = g, score
        if best is not None:
            best['entries'].append((run_idx, row))
            return
        self.groups.append({'key': key, 'entries': [(run_idx, row)]})

    def _score(self, kind, key, head_key, row, head_row):
        """返回匹配分（>0 即可归组）；按 ①锚 ②标题 两级。"""
        if kind in ('fp', 'trk'):
            f1, l1 = key
            f2, l2 = head_key
            if f1 and f2 and f1 == f2:
                if kind == 'fp' and isinstance(l1, list) and isinstance(l2, list) and l1 and l2:
                    span1 = (l1[0][0], l1[-1][1])
                    span2 = (l2[0][0], l2[-1][1])
                    v = iou(span1, span2)
                    if v is not None and v >= 0.25:
                        return 1.0 + v
                elif kind == 'trk' and isinstance(l1, int) and isinstance(l2, int):
                    if abs(l1 - l2) <= 10:
                        return 1.0
        if kind == 'tc':
            f1, l1 = key
            f2, l2 = head_key
            if f1 and f1 == f2 and l1 is not None and l2 is not None and abs(l1 - l2) <= 2:
                return 2.0
        # ② 标题/名称模糊（同模块优先）
        t1 = norm_title(row.get('title') or row.get('name'))
        t2 = norm_title(head_row.get('title') or head_row.get('name'))
        if t1 and t2:
            s = difflib.SequenceMatcher(None, t1, t2).ratio()
            need = 0.80 if kind == 'fp' else 0.82
            mod_ok = True
            if kind == 'fp' and row.get('module') and head_row.get('module'):
                mod_ok = row['module'].split('·')[0] == head_row['module'].split('·')[0]
            if s >= need and mod_ok:
                return s
        return 0.0


# ---------------------------------------------------------------- 共识与置信度

def consensus(entries, status_key, run_labels):
    """返回 (共识状态或 None, 置信度, 依据, 投票 Counter)。

    多轮共识规则（见 semantic-caliber §多轮对齐置信度）：
    final 必须同时满足 在场 ≥3 轮 与 置信度 ≥ 0.85——「保留重复出现 3 次且置信度达标」。
    在场 ≤2 轮（含两轮一致）一律 0.50 进仲裁桶（枚举层证据不足以入分母，由仲裁
    按源码分析置信度裁决，不静默保留也不静默删除）。
    """
    pres = len({i for i, _ in entries})
    votes = Counter(r.get(status_key) for _, r in entries)
    top = votes.most_common()
    best_status, best_n = top[0]
    ties = [s for s, n in top if n == best_n]
    if pres == 1:
        return best_status, UNRESOLVED, '单轮采到，无对照', votes
    if len(ties) > 1:
        return None, UNRESOLVED, f'{pres} 轮判定分裂无多数（{"，".join(f"{s}×{n}" for s, n in top)}）', votes
    if best_n == pres:
        if pres >= 3:
            return best_status, UNANIMOUS_3, f'{pres}/{pres} 轮判定一致', votes
        return best_status, UNRESOLVED, '2 轮判定一致（枚举层缺第 3 轮，进仲裁桶）', votes
    if pres >= 3 and best_n >= 2:
        return best_status, ARBITRATED, \
            f'{pres} 轮采到 {best_n}:{pres - best_n} 多数（仲裁档，异见保留）', votes
    return best_status, UNRESOLVED, f'{pres} 轮采到 {best_n}:{pres - best_n} 无稳定多数', votes


def rep_row(entries, status_key, status):
    """代表行：优先取判定等于共识的第一轮行，否则首个在场行。"""
    for _, r in entries:
        if r.get(status_key) == status:
            return r
    return entries[0][1]


def vote_note(base_note, votes, entries, status_key, status, labels):
    vote_str = '；'.join(f'{s}×{n}' for s, n in votes.most_common())
    dissent = [f'{labels[i]} 判 {r.get(status_key)}' for i, r in entries
               if r.get(status_key) != status]
    parts = [base_note] if base_note else []
    parts.append(f'多轮投票 {vote_str}' + (f'（异见：{"，".join(dissent)}）' if dissent else ''))
    return '。'.join(parts)


# ---------------------------------------------------------------- FP / TRK 对齐产出

def _unique_id(base, run_label, used):
    """代表 ID 唯一化：语义 ID 域下不同组可能选中跨轮同名 ID（如 v0/v1 各有 ITEM-04）。"""
    rid = base
    if rid in used:
        rid = f'{base}@{run_label}'
        n = 2
        while rid in used:
            rid = f'{base}@{run_label}#{n}'
            n += 1
    used.add(rid)
    return rid


def align_generic(kind, runs_rows, run_labels, status_key, statuses,
                  strip_prefix=None, symbols=None, source_root=None):
    """返回 (全量对齐行, {组序号: 唯一代表 ID}, Groups)。

    - symbols（census 稳定 ID 域）：条目经规范锚绑定包围符号，符号指纹为最高优先对齐键；
    - source_root（证据鲁棒性）：代表行偏好「可验证证据」（文件存在+行界内），
      失效证据记 evidenceWarning 并入 Groups.drift（对齐层即拦截，不等 verify）。
    """
    grp = Groups(run_labels, symbols=symbols, strip_prefix=strip_prefix)
    grp.drift = []
    for idx, rows in enumerate(runs_rows):
        for row in rows:
            grp.add(kind, idx, row)
    out_all, rep_ids, used = [], {}, set()
    for gi, g in enumerate(grp.groups):
        entries = g['entries']
        status, conf, basis, votes = consensus(entries, status_key, run_labels)
        field = 'sourceEvidence' if kind == 'fp' else 'source'
        candidates = ([r for _, r in entries if r.get(status_key) == status] if status
                      else [r for _, r in entries])
        if not candidates:
            candidates = [entries[0][1]]
        rep = candidates[0]
        warning = ''
        pending_drift = []
        if source_root:
            validated = None
            for r in candidates:
                anc = canonical_anchors(r.get(field), strip_prefix)
                if not anc:
                    continue
                ok, why = evidence_ok(anc, source_root)
                if ok:
                    validated = r
                    break
                pending_drift.append({'kind': kind, 'reason': why,
                                      'candidateStatus': r.get(status_key)})
            if validated is not None:
                rep = validated
            else:
                anc = canonical_anchors(rep.get(field), strip_prefix)
                if anc:
                    ok, why = evidence_ok(anc, source_root)
                    if not ok:
                        warning = why
                        pending_drift.append({'kind': kind, 'reason': why, 'chosen': True,
                                              'candidateStatus': rep.get(status_key)})
        rid = _unique_id(rep['id'], run_labels[entries[0][0]], used)
        rep_ids[gi] = rid
        for d in pending_drift:
            d['id'] = rid
            grp.drift.append(d)
        note = vote_note(rep.get('note', ''), votes, entries, status_key, status, run_labels)
        rec = {
            'id': rid,
            'confidence': conf,
            'confidenceBasis': f'{basis}（{"/".join(run_labels)}）',
            'votes': {s: n for s, n in votes.items()},
            'runs': len({i for i, _ in entries}),
        }
        if g.get('symbol'):
            rec['symbolId'] = g['symbol'][0]
            rec['symbolName'] = g['symbol'][1]
        if warning:
            rec['evidenceWarning'] = warning
        if kind == 'fp':
            rec.update({'module': rep.get('module', ''), 'title': rep.get('title', ''),
                        'status': status if status else rep.get(status_key),
                        'sourceEvidence': _append_anchors(
                            rep.get('sourceEvidence', ''),
                            canonical_anchors(rep.get('sourceEvidence'), strip_prefix)),
                        'targetEvidence': rep.get('targetEvidence', ''), 'note': note})
        else:
            rec.update({'name': rep.get('name', ''), 'group': rep.get('group', ''),
                        'status': status if status else rep.get(status_key),
                        'source': _append_anchors(
                            rep.get('source', ''),
                            canonical_anchors(rep.get('source'), strip_prefix)),
                        'target': rep.get('target', ''),
                        'note': note})
        out_all.append(rec)
    return out_all, rep_ids, grp


# ---------------------------------------------------------------- TC 对齐（fps 重映射）

def align_tc(runs_rows, run_labels, fp_groups, fp_rep_ids, final_fp_ids):
    """TC 多轮对齐：① FP 介导键（重映射后的最终 FP 集合 + type）② 原锚/标题兜底。

    迁移对齐范式的合成用例无 scripts/test-*.cjs 锚，跨轮对齐主键 = 其覆盖的
    对齐后 FP 组（重映射为代表 FP id）+ type；fps 全部可映射的行先进键控桶，
    其余（悬空/空 fps）走原 Groups 锚/标题对齐（保持既有用例兼容）。
    fp_groups: Groups.groups；fp_rep_ids: {组序号: 唯一代表 ID}；final_fp_ids: 最终 FP id 集合。
    """
    # run 索引 → {fp_id → 组序号}
    fp_group_of = {}
    for gi, g in enumerate(fp_groups):
        for i, r in g['entries']:
            fp_group_of.setdefault(i, {})[r['id']] = gi

    def remap(run_idx, fps):
        out = []
        for f in fps or []:
            gi = fp_group_of.get(run_idx, {}).get(f)
            out.append(fp_rep_ids.get(gi, f) if gi is not None else f)
        return sorted(set(out))

    # ① 键控桶：fps 非空且全部可映射 → (重映射 FP 元组, type)
    keyed = {}
    legacy_rows = []
    for idx, rows in enumerate(runs_rows):
        for row in rows:
            fps = row.get('fps') or []
            gis = [fp_group_of.get(idx, {}).get(f) for f in fps]
            if fps and all(g is not None for g in gis):
                key = (tuple(fp_rep_ids[g] for g in gis), row.get('type'))
                keyed.setdefault(key, []).append((idx, row))
            else:
                legacy_rows.append((idx, row))

    # ② 兜底桶：原锚/标题对齐（悬空 fps 或空 fps）
    grp = Groups(run_labels)
    for idx, row in legacy_rows:
        grp.add('tc', idx, row)

    all_groups = list(keyed.values()) + list(grp.groups)
    out_all, used_ids = [], set()
    for entries in all_groups:
        pres = len({i for i, _ in entries})
        sets = [frozenset(remap(i, r.get('fps'))) for i, r in entries]
        types = [r.get('type') for _, r in entries]
        same_fps = len(sets) == 1 or all(s == sets[0] for s in sets)
        same_type = len(set(types)) == 1
        # 显式 result 共识：多数显式判定优先，无显式/平票 → null（P3 gating 自动判定）
        res_votes = Counter(r.get('result') for _, r in entries if r.get('result') is not None)
        cons_result = None
        if res_votes:
            top_res = res_votes.most_common()
            if len(top_res) == 1 or (len(top_res) > 1 and top_res[0][1] > top_res[1][1]):
                cons_result = top_res[0][0]
        if pres == 1:
            conf, basis = UNRESOLVED, '单轮采到，无对照'
        elif pres == 2:
            conf, basis = UNRESOLVED, '2 轮采到（进仲裁桶，两轮一致性见 votes）'
        elif same_fps and same_type:
            conf = UNANIMOUS_3
            basis = f'{pres}/{pres} 轮用例与 FP 映射一致'
        else:
            conf, basis = UNRESOLVED, (f'{pres} 轮 FP 映射/类型分歧（未仲裁）'
                                       if not same_fps else f'{pres} 轮类型分歧')
        votes = Counter(types)
        rep = entries[0][1]
        rid = _unique_id(rep['id'], run_labels[entries[0][0]], used_ids)
        # 共识 fps：逐 FP 多数（在场轮中出现次数 ≥ 半数）
        cnt = Counter()
        for s in sets:
            for f in s:
                cnt[f] += 1
        half = (pres + 1) // 2
        cons_fps = sorted(f for f, n in cnt.items() if n >= half)
        note = rep.get('note', '')
        extra = [f'多轮映射投票：{dict(cnt)}']
        if res_votes:
            extra.append(f'显式判定投票：{dict(res_votes)}（共识 {cons_result or "null→gating"}）')
        note = (note + '。' if note else '') + '；'.join(extra)
        rec = {
            'id': rid, 'module': rep.get('module', ''), 'title': rep.get('title', ''),
            'fps': cons_fps, 'type': rep.get('type', ''), 'note': note,
            'result': cons_result,
            'confidence': conf, 'confidenceBasis': f'{basis}（{"/".join(run_labels)}）',
            'votes': {t: n for t, n in votes.items()}, 'runs': pres,
        }
        out_all.append(rec)
    return out_all


def status_drift(groups, status_key):
    """跨轮状态翻转（无向对称）+ 分状态保持率 + 仲裁优先域（keep 最低的状态）。

    L3 仲裁指引的执行侧：保持率最低的状态 = 仲裁优先域。
    """
    pair_keeps, pair_flips = Counter(), Counter()
    for g in groups:
        entries = g['entries']
        for i in range(len(entries)):
            for j in range(i + 1, len(entries)):
                a = entries[i][1].get(status_key)
                b = entries[j][1].get(status_key)
                if a == b:
                    pair_keeps[(a, a)] += 1
                else:
                    pair_flips[(a, b)] += 1
                    pair_flips[(b, a)] += 1
    keep_rate = {}
    for s in {k[0] for k in pair_keeps} | {x for p in pair_flips for x in p}:
        kept = pair_keeps.get((s, s), 0)
        moved = sum(n for (a, b), n in pair_flips.items() if a == s and b != s)
        if kept + moved:
            keep_rate[s] = (kept, kept + moved)
    priority = None
    if keep_rate:
        priority = min(keep_rate, key=lambda s: (keep_rate[s][0] / keep_rate[s][1], s))
    flips = {f'{a}->{b}': n for (a, b), n in pair_flips.items() if a < b}
    return flips, keep_rate, priority


def canonical_anchors(evidence, strip_prefix=None):
    """从证据串机械派生规范 path:line 锚（E 契约，供 evidence_lint/extraction-gate 校验）。

    规则：文件 token 唯一（去重后）且存在行引用时，产出每个行区间的 `path:lo[-hi]`；
    多文件歧义或无行号 → 不派生（保留原样，交 C6 警告如实披露）。不发明新证据——
    只把原文中已引用的行号重排为机器可校验形态。
    """
    if not evidence:
        return []
    text = str(evidence)
    files = sorted(set(_FILE_TOKEN.findall(text)))
    if not files or len(files) != 1:
        return []
    lines = parse_lines(text)
    if not lines:
        return []
    f = files[0]
    if strip_prefix and f.startswith(strip_prefix):
        f = f[len(strip_prefix):]
    out = []
    for a, b in lines[:4]:
        out.append(f'{f}:{a}' if a == b else f'{f}:{a}-{b}')
    return out


def _append_anchors(evidence, anchors):
    if not anchors:
        return evidence
    # 全角括号收尾：LOC_RE 的终止符集含「）」，确保锚可被 evidence_lint / extraction-gate 提取
    tag = '（锚 ' + ' · '.join(anchors) + '）'
    return (evidence or '') + tag


# ---------------------------------------------------------------- 主流程

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--fp', nargs='+', help='N 轮 fp.jsonl（≥2）')
    ap.add_argument('--tc', nargs='+', help='N 轮 tc.jsonl')
    ap.add_argument('--trk', nargs='+', help='N 轮 trk.jsonl')
    ap.add_argument('--labels', help='轮标签，逗号分隔（默认 run1,run2,…）')
    ap.add_argument('--min-confidence', type=float, default=DEFAULT_MIN_CONF)
    ap.add_argument('--min-runs', type=int, default=3,
                    help='最少独立采样轮数（默认 3：final 须在场 ≥3 轮且置信度达标）')
    ap.add_argument('--allow-diagnostic', action='store_true',
                    help='显式豁免：允许 --min-runs <3 只出诊断结果（不得冒充验收）')
    ap.add_argument('--out-dir', default='aligned')
    ap.add_argument('--anchor-strip-prefix', default=None,
                    help='派生规范锚时从路径剥离的前缀（如 TRK 源证据带工程目录前缀 "proj/"）')
    ap.add_argument('--symbols', default=None,
                    help='census symbols.stable.jsonl（symbol_census 产物）：符号指纹为最高优先对齐键，'
                         '既有语义产物免重判进入稳定 ID 域')
    ap.add_argument('--source-root', default=None,
                    help='源工程根：代表行偏好可验证证据（文件存在+行界内），失效证据标 evidenceWarning')
    ap.add_argument('--formula-version', default='mv-1',
                    help='指标公式版本（与 measurement.lock.json 对齐，默认 mv-1）')
    ap.add_argument('--stable-ids', action='store_true',
                    help='启用相同 id 直配（仅限 census G5 稳定 ID 域；语义 ID 勿开）')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    if args.self_test:
        self_test()
        return
    if args.min_runs < 3 and not args.allow_diagnostic:
        die('严格模式要求 --min-runs ≥3（当前 %d）；仅 --allow-diagnostic 可放宽为诊断用途'
            % args.min_runs)
    if not args.fp or len(args.fp) < args.min_runs:
        die(f'共识范式要求 ≥{args.min_runs} 轮独立采样（分母/分子统计至少 3 次；'
            f'当前 {len(args.fp) or 0} 轮；诊断用途用 --allow-diagnostic --min-runs 放宽）')
    for opt, lst in (('--tc', args.tc), ('--trk', args.trk)):
        if lst and len(lst) != len(args.fp):
            die(f'{opt} 轮数须与 --fp 一致')
    n = len(args.fp)
    labels = [s.strip() for s in (args.labels or ','.join(f'run{i+1}' for i in range(n))).split(',') if s.strip()]
    if len(labels) != n:
        die(f'--labels 数量 {len(labels)} 与轮数 {n} 不一致')

    fp_runs = [load_jsonl(p, f'FP[{labels[i]}]', FP_STATUSES, 'status') for i, p in enumerate(args.fp)]
    tc_runs = ([load_jsonl(p, f'TC[{labels[i]}]', ('pass', 'fail', 'blocked', 'pending', None), 'result')
                for i, p in enumerate(args.tc)] if args.tc else [])
    trk_runs = ([load_jsonl(p, f'TRK[{labels[i]}]', TRK_STATUSES, 'status')
                 for i, p in enumerate(args.trk)] if args.trk else [])

    os.makedirs(args.out_dir, exist_ok=True)

    symbols = load_symbols(args.symbols) if args.symbols else {}
    if symbols:
        log(f'census 符号域已加载: {sum(len(v) for v in symbols.values())} 符号 / {len(symbols)} 文件'
            f'（符号指纹为最高优先对齐键）')

    # FP 对齐（符号域/锚/标题；证据锚规范化；代表行可验证性偏好）
    fp_all, fp_rep_ids, grp_fp = align_generic('fp', fp_runs, labels, 'status', FP_STATUSES,
                                                strip_prefix=args.anchor_strip_prefix,
                                                symbols=symbols, source_root=args.source_root)
    fp_final = [r for r in fp_all if r['confidence'] >= args.min_confidence]
    fp_unres = [r for r in fp_all if r['confidence'] < args.min_confidence]
    final_fp_ids = {r['id'] for r in fp_final}

    # TC 对齐 + fps 重映射 + 裁剪
    tc_all = (align_tc(tc_runs, labels, grp_fp.groups, fp_rep_ids, final_fp_ids)
              if tc_runs else [])
    tc_final, tc_unres = [], []
    for r in tc_all:
        kept = [f for f in r['fps'] if f in final_fp_ids]
        dropped = len(r['fps']) - len(kept)
        if r['confidence'] >= args.min_confidence and kept:
            r2 = dict(r)
            if dropped:
                r2['note'] = (r['note'] + '。' if r['note'] else '') + \
                    f'fps 裁剪：{dropped} 个低于阈值 FP 已移出（保留 {len(kept)}）'
            r2['fps'] = kept
            tc_final.append(r2)
        else:
            r['unresolvedReason'] = ('关联 FP 均低于置信度阈值' if not kept and dropped else
                                     '置信度低于阈值（映射/枚举分歧）')
            tc_unres.append(r)

    # TRK 对齐（捕获 Groups 供分状态保持率计算；证据锚规范化 + 符号域）
    trk_all, _, grp_trk = (align_generic('trk', trk_runs, labels, 'status', TRK_STATUSES,
                                         strip_prefix=args.anchor_strip_prefix,
                                         symbols=symbols, source_root=args.source_root)
                           if trk_runs else ([], {}, None))
    trk_final = [r for r in trk_all if r['confidence'] >= args.min_confidence]
    trk_unres = [r for r in trk_all if r['confidence'] < args.min_confidence]

    def dump(name, rows):
        with open(os.path.join(args.out_dir, name), 'w', encoding='utf-8') as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + '\n')

    dump('fp.all.jsonl', fp_all); dump('fp.final.jsonl', fp_final); dump('fp.unresolved.jsonl', fp_unres)
    if tc_runs:
        dump('tc.all.jsonl', tc_all); dump('tc.final.jsonl', tc_final); dump('tc.unresolved.jsonl', tc_unres)
    if trk_runs:
        dump('trk.all.jsonl', trk_all); dump('trk.final.jsonl', trk_final); dump('trk.unresolved.jsonl', trk_unres)

    def hist(rows):
        c = Counter(('≥0.85' if r['confidence'] >= args.min_confidence else '0.50') for r in rows)
        pres = Counter(r.get('runs') for r in rows)
        return {'confidence': dict(c), 'presence': {str(k): v for k, v in sorted(pres.items(), key=lambda x: -x[0])}}

    # L3 仲裁指引：跨轮状态翻转 + 分状态保持率 → 仲裁优先域（keep 最低的边界态）
    fp_flips, fp_keep, fp_priority = status_drift(grp_fp.groups, 'status')
    trk_flips, trk_keep, trk_priority = status_drift(grp_trk.groups, 'status') if trk_runs else ({}, {}, None)

    summary = {
        'runs': labels,
        'protocolVersion': 'mra-1',
        'formulaVersion': getattr(args, 'formula_version', 'mv-1'),
        'minRuns': args.min_runs,
        'minConfidence': args.min_confidence,
        'confidenceRule': ('多轮共识规则：在场≥3 全一致=0.95 / 在场≥3 多数=0.85 / '
                           '在场≤2（含两轮一致）与分裂·单轮=0.50 进仲裁桶；'
                           'final = 在场≥3 且置信度≥阈值；语义依据 references/semantic-caliber.md'),
        'symbolDomain': ({'source': args.symbols,
                          'boundFp': sum(1 for r in fp_all if r.get('symbolId')),
                          'boundTrk': (sum(1 for r in trk_all if r.get('symbolId'))
                                       if trk_runs else 0)} if symbols else None),
        'evidenceDrift': (getattr(grp_fp, 'drift', []) +
                          (getattr(grp_trk, 'drift', []) if trk_runs else [])),
        'fp': {'inputCounts': [len(r) for r in fp_runs], 'alignedGroups': len(fp_all),
               'final': len(fp_final), 'unresolved': len(fp_unres),
               'statusFlips': fp_flips,
               'keepRate': {s: f'{c}/{t}' for s, (c, t) in fp_keep.items()},
               **hist(fp_all)},
        'tc': ({'inputCounts': [len(r) for r in tc_runs], 'alignedGroups': len(tc_all),
                'final': len(tc_final), 'unresolved': len(tc_unres), **hist(tc_all)} if tc_runs else None),
        'trk': ({'inputCounts': [len(r) for r in trk_runs], 'alignedGroups': len(trk_all),
                 'final': len(trk_final), 'unresolved': len(trk_unres),
                 'statusFlips': trk_flips,
                 'keepRate': {s: f'{c}/{t}' for s, (c, t) in trk_keep.items()},
                 **hist(trk_all)} if trk_runs else None),
        'arbitrationPriority': {'fp': fp_priority, 'trk': trk_priority},
        'note': ('final=去重后置信度达标列表；unresolved=仲裁桶（单轮无对照/判定分裂/映射分歧），'
                 '不静默删除，供人工仲裁或第 4 轮复采；仲裁优先域=分状态保持率最低的边界态（L3）'),
    }
    with open(os.path.join(args.out_dir, 'alignment-summary.json'), 'w', encoding='utf-8') as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)

    print(f'[multi-run-align] FP: {len(fp_all)} 组（final {len(fp_final)} / unresolved {len(fp_unres)}）')
    if tc_runs:
        print(f'[multi-run-align] TC: {len(tc_all)} 组（final {len(tc_final)} / unresolved {len(tc_unres)}）')
    if trk_runs:
        print(f'[multi-run-align] TRK: {len(trk_all)} 组（final {len(trk_final)} / unresolved {len(trk_unres)}）')
    if fp_priority:
        print(f'[multi-run-align] 仲裁优先域（L3，keep 最低态）：FP={fp_priority} '
              f'{fp_keep[fp_priority][0]}/{fp_keep[fp_priority][1]}'
              + (f' · TRK={trk_priority} {trk_keep[trk_priority][0]}/{trk_keep[trk_priority][1]}'
                 if trk_priority else ''))
    if symbols:
        print(f'[multi-run-align] census 符号域绑定：FP {summary["symbolDomain"]["boundFp"]}/{len(fp_all)}'
              + (f' · TRK {summary["symbolDomain"]["boundTrk"]}/{len(trk_all)}' if trk_runs else '')
              + '（符号指纹键对齐，同 HEAD 恒定）')
    drift = summary['evidenceDrift']
    if drift:
        print(f'[multi-run-align] 证据漂移（对齐层拦截，代表行已换用可验证证据或标 warning）：{len(drift)} 处')
        for d in drift[:5]:
            print(f'  - {d.get("id")} {d.get("reason")}')
    print(f'[multi-run-align] 输出目录 {args.out_dir}（含 all/final/unresolved 与 alignment-summary.json）')


# ---------------------------------------------------------------- self-test（合成数据全链路）

def self_test():
    import tempfile

    def fp(i, st, title, sec, note=''):
        return {'id': f'FP-X-{i:03d}', 'module': '示例页·导航栏', 'title': title, 'status': st,
                'sourceEvidence': f'src/a.ts:{sec}', 'targetEvidence': 'tgt/b.ts:1', 'note': note}

    # 3 轮：① 全一致 0.95；② 2:1 多数 0.85；③ 2/3 一致 0.85；④ 单轮 0.50；⑤ 三方分裂 0.50
    # 另含跨轮同名 ID 碰撞用例（A/B 各有 FP-X-010 但语义/锚不同 → 唯一化消歧）
    A = [fp(1, 'full', '返回按钮点击', 'L10-20'), fp(2, 'full', '搜索入口点击', 'L30-40'),
         fp(3, 'part', '分享弹层展示', 'L60-80'), fp(4, 'none', 'H5形态挂载', 'L100-110'),
         fp(5, 'full', '点赞交互', 'L130-140'), fp(10, 'full', '独立功能甲', 'L300-310')]
    B = [fp(1, 'full', '返回按钮点击', 'L10-20'), fp(2, 'part', '搜索入口点击', 'L30-40'),
         fp(3, 'part', '分享弹层展示', 'L62-82'), fp(5, 'part', '点赞交互', 'L130-140'),
         fp(6, 'full', '新增功能乙', 'L200-210'), fp(10, 'part', '无关功能乙', 'L400-410')]
    C = [fp(1, 'full', '返回按钮点击', 'L10-20'), fp(2, 'full', '搜索入口点击', 'L30-40'),
         fp(3, 'none', '分享弹层展示', 'L60-80'), fp(4, 'none', 'H5形态挂载', 'L100-110'),
         fp(5, 'none', '点赞交互', 'L130-140'), fp(6, 'full', '新增功能乙', 'L200-210')]

    tcA = {'id': 'TC-X-001', 'module': '示例页', 'title': '返回用例', 'fps': ['FP-X-001'],
           'type': '正常', 'note': '断言 scripts/test-a.cjs:12'}
    tcA2 = {'id': 'TC-X-011', 'module': '示例页', 'title': '返回边界用例（FP 介导）', 'fps': ['FP-X-001'],
            'type': '边界', 'result': 'fail', 'note': ''}   # 与 C 轮同键：跨轮标题不同仅靠 FP 键对齐
    tcB2 = {'id': 'TC-X-012', 'module': '示例页', 'title': '两轮用例甲', 'fps': ['FP-X-002'],
            'type': '边界', 'note': ''}                      # 仅 A/B 两轮 → 0.50 仲裁桶
    tcB = {'id': 'TC-X-002', 'module': '示例页', 'title': '返回用例', 'fps': ['FP-X-001'],
           'type': '正常', 'note': '断言 scripts/test-a.cjs:12'}
    tcC = {'id': 'TC-X-003', 'module': '示例页', 'title': '返回用例', 'fps': ['FP-X-001'],
           'type': '正常', 'note': '断言 scripts/test-a.cjs:12'}
    tcC2 = {'id': 'TC-X-013', 'module': '示例页', 'title': '返回边界用例（FP 介导·措辞不同）',
            'fps': ['FP-X-001'], 'type': '边界', 'result': 'fail', 'note': ''}

    def trk(i, st, name, src):
        return {'id': f'TRK-{i:03d}', 'name': name, 'group': '示例页', 'status': st,
                'source': src, 'target': 'tgt/t.ts:1', 'note': ''}

    trkA = [trk(1, 'ok', '返回埋点', 'src/nav.ts:88'), trk(2, 'part', '搜索埋点', 'src/nav.ts:120')]
    trkB = [trk(1, 'ok', '返回埋点', 'src/nav.ts:90'), trk(2, 'miss', '搜索埋点', 'src/nav.ts:122')]
    trkC = [trk(1, 'ok', '返回埋点', 'src/nav.ts:89'), trk(2, 'part', '搜索埋点', 'src/nav.ts:118'),
            trk(3, 'ok', '单轮埋点', 'src/nav.ts:300')]

    with tempfile.TemporaryDirectory() as td:
        def w(name, rows):
            p = os.path.join(td, name)
            with open(p, 'w', encoding='utf-8') as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + '\n')
            return p
        pa, pb, pc = w('fa.jsonl', A), w('fb.jsonl', B), w('fc.jsonl', C)
        tcB3 = {'id': 'TC-X-015', 'module': '示例页', 'title': '返回边界用例（FP 介导·B 轮）',
                'fps': ['FP-X-001'], 'type': '边界', 'result': 'fail', 'note': ''}
        ta = w('ta.jsonl', [tcA, tcA2, tcB2])
        tb = w('tb.jsonl', [tcB, tcB3, dict(tcB2, id='TC-X-014', title='两轮用例乙')])
        tc_ = w('tcc.jsonl', [tcC, tcC2])
        ka, kb, kc = w('ka.jsonl', trkA), w('kb.jsonl', trkB), w('kc.jsonl', trkC)
        out = os.path.join(td, 'aligned')
        # 复用 main 的核心：直接调用内部函数
        labels = ['A', 'B', 'C']
        fp_runs = [load_jsonl(p, 'FP', FP_STATUSES, 'status') for p in (pa, pb, pc)]
        fp_all, fp_rep_ids, grp_fp = align_generic('fp', fp_runs, labels, 'status', FP_STATUSES)
        by_title = {r['title']: r for r in fp_all}
        assert len(fp_all) == 8, len(fp_all)                       # 8 个语义单元去重完成
        assert by_title['返回按钮点击']['confidence'] == 0.95       # 3/3 一致
        assert by_title['搜索入口点击']['confidence'] == 0.85       # 3/3 2:1 多数（full/full/part → full? B=part,A=full,C=full → full×2 0.85）
        assert by_title['搜索入口点击']['status'] == 'full'
        assert '异见' in by_title['搜索入口点击']['note']
        assert by_title['分享弹层展示']['confidence'] == 0.85       # 3 轮 2:1（part/part/none → part）
        assert by_title['H5形态挂载']['confidence'] == 0.50         # 2 轮在场（none）→ 仲裁桶
        assert by_title['新增功能乙']['confidence'] == 0.50         # 2 轮在场（full）→ 仲裁桶
        assert by_title['点赞交互']['confidence'] == 0.50           # 三方分裂
        # 跨轮同名 ID 碰撞 → 唯一化消歧（两个不同组、两个不同 id）
        ids = [r['id'] for r in fp_all]
        assert len(ids) == len(set(ids)), ids                      # 代表 id 全局唯一
        assert 'FP-X-010' in ids and 'FP-X-010@B' in ids, ids      # 碰撞组带轮标签消歧
        assert by_title['独立功能甲']['confidence'] == 0.50         # 单轮无对照
        assert by_title['无关功能乙']['confidence'] == 0.50
        # 证据锚规范化（E 契约）：从已引用行号机械派生 path:line 锚，原文保留
        assert canonical_anchors('src/a.ts:symbol L10-20') == ['src/a.ts:10-20']
        assert canonical_anchors('proj/src/a.ts:symbol L10-20', strip_prefix='proj/') == ['src/a.ts:10-20']
        assert canonical_anchors('src/a.ts:symbol') == []                      # 无行号不派生
        assert canonical_anchors('src/a.ts:1 src/b.ts:2') == []                # 多文件歧义不派生
        assert '（锚 ' in by_title['返回按钮点击']['sourceEvidence']
        # TRK
        trk_runs = [load_jsonl(p, 'TRK', TRK_STATUSES, 'status') for p in (ka, kb, kc)]
        trk_all, _, _ = align_generic('trk', trk_runs, labels, 'status', TRK_STATUSES)
        by_name = {r['name']: r for r in trk_all}
        assert len(trk_all) == 3, len(trk_all)
        assert by_name['返回埋点']['confidence'] == 0.95 and by_name['返回埋点']['status'] == 'ok'
        assert by_name['搜索埋点']['status'] == 'part' and by_name['搜索埋点']['confidence'] == 0.85  # part×2:1
        assert by_name['单轮埋点']['confidence'] == 0.50
        # TC 锚对齐 + fps 重映射
        tc_runs = [load_jsonl(p, 'TC', ('pass', 'fail', 'blocked', 'pending', None), 'result')
                   for p in (ta, tb, tc_)]
        tc_all = align_tc(tc_runs, labels, grp_fp.groups, fp_rep_ids, set())
        assert len(tc_all) == 3, len(tc_all)                        # 键控桶：返回正常/返回边界/两轮桶
        by_tc_title = {r['title']: r for r in tc_all}
        assert by_tc_title['返回用例']['confidence'] == 0.95        # 三轮同 FP+type 去重
        assert by_tc_title['返回用例']['fps'] == ['FP-X-001']
        # FP 介导键：跨轮标题措辞不同，仍按（重映射 FP 集, type）对齐 → 3 轮一致 0.95
        fpkey = by_tc_title['返回边界用例（FP 介导）']
        assert fpkey['confidence'] == 0.95 and fpkey['fps'] == ['FP-X-001'] and fpkey['runs'] == 3
        # 两轮 TC（A/B）→ 0.50 仲裁桶
        two = by_tc_title['两轮用例甲']
        assert two['confidence'] == 0.50 and two['runs'] == 2
        # 端到端：跑 main（final/unresolved 分桶 + 落盘）
        import contextlib
        with contextlib.redirect_stdout(sys.stdout):
            sys.argv = ['multi_run_align.py', '--fp', pa, pb, pc, '--tc', ta, tb, tc_,
                        '--trk', ka, kb, kc, '--labels', 'A,B,C', '--out-dir', out]
            try:
                main()
            except SystemExit:
                raise AssertionError('self-test main 不应退出')
        fp_final = [json.loads(l) for l in open(os.path.join(out, 'fp.final.jsonl'), encoding='utf-8')]
        fp_unres = [json.loads(l) for l in open(os.path.join(out, 'fp.unresolved.jsonl'), encoding='utf-8')]
        assert len(fp_final) == 3 and len(fp_unres) == 5           # 仲裁桶：点赞/独立甲/无关乙/H5形态/新增乙
        fids = [r['id'] for r in fp_final + fp_unres]
        assert len(fids) == len(set(fids))                         # 最终域 id 唯一（含消歧后）
        tc_final = [json.loads(l) for l in open(os.path.join(out, 'tc.final.jsonl'), encoding='utf-8')]
        assert len(tc_final) == 2 and {tuple(r['fps']) for r in tc_final} == {('FP-X-001',)}
        trk_final = [json.loads(l) for l in open(os.path.join(out, 'trk.final.jsonl'), encoding='utf-8')]
        assert len(trk_final) == 2 and len({r['id'] for r in trk_final}) == 2
        summary = json.load(open(os.path.join(out, 'alignment-summary.json'), encoding='utf-8'))
        assert summary['fp']['final'] == 3 and summary['fp']['unresolved'] == 5
        # L3 仲裁指引：分状态翻转/保持率/仲裁优先域
        assert summary['fp']['statusFlips'], summary['fp']            # 合成数据存在跨轮翻转
        assert summary['arbitrationPriority']['fp'] in ('full', 'part', 'none', 'none-platform', 'none-dissolved')
        assert 'keepRate' in summary['fp'] and 'keepRate' in summary['trk']
    print('[multi-run-align] SELF-TEST PASS（8 组去重 / 共识阶梯：在场≥3 全一致 0.95·多数 0.85·在场≤2 进仲裁 / '
          '同名 ID 碰撞消歧 / TC FP 介导键对齐重映射 / final+unresolved 分桶）')


if __name__ == '__main__':
    main()
