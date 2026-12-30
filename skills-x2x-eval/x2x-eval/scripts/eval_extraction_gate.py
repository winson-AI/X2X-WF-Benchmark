#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P1/P2 抽取溯源机械门禁（extraction-caliber.md 的可判定侧执行器）。

检查条目结构、枚举、外键、覆盖与签名，并通过证据快照核对引文。

用法：
  eval_extraction_gate.py check --fp fp.jsonl --tc tc.jsonl --trk trk.jsonl \
      [--expected-fp N --expected-tc N --expected-trk N] [--out gate-report.json]
  eval_extraction_gate.py snapshot --fp fp.jsonl --trk trk.jsonl \
      --source-root <工程根> [--out evidence-snapshot.json]
  eval_extraction_gate.py verify --snapshot <evidence-snapshot.json> \
      --source-root <工程根> [--out verify-report.json]
  eval_extraction_gate.py --self-test

check 校验项（C1-C17，全部机械——只查存在/计数/二值/枚举/字面，不碰语义）：
  C1 结构     JSONL 可解析、必填字段齐全
  C2 枚举     TC.type ∈ {正常,边界,异常,平台}；status（若存在）∈ 五态/三维度
  C3 唯一     FP/TC/TRK ID 无重复；FP/TRK 签名无精确重复
  C4 外键     TC.fps ⊆ FP ids（悬空引用 FAIL）
  C5 周延     每个 FP 被 ≥1 条 TC 覆盖（「上游拆了、下游漏测」FAIL，列出缺口）
  C6 证据     FP.sourceEvidence 含 file:line 模式；status=full/part 时 targetEvidence 非空
  C7 SKIP     note 含 [SKIP: <reason>] 时 reason 非空
  C8 去重     TC (title,fps,type,note) 精确签名重复检测（只报告不删，绝不抹平数据差异）
  C9 冻结     与 --expected-* 计数比对（分母冻结完整性）
  C10/C11 锁  measurement.lock.json 分母/内容/证据/公式版本
  C12 身份    featureKey 全覆盖/唯一/ID 未换内容
  C13 枚举    三视角枚举收敛裁决（BLOCK 不得直接算指标）
  C14 复判    轮内复判协议 K≥3 且 P3 消费 final 列表
  C15 构念    锁内含 gating 指纹与身份摘要
  C16 图谱    code graph 契约自洽且图谱与源码树对齐（同一码树同一分析逻辑）
  C17 台账    指标台账重算后统计列表逐位一致（分子/分母来源可追溯）

snapshot/verify：对 fp.sourceEvidence / trk.source 中全部 `文件.扩展名:行号` 字面量
抽取实际源码行文本（trim）+ sha256 快照；verify 重读比对。漂移分类：
FILE_MISSING / LINE_OUT_OF_RANGE / TEXT_DRIFT；任一漂移非零退出。
快照一致 ⇒ 溯源引文仍真实（不证明判定正确——可判定性边界，见规范 §2.2）。

退出码：0=通过；2=校验/漂移失败；1=输入无效。仅标准库。
"""
import argparse
import hashlib
import json
import os
import re
import sys
import tempfile

from evidence_locations import CODE_EXTS, LOC_RE, extract_locs

FP_STATUSES = ('full', 'part', 'none', 'none-platform', 'none-dissolved')
TRK_STATUSES = ('ok', 'part', 'miss')
TC_TYPES = ('正常', '边界', '异常', '平台')
SKIP_RE = re.compile(r'\[SKIP[:：]\s*([^\]]*)\]')


def die(msg):
    print(f'[extraction-gate] FAIL {msg}', file=sys.stderr)
    sys.exit(1)


def log(msg):
    print(f'[extraction-gate] {msg}', file=sys.stderr)


def load_jsonl(path, what):
    if not path or not os.path.exists(path):
        die(f'输入缺失: {what} → {path}')
    rows = []
    for i, line in enumerate(open(path, encoding='utf-8'), 1):
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as e:
            die(f'{what} 第 {i} 行 JSON 解析失败: {e}')
    return rows


def _report(out, report):
    report['ok'] = not report['failures']
    if out:
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        with open(out, 'w', encoding='utf-8') as f:
            json.dump(report, f, ensure_ascii=False, indent=1)
        log(f'报告写出: {out}')
    return report['ok']


# ---------------------------------------------------------------- check（C1-C9）

def cmd_check(a):
    fps = load_jsonl(a.fp, 'fp')
    tcs = load_jsonl(a.tc, 'tc')
    trks = load_jsonl(a.trk, 'trk')
    r = {'mode': 'check', 'counts': {'fp': len(fps), 'tc': len(tcs), 'trk': len(trks)},
         'failures': [], 'warnings': []}
    fail = r['failures'].append
    warn = r['warnings'].append

    # C1 结构
    for kind, rows, req in (('fp', fps, ('id', 'module', 'title', 'sourceEvidence')),
                            ('tc', tcs, ('id', 'title', 'fps', 'type')),
                            ('trk', trks, ('id', 'name', 'group'))):
        for row in rows:
            miss = [k for k in req if not row.get(k)]
            if miss:
                fail(f'C1 {kind} {row.get("id", "?")} 缺字段 {miss}')

    # C2 枚举
    fp_ids, fp_by_id = set(), {}
    for row in fps:
        fp_ids.add(row['id'])
        fp_by_id[row['id']] = row
        st = row.get('status')
        if st is not None and st not in FP_STATUSES:
            fail(f'C2 fp {row["id"]} status 非法: {st}')
    for row in tcs:
        if row.get('type') not in TC_TYPES:
            fail(f'C2 tc {row["id"]} type 非法: {row.get("type")}')
        rs = row.get('result')
        if rs is not None and rs not in ('pass', 'fail', 'blocked', 'pending'):
            fail(f'C2 tc {row["id"]} result 非法: {rs}')
    for row in trks:
        st = row.get('status')
        if st is not None and st not in TRK_STATUSES:
            fail(f'C2 trk {row["id"]} status 非法: {st}')

    # C3 唯一（ID + FP/TRK 精确签名）
    def dup_ids(rows, what):
        seen, dups = {}, []
        for row in rows:
            rid = row.get('id')
            if rid in seen:
                dups.append(rid)
            seen[rid] = 1
        return dups
    for what, rows in (('fp', fps), ('tc', tcs), ('trk', trks)):
        d = dup_ids(rows, what)
        if d:
            fail(f'C3 {what} ID 重复: {d[:5]}')
    for what, rows, sigfn in (('fp', fps, lambda x: (x.get('module'), x.get('title'))),
                              ('trk', trks, lambda x: (x.get('group'), x.get('name')))):
        seen, dups = {}, []
        for row in rows:
            s = sigfn(row)
            if s in seen:
                dups.append((row.get('id'), s))
            seen[s] = 1
        for rid, s in dups:
            warn(f'C8 {what} 精确签名重复（报告不删，语义侧裁决）: {rid} {s}')

    # C4 外键
    for row in tcs:
        dangling = [f for f in (row.get('fps') or []) if f not in fp_ids]
        if dangling:
            fail(f'C4 tc {row["id"]} 悬空引用 FP: {dangling}')

    # C5 周延（每个 FP ≥1 TC）
    covered = set()
    for row in tcs:
        covered.update(row.get('fps') or [])
    uncovered = sorted(fp_ids - covered)
    if uncovered:
        fail(f'C5 周延缺口——以下 {len(uncovered)} 个 FP 无任何 TC 覆盖（上游拆了、下游漏测）: {uncovered[:10]}')

    # C6 证据
    for row in fps:
        if not LOC_RE.search(row.get('sourceEvidence') or ''):
            warn(f'C6 fp {row["id"]} sourceEvidence 未见 file:line 模式（图谱符号证据请含行号）')
        if row.get('status') in ('full', 'part') and not (row.get('targetEvidence') or '').strip():
            fail(f'C6 fp {row["id"]} status={row["status"]} 但 targetEvidence 为空')
    for row in trks:
        if not any(LOC_RE.search(row.get(side) or '') for side in ('source', 'target')):
            warn(f'C6 trk {row["id"]} source/target 未见 file:line 模式')

    # C7 SKIP 规范
    for row in tcs:
        note = row.get('note') or ''
        m = SKIP_RE.search(note)
        if m and not m.group(1).strip():
            fail(f'C7 tc {row["id"]} [SKIP: <空原因>] 不合格')

    # C8 TC 精确签名重复（只报告）
    seen, dups = {}, []
    for row in tcs:
        s = (row.get('title'), tuple(sorted(row.get('fps') or [])), row.get('type'), row.get('note'))
        if s in seen:
            dups.append(row['id'])
        seen[s] = 1
    if dups:
        warn(f'C8 tc 精确签名重复（报告不删）: {dups[:5]}')

    # C9 冻结计数
    for name, got, want in (('fp', len(fps), getattr(a, 'expected_fp', None)),
                            ('tc', len(tcs), getattr(a, 'expected_tc', None)),
                            ('trk', len(trks), getattr(a, 'expected_trk', None))):
        if want is not None and got != want:
            fail(f'C9 分母冻结不符: {name} 实际 {got} ≠ 冻结 {want}')

    # C10 测量锁（分母/内容/证据摘要）——锁是 P3 前的完整契约，C9 只是计数子集
    lock_path = getattr(a, 'lock', None)
    if lock_path:
        try:
            import measurement_lock as ML
        except ImportError as e:
            fail(f'C10 测量锁依赖 measurement_lock.py 不可用: {e}')
            ML = None
        if ML is not None:
            if not os.path.exists(lock_path):
                fail(f'C10 测量锁不存在: {lock_path}')
            else:
                lock = json.load(open(lock_path, encoding='utf-8'))
                lv = ML.verify_lock(lock, a.fp, a.tc, a.trk,
                                    config=getattr(a, 'config', None),
                                    evidence_snapshot=getattr(a, 'evidence_snapshot', None))
                if lock.get('formulaVersion') != getattr(a, 'formula_version', None) \
                        and getattr(a, 'formula_version', None):
                    lv['ok'] = False
                    lv['drifts'].append({'check': 'FORMULA_VERSION',
                                         'expected': a.formula_version,
                                         'actual': lock.get('formulaVersion')})
                for d in lv['drifts']:
                    if d.get('check') == 'CONTENT_DRIFT' and getattr(a, 'allow_content_drift', False):
                        warn(f'C10 内容漂移已放行（{d.get("kind")}/{d.get("field")}）: '
                             f'{d.get("expected")} → {d.get("actual")}')
                    elif d.get('check') == 'FORMULA_VERSION':
                        fail(f'C11 公式版本不一致: 锁 {d.get("actual")} ≠ 期望 {d.get("expected")}')
                    else:
                        fail(f'C10 测量锁不一致 {d.get("check")} {d.get("kind", "")}'
                             f'{d.get("field", "")}: {d.get("expected")} → {d.get("actual")}')
                if lv['ok']:
                    log(f'C10/C11 测量锁一致（formula={lock.get("formulaVersion")}，'
                        f'digest={str(lock.get("lockDigest"))[:16]}…）')

    # C12 功能身份：featureKey 覆盖率 / 双射 / 同 ID 换内容
    fc_path = getattr(a, 'feature_contract', None)
    if fc_path:
        try:
            import feature_identity as FI
        except ImportError as e:
            fail(f'C12 功能身份依赖 feature_identity.py 不可用: {e}')
            FI = None
        if FI is not None:
            if not os.path.exists(fc_path):
                fail(f'C12 功能身份契约不存在: {fc_path}')
            else:
                contract = FI.load_rows(fc_path, 'feature-contract')
                ver = FI.verify_contract(contract, {'fp': fps, 'tc': tcs, 'trk': trks})
                for d in ver['drifts']:
                    fail(f'C12 功能身份不一致 {d.get("check")} {d.get("kind", "")}: {d}')
                if ver['ok']:
                    log('C12 功能身份契约一致（featureKey 全覆盖/无重复/ID 未换内容）')

    # C13 枚举收敛：BLOCK 必须留分母并先裁决，不得直接算指标
    er_path = getattr(a, 'enumeration_report', None)
    if er_path:
        if not os.path.exists(er_path):
            fail(f'C13 枚举收敛报告不存在: {er_path}')
        else:
            er = json.load(open(er_path, encoding='utf-8'))
            verdict = er.get('verdict')
            if verdict == 'BLOCK':
                fail(f'C13 枚举未收敛（BLOCK）: {er.get("blockers")}')
            elif verdict == 'WARN':
                warn(f'C13 枚举收敛告警（WARN）: {er.get("warnings")}')
            else:
                log('C13 枚举收敛 PASS')

    # C14 轮内复判协议：K≥3、结构自检、final 与 P3 输入一致
    rj_path = getattr(a, 'rejudge_report', None)
    if rj_path:
        if not os.path.exists(rj_path):
            fail(f'C14 轮内复判报告不存在: {rj_path}')
        else:
            rj = json.load(open(rj_path, encoding='utf-8'))
            proto = rj.get('protocol') or {}
            if int(proto.get('passes') or 0) < 3:
                fail(f'C14 轮内复判 pass 数 <3: {proto.get("passes")}')
            if not (rj.get('selfCheck') or {}).get('ok'):
                fail('C14 轮内复判结构自检未通过')
            buckets = rj.get('buckets') or {}
            summary = rj.get('summary') or {}
            lock_obj2 = None
            lp = getattr(a, 'lock', None)
            if lp and os.path.exists(lp):
                lock_obj2 = json.load(open(lp, encoding='utf-8'))
            judge_cfg2 = ((lock_obj2 or {}).get('judge') or {})
            max_drop = float(judge_cfg2.get('maxDropRate', 0.10))
            ret_pol = str(summary.get('retentionPolicy') or 'legacy')
            ret_by = summary.get('retentionByKind') or {}
            drop_by = summary.get('dropRateByKind') or {}
            for kind, rows in (('fp', fps), ('tc', tcs), ('trk', trks)):
                b = buckets.get(kind) or {}
                if b.get('final') is not None and int(b['final']) != len(rows):
                    fail(f'C14 {kind} 输入 {len(rows)} ≠ 复判 final {b["final"]}'
                         '（P3 应消费 final 列表）')
                # 三桶守恒：final + unresolved + dropped = judged union（舍弃不得静默消失）
                trio = [b.get('judgedUnion'), b.get('final'),
                        b.get('unresolved'), b.get('dropped')]
                if all(v is not None for v in trio):
                    if int(b['final']) + int(b['unresolved']) + int(b['dropped']) \
                            != int(b['judgedUnion']):
                        fail(f'C14 {kind} 三桶不守恒：final {b["final"]} + '
                             f'unresolved {b["unresolved"]} + dropped {b["dropped"]} '
                             f'≠ judged union {b["judgedUnion"]}')
                    if b.get('expected') is not None and not b.get('extra') \
                            and not b.get('missing') and int(b['judgedUnion']) != int(b['expected']):
                        fail(f'C14 {kind} judged union {b["judgedUnion"]} '
                             f'≠ 冻结分母 {b["expected"]}')
                if ret_pol != 'legacy':
                    if ret_by.get(kind) not in (None, 'PASS'):
                        fail(f'C14 {kind} 保留裁决 {ret_by.get(kind)} ≠ PASS'
                             f'（retentionPolicy={ret_pol}）')
                    dr = drop_by.get(kind)
                    if dr is not None and float(dr) > max_drop:
                        fail(f'C14 {kind} dropRate {dr} > maxDropRate {max_drop}'
                             '（舍弃改变分母，必须在预注册上限内）')
            log('C14 轮内复判协议一致（三桶守恒 + 保留/舍弃裁决）')

    # C15 指标构造披露：锁内必须有 gating 指纹与身份摘要
    if getattr(a, 'require_construct', False):
        lock_path2 = getattr(a, 'lock', None)
        if not lock_path2 or not os.path.exists(lock_path2):
            fail('C15 需要测量锁以校验指标构造披露')
        else:
            lock_obj = json.load(open(lock_path2, encoding='utf-8'))
            con = lock_obj.get('construct') or {}
            if not con.get('gatingPolicySha256'):
                fail('C15 锁缺少 construct.gatingPolicySha256（指标构造不可比）')
            if not (lock_obj.get('identity') or {}).get('kinds'):
                fail('C15 锁缺少 identity（无法证明分母身份）')
            else:
                log('C15 指标构造与身份披露存在')

    # C16 代码图谱契约：同一棵源码树必须用同一套分析逻辑，且图谱与源码树对齐
    cg_paths = [(side, getattr(a, f'code_graph_{side}', None))
                for side in ('source', 'target')]
    cg_paths = [(side, p) for side, p in cg_paths if p]
    if cg_paths:
        for side, path in cg_paths:
            if not os.path.exists(path):
                fail(f'C16 {side} 代码图谱契约不存在: {path}')
                continue
            cg = json.load(open(path, encoding='utf-8'))
            want = cg.get('contractDigest')
            got = hashlib.sha256(json.dumps(
                {k: v for k, v in cg.items() if k != 'contractDigest'},
                ensure_ascii=False, sort_keys=True,
                separators=(',', ':')).encode()).hexdigest()
            if want != got:
                fail(f'C16 {side} 代码图谱契约被改写: {want} → {got}')
            prof = cg.get('analyzerProfile') or {}
            pgot = hashlib.sha256(json.dumps(
                {k: v for k, v in prof.items() if k != 'profileSha256'},
                ensure_ascii=False, sort_keys=True,
                separators=(',', ':')).encode()).hexdigest()
            if prof.get('profileSha256') not in (None, pgot):
                fail(f'C16 {side} 分析器画像被改写')
            cons = cg.get('consistency') or {}
            if not cons.get('ok'):
                fail(f'C16 {side} 图谱与源码树不一致（缺 {cons.get("missingInGraphCount")} / '
                     f'过期 {cons.get("staleFilesCount")} / 多出 {cons.get("extraInGraphCount")}）')
            if not (cg.get('snapshot') or {}).get('snapshotDigest'):
                fail(f'C16 {side} 契约缺少 snapshotDigest')
            if cons.get('ok') and cg.get('snapshot', {}).get('snapshotDigest'):
                log(f'C16 {side} 代码图谱契约一致（profile={str(prof.get("profileSha256"))[:16]}…）')

    # C17 指标台账：重算后统计列表与发布台账逐位一致
    ml_path = getattr(a, 'metric_ledger', None)
    if ml_path:
        if not os.path.exists(ml_path):
            fail(f'C17 指标台账不存在: {ml_path}')
        else:
            try:
                import functional_migration_eval as FME
            except ImportError as e:
                fail(f'C17 指标台账依赖 functional_migration_eval.py 不可用: {e}')
                FME = None
            if FME is not None:
                led = json.load(open(ml_path, encoding='utf-8'))
                want = led.get('ledgerDigest')
                got = hashlib.sha256(json.dumps(
                    {k: v for k, v in led.items() if k != 'ledgerDigest'},
                    ensure_ascii=False, sort_keys=True,
                    separators=(',', ':')).encode()).hexdigest()
                if want != got:
                    fail(f'C17 指标台账被改写: {want} → {got}')
                reason = led.get('kinds', {}).get('trk', {}).get('emptyTrackingReason')
                if reason is not None:
                    FME.load_tracking(a.trk, reason)
                fresh = FME.build_metric_ledger(fps, tcs, trks, empty_tracking_reason=reason)
                if fresh['ledgerDigest'] != want:
                    fail('C17 指标台账与输入重算不一致（统计列表或状态漂移）: '
                         f"{str(want)[:16]}… → {fresh['ledgerDigest'][:16]}…")
                else:
                    log(f'C17 指标台账重算一致（digest={str(want)[:16]}…）')

    ok = _report(a.out, r)
    log(f'C1-C17 完成: {"PASS" if ok else "FAIL"}（fp={len(fps)} tc={len(tcs)} trk={len(trks)}，'
        f'fail={len(r["failures"])} warn={len(r["warnings"])}）')
    sys.exit(0 if ok else 2)


# ---------------------------------------------------------------- snapshot / verify

def _resolve(root, path):
    """路径解析：①root/<path> ②root/src/<path> ③后缀索引（证据路径可能相对组件目录等书写）。
    后缀索引确定性：多候选时取排序后首个（可复现）。索引按 root 缓存（支持源/目标双根）。"""
    root = os.path.abspath(root)
    cands = [os.path.join(root, path), os.path.join(root, 'src', path)]
    for c in cands:
        if os.path.isfile(c):
            return c
    idx = _SUFFIX_IDX.get(root)
    if idx is None:
        idx = {}
        for dirpath, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in (
                'node_modules', '.git', '.codegraph', '.homegraph', '.knowledge-runtime',
                'dist', 'build', 'pack', '.generated-routes')]
            for fn in files:
                if not fn.endswith(CODE_EXTS):
                    continue
                rel = os.path.relpath(os.path.join(dirpath, fn), root).replace(os.sep, '/')
                parts = rel.split('/')
                for i in range(len(parts)):
                    idx.setdefault('/'.join(parts[i:]), []).append(rel)
        _SUFFIX_IDX[root] = idx
    hits = sorted(set(idx.get(path, [])))
    if hits:
        return os.path.join(root, hits[0])
    return None


_SUFFIX_IDX = {}


def _snap_lines(root, path, line):
    """读取 root 下 path:line 的实际行文本并返回快照条目（含错误分类）。"""
    f = _resolve(root, path)
    if not f:
        return {'file': path, 'line': line, 'error': 'FILE_MISSING'}
    with open(f, encoding='utf-8', errors='replace') as stream:
        lines = stream.read().splitlines()
    if line < 1 or line > len(lines):
        return {'file': path, 'line': line, 'error': 'LINE_OUT_OF_RANGE'}
    text = lines[line - 1].strip()
    return {'file': path, 'line': line,
            'sha256': hashlib.sha256(text.encode('utf-8')).hexdigest()}


def cmd_snapshot(a):
    """快照 P1（sourceEvidence/trk.source，源端根）与 P2（fp.targetEvidence/trk.target，
    --target-root 提供时，目标端根）证据行文本+哈希。条目 root 字段标记归属端。"""
    fps = load_jsonl(a.fp, 'fp')
    trks = load_jsonl(a.trk, 'trk')
    snap = {'version': 2, 'sourceRoot': os.path.abspath(a.source_root),
            'targetRoot': os.path.abspath(a.target_root) if a.target_root else None,
            'entries': {}, 'stats': {}}
    total = hit = 0

    def add(kind, rid, locs, root, tag):
        nonlocal total, hit
        items = []
        for path, line in locs:
            total += 1
            it = _snap_lines(root, path, line)
            it['root'] = tag
            if 'sha256' in it:
                hit += 1
            items.append(it)
        if items:
            snap['entries'][f'{kind}:{rid}'] = items

    for row in fps:
        add('fp', row['id'], extract_locs(row.get('sourceEvidence')), a.source_root, 'source')
        if a.target_root:
            add('fpT', row['id'], extract_locs(row.get('targetEvidence')), a.target_root, 'target')
    for row in trks:
        add('trk', row['id'], extract_locs(row.get('source')), a.source_root, 'source')
        if a.target_root:
            add('trkT', row['id'], extract_locs(row.get('target')), a.target_root, 'target')
    snap['stats'] = {'totalLocs': total, 'snapshotted': hit, 'unresolved': total - hit}
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, 'w', encoding='utf-8') as f:
            json.dump(snap, f, ensure_ascii=False, indent=1)
        log(f'快照写出: {a.out}')
    log(f'快照完成: loc={total} 命中={hit} 未解析={total - hit}'
        f'（含目标端 {sum(1 for v in snap["entries"].values() for i in v if i["root"] == "target")} 处；未解析条目仅记录不判失败）')
    sys.exit(0)


def cmd_verify(a):
    if not os.path.exists(a.snapshot):
        die(f'快照缺失: {a.snapshot}')
    snap = json.load(open(a.snapshot, encoding='utf-8'))
    src_root = a.source_root or snap.get('sourceRoot')
    tgt_root = a.target_root or snap.get('targetRoot')
    r = {'mode': 'verify', 'drifts': [], 'checked': 0, 'match': 0}
    drift = r['drifts'].append
    for key, items in snap.get('entries', {}).items():
        for it in items:
            r['checked'] += 1
            tag = it.get('root', 'source')
            root = tgt_root if tag == 'target' else src_root
            if root is None:
                drift({'entry': key, 'file': it['file'], 'line': it['line'],
                       'kind': 'TARGET_ROOT_MISSING'})
                continue
            f = _resolve(root, it['file'])
            if not f:
                drift({'entry': key, 'file': it['file'], 'line': it['line'], 'kind': 'FILE_MISSING'})
                continue
            with open(f, encoding='utf-8', errors='replace') as stream:
                lines = stream.read().splitlines()
            if it['line'] < 1 or it['line'] > len(lines):
                drift({'entry': key, 'file': it['file'], 'line': it['line'], 'kind': 'LINE_OUT_OF_RANGE'})
                continue
            text = lines[it['line'] - 1].strip()
            h = hashlib.sha256(text.encode('utf-8')).hexdigest()
            if h != it.get('sha256'):
                drift({'entry': key, 'file': it['file'], 'line': it['line'], 'kind': 'TEXT_DRIFT',
                       'root': tag, 'expected': it.get('sha256'), 'actual': h})
            else:
                r['match'] += 1
    r['ok'] = not r['drifts']
    if a.out:
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, 'w', encoding='utf-8') as f:
            json.dump(r, f, ensure_ascii=False, indent=1)
        log(f'报告写出: {a.out}')
    log(f'溯源验证: checked={r["checked"]} match={r["match"]} drift={len(r["drifts"])}')
    for d in r['drifts'][:10]:
        log(f'  漂移 {d["kind"]}: {d["entry"]} {d["file"]}:{d["line"]}')
    sys.exit(0 if r['ok'] else 2)


# ---------------------------------------------------------------- self-test

def _self_test():
    tmp = tempfile.mkdtemp(prefix='extraction-gate-selftest-')
    src = os.path.join(tmp, 'src')
    os.makedirs(os.path.join(src, 'pages'), exist_ok=True)
    with open(os.path.join(src, 'pages', 'home.ts'), 'w', encoding='utf-8') as f:
        f.write('export function handleTap() {\n  return 1;\n}\n')
    tgt = os.path.join(tmp, 'target')
    os.makedirs(os.path.join(tgt, 'src', 'pages'), exist_ok=True)
    with open(os.path.join(tgt, 'src', 'pages', 'other.ts'), 'w', encoding='utf-8') as f:
        f.write('export function targetImpl() {\n  return 1;\n}\n')
    fp = os.path.join(tmp, 'fp.jsonl')
    tc = os.path.join(tmp, 'tc.jsonl')
    trk = os.path.join(tmp, 'trk.jsonl')
    with open(fp, 'w', encoding='utf-8') as f:
        f.write(json.dumps({'id': 'FP-X-01', 'module': 'X', 'title': '点击跳转',
                            'status': 'full', 'sourceEvidence': 'src/pages/home.ts:1',
                            'targetEvidence': 'src/pages/other.ts:1'}, ensure_ascii=False) + '\n')
    with open(tc, 'w', encoding='utf-8') as f:
        f.write(json.dumps({'id': 'TC-X-001', 'title': '验证点击跳转', 'fps': ['FP-X-01'],
                            'type': '正常', 'result': None, 'note': '点击「跳转」按钮'}, ensure_ascii=False) + '\n')
    with open(trk, 'w', encoding='utf-8') as f:
        f.write(json.dumps({'id': 'TRK-001', 'name': '点击埋点', 'group': '卡片', 'status': 'ok',
                            'source': 'src/pages/home.ts:2 trackClick', 'target': 'src/pages/other.ts:2',
                            'note': 'ok'}, ensure_ascii=False) + '\n')
    gate = os.path.join(tmp, 'gate-report.json')
    snapf = os.path.join(tmp, 'evidence-snapshot.json')
    verf = os.path.join(tmp, 'verify-report.json')

    # 1. check PASS
    a = argparse.Namespace(fp=fp, tc=tc, trk=trk, expected_fp=1, expected_tc=1, expected_trk=1, out=gate)
    if _run_quiet(cmd_check, a) or not json.load(open(gate))['ok']:
        die('self-test check 阶段未通过（应 PASS）')
    # 2. 破坏周延：去掉 TC 覆盖 → C4+C5 FAIL
    with open(tc, 'w', encoding='utf-8') as f:
        f.write(json.dumps({'id': 'TC-X-002', 'title': '另一用例', 'fps': ['FP-X-02'],
                            'type': '边界', 'note': 'x'}, ensure_ascii=False) + '\n')
    a = argparse.Namespace(fp=fp, tc=tc, trk=trk, expected_fp=None, expected_tc=None,
                           expected_trk=None, out=gate + '.2')
    rc = _run_quiet(cmd_check, a)
    rep = json.load(open(gate + '.2'))
    assert rc == 2 and any('C4' in x for x in rep['failures']) and \
        any('C5' in x for x in rep['failures']), '破坏用例应触发 C4+C5'
    # 3. 双端 snapshot + verify PASS（源根 tmp，目标根 tgt：P2 证据一并快照）
    _run_quiet(cmd_snapshot, argparse.Namespace(fp=fp, trk=trk, source_root=tmp,
                                                target_root=tgt, out=snapf))
    assert os.path.exists(snapf)
    snap = json.load(open(snapf))
    assert snap['stats']['snapshotted'] == 4, '双端应共快照 4 处（源 2 + 目标 2）'
    rc = _run_quiet(cmd_verify, argparse.Namespace(snapshot=snapf, source_root=tmp,
                                                   target_root=tgt, out=verf))
    assert rc == 0, 'verify 初次应 PASS'
    # 4. 目标端源码漂移 → verify FAIL（目标侧 TEXT_DRIFT；源端未漂移不受影响）
    with open(os.path.join(tgt, 'src', 'pages', 'other.ts'), 'w', encoding='utf-8') as f:
        f.write('export function targetImpl() {\n  return 2; // changed\n}\n')
    rc = _run_quiet(cmd_verify, argparse.Namespace(snapshot=snapf, source_root=tmp,
                                                   target_root=tgt, out=verf + '.2'))
    rep = json.load(open(verf + '.2'))
    assert rc == 2 and any(d['kind'] == 'TEXT_DRIFT' for d in rep['drifts']), '目标端漂移应触发 TEXT_DRIFT'
    print('[extraction-gate] SELF-TEST PASS', file=sys.stderr)
    sys.exit(0)


def _run_quiet(fn, a):
    """运行子命令并捕获退出码（self-test 用）。"""
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        try:
            fn(a)
        except SystemExit as e:
            return e.code
    return 0


def main():
    p = argparse.ArgumentParser(description='P1/P2 抽取溯源机械门禁（见 references/extraction-caliber.md）')
    sub = p.add_subparsers(dest='cmd')
    c = sub.add_parser('check')
    for flag in ('--fp', '--tc', '--trk'):
        c.add_argument(flag, required=True)
    for flag in ('--expected-fp', '--expected-tc', '--expected-trk'):
        c.add_argument(flag, type=int, default=None)
    c.add_argument('--lock', default=None, help='measurement.lock.json（C10 分母/内容/身份锁）')
    c.add_argument('--formula-version', default=None, help='期望公式版本（C11）')
    c.add_argument('--config', default=None, help='eval-config（锁内含 config 摘要时比对）')
    c.add_argument('--evidence-snapshot', default=None,
                   help='证据快照（锁内含 snapshot 摘要时比对）')
    c.add_argument('--allow-content-drift', action='store_true',
                   help='内容漂移降级为 warning（分母漂移仍 fail-closed）')
    c.add_argument('--feature-contract', default=None,
                   help='feature_identity.py 契约（C12 身份/双射）')
    c.add_argument('--enumeration-report', default=None,
                   help='enumeration_gate.py 报告（C13 枚举收敛）')
    c.add_argument('--rejudge-report', default=None,
                   help='intra_round_rejudge.py report.json（C14 轮内复判协议）')
    c.add_argument('--require-construct', action='store_true',
                   help='C15 要求锁内含 construct.gatingPolicySha256 与 identity')
    c.add_argument('--code-graph-source', default=None,
                   help='源端 code_graph_contract.py 契约 JSON（C16）')
    c.add_argument('--code-graph-target', default=None,
                   help='目标端 code_graph_contract.py 契约 JSON（C16）')
    c.add_argument('--metric-ledger', default=None,
                   help='metric_ledger.py 台账 JSON（C17 统计列表逐位复核）')
    c.add_argument('--out', default=None)
    s = sub.add_parser('snapshot')
    s.add_argument('--fp', required=True)
    s.add_argument('--trk', required=True)
    s.add_argument('--source-root', required=True)
    s.add_argument('--target-root', default=None,
                   help='目标工程根（提供时对 fp.targetEvidence/trk.target 一并快照）')
    s.add_argument('--out', required=True)
    v = sub.add_parser('verify')
    v.add_argument('--snapshot', required=True)
    v.add_argument('--source-root', required=True)
    v.add_argument('--target-root', default=None)
    v.add_argument('--out', default=None)
    p.add_argument('--self-test', action='store_true')
    a = p.parse_args()
    if a.self_test:
        _self_test()
    elif a.cmd == 'check':
        cmd_check(a)
    elif a.cmd == 'snapshot':
        cmd_snapshot(a)
    elif a.cmd == 'verify':
        cmd_verify(a)
    else:
        p.print_help()


if __name__ == '__main__':
    main()
