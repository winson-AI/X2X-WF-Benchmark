#!/usr/bin/env python3
"""[x2x-eval] G12 / G13 评估声明·证据门槛机检（配置驱动、fail-closed）。

与 scripts/target_source_gate.py（G1–G11+G7b 目标源码机检）分工：本脚本约束「报告可以宣称什么」，
不检查目标源码。门槛定义见
references/render-fidelity-and-interaction-sample-gates.md。

  G12 渲染保真度声明门：「有画面 / 非空白 / 数据面板可见」≠「正确 render」；
      报告必须显式披露「双端均正确 render 仅 X/总数」，且不得出现「可见预览达成」高估措辞。
  G13 交互验证样本资格门：台账「有交互」代码级标签 ≠ 交互验证样本；
      交互应是下拉/刷新/缩放状态变化；静态 mock 卡片带点击不能当验证样本；
      报告必须显式披露「交互验证样本 = 0」并标注「台账代码级标签」；当回执存在真实事件证据
      （样本数 > 0）时，默认的「= 0」短语不适用，须改为披露与回执一致的「交互验证样本 = X/总数」。

设计：
  - 配置块缺失 → verdict=BLOCKED（fail-closed，不允许「没配就算过」）。
  - enabled:false → 可审计豁免（waived，单列，不冒充 PASS 的证据充分）。
  - 所有「不得」检查用【精确高估短语】，避免否定语境（如「非『正确 render 达成』」）误报；
    正向「必须披露」短语同时校验，缺失即 BLOCKED。
  - --self-test：构造临时 config/report/receipt，干净态 PASS + 6 类破坏逐一被拦下；
    不触碰任何真实产物。

用法：
  eval_claim_gate.py --config <eval-config.json> [--report <report.html>]
                     [--receipt <render-fidelity.json>] [--out <gate.json>]
  eval_claim_gate.py --self-test

配置结构（eval-config.json，位于 alignment.targetSourceGate.target 下，与 engineFixGate 同级）：
  "renderFidelityGate":   {"enabled": true, "note": "...", "requireDisclosure": [...], "forbiddenClaims": [...]}
  "interactionSampleGate":{"enabled": true, "note": "...", "mustIncludeEvents": [...],
                           "requireDisclosure": [...], "forbiddenClaims": [...]}
"""
import argparse
import json
import sys
import tempfile
from pathlib import Path

CONTRACT = 'eval-claim-gate-v1'


def load_json(p, default=None):
    try:
        return json.loads(Path(p).read_text(encoding='utf-8'))
    except Exception:
        return default


def build_check(cid, ok, detail, evidence, waived=False):
    return {'id': cid, 'ok': bool(ok), 'detail': detail, 'evidence': evidence,
            'waived': bool(waived)}


def gate_one(cfg, target, receipt, report_text, cid, kind):
    """返回该门槛的 checks 列表（含配置门 + 内容门）。"""
    checks = []
    block = target.get(kind)
    # fail-closed：配置块缺失即 BLOCKED
    if not isinstance(block, dict):
        checks.append(build_check(cid + '-config', False,
                                  '配置块 %s 缺失（fail-closed）' % kind,
                                  'alignment.targetSourceGate.target.%s' % kind))
        return checks
    checks.append(build_check(cid + '-config', True,
                              '配置块存在', 'alignment.targetSourceGate.target.%s' % kind))
    enabled = block.get('enabled', None)
    if enabled is False:
        checks.append(build_check(cid + '-enabled', True,
                                  'enabled:false 可审计豁免（waived，非证据充分）',
                                  '%s.enabled=false' % kind, waived=True))
        return checks  # 豁免后不再跑内容门，但仍单列留痕
    checks.append(build_check(cid + '-enabled', True, 'enabled:true，执行内容机检',
                              '%s.enabled=true' % kind))

    # G13 额外：契约 mustInclude 必须含 refresh/pull-down/scroll（状态变化硬条件）
    if kind == 'interactionSampleGate':
        need = set(block.get('mustIncludeEvents', ['refresh', 'pull-down', 'scroll']))
        sc = (cfg.get('stateChange') or {}).get('mustInclude', [])
        miss = [e for e in need if e not in sc]
        checks.append(build_check(cid + '-contract', not miss,
                                  ('stateChange.mustInclude 缺失 %s' % miss) if miss
                                  else 'stateChange.mustInclude 含 refresh/pull-down/scroll（下拉/刷新/滚动硬条件）',
                                  'eval-config.json#stateChange.mustInclude=%s' % sc))

    # 回执存在 + 一致性
    extra_token = None
    if kind == 'renderFidelityGate':
        dcr = (receipt or {}).get('dualEndCorrectRender', {})
        c, t = dcr.get('count'), dcr.get('total')
        ok = isinstance(receipt, dict) and isinstance(c, int) and isinstance(t, int) and 0 <= c <= t
        checks.append(build_check(cid + '-receipt', ok,
                                  ('render-fidelity.json 缺失或 dualEndCorrectRender 非法' if not ok
                                   else '双端均正确 render = %d/%d（由真实 capture-manifest 确定性派生）' % (c, t)),
                                  'receipts/render-fidelity.json#dualEndCorrectRender'))
        extra_token = '%d/%d' % (c, t) if ok else None
    else:
        ivs = (receipt or {}).get('interactionValidationSamples', {})
        ci = (receipt or {}).get('contractInteraction', {})
        cnt = ivs.get('count')
        # 一致性：无 eventTriggered / 无 producedMp4 时，样本数必须为 0（fail-closed）
        no_evidence = (ci.get('eventTriggered', 0) == 0 and ci.get('producedMp4', 0) == 0)
        ok = isinstance(receipt, dict) and isinstance(cnt, int) and (not no_evidence or cnt == 0)
        # 交互样本数与 G12 同款「X/总数」回执一致：有真实事件证据的轮次样本数可以 >0，
        # 此时默认短语「交互验证样本 = 0」不适用，报告必须披露与回执一致的计数
        if ok and isinstance(ivs.get('total'), int) and 0 <= cnt <= ivs['total']:
            extra_token = '%d/%d' % (cnt, ivs['total'])
        checks.append(build_check(cid + '-receipt', ok,
                                  ('interactionValidationSamples 缺失，或无事件/录屏证据却声明样本数>0' if not ok
                                   else '交互验证样本 = 0（无 eventTriggered、无 producedMp4，与回执一致）'),
                                  'receipts/render-fidelity.json#interactionValidationSamples'))

    # 报告：正向「必须披露」短语（逐条检查，不替换）
    for i, phrase in enumerate(block.get('requireDisclosure', [])):
        present = bool(report_text) and (phrase in report_text)
        checks.append(build_check('%s-disclose-%d' % (cid, i), present,
                                  ('报告缺少披露「%s」' % phrase) if not present
                                  else '报告已披露「%s」' % phrase,
                                  'report.html'))
    # 渲染保真度门 / 交互样本门额外：必须披露具体 X/总数（与回执一致）
    if extra_token:
        present = bool(report_text) and (extra_token in report_text)
        checks.append(build_check(cid + '-disclose-count', present,
                                  ('报告缺少「%s」计数披露' % extra_token) if not present
                                  else '报告已披露「%s」（与回执一致）' % extra_token,
                                  'report.html'))
    # 报告：反向「不得出现」的高估短语。只使用【不会出现在否定语境】的精确徽章串
    # （例如报告里有「不冒充…或「交互样本已验证」」这类否定引用，故禁用此类短语避免误报）。
    for i, phrase in enumerate(block.get('forbiddenClaims', [])):
        hit = bool(report_text) and (phrase in report_text)
        checks.append(build_check('%s-forbid-%d' % (cid, i), not hit,
                                  ('报告出现高估措辞「%s」' % phrase) if hit
                                  else '报告未出现高估措辞「%s」' % phrase,
                                  'report.html'))
    return checks


def run(config_path, report_path, receipt_path):
    cfg = load_json(config_path, None)
    if not isinstance(cfg, dict):
        return {'contract': CONTRACT, 'verdict': 'BLOCKED', 'failedChecks': ['config-unreadable'],
                'checks': [build_check('config', False, 'eval-config.json 不可读', str(config_path))],
                'reason': '配置不可读，fail-closed'}
    target = ((cfg.get('alignment') or {}).get('targetSourceGate') or {}).get('target') or {}
    receipt = load_json(receipt_path, None) if receipt_path else None
    report_text = ''
    if report_path and Path(report_path).exists():
        try:
            report_text = Path(report_path).read_text(encoding='utf-8')
        except Exception:
            report_text = ''

    checks = []
    checks += gate_one(cfg, target, receipt, report_text, 'G12-render-fidelity', 'renderFidelityGate')
    checks += gate_one(cfg, target, receipt, report_text, 'G13-interaction-sample', 'interactionSampleGate')

    failed = [c['id'] for c in checks if not c['ok']]
    waived = [c['id'] for c in checks if c['waived']]
    verdict = 'PASS' if not failed else 'BLOCKED'
    reason = ('干净态：G12/G13 声明门全满足（报告已降级、回执一致、契约含状态变化硬条件）'
              if not failed else '存在 %d 项不满足：%s' % (len(failed), ', '.join(failed)))
    disclosure = ('本门只约束「报告可以宣称什么」，不证明双端已正确 render、'
                  '不证明交互样本已验证、不替代正式验收分。PASS 不得冒充验收通过。')
    return {'contract': CONTRACT, 'verdict': verdict, 'failedChecks': failed,
            'waivedChecks': waived, 'checks': checks,
            'reason': reason, 'disclosure': disclosure}


def self_test():
    """构造临时干净态 + 6 类破坏，验证 fail-closed 与精确短语不误报。"""
    clean_cfg = {
        'stateChange': {'mustInclude': ['refresh', 'pull-down', 'scroll'],
                        'eventTriggered': 0, 'producedMp4': 0},
        'alignment': {'targetSourceGate': {'target': {
            'renderFidelityGate': {
                'enabled': True,
                'requireDisclosure': ['双端均正确 render 仅', '均有画面'],
                'forbiddenClaims': ['可见预览达成（诊断级）', '双端均正确 render 达成']},
            'interactionSampleGate': {
                'enabled': True,
                'mustIncludeEvents': ['refresh', 'pull-down', 'scroll'],
                'requireDisclosure': ['交互验证样本 = 0', '台账代码级标签', 'refresh / pull-down / scroll'],
                'forbiddenClaims': ['交互实采完成', '交互已验证通过']}}}}}
    clean_receipt = {
        'dualEndCorrectRender': {'count': 4, 'total': 80},
        'contractInteraction': {'eventTriggered': 0, 'producedMp4': 0},
        'interactionValidationSamples': {'count': 0, 'total': 80}}
    # 干净态报告：降级措辞齐备、无高估徽章。禁用短语均为「不会出现在否定语境」的精确串，
    # 因此这里不放「非『…』」之类否定引用（真实报告含此类引用，见 forbiddenClaims 设计说明）。
    clean_report = ('诚实结论：双端逐 fixture 均有画面（诊断级），但双端均正确 render 仅 4/80；'
                    '台账代码级标签，交互验证样本 = 0/80；契约 refresh / pull-down / scroll 为硬条件。')

    tmp = Path(tempfile.mkdtemp(prefix='eval-claim-gate-selftest-'))
    cfg_p, rep_p, rec_p = tmp / 'c.json', tmp / 'r.html', tmp / 'rf.json'

    def write(cfg, report, receipt):
        cfg_p.write_text(json.dumps(cfg, ensure_ascii=False), encoding='utf-8')
        rep_p.write_text(report, encoding='utf-8')
        rec_p.write_text(json.dumps(receipt, ensure_ascii=False), encoding='utf-8')
        return run(str(cfg_p), str(rep_p), str(rec_p))

    import copy
    results = []
    r = write(clean_cfg, clean_report, clean_receipt)
    results.append(('干净态 → PASS', r['verdict'] == 'PASS', r['verdict']))

    # 破坏 1：删 renderFidelityGate 配置块（fail-closed）
    c1 = copy.deepcopy(clean_cfg); c1['alignment']['targetSourceGate']['target'].pop('renderFidelityGate')
    r1 = write(c1, clean_report, clean_receipt)
    results.append(('缺 renderFidelityGate 块 → BLOCKED', r1['verdict'] == 'BLOCKED', r1['verdict']))

    # 破坏 2：删 interactionSampleGate 配置块
    c2 = copy.deepcopy(clean_cfg); c2['alignment']['targetSourceGate']['target'].pop('interactionSampleGate')
    r2 = write(c2, clean_report, clean_receipt)
    results.append(('缺 interactionSampleGate 块 → BLOCKED', r2['verdict'] == 'BLOCKED', r2['verdict']))

    # 破坏 3：报告注入旧高估徽章「可见预览达成（诊断级）」
    r3 = write(clean_cfg, clean_report + ' 逐 fixture 双端可见预览达成（诊断级）', clean_receipt)
    results.append(('注入「可见预览达成（诊断级）」→ BLOCKED', r3['verdict'] == 'BLOCKED', r3['verdict']))

    # 破坏 3b：交互样本计数与回执不一致（回执 14/14，报告写 14/20）
    r3b = write(clean_cfg, clean_report.replace('交互验证样本 = 0/80', '交互验证样本 = 0/79'),
                {'dualEndCorrectRender': {'count': 4, 'total': 80},
                 'contractInteraction': {'eventTriggered': 336, 'producedMp4': 0},
                 'interactionValidationSamples': {'count': 14, 'total': 14}})
    results.append(('交互样本计数与回执不一致 → BLOCKED', r3b['verdict'] == 'BLOCKED', r3b['verdict']))
    # 破坏 4：报告删掉「双端均正确 render 仅 4/80」披露
    r4 = write(clean_cfg, clean_report.replace('双端均正确 render 仅 4/80', '预览良好'), clean_receipt)
    results.append(('删正确 render 披露 → BLOCKED', r4['verdict'] == 'BLOCKED', r4['verdict']))

    # 破坏 5：契约 mustInclude 去掉 refresh（状态变化硬条件缺失）
    c5 = copy.deepcopy(clean_cfg); c5['stateChange']['mustInclude'] = ['tap']
    r5 = write(c5, clean_report, clean_receipt)
    results.append(('mustInclude 去 refresh → BLOCKED', r5['verdict'] == 'BLOCKED', r5['verdict']))

    # 破坏 6：回执 interactionValidationSamples.count 造假为 68（但无事件证据）
    rec6 = copy.deepcopy(clean_receipt); rec6['interactionValidationSamples']['count'] = 68
    r6 = write(clean_cfg, clean_report, rec6)
    results.append(('回执伪造样本数 68 → BLOCKED', r6['verdict'] == 'BLOCKED', r6['verdict']))

    # 破坏 7：报告注入高估徽章「交互实采完成」
    r7 = write(clean_cfg, clean_report + ' 交互实采完成', clean_receipt)
    results.append(('注入「交互实采完成」→ BLOCKED', r7['verdict'] == 'BLOCKED', r7['verdict']))

    # 豁免验证：enabled:false 应为 PASS 且单列 waived
    cw = copy.deepcopy(clean_cfg)
    cw['alignment']['targetSourceGate']['target']['renderFidelityGate']['enabled'] = False
    rw = write(cw, clean_report, clean_receipt)
    results.append(('enabled:false 可审计豁免 → PASS + waived',
                    rw['verdict'] == 'PASS' and any(x['waived'] for x in rw['checks']), rw['verdict']))

    ok = all(v for _, v, _ in results)
    print(json.dumps({'selfTest': 'PASS' if ok else 'FAIL', 'cases': len(results),
                      'results': [{'case': n, 'ok': v, 'verdict': vd} for n, v, vd in results]},
                     ensure_ascii=False, indent=1))
    return 0 if ok else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', default=None)
    ap.add_argument('--report', default=None)
    ap.add_argument('--receipt', default=None)
    ap.add_argument('--out', default=None)
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    if not args.config:
        print('需要 --config <eval-config.json>（或 --self-test）', file=sys.stderr)
        return 2
    cfg_dir = Path(args.config).resolve().parent
    report = args.report or str(cfg_dir / 'report.html')
    receipt = args.receipt or str(cfg_dir / 'receipts' / 'render-fidelity.json')
    out = run(args.config, report, receipt)
    if args.out:
        Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps({'verdict': out['verdict'], 'checks': len(out['checks']),
                      'failedChecks': out['failedChecks'], 'waivedChecks': out['waivedChecks']},
                     ensure_ascii=False, indent=1))
    return 0 if out['verdict'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
