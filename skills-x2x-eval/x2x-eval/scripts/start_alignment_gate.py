#!/usr/bin/env python3
"""[x2x-eval] SA1–SA9 起点零硬编码校准门槛机检（配置驱动、fail-closed）。

与 scripts/target_source_gate.py（G1–G11+G7b 目标源码面）、scripts/eval_claim_gate.py
（G12/G13 报告声明面）分工：本脚本约束「纵向起点对齐值的来源与注入方式」——
对齐值必须由本次测量生成，禁止使用预设补偿值。

  SA1 配置块存在          alignment.startOrigin.calibration 存在且 mode=measured-per-round
  SA2 校准回执有效        roundId==runId ∧ provenance==measured（跨轮携带/缺回执即拦）
  SA3 探测器合法          detector ∈ allowedDetectors；first-non-white-row 显式拦截（假对齐根因）
  SA4 锚覆盖              回执 rows 覆盖全部 anchorFixtures，双端实测值齐全
  SA5 残余偏差            逐 row deltaAfterCalibration ≤ thresholdPx（剥离状态栏后宿主顶边）
  SA6 截图成对            逐 row 双端 screenshotSize 相等
  SA7 零硬编码扫描        宿主源文件不命中 forbiddenPatterns（||N 回退 / 写死 margin-top 等）
  SA8 注入链路            回执 row 的 alignPadProvenance==measured（default/手改生成物即拦）
  SA9 调整面白名单        source/targetAdjustments 路径 ⊆ eval 可调面，且不命中产品源码 glob
                          （源码修改不对称：源项目源码禁改，源端仅评估脚手架；目标项目源码
                           可改但收敛 eval 分支白名单）

设计（对齐 eval_claim_gate.py 范式）：
  - 配置块缺失 → verdict=BLOCKED（fail-closed，不允许「没配就算过」）。
  - enabled:false → 可审计豁免（waived 单列，不冒充 PASS）。
  - --self-test：临时 config/receipt/宿主源文件，干净态 PASS + 12 类破坏逐一被拦下；
    不触碰任何真实产物。

用法：
  start_alignment_gate.py --config <eval-config.json> [--run-root <runRoot>]
                          [--out <gate.json>]
  start_alignment_gate.py --self-test

配置结构（eval-config.json → alignment.startOrigin.calibration）：
  {
    "enabled": true,
    "mode": "measured-per-round",
    "adjustmentPolicy": "source-reference",
    "detector": "dark-ratio-row",
    "allowedDetectors": ["dark-ratio-row"],
    "anchorFixtures": ["canonical-default"],
    "thresholdPx": 8,
    "receipt": "receipts/start-origin-calibration.json",
    "hardcodeScan": {
      "root": "/abs/or/relative/to/runRoot",
      "paths": ["<target-project>/src/pages/probe/index.ts"],
      "forbiddenPatterns": ["alignPad[^\\n]*\\|\\|\\s*\\d+", "margin-top\\s*:\\s*8px"]
    },
    "productSourceGlobs": ["<source-project>/src/**"],
    "evalOnlySurfaces": ["work/source-debug/**", "<target-project>/src/pages/probe/**"]
  }
"""
import argparse
import fnmatch
import json
import re
import sys
import tempfile
from pathlib import Path

CONTRACT = 'start-alignment-gate-v1'
DEFAULT_ALLOWED_DETECTORS = ['dark-ratio-row']
FORBIDDEN_DETECTORS = ['first-non-white-row', 'first-nonblank-row', 'row-std']


def load_json(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding='utf-8'))
    except Exception:
        return default


def build_check(cid, ok, detail, evidence, waived=False):
    return {'id': cid, 'ok': bool(ok), 'detail': detail, 'evidence': evidence,
            'waived': bool(waived)}


def match_any(path, patterns):
    return any(fnmatch.fnmatch(path, pat) for pat in patterns)


def art_root_of(out_root):
    """run 根目录推导：outputRoot 常约定为 <art>/ends（或 <art>/metrics）——回执/宿主相对路径
    要按 <art> 解析（与 live_capture_lib.RoundPaths 同口径），否则复跑其他轮次会误判回执缺失。"""
    p = str(out_root).rstrip('/')
    if p.rsplit('/', 1)[-1] in ('ends', 'metrics') and '/' in p:
        return p.rsplit('/', 1)[0]
    return p


def run(config_path, run_root=None):
    cfg = load_json(config_path)
    checks = []
    if not isinstance(cfg, dict):
        print('config 不可读: %s' % config_path, file=sys.stderr)
        return 2, {'verdict': 'BLOCKED', 'contract': CONTRACT, 'checks': checks}
    run_id = (cfg.get('run') or {}).get('id', '')
    out_root = str((cfg.get('run') or {}).get('outputRoot') or str(Path(config_path).parent))
    from os.path import isabs, join as _pjoin, dirname as _pdirname, abspath as _pabs
    if not isabs(out_root):
        out_root = _pjoin(_pdirname(_pabs(str(config_path))), out_root)
    root = run_root or art_root_of(out_root)
    root = Path(root)
    so = ((cfg.get('alignment') or {}).get('startOrigin') or {})
    cal = so.get('calibration')

    # ---- SA1 配置块（fail-closed） ----
    if not isinstance(cal, dict):
        checks.append(build_check('SA1-config', False,
                                  '配置块 alignment.startOrigin.calibration 缺失（fail-closed）',
                                  'alignment.startOrigin.calibration'))
        return finish(checks)
    mode = cal.get('mode')
    if mode != 'measured-per-round':
        checks.append(build_check('SA1-mode', False,
                                  'mode=%r 非法（唯一合法 measured-per-round：校准值逐轮实测，'
                                  '禁止跨轮携带/模板常量）' % mode, 'calibration.mode'))
        return finish(checks)
    checks.append(build_check('SA1', True, '配置块存在且 mode=measured-per-round',
                              'alignment.startOrigin.calibration'))

    # ---- 豁免（可审计，不冒充 PASS） ----
    if cal.get('enabled') is False:
        checks.append(build_check('SA1-enabled', True,
                                  'enabled:false 可审计豁免（waived，非证据充分）',
                                  'calibration.enabled=false', waived=True))
        return finish(checks)

    # ---- SA2 校准回执 ----
    receipt_rel = cal.get('receipt', 'receipts/start-origin-calibration.json')
    receipt = load_json(root / receipt_rel)
    if not isinstance(receipt, dict):
        checks.append(build_check('SA2-receipt', False,
                                  '校准回执缺失: %s（每轮必须产出，不留跨轮携带）' % receipt_rel,
                                  str(root / receipt_rel)))
        return finish(checks)
    if receipt.get('provenance') != 'measured':
        checks.append(build_check('SA2-provenance', False,
                                  'provenance=%r 非法（唯一合法 measured；default/carried/'
                                  'inherited 均为硬编码腐化）' % receipt.get('provenance'),
                                  '%s.provenance' % receipt_rel))
    if run_id and receipt.get('roundId') != run_id:
        checks.append(build_check('SA2-round', False,
                                  'roundId=%r != runId=%r（跨轮回执携带即陈旧校准值）'
                                  % (receipt.get('roundId'), run_id),
                                  '%s.roundId' % receipt_rel))
    if not checks or all(c['ok'] for c in checks):
        checks.append(build_check('SA2', True, '校准回执有效（本轮实测）',
                                  str(root / receipt_rel)))
    if any(not c['ok'] for c in checks):
        return finish(checks)

    # ---- SA3 探测器 ----
    allowed = cal.get('allowedDetectors', DEFAULT_ALLOWED_DETECTORS)
    detector = receipt.get('detector')
    if detector in FORBIDDEN_DETECTORS:
        checks.append(build_check('SA3', False,
                                  'detector=%r 被禁用（「首个非白行」类探测与状态栏图标/纯灰条混淆，'
                                  '须用深色占比逐行法）' % detector,
                                  '%s.detector' % receipt_rel))
    elif detector not in allowed:
        checks.append(build_check('SA3', False,
                                  'detector=%r 不在 allowedDetectors=%s' % (detector, allowed),
                                  '%s.detector' % receipt_rel))
    else:
        checks.append(build_check('SA3', True, '探测器合法（%s）' % detector,
                                  '%s.detector' % receipt_rel))
    if any(not c['ok'] for c in checks):
        return finish(checks)

    # ---- SA4/SA5/SA6/SA8 逐 row ----
    rows = receipt.get('rows') or []
    row_by_fid = {r.get('fixtureId'): r for r in rows if isinstance(r, dict)}
    anchors = cal.get('anchorFixtures') or []
    threshold = cal.get('thresholdPx', 8)
    sa4_ok, sa5_ok, sa6_ok, sa8_ok = True, True, True, True
    sa5_bad, sa6_bad, sa8_bad = [], [], []
    if not anchors:
        anchors = sorted(row_by_fid.keys())
        if not anchors:
            checks.append(build_check('SA4', False, 'anchorFixtures 未配置且回执 rows 为空',
                                      'calibration.anchorFixtures'))
            return finish(checks)
    for fid in anchors:
        r = row_by_fid.get(fid)
        if not r or r.get('sourceHostTopEdge') is None or r.get('targetHostTopEdge') is None:
            sa4_ok = False
            checks.append(build_check('SA4-%s' % fid, False,
                                      '锚 fixture 缺双端实测（sourceHostTopEdge/targetHostTopEdge）',
                                      '%s.rows[%s]' % (receipt_rel, fid)))
            continue
        delta = r.get('deltaAfterCalibration')
        if delta is None:
            delta = abs(r.get('targetHostTopEdge', 0) - r.get('sourceHostTopEdge', 0))
        if delta > threshold:
            sa5_ok = False
            sa5_bad.append('%s Δ=%s>%s' % (fid, delta, threshold))
        sz = r.get('screenshotSize')
        ssz, tsz = r.get('sourceSize'), r.get('targetSize')
        if (ssz and tsz and ssz != tsz) or (sz is None and (ssz or tsz)):
            sa6_ok = False
            sa6_bad.append(fid)
        ap = r.get('appliedAlignPad')
        if ap is None:
            continue  # 未施加校准（Δ 已达标）不要求 alignPad 字段
        if r.get('alignPadProvenance') != 'measured':
            sa8_ok = False
            sa8_bad.append('%s provenance=%r' % (fid, r.get('alignPadProvenance')))
    checks.append(build_check('SA4', sa4_ok,
                              '锚覆盖 %d/%d（双端实测齐全）' % (
                                  len([f for f in anchors if f in row_by_fid]), len(anchors)),
                              '%s.rows' % receipt_rel))
    checks.append(build_check('SA5', sa5_ok,
                              '残余偏差 ≤ %spx%s' % (threshold,
                                                     ('；超阈: ' + '; '.join(sa5_bad)) if sa5_bad else ''),
                              '%s.rows[].deltaAfterCalibration' % receipt_rel))
    checks.append(build_check('SA6', sa6_ok,
                              '截图成对尺寸相等%s' % (('；不等于: ' + '; '.join(sa6_bad)) if sa6_bad else ''),
                              '%s.rows[].screenshotSize' % receipt_rel))
    checks.append(build_check('SA8', sa8_ok,
                              '注入链路 provenance=measured%s' % (('；违规: ' + '; '.join(sa8_bad)) if sa8_bad else ''),
                              '%s.rows[].alignPadProvenance' % receipt_rel))

    # ---- SA7 零硬编码扫描 ----
    scan = cal.get('hardcodeScan') or {}
    scan_root = root
    if scan.get('root'):
        cand = Path(scan['root'])
        scan_root = cand if cand.is_absolute() else (root / cand)
    patterns = scan.get('forbiddenPatterns') or []
    hits = []
    for rel in scan.get('paths') or []:
        f = scan_root / rel
        if not f.exists():
            hits.append('%s（文件缺失）' % rel)
            continue
        text = f.read_text(encoding='utf-8', errors='replace')
        for pat in patterns:
            if re.search(pat, text):
                hits.append('%s 命中 %s' % (rel, pat))
                break
    checks.append(build_check(
        'SA7', not hits,
        '宿主源零硬编码（无回退常量/写死对齐值）%s' % (('；命中: ' + '; '.join(hits[:5])) if hits else ''),
        'calibration.hardcodeScan.paths × forbiddenPatterns'))

    # ---- SA9 调整面白名单 ----
    eval_surfaces = cal.get('evalOnlySurfaces') or []
    product_globs = cal.get('productSourceGlobs') or []
    viol = []
    for adj in (receipt.get('sourceAdjustments') or []) + (receipt.get('targetAdjustments') or []):
        p = adj.get('path', '') if isinstance(adj, dict) else str(adj)
        if not p:
            continue
        if match_any(p, product_globs):
            viol.append('%s 命中产品源码' % p)
        elif eval_surfaces and not match_any(p, eval_surfaces):
            viol.append('%s 不在 eval 专用面白名单' % p)
    checks.append(build_check(
        'SA9', not viol,
        '调整面白名单（产品源码零改动）%s' % (('；违规: ' + '; '.join(viol[:5])) if viol else ''),
        'receipt.{source,target}Adjustments × calibration.{productSourceGlobs,evalOnlySurfaces}'))

    return finish(checks)


def finish(checks):
    blocked = [c for c in checks if not c['ok'] and not c.get('waived')]
    waived = [c for c in checks if c.get('waived')]
    verdict = 'BLOCKED' if blocked else 'PASS'
    doc = {'contract': CONTRACT, 'verdict': verdict,
           'summary': {'total': len(checks), 'passed': sum(1 for c in checks if c['ok'] and not c.get('waived')),
                       'failed': len(blocked), 'waived': len(waived)},
           'checks': checks,
           'semantics': 'BLOCKED：批量采集不得启动；已采样本按 start-alignment C7 判 blocked 留分母'}
    return (1 if verdict == 'BLOCKED' else 0), doc


# ---------------------------------------------------------------- self-test
def self_test():
    tmp = Path(tempfile.mkdtemp(prefix='sa-gate-'))
    (tmp / 'probe').mkdir()
    host = tmp / 'probe' / 'index.ts'
    host.write_text('alignPad: (entry.alignPad) || 12\n', encoding='utf-8')
    good_host = tmp / 'probe' / 'good.ts'
    good_host.write_text('alignPad: (entry.alignPad)\nif (alignPad == null) fail("ALIGN_MISS")\n',
                         encoding='utf-8')

    def cfg(enabled=True, mode='measured-per-round', receipt='receipts/start-origin-calibration.json',
            paths=('probe/index.ts',), patterns=('alignPad[^\\n]*\\|\\|\\s*\\d+',)):
        return {
            'run': {'id': 'test-run', 'outputRoot': str(tmp)},
            'alignment': {'startOrigin': {'calibration': {
                'enabled': enabled, 'mode': mode, 'detector': 'dark-ratio-row',
                'allowedDetectors': ['dark-ratio-row'],
                'anchorFixtures': ['fx-a'], 'thresholdPx': 8,
                'receipt': receipt,
                'hardcodeScan': {'paths': list(paths), 'forbiddenPatterns': list(patterns)},
                'productSourceGlobs': ['source-project/src/**'],
                'evalOnlySurfaces': ['work/source-debug/**', 'probe/**'],
            }}},
        }

    def rec(**kw):
        r = {
            'roundId': 'test-run', 'provenance': 'measured', 'detector': 'dark-ratio-row',
            'designPxScale': 2.88, 'adjustmentPolicy': 'source-reference',
            'rows': [{'fixtureId': 'fx-a', 'sourceHostTopEdge': 126, 'targetHostTopEdge': 129,
                      'deltaAfterCalibration': 3, 'appliedAlignPad': 1.0,
                      'alignPadProvenance': 'measured', 'screenshotSize': '1080x2400'}],
            'sourceAdjustments': [], 'targetAdjustments': [{'path': 'probe/good.ts'}],
        }
        r.update(kw)
        return r

    def write_receipt(r, name='receipts/start-origin-calibration.json'):
        p = tmp / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(r, ensure_ascii=False), encoding='utf-8')

    def go(config, name):
        cp = tmp / name
        cp.write_text(json.dumps(config, ensure_ascii=False), encoding='utf-8')
        code, doc = run(str(cp), str(tmp))
        return code, doc

    failures = []

    def expect(label, cond):
        print(('  PASS  ' if cond else '  FAIL  ') + label)
        if not cond:
            failures.append(label)

    # 1 干净态（合法宿主 + 合法回执）
    write_receipt(rec())
    code, doc = go(cfg(paths=('probe/good.ts',)), 'clean.json')
    expect('clean PASS', code == 0 and doc['verdict'] == 'PASS')

    # 2 配置块缺失
    no_cal = {'run': {'id': 'test-run', 'outputRoot': str(tmp)}}
    code, doc = go(no_cal, 'nocal.json')
    expect('SA1 missing config BLOCKED', code != 0 and 'SA1' in doc['checks'][0]['id'])

    # 3 非法 mode
    write_receipt(rec())
    code, doc = go(cfg(mode='carry-over'), 'mode.json')
    expect('SA1 illegal mode BLOCKED', code != 0)

    # 4 enabled:false 豁免
    code, doc = go(cfg(enabled=False), 'waive.json')
    expect('enabled:false waived', code == 0 and any(c.get('waived') for c in doc['checks']))

    # 5 回执缺失
    code, doc = go(cfg(receipt='receipts/missing.json'), 'noreceipt.json')
    expect('SA2 missing receipt BLOCKED', code != 0)

    # 6 跨轮携带
    write_receipt(rec(roundId='old-run'))
    code, doc = go(cfg(), 'stale.json')
    expect('SA2 stale roundId BLOCKED', code != 0)

    # 7 provenance 非法
    write_receipt(rec(provenance='carried'))
    code, doc = go(cfg(), 'prov.json')
    expect('SA2 provenance carried BLOCKED', code != 0)

    # 8 非法探测器
    write_receipt(rec(detector='first-non-white-row'))
    code, doc = go(cfg(), 'det.json')
    expect('SA3 forbidden detector BLOCKED', code != 0)

    # 9 锚缺失
    write_receipt(rec(rows=[]))
    code, doc = go(cfg(), 'noanchor.json')
    expect('SA4 missing anchor BLOCKED', code != 0)

    # 10 残余超阈
    write_receipt(rec())
    r = rec()
    r['rows'][0]['deltaAfterCalibration'] = 42
    write_receipt(r)
    code, doc = go(cfg(), 'delta.json')
    expect('SA5 delta over threshold BLOCKED', code != 0)

    # 11 尺寸不等
    r = rec()
    r['rows'][0]['sourceSize'] = '1080x2400'
    r['rows'][0]['targetSize'] = '1080x2340'
    write_receipt(r)
    code, doc = go(cfg(), 'size.json')
    expect('SA6 screenshot size mismatch BLOCKED', code != 0)

    # 12 硬编码回退常量
    write_receipt(rec())
    code, doc = go(cfg(paths=('probe/index.ts',)), 'hardcode.json')
    expect('SA7 hardcoded fallback BLOCKED', code != 0 and
           any(c['id'] == 'SA7' and not c['ok'] for c in doc['checks']))

    # 13 alignPad 来源非法
    r = rec()
    r['rows'][0]['alignPadProvenance'] = 'default'
    write_receipt(r)
    code, doc = go(cfg(paths=('probe/good.ts',)), 'ap.json')
    expect('SA8 alignPad provenance default BLOCKED', code != 0)

    # 14 调整面命中产品源码
    write_receipt(rec(targetAdjustments=[{'path': 'source-project/src/pages/home/index.tsx'}]))
    code, doc = go(cfg(paths=('probe/good.ts',)), 'prod.json')
    expect('SA9 product source adjustment BLOCKED', code != 0)

    # 15 ends 后缀 outputRoot：缺省按 <art> 解析回执（实拍轮复跑免 --run-root）
    art2 = tmp / 'round2'
    (art2 / 'ends').mkdir(parents=True)
    (art2 / 'receipts').mkdir()
    (art2 / 'receipts' / 'start-origin-calibration.json').write_text(
        json.dumps(rec(), ensure_ascii=False), encoding='utf-8')
    (art2 / 'probe').mkdir()
    (art2 / 'probe' / 'good.ts').write_text('alignPad: (entry.alignPad)\n', encoding='utf-8')
    cfg2 = cfg(paths=('probe/good.ts',))
    cfg2['run']['outputRoot'] = str(art2 / 'ends')
    cp2 = art2 / 'round2.json'
    cp2.write_text(json.dumps(cfg2, ensure_ascii=False), encoding='utf-8')
    code, doc = run(str(cp2))
    expect('ends-suffix outputRoot 缺省解析 PASS', code == 0 and doc['verdict'] == 'PASS')

    print('  self-test %s (%d failures)' % ('PASS' if not failures else 'FAIL', len(failures)))
    return 0 if not failures else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', default=None)
    ap.add_argument('--run-root', default=None, help='run 根目录（解析回执相对路径；缺省按 run.outputRoot 去 ends/metrics 后缀推导 <art>）')
    ap.add_argument('--out', default=None, help='门禁回执输出 JSON 路径')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    if not args.config:
        print('需要 --config <eval-config.json>（或 --self-test）', file=sys.stderr)
        return 2
    code, doc = run(args.config, args.run_root)
    out = args.out or 'receipts/start-alignment-gate.json'
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding='utf-8')
    print('verdict=%s (%d checks: %d pass / %d fail / %d waived) -> %s'
          % (doc['verdict'], doc['summary']['total'], doc['summary']['passed'],
             doc['summary']['failed'], doc['summary']['waived'], out))
    for c in doc['checks']:
        if not c['ok'] and not c.get('waived'):
            print('  ✘ %s: %s' % (c['id'], c['detail']))
    return code


if __name__ == '__main__':
    sys.exit(main())
