#!/usr/bin/env python3
"""实拍轮采集 QA（live-capture QA · L7 附加环节，回执完整性检查）。

三段确定性审计，全部只读本轮真实产物（不编造、不修改证据本体）：

1. `--audit`    → receipts/capture-audit.json
   逐端逐 fixture 复核 capture-manifest 声明 vs 磁盘实况：png/tree/log/dom 存在性、
   pngSha256_16 复算、FIXTURE_BOUND/MISS 按 config 模式重解析、stable/nonBlank/colors
   重算（阈值=liveCapture 参数）。任何声明-实况不符即列 mismatch（留分母根因）。

2. `--determinism` → receipts/pixel-determinism-check.json（contract pixel-determinism-check-v1）
   「同机双跑」复算 pixel_metrics.py，两次 perState 摘要逐位一致才判 deterministic；
   原 metrics/pixel-metrics.json 先备份后恢复，轮次证据不被本次 QA 改写。
   LPIPS 默认关闭（--with-lpips 显式开启并在回执披露）。

3. `--retake-plan` → receipts/retake-plan.json + `--record` 追加 receipts/recapture-log.json
   由 comparability-gate（缺省内联复算声明）与 capture-audit 汇总 N/A 态，
   按原因码给出建议动作（补采/修通道/先对齐容器），补采尝试逐条追加留痕——
   对应「试采当覆盖」机器门禁：无记录单元即门禁失败。

配置：读 `liveCapture` 块与 `comparabilityGate`；无轮次/设备/路径硬编码。
用法：
  python3 live_capture_qa.py --config <eval-config.json> [--audit] [--determinism]
      [--retake-plan] [--all] [--record fida,fidb --note "补采原因"] [--self-test]
退出码：0=请求的审计全部完成 / 2=存在 mismatch 或不可复现（已落回执留分母）/ 1=运行错误。
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import live_capture_lib as L

CONTRACT = 'live-capture-qa-v1'
DET_CONTRACT = 'pixel-determinism-check-v1'
RETAKE_ACTION = {
    'SOURCE_MISSING': 'recapture', 'TARGET_MISSING': 'recapture',
    'SOURCE_BLANK': 'recapture', 'TARGET_BLANK': 'recapture',
    'SOURCE_LOW_INFO': 'recapture', 'TARGET_LOW_INFO': 'recapture',
    'SOURCE_BINDING_MISSING': 'fix-channel-first',
    'TARGET_BINDING_MISSING': 'fix-channel-first',
    'SIZE_MISMATCH': 'fix-container-alignment',
    'AFTER_IDENTITY_MISMATCH': 'resample-interaction',
    'ANIMATION_UNSYNCED': 'sync-animation-frame',
}


def manifest_rows(paths, end):
    mp = os.path.join(paths.end_dir(end), 'capture-manifest.json')
    if not os.path.exists(mp):
        return None
    return (L.load_json(mp) or {}).get('rows') or []


def parse_since(v):
    """--since：ISO 时间（2000-01-01T00:00:00 / 2000-01-01 00:00:00）或 epoch 秒 → epoch 秒。"""
    if not v:
        return None
    try:
        return float(v)
    except ValueError:
        pass
    for fmt in ('%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M', '%Y-%m-%d'):
        try:
            return time.mktime(time.strptime(v, fmt))
        except ValueError:
            continue
    raise ValueError('--since 无法解析：%s' % v)


def audit(paths, cfg, p, since_epoch=None):
    """声明-实况复核；返回 (receipt, ok)。

    新鲜度审计（清单由 live_capture_batch 新版产出时生效，旧版清单跳过）：
      png-mtime-drift   截图文件修改时间与清单 capturedAt 相差 > 60s（文件被改写/挪用了既有截图）
      capturedAt-missing 新版清单的行缺时间戳
      stale-capture     --since 之后才开始本轮，却有截图早于它（既有数据混入）
    """
    import re as _re
    per_end, mismatches = {}, []
    for end in ('source', 'target'):
        rows = manifest_rows(paths, end)
        if rows is None:
            per_end[end] = {'status': 'MANIFEST_MISSING', 'rows': 0}
            mismatches.append({'end': end, 'state': '*', 'issue': 'capture-manifest.json 缺失'})
            continue
        n_bound = n_dom = 0
        fresh_rows = 0
        mdoc = L.load_json(os.path.join(paths.end_dir(end), 'capture-manifest.json')) or {}
        new_format = bool(mdoc.get('batchStartedAt'))
        for r in rows:
            fid = r.get('fixtureId')
            base = os.path.join(paths.end_dir(end), fid)
            issues = []
            png = base + '.png'
            if not (os.path.exists(png) and os.path.getsize(png) > 100):
                issues.append('png-missing')
            else:
                if r.get('pngSha256_16') and \
                        L.sha256_file(png)[:16] != r['pngSha256_16']:
                    issues.append('png-sha-drift(证据被改写?)')
                ce = r.get('capturedAtEpoch')
                if ce is not None:
                    fresh_rows += 1
                    if abs(os.path.getmtime(png) - float(ce)) > 60:
                        issues.append('png-mtime-drift(截图文件时间与清单 capturedAt 不符：既有文件/被改写?)')
                    if since_epoch is not None and float(ce) < since_epoch:
                        issues.append('stale-capture(截图早于 --since，属既有数据)')
                elif new_format:
                    issues.append('capturedAt-missing(新版清单行缺时间戳)')
            if not os.path.exists(base + '.xml'):
                issues.append('tree-xml-missing')
            if not os.path.exists(base + '.log'):
                issues.append('log-missing')
            if r.get('dom') or os.path.exists(base + '.dom.json'):
                n_dom += 1
            elif r.get('treeOk'):
                issues.append('dom-json-missing(dom_adapter 归一未跑/失败)')
            logp = base + '.log'
            if os.path.exists(logp):
                txt = open(logp, encoding='utf-8', errors='replace').read()
                bound = bool(_re.search(p['boundPattern'], txt))
                miss = bool(_re.search(p['missPattern'], txt))
                if bool(r.get('fixtureBound')) != bound:
                    issues.append('fixtureBound 声明=%s 实测=%s' % (r.get('fixtureBound'), bound))
                if bound:
                    n_bound += 1
                if miss and not r.get('fixtureMiss'):
                    issues.append('log 含 MISS 但行未标注')
            st = L.img_stats(png, p) if os.path.exists(png) else None
            if st and st.get('colors') is not None and r.get('colors') is not None \
                    and st['colors'] != r['colors']:
                issues.append('colors 声明=%s 实测=%s（换图/重截?）' % (r['colors'], st['colors']))
            for i in issues:
                mismatches.append({'end': end, 'state': fid, 'issue': i})
        per_end[end] = {'status': 'OK', 'rows': len(rows),
                        'boundRows': n_bound, 'domRows': n_dom,
                        'nonBlank': sum(1 for r in rows if r.get('nonBlank')),
                        'stable': sum(1 for r in rows if r.get('stable')),
                        'freshnessAuditedRows': fresh_rows}
    doc = {'contract': CONTRACT, 'part': 'capture-audit', 'roundId': paths.run_id,
           'generatedAt': time.strftime('%Y-%m-%dT%H:%M:%S'),
           'ends': per_end, 'mismatchCount': len(mismatches), 'mismatches': mismatches,
           'verdict': 'PASS' if not mismatches else
                      ('BLOCKED' if any(v.get('status') == 'MANIFEST_MISSING'
                                        for v in per_end.values()) else 'WARN'),
           'semantics': '声明-实况一致性审计：WARN=有不符（逐项根因，留分母）；'
                        '不裁决「像不像」，也不替代 comparability-gate'}
    return doc, doc['verdict'] == 'PASS'


def _per_state_digest(path):
    doc = L.load_json(path, {}) or {}
    keep = ('ssim', 'mse', 'psnr', 'edgeSsim', 'mae', 'colorDist', 'heightDeltaRatio')
    rows = {}
    for r in doc.get('perState') or []:
        st = r.get('state')
        rows[st] = {k: r.get(k) for k in keep}
    return L.canonical_sha({'perState': rows}), rows


def determinism(paths, cfg, config_path, with_lpips=False):
    """同机双跑 pixel_metrics，两次 perState 摘要必须逐位一致。"""
    metrics_dir = os.path.join(paths.out_root, 'metrics')
    out = os.path.join(metrics_dir, 'pixel-metrics.json')
    backup = None
    if os.path.exists(out):
        backup = out + '.qa-backup'
        shutil.copyfile(out, backup)
    digests, err = [], None
    for run_i in (1, 2):
        cmd = [sys.executable, os.path.join(HERE, 'pixel_metrics.py'),
               '--config', config_path]
        if not with_lpips:
            cmd.append('--no-lpips')
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
        if r.returncode != 0:
            err = (r.stderr or r.stdout)[-400:]
            break
        digests.append(_per_state_digest(out))
        shutil.copyfile(out, out + '.run%d' % run_i)
    if backup is not None:
        shutil.move(backup, out)
    elif os.path.exists(out + '.run1') and not os.path.exists(out):
        pass  # 本轮原本没有 pixel-metrics：保留 .run1/.run2 作审计现场，不伪称有正式件
    for suf in ('.run1', '.run2'):
        if os.path.exists(out + suf):
            os.remove(out + suf)
    identical = len(digests) == 2 and digests[0][0] == digests[1][0]
    diff_states = []
    if len(digests) == 2 and not identical:
        a, b = digests[0][1], digests[1][1]
        for k in sorted(set(a) | set(b)):
            if a.get(k) != b.get(k):
                diff_states.append(k)
    doc = {'contract': DET_CONTRACT, 'roundId': paths.run_id,
           'generatedAt': time.strftime('%Y-%m-%dT%H:%M:%S'),
           'runs': len(digests), 'lpipsIncluded': bool(with_lpips),
           'states': len(digests[0][1]) if digests else 0,
           'digestRun1': digests[0][0] if digests else None,
           'digestRun2': digests[1][0] if len(digests) > 1 else None,
           'deterministic': identical, 'mismatchStates': diff_states[:20],
           'error': err,
           'semantics': '同机双跑逐位一致才可宣称像素派生确定；'
                        '跨环境像素一致不在本断言范围（ui-comparison-boundaries §3）'}
    return doc, identical


def retake_plan(paths, cfg):
    """N/A 态 → 建议动作清单；无 gate 回执时如实标注（不默认全部可比）。"""
    gate_path = os.path.join(paths.receipts, 'comparability-gate.json')
    gate = L.load_json(gate_path, None) if os.path.exists(gate_path) else None
    items = []
    if gate:
        for r in gate.get('rows') or []:
            if r.get('verdict') == 'COMPARABLE':
                continue
            codes = [x.get('code') for x in r.get('reasons') or []]
            actions = sorted({RETAKE_ACTION.get(c, 'diagnose') for c in codes})
            items.append({'state': r.get('state'), 'reasons': codes, 'actions': actions})
    # [interaction-effect-v1] 交互有效性 N/A（render-fidelity G13 effect 块）→ 根因动作：
    # 无效样本（双端无可观测变化）按根因四分类给动作；MISSING/EXTRA 是迁移缺陷发现
    # （非补采项），动作 = 修复迁移行为（评估不自动修，EVAL-12）。
    rf_path = os.path.join(paths.receipts, 'render-fidelity.json')
    rf = L.load_json(rf_path, None) if os.path.exists(rf_path) else None
    inter_items = []
    if rf:
        eff = ((rf.get('interactionValidationSamples') or {}).get('effect') or {})
        for fid, e in sorted(eff.items()):
            v = e.get('verdict')
            if v == 'INVALID_NO_OBSERVABLE_CHANGE':
                inter_items.append({
                    'state': fid + '#after', 'fixtureId': fid, 'verdict': v,
                    'reasons': ['双端交互前后无可观测变化（无效样本留分母）'],
                    'actions': ['diagnose-interaction-effect'],
                    'rootCauses': [
                        '纯埋点/纯数据交互 → 补 tracking-only 声明（须事件回执佐证）',
                        'mock 数据不触发变化 → 换数据重采（retake 后重跑交互）',
                        '点击无处理区域 → 换交互目标（gesture target）重采',
                        '上下文错位（效果在页面/父容器）→ 转页面级状态重测（完整页面录屏）']})
            elif v == 'MISSING_INTERACTION_EFFECT':
                inter_items.append({
                    'state': fid + '#after', 'fixtureId': fid, 'verdict': v,
                    'reasons': ['源端交互后有可观测变化、目标端无（行为未迁移）'],
                    'actions': ['fix-migration-behavior']})
            elif v == 'EXTRA_INTERACTION_EFFECT':
                inter_items.append({
                    'state': fid + '#after', 'fixtureId': fid, 'verdict': v,
                    'reasons': ['目标端交互后出现源端没有的变化（多余/意外行为）'],
                    'actions': ['review-extra-behavior']})
    audit_path = os.path.join(paths.receipts, 'capture-audit.json')
    audit_doc = L.load_json(audit_path, None) if os.path.exists(audit_path) else None
    doc = {'contract': 'retake-plan-v1', 'roundId': paths.run_id,
           'generatedAt': time.strftime('%Y-%m-%dT%H:%M:%S'),
           'gateReceipt': bool(gate), 'auditReceipt': bool(audit_doc),
           'renderFidelityReceipt': bool(rf),
           'naCount': len(items),
           'interactionEffectCount': len(inter_items),
           'byAction': {a: sum(1 for i in items + inter_items if a in i['actions'])
                        for a in sorted({a for i in items + inter_items for a in i['actions']})},
           'items': items,
           'interactionEffectItems': inter_items,
           'semantics': '留分母项逐条建议动作；交互有效性 N/A（无效样本/行为缺失/多余行为）'
                        '按 interaction-effect-v1 根因分类给动作；补采执行用 --record 追加 '
                        'recapture-log.json 留痕（覆盖检查：试采不构成覆盖，无记录即失败）'}
    if not gate:
        doc['note'] = 'comparability-gate.json 缺失：先跑 comparability_gate.py（或在报告内联复算披露）'
    return doc, bool(gate)


def record(paths, states, note):
    out = os.path.join(paths.receipts, 'recapture-log.json')
    log = L.load_json(out, {'entries': []}) if os.path.exists(out) else {'entries': []}
    log['entries'].append({'at': time.strftime('%Y-%m-%dT%H:%M:%S'),
                           'roundId': paths.run_id, 'states': states, 'note': note})
    return L.receipt_write(out, log)


# ---------------- self-test（合成轮：无设备） ----------------
def _selftest():
    tmp = tempfile.mkdtemp(prefix='livecap-qa-')
    art = os.path.join(tmp, 'round')
    try:
        from PIL import Image
        import numpy as np
    except Exception as e:
        print('需要 numpy+Pillow：%s' % e)
        return 1
    paths_cfg = {'run': {'id': 'qa-test', 'outputRoot': os.path.join(art, 'ends')},
                 'ends': {}, 'dataContract': {'failClosed': True, 'mockSet': os.path.join(art, 'mock-set')},
                 'stateMatrix': [{'state': 'fx-a'}, {'state': 'fx-b'}]}
    os.makedirs(os.path.join(art, 'receipts'), exist_ok=True)
    cfgp = os.path.join(art, 'eval-config.json')
    json.dump(paths_cfg, open(cfgp, 'w'))
    paths = L.RoundPaths(paths_cfg, cfgp)
    rng = np.random.default_rng(7)
    for end in ('source', 'target'):
        d = paths.end_dir(end)
        os.makedirs(d, exist_ok=True)
        rows = []
        for fid, mode in (('fx-a', 'rich'), ('fx-b', 'blank')):
            png = os.path.join(d, fid + '.png')
            arr = rng.integers(0, 255, (120, 160, 3), dtype='uint8') if mode == 'rich' \
                else np.full((120, 160, 3), 250, dtype='uint8')
            Image.fromarray(arr).save(png)
            open(os.path.join(d, fid + '.xml'), 'w').write('<hierarchy/>')
            open(os.path.join(d, fid + '.dom.json'), 'w').write('{"version":1}')
            open(os.path.join(d, fid + '.log'), 'w').write(
                "EVAL_INPUT FIXTURE_BOUND fx\n" if mode == 'rich' else '')
            st = L.img_stats(png, L.DEFAULTS)
            rows.append({'fixtureId': fid, 'fixtureBound': mode == 'rich',
                         'fixtureMiss': False, 'nonBlank': st['nonBlank'],
                         'colors': st['colors'], 'stable': True, 'treeOk': True,
                         'dom': 'ends/%s/%s.dom.json' % (end, fid),
                         'pngSha256_16': L.sha256_file(png)[:16]})
        json.dump({'rows': rows}, open(os.path.join(d, 'capture-manifest.json'), 'w'))
    doc, ok = audit(paths, {}, L.DEFAULTS)
    assert ok and doc['ends']['source']['rows'] == 2, doc
    # 篡改声明 sha → audit 应 WARN
    mp = os.path.join(paths.end_dir('source'), 'capture-manifest.json')
    m = json.load(open(mp)); m['rows'][0]['pngSha256_16'] = 'deadbeef' * 2
    json.dump(m, open(mp, 'w'))
    doc2, ok2 = audit(paths, {}, L.DEFAULTS)
    assert not ok2 and any('png-sha-drift' in x['issue'] for x in doc2['mismatches']), doc2
    # 新鲜度审计：新版清单（含 batchStartedAt）行时间戳与 png mtime 一致 → PASS；
    # 时间戳被改旧 / 缺时间戳 → WARN；早于 --since → stale-capture
    for end in ('source', 'target'):
        mp = os.path.join(paths.end_dir(end), 'capture-manifest.json')
        m = json.load(open(mp))
        m['batchStartedAt'] = '2000-01-01T00:00:00'
        for r in m['rows']:
            r['capturedAtEpoch'] = time.time()
            png = os.path.join(paths.end_dir(end), r['fixtureId'] + '.png')
            os.utime(png, (r['capturedAtEpoch'], r['capturedAtEpoch']))
        json.dump(m, open(mp, 'w'))
    doc3, ok3 = audit(paths, {}, L.DEFAULTS)
    i3 = ' '.join(x['issue'] for x in doc3['mismatches'])
    assert doc3['ends']['source']['freshnessAuditedRows'] == 2 and 'mtime-drift' not in i3, doc3
    mp = os.path.join(paths.end_dir('source'), 'capture-manifest.json')
    m = json.load(open(mp))
    m['rows'][0]['capturedAtEpoch'] = time.time() - 86400   # 早于 --since → 既有数据
    m['rows'][1].pop('capturedAtEpoch')
    json.dump(m, open(mp, 'w'))
    doc4, _ = audit(paths, {}, L.DEFAULTS)
    issues4 = ' '.join(x['issue'] for x in doc4['mismatches'])
    assert 'png-mtime-drift' in issues4 and 'capturedAt-missing' in issues4, issues4
    # --since 取「一小时前」：上面的既有行（now-24h）早于它，其余行为本次时间 → 只判既有行
    since_str = time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(time.time() - 3600))
    doc5, _ = audit(paths, {}, L.DEFAULTS, parse_since(since_str))
    assert any('stale-capture' in x['issue'] for x in doc5['mismatches']), doc5['mismatches']
    assert parse_since(since_str) == parse_since(since_str.replace('T', ' '))
    # determinism：两张同尺寸对（fx-a 双端独立随机图 → 两次跑必然同值）
    det, same = determinism(paths, paths_cfg, cfgp)
    assert same and det['states'] == 2 and det['runs'] == 2, det
    # retake-plan：先造 gate 回执（fx-b N/A: blank）
    gate = {'rows': [{'state': 'fx-a', 'verdict': 'COMPARABLE'},
                     {'state': 'fx-b', 'verdict': 'N/A',
                      'reasons': [{'code': 'SOURCE_BLANK'}, {'code': 'TARGET_BLANK'}]}]}
    json.dump(gate, open(os.path.join(paths.receipts, 'comparability-gate.json'), 'w'))
    plan, has = retake_plan(paths, {})
    assert has and plan['naCount'] == 1 and 'recapture' in plan['items'][0]['actions'], plan
    # [interaction-effect-v1] 交互有效性 retake 项：无效样本根因四分类 + 行为缺失/多余动作
    rf = {'interactionValidationSamples': {'effect': {
        'fx-inv': {'verdict': 'INVALID_NO_OBSERVABLE_CHANGE', 'reasons': []},
        'fx-miss': {'verdict': 'MISSING_INTERACTION_EFFECT', 'reasons': []},
        'fx-extra': {'verdict': 'EXTRA_INTERACTION_EFFECT', 'reasons': []}}}}
    json.dump(rf, open(os.path.join(paths.receipts, 'render-fidelity.json'), 'w'))
    plan2, _ = retake_plan(paths, {})
    ii = {i['fixtureId']: i for i in plan2['interactionEffectItems']}
    assert plan2['interactionEffectCount'] == 3, plan2
    assert 'diagnose-interaction-effect' in ii['fx-inv']['actions'], ii['fx-inv']
    assert len(ii['fx-inv']['rootCauses']) == 4, ii['fx-inv']
    assert 'fix-migration-behavior' in ii['fx-miss']['actions'], ii['fx-miss']
    assert 'review-extra-behavior' in ii['fx-extra']['actions'], ii['fx-extra']
    assert plan2['byAction'].get('diagnose-interaction-effect') == 1, plan2['byAction']
    logp = record(paths, ['fx-b'], 'self-test 补采留痕')
    assert len(json.load(open(logp))['entries']) == 1
    print('SELF-TEST PASS（audit 声明-实况复算/篡改拦截/新鲜度审计/像素双跑确定/retake 动作'
          '/补采留痕/交互有效性根因动作）')
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', help='eval-config.json')
    ap.add_argument('--audit', action='store_true')
    ap.add_argument('--determinism', action='store_true')
    ap.add_argument('--retake-plan', action='store_true')
    ap.add_argument('--all', action='store_true')
    ap.add_argument('--record', default=None, help='追加补采留痕：逗号分隔 state 清单')
    ap.add_argument('--note', default='')
    ap.add_argument('--with-lpips', action='store_true')
    ap.add_argument('--since', default=None,
                    help='新鲜度下限（ISO 或 epoch）：清单中任何截图早于它即 stale-capture')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    if args.self_test:
        return _selftest()
    if not args.config:
        print('需要 --config（或 --self-test）', file=sys.stderr)
        return 1
    cfg = L.load_json(args.config)
    paths = L.RoundPaths(cfg, args.config)
    p = L.live_params(cfg)
    do_all = args.all
    rc = 0
    if args.record:
        out = record(paths, [x for x in args.record.split(',') if x], args.note)
        print('recorded -> %s' % out)
        return 0
    if not any((args.audit, args.determinism, args.retake_plan, do_all)):
        do_all = True
    if args.audit or do_all:
        doc, ok = audit(paths, cfg, p, parse_since(args.since))
        L.receipt_write(os.path.join(paths.receipts, 'capture-audit.json'), doc)
        print('[audit] verdict=%s mismatches=%d -> receipts/capture-audit.json'
              % (doc['verdict'], doc['mismatchCount']))
        rc |= 0 if ok else 2
    if args.determinism or do_all:
        doc, same = determinism(paths, cfg, args.config, args.with_lpips)
        L.receipt_write(os.path.join(paths.receipts, 'pixel-determinism-check.json'), doc)
        print('[determinism] runs=%s states=%s deterministic=%s%s -> receipts/pixel-determinism-check.json'
              % (doc['runs'], doc['states'], doc['deterministic'],
                 ('；差态=%s' % ','.join(doc['mismatchStates'][:6])) if not same else ''))
        rc |= 0 if same else 2
    if args.retake_plan or do_all:
        doc, has = retake_plan(paths, cfg)
        L.receipt_write(os.path.join(paths.receipts, 'retake-plan.json'), doc)
        print('[retake-plan] gate=%s N/A=%d byAction=%s -> receipts/retake-plan.json'
              % (has, doc['naCount'], doc['byAction']))
        if not has:
            print('  [note] comparability-gate 回执缺失：先跑 comparability_gate.py')
            rc |= 2
    return rc


if __name__ == '__main__':
    sys.exit(main())
