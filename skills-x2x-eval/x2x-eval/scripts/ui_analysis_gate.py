#!/usr/bin/env python3
"""x2x-eval · UI 分析汇总前置门（S0 / ui-analysis-gate）。

UI 还原度评估的分母、交互分型与粒度不能靠印象临场决定。开工前必须已有：

  · 源端 UI 分析汇总：组件清单（交互分型 + `file:line` 证据）、组合模式、页面模式；
  · 目标端 UI 分析汇总：同一套分类法，便于跨端对照；
  · 跨端映射：逐组件直迁 / 合并 / 拆分 / 内联 / 消解 / 改名 + 非等价清单。

本脚本消费分析阶段产出的**机器可读摘要** `ui-analysis-summary.json`（人读报告仍可
是 markdown/html，摘要只固定可机检字段），按 A1–A9 做 fail-closed 检查。
摘要缺失/结构不完整 → `verdict=BLOCKED`，不得启动采集与评分（分母、交互分型未定）。

用法：
  python3 ui_analysis_gate.py --config eval-config.json \
      --out receipts/ui-analysis-gate.json
  python3 ui_analysis_gate.py --summary mock-set/ui-analysis-summary.json --out ...
  python3 ui_analysis_gate.py --self-test

退出码：0=PASS / 2=BLOCKED / 1=运行错误。
"""
import argparse
import json
import os
import re
import sys
import tempfile

KINDS = {'component', 'card', 'floor', 'page', 'non-component'}
INTERACTIVITY = {'interactive', 'display', 'passthrough', 'dispatcher'}
# [interaction-effect-v1] 交互组件的效果边界分型：component（隔离宿主可验）|
# page-context（效果超出组件渲染区/触发宿主是页面环境——须页面级状态 + 完整页面录屏）
EFFECT_SCOPES = {'component', 'page-context'}
# [interaction-behavior-taxonomy-v1] 交互行为效果通道定性分类（决定取证通道；缺失记未分型披露，
# 非法 BLOCK）。定义/可评估性矩阵/无变化合法性见 references/interaction-behavior-taxonomy.md。
BEHAVIOR_CLASSES = {'ui-state', 'data-refresh', 'navigation', 'feedback-only',
                    'tracking-only', 'transient', 'consumed-noop', 'round-trip'}
METHODS = {'direct', 'merge', 'split', 'inline', 'dissolve', 'rename', 'missing'}
FILE_LINE_RE = re.compile(r'[\w./@\-]+\.(?:tsx?|jsx?|html|css|json|html|css|scss|swift|kt|java|m|h)(?::\d+(?:-\d+)?)?')


def load_json(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def check(summary, cfg=None):
    """返回 (verdict, checks)。checks 为 [{id, ok, detail}]。"""
    cfg = cfg or {}
    require_evidence = bool(cfg.get('requireEvidence', True))
    require_mapping = bool(cfg.get('requireMapping', True))
    require_pages = bool(cfg.get('requirePages', True))
    require_patterns = bool(cfg.get('requirePatterns', True))
    min_components = int(cfg.get('minComponents', 1))
    allow_out_of_scope = bool(cfg.get('allowOutOfScope', True))
    checks = []

    def add(cid, ok, detail):
        checks.append({'id': cid, 'ok': bool(ok), 'detail': detail})

    if not isinstance(summary, dict):
        add('A1', False, '摘要不是 JSON object')
        return 'BLOCKED', checks
    add('A1', True, '摘要可解析')

    ends = {}
    for end in ('source', 'target'):
        sec = summary.get(end)
        ok = isinstance(sec, dict)
        comps = (sec or {}).get('components') if ok else None
        ok = ok and isinstance(comps, list) and len(comps) >= min_components
        add('A2.' + end, ok,
            '%s 组件清单 %s 条（min=%d）' % (end, len(comps) if isinstance(comps, list) else '—', min_components))
        if ok:
            ends[end] = comps

    # A3 组件字段 / 证据
    seen = {}
    a3_bad = []
    scope_missing = []
    behavior_missing = []
    for end, comps in ends.items():
        seen[end] = set()
        for i, c in enumerate(comps):
            if not isinstance(c, dict):
                a3_bad.append('%s[%d] 不是 object' % (end, i))
                continue
            cid = (c or {}).get('id')
            if not cid or cid in seen[end]:
                a3_bad.append('%s[%d] 缺 id 或重复' % (end, i))
                continue
            seen[end].add(cid)
            if c.get('kind') not in KINDS:
                a3_bad.append('%s/%s kind 非法：%r' % (end, cid, c.get('kind')))
            if c.get('interactivity') not in INTERACTIVITY:
                a3_bad.append('%s/%s interactivity 非法：%r' % (end, cid, c.get('interactivity')))
            # [interaction-effect-v1] effectScope 分型：交互组件的效果边界（component=隔离宿主
            # 可验；page-context=效果超出组件渲染区/触发宿主是页面环境——导航跳转、页面手势
            # （下拉/上拉）、置顶回顶、跨楼层联动、全屏弹层、键盘、吸顶、加载更多——须在
            # 页面级状态声明并走完整页面录屏）。非法值 BLOCK；缺失不阻断（既有摘要兼容），
            # 记入 A3 detail 供分型补齐（组件级声明但源端 Δ=0 且 after diff 超出组件框 →
            # 疑似页面上下文交互，retake-plan 给转页面级动作）。
            if c.get('interactivity') == 'interactive':
                es = c.get('effectScope')
                if es is None:
                    scope_missing.append('%s/%s' % (end, cid))
                elif es not in EFFECT_SCOPES:
                    a3_bad.append('%s/%s effectScope 非法：%r（合法值 %s）'
                                  % (end, cid, es, '|'.join(sorted(EFFECT_SCOPES))))
                elif es == 'page-context':
                    ev2 = c.get('effectEvidence') or c.get('evidence')
                    ev2 = ev2 if isinstance(ev2, list) else ([ev2] if ev2 else [])
                    if require_evidence and not any(FILE_LINE_RE.search(str(x)) for x in ev2):
                        a3_bad.append('%s/%s effectScope=page-context 缺 effectEvidence(file:line)'
                                      % (end, cid))
                # [interaction-behavior-taxonomy-v1] behaviorClass 效果通道定性：缺失记未分型
                # 披露（既有摘要兼容，不阻断）；非法值 BLOCK。多行为组件另见 behaviors[] 子清单。
                bc = c.get('behaviorClass')
                if bc is None:
                    behavior_missing.append('%s/%s' % (end, cid))
                elif bc not in BEHAVIOR_CLASSES:
                    a3_bad.append('%s/%s behaviorClass 非法：%r（合法值 %s）'
                                  % (end, cid, bc, '|'.join(sorted(BEHAVIOR_CLASSES))))
            ev = c.get('evidence')
            ev = ev if isinstance(ev, list) else ([ev] if ev else [])
            if require_evidence and not ev:
                a3_bad.append('%s/%s 缺 evidence(file:line)' % (end, cid))
            elif require_evidence and not any(FILE_LINE_RE.search(str(x)) for x in ev):
                a3_bad.append('%s/%s evidence 未含 file:line' % (end, cid))
    add('A3', not a3_bad, '组件字段/证据问题 %d 项%s'
        % (len(a3_bad), ('：' + '；'.join(a3_bad[:5])) if a3_bad else ''))
    # A3b effectScope 分型账（缺失不阻断——既有摘要兼容；页面上下文交互的分型决定采集
    # 路由：page-context 须声明在页面级状态并走完整页面录屏）
    add('A3b', True,
        'interactive 组件 effectScope 分型：page-context %d / component %d / 未分型 %d%s'
        % (sum(1 for end, comps in ends.items() for c in comps
               if isinstance(c, dict) and c.get('interactivity') == 'interactive'
               and c.get('effectScope') == 'page-context'),
           sum(1 for end, comps in ends.items() for c in comps
               if isinstance(c, dict) and c.get('interactivity') == 'interactive'
               and c.get('effectScope') == 'component'),
           len(scope_missing),
           ('（未分型按 component 兜底：%s）' % '、'.join(scope_missing[:6])) if scope_missing else ''))

    # A3c behaviorClass 效果通道分型账（缺失不阻断——既有摘要兼容；行为性质决定取证通道：
    # ui-state→像素+DOM、data-refresh 幂等/transient/round-trip→录屏+回执、tracking-only→埋点日志）
    _bc_counts = {}
    for end, comps in ends.items():
        for c in comps:
            if isinstance(c, dict) and c.get('interactivity') == 'interactive' and c.get('behaviorClass'):
                _bc_counts[c['behaviorClass']] = _bc_counts.get(c['behaviorClass'], 0) + 1
    add('A3c', True,
        'interactive 组件 behaviorClass 分型：%s；未分型 %d%s'
        % ('、'.join('%s=%d' % (k, v) for k, v in sorted(_bc_counts.items())) or '无',
           len(behavior_missing),
           ('（未分型记披露：%s）' % '、'.join(behavior_missing[:6])) if behavior_missing else ''))

    # A4 跨端映射
    mapping = summary.get('mapping')
    if require_mapping:
        mapping = mapping if isinstance(mapping, list) else []
        a4_bad = []
        if not mapping:
            a4_bad.append('mapping 为空')
        src_ids = seen.get('source', set())
        tgt_ids = seen.get('target', set())
        mapped = {}
        for i, m in enumerate(mapping):
            if not isinstance(m, dict):
                a4_bad.append('mapping[%d] 非 object' % i)
                continue
            s = m.get('source')
            if not s or s not in src_ids:
                a4_bad.append('mapping[%d] source 未在源端清单：%r' % (i, s))
            elif s in mapped:
                a4_bad.append('mapping 重复 source：%s' % s)
            else:
                mapped[s] = m
            if m.get('method') not in METHODS:
                a4_bad.append('mapping[%s] method 非法：%r' % (s, m.get('method')))
            t = m.get('target')
            if t is not None and t not in tgt_ids:
                a4_bad.append('mapping[%s] target 未在目标端清单：%r' % (s, t))
            if t is None and m.get('method') not in ('dissolve', 'missing'):
                a4_bad.append('mapping[%s] target=null 但 method=%r 需要 target' % (s, m.get('method')))
            if not str(m.get('reason') or '').strip():
                a4_bad.append('mapping[%s] 缺 reason' % s)
        add('A4', not a4_bad, '映射问题 %d 项%s'
            % (len(a4_bad), ('：' + '；'.join(a4_bad[:5])) if a4_bad else ''))
    else:
        mapped = {}

    # A5 页面模式
    a5_bad = []
    for end in ('source', 'target'):
        sec = summary.get(end) or {}
        pages = sec.get('pages')
        pages = pages if isinstance(pages, list) else []
        if require_pages and not pages:
            a5_bad.append('%s pages 为空' % end)
        for i, p in enumerate(pages):
            if not isinstance(p, dict) or not p.get('id'):
                a5_bad.append('%s/pages[%d] 缺 id' % (end, i))
                continue
            if not p.get('skeleton'):
                a5_bad.append('%s/%s 缺 skeleton' % (end, p['id']))
            if not p.get('eventChain'):
                a5_bad.append('%s/%s 缺 eventChain' % (end, p['id']))
    add('A5', not a5_bad, '页面模式问题 %d 项%s'
        % (len(a5_bad), ('：' + '；'.join(a5_bad[:5])) if a5_bad else ''))

    # A6 组合模式
    a6_bad = []
    for end in ('source', 'target'):
        pats = (summary.get(end) or {}).get('patterns')
        pats = pats if isinstance(pats, list) else []
        if require_patterns and not pats:
            a6_bad.append('%s patterns 为空' % end)
        for i, p in enumerate(pats):
            if not isinstance(p, dict) or not (p.get('id') or p.get('name')):
                a6_bad.append('%s/patterns[%d] 缺 id/name' % (end, i))
    add('A6', not a6_bad, '组合模式问题 %d 项%s'
        % (len(a6_bad), ('：' + '；'.join(a6_bad[:5])) if a6_bad else ''))

    # A7 范围账：inScope + outOfScope == 源端组件全集；不得重叠
    scope = summary.get('scope') or {}
    in_scope = scope.get('inScope')
    out_scope = scope.get('outOfScope')
    a7_bad = []
    if not isinstance(in_scope, list) or not in_scope:
        a7_bad.append('scope.inScope 为空')
        in_scope = []
    if out_scope is None:
        out_scope = []
    if not isinstance(out_scope, list):
        a7_bad.append('scope.outOfScope 非数组')
        out_scope = []
    if out_scope and not allow_out_of_scope:
        a7_bad.append('配置不允许 out-of-scope，但摘要存在 %d 条' % len(out_scope))
    src_ids = seen.get('source', set())
    unknown = [x for x in in_scope if x not in src_ids]
    if unknown:
        a7_bad.append('inScope 含未知源组件：%s' % '、'.join(map(str, unknown[:5])))
    overlap = set(in_scope) & {o.get('id') for o in out_scope if isinstance(o, dict)}
    if overlap:
        a7_bad.append('inScope 与 outOfScope 重叠：%s' % '、'.join(sorted(overlap)[:5]))
    for o in out_scope:
        if not isinstance(o, dict) or not o.get('id'):
            a7_bad.append('outOfScope 项缺 id')
        elif not str(o.get('reason') or '').strip():
            a7_bad.append('outOfScope/%s 缺 reason' % o['id'])
        elif o['id'] not in src_ids:
            a7_bad.append('outOfScope 含未知源组件：%s' % o['id'])
    cover = set(in_scope) | {o.get('id') for o in out_scope if isinstance(o, dict)}
    missing = src_ids - cover
    extra = cover - src_ids
    if missing:
        a7_bad.append('源组件未登记范围：%s' % '、'.join(sorted(missing)[:8]))
    if extra:
        a7_bad.append('范围含未知组件：%s' % '、'.join(sorted(extra)[:8]))
    add('A7', not a7_bad, '范围账问题 %d 项%s'
        % (len(a7_bad), ('：' + '；'.join(a7_bad[:5])) if a7_bad else ''))

    # A8 映射覆盖：每个 in-scope 源组件都有映射
    a8_bad = [x for x in in_scope if x not in mapped] if require_mapping else []
    add('A8', not a8_bad, 'in-scope 源组件未映射 %d 项%s'
        % (len(a8_bad), ('：' + '、'.join(map(str, a8_bad[:8]))) if a8_bad else ''))

    # A9 引用的报告/摘要文件存在（可选）
    a9_bad = []
    if cfg.get('checkFiles'):
        base = cfg.get('baseDir') or '.'
        for end in ('source', 'target'):
            ref = (summary.get(end) or {}).get('report')
            if ref and not os.path.exists(os.path.join(base, ref)):
                a9_bad.append('%s report 不存在：%s' % (end, ref))
    add('A9', not a9_bad, '引用文件缺失 %d 项%s'
        % (len(a9_bad), ('：' + '；'.join(a9_bad[:5])) if a9_bad else ''))

    verdict = 'PASS' if all(c['ok'] for c in checks) else 'BLOCKED'
    return verdict, checks


def _write(out, verdict, checks, summary_path):
    doc = {
        'contract': 'ui-analysis-precondition.md',
        'verdict': verdict,
        'summaryPath': summary_path,
        'checks': checks,
        'summary': {
            'total': len(checks),
            'pass': sum(1 for c in checks if c['ok']),
            'failed': [c['id'] for c in checks if not c['ok']],
        },
        'semantics': 'BLOCKED = 分母/交互分型/映射未定，不得启动采集与评分；'
                     'PASS ≠ UI 已还原，只证明分析汇总契约齐备。',
    }
    os.makedirs(os.path.dirname(os.path.abspath(out)) or '.', exist_ok=True)
    with open(out, 'w', encoding='utf-8') as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)
    return doc


def _selftest():
    base = {
        'source': {
            'report': 'src-report.html',
            'components': [
                {'id': 'CardA', 'kind': 'card', 'interactivity': 'interactive',
                 'evidence': ['src/cards/CardA/index.tsx:12']},
                {'id': 'Masker', 'kind': 'component', 'interactivity': 'display',
                 'evidence': ['src/components/Masker/index.tsx:3']},
            ],
            'patterns': [{'id': 'P1', 'name': 'data-driven card dispatch'}],
            'pages': [{'id': 'page-home', 'skeleton': ['header', 'list'], 'eventChain': ['tap->open']}],
        },
        'target': {
            'report': 'tgt-report.html',
            'components': [
                {'id': 'CardA', 'kind': 'card', 'interactivity': 'interactive',
                 'evidence': ['src/cards/CardA/index.html:5']},
                {'id': 'Masker', 'kind': 'component', 'interactivity': 'display',
                 'evidence': ['src/components/Masker/index.ts:2']},
            ],
            'patterns': [{'id': 'P1', 'name': 'card router'}],
            'pages': [{'id': 'page-home', 'skeleton': ['header', 'waterfall'], 'eventChain': ['tap->navigateTo']}],
        },
        'mapping': [
            {'source': 'CardA', 'target': 'CardA', 'method': 'direct', 'reason': '同名同职责'},
            {'source': 'Masker', 'target': 'Masker', 'method': 'direct', 'reason': '纯装饰件'},
        ],
        'scope': {'inScope': ['CardA', 'Masker'], 'outOfScope': []},
    }
    cfg = {'requireEvidence': True, 'requireMapping': True, 'requirePages': True,
           'requirePatterns': True, 'minComponents': 1, 'allowOutOfScope': True}
    failures = []

    v, cs = check(base, cfg)
    if v != 'PASS':
        failures.append(('干净态应 PASS', [c for c in cs if not c['ok']]))
    import copy
    scoped = copy.deepcopy(base)
    scoped['source']['components'][0]['effectScope'] = 'page-context'
    scoped['source']['components'][0]['effectEvidence'] = ['src/pages/home/index.tsx:88']
    scoped['target']['components'][0]['effectScope'] = 'page-context'
    scoped['target']['components'][0]['effectEvidence'] = ['src/pages/home/index.html:40']
    v2, cs2 = check(scoped, cfg)
    a3b = [c for c in cs2 if c['id'] == 'A3b']
    if v2 != 'PASS' or not a3b or 'page-context 2' not in a3b[0]['detail']:
        failures.append(('effectScope 分型应 PASS 且计入 page-context', [c for c in cs2 if not c['ok']] or a3b))
    a3b_base = [c for c in cs if c['id'] == 'A3b']
    if not a3b_base or '未分型 2' not in a3b_base[0]['detail']:
        failures.append(('无 effectScope 摘要应记未分型兜底', a3b_base))

    def broken(mut):
        import copy
        d = copy.deepcopy(base)
        mut(d)
        return check(d, cfg)[0]

    cases = {
        '缺映射': lambda d: d.update(mapping=[]),
        '证据缺 file:line': lambda d: d['source']['components'][0].update(evidence=['see code']),
        '无交互分型': lambda d: d['source']['components'][0].pop('interactivity'),
        'behaviorClass 非法': lambda d: d['source']['components'][0].update(behaviorClass='bogus'),
        '范围漏登记': lambda d: d['scope'].update(inScope=['CardA']),
        'out-of-scope 无原因': lambda d: (d['scope'].update(outOfScope=[{'id': 'Masker'}]),
                                           d['scope'].update(inScope=['CardA'])),
        '页面缺 eventChain': lambda d: d['source']['pages'][0].pop('eventChain'),
        '映射 target 悬空': lambda d: d['mapping'][0].update(target='Ghost'),
        '组合模式为空': lambda d: d['source'].update(patterns=[]),
        '缺目标端清单': lambda d: d['target'].update(components=[]),
        'effectScope 非法值': lambda d: d['source']['components'][0].update(effectScope='global'),
        'page-context 缺 effectEvidence': lambda d: d['source']['components'][0].update(
            effectScope='page-context', effectEvidence=['see page']),
    }
    for name, mut in cases.items():
        try:
            verdict = broken(mut)
        except Exception as e:  # 构造失败也要显式失败
            failures.append((name, str(e)))
            continue
        if verdict != 'BLOCKED':
            failures.append((name, '未被拦下'))

    if failures:
        print('SELF-TEST FAILED')
        for name, detail in failures:
            print(' -', name, detail)
        return 1
    print('SELF-TEST PASS（干净态 PASS + effectScope 分型/兜底 + %d 类破坏全部 BLOCKED）' % len(cases))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config')
    ap.add_argument('--summary')
    ap.add_argument('--out', default='receipts/ui-analysis-gate.json')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()

    if args.self_test:
        return _selftest()

    cfg = {}
    if args.config:
        full = load_json(args.config)
        cfg = ((full.get('alignment') or {}).get('uiAnalysisGate') or {})
        if not args.summary:
            args.summary = cfg.get('summaryPath')
        if not cfg.get('enabled', True):
            print(json.dumps({'verdict': 'WAIVED', 'reason': 'uiAnalysisGate.enabled=false'},
                             ensure_ascii=False))
            return 0
    if not args.summary:
        _write(args.out, 'BLOCKED', [{'id': 'A0', 'ok': False,
                                      'detail': '未提供 --summary 且配置无 summaryPath'}], None)
        print('BLOCKED: 未提供 ui-analysis-summary.json', file=sys.stderr)
        return 2
    cfg = dict(cfg)
    cfg.setdefault('baseDir', os.path.dirname(os.path.abspath(args.config)) if args.config else '.')
    try:
        summary = load_json(args.summary)
    except Exception as e:
        _write(args.out, 'BLOCKED', [{'id': 'A1', 'ok': False, 'detail': '读取失败：%s' % e}],
               args.summary)
        print('BLOCKED: %s' % e, file=sys.stderr)
        return 2

    verdict, checks = check(summary, cfg)
    _write(args.out, verdict, checks, args.summary)
    print(json.dumps({'verdict': verdict,
                      'checks': len(checks),
                      'failed': [c['id'] for c in checks if not c['ok']]},
                     ensure_ascii=False))
    return 0 if verdict == 'PASS' else 2


if __name__ == '__main__':
    sys.exit(main())
