#!/usr/bin/env python3
"""[x2x-eval] 功能/业务类指标脚本（metrics_functional）。

聚合本类既有指标 + 候选指标：
  既有（只读消费三阶段严格轨道产物）：功能覆盖率 / 行为等价率 / 埋点准确率
  （三率严格/宽松/排除口径，functional/migration-eval.json）。
  候选（本脚本计算，同级原子指标）：
    - apiContract      跨端 API 契约漂移（归一规则=形态/值差异 + 冻结请求规模）
    - apiContractDrift 源端冻结请求 functionId 盘点（目标端无独立响应采集时 drift N/A）
    - navGraph         导航目标集合等价（scheme des + navigate 字面路由 Jaccard，启发式）
    - navGraphPrecise  精确导航图（code graph 已索引源文件 + 路由表：悬空路由、入口可达性）
    - trackingOrder    埋点时序一致（双端锚点序 concordance，Kendall-tau 式）
    - requestSequence / trackingRuntime（逐页面态）双端回放命中集合与顺序、运行时埋点序列
    - testCoverage     UI 测试迁移覆盖率（双端插桩后的语句覆盖率；工程级，缺任一端 N/A）
  逐页面态指标落 candidates.perState（requestSequence / trackingRuntime）。

输出：metrics/functional.json（schema category-metrics-v2：
  {category, migrationEval, coverage, existing: {...},
   candidates: {perState, summary, method, naReasons, apiContract, apiContractDrift, navGraph,
                navGraphPrecise, trackingOrder, testCoverage}}）。
  summary.statesWith 给出各均值有数值的页面态数；naReasons 披露逐页面态 N/A 的原因构成。

用法：python3 metrics_functional.py --config <cfg>
      [--normalizations <json>] [--trk <jsonl>] [--self-test]
"""
import argparse
import json
import os
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
import ext_metrics_lib as X        # noqa: E402
import live_capture_lib as CL      # noqa: E402

CATEGORY = 'functional'

# 汇总键（逐页面态）：(汇总键, 行内键[, 子键])。均值只计该键有数值的页面态，N/A 不计入、也不按 0 计。
SUMMARY_KEYS = X.FUNCTIONAL_KEYS


def run(cfg_path, args):
    cfg = CL.load_json(cfg_path) or {}
    pt = CL.RoundPaths(cfg, cfg_path)

    norm_path = args.normalizations or os.path.join(pt.art, 'work', 'normalizations.json')
    trk_path = args.trk or os.path.join(pt.art, 'functional', 'align', 'strict',
                                        'p3', 'trk.jsonl')
    src_proj = ((cfg.get('ends') or {}).get('source') or {}).get('project')
    tgt_proj = ((cfg.get('ends') or {}).get('target') or {}).get('project')

    candidates = {}
    # 逐页面态：冻结请求回放命中 / 运行时埋点序列；工程级：精确导航图、API 契约漂移
    replay = X.guard_value(X.functional_metrics, pt, cfg, trk_path=trk_path)
    candidates.update(replay)
    # 按键均值：平铺进 summary；statesWith 给出各键有数值的页面态数（N/A 不计入均值）
    rows = candidates.get('perState') or []
    candidates['comparability'] = X.apply_comparability(
        rows, os.path.join(pt.receipts, 'comparability-gate.json'))
    keyed = X.summarize_keys(rows, SUMMARY_KEYS)
    candidates['summary'] = dict(keyed['mean'], statesWith=keyed['statesWith'])
    candidates['naReasons'] = X.na_reason_counts(rows)
    candidates['method'] = ('navGraphPrecise=code graph 已索引源文件内的导航字面量（des/url/navigate）及其调用方符号，'
                            '悬空路由=不在路由表内的应用页路由；可达性=路由表页面入口符号沿调用/引用边 BFS；'
                            'apiContractDrift=源端冻结请求 functionId 盘点（目标端无独立响应采集时 drift N/A）；'
                            'requestSequence=冻结请求 id 与双端回放 hit 集合及顺序；'
                            'trackingRuntime=双端运行日志中埋点 id 的出现集合与顺序')
    if replay.get('na'):
        candidates['na'] = replay['na']

    candidates.update({
        'apiContract': X.api_contract(norm_path if os.path.exists(norm_path) else None, pt.art),
        'navGraph': X.nav_graph(src_proj, tgt_proj) if (src_proj and tgt_proj)
        else {'na': 'PROJECT_PATHS_MISSING'},
        'trackingOrder': X.tracking_order(trk_path if os.path.exists(trk_path) else None),
    })
    # UI 测试迁移覆盖率（工程级）：双端插桩后的语句覆盖率汇总；缺任一端如实记空
    _cov = {e: ((cfg.get('ends') or {}).get(e) or {}).get('coverageSummary') for e in ('source', 'target')}
    candidates['testCoverage'] = dict(zip(('value', 'na'),
                                          X.guard_pair(X.coverage_parity, _cov['source'], _cov['target'])))

    # 既有聚合（只读；路径兼容 outputRoot/functional 与 <art>/functional/align 两种布局）
    me = None
    for cand in (os.path.join(pt.out_root, 'functional', 'migration-eval.json'),
                 os.path.join(pt.art, 'functional', 'align', 'functional', 'migration-eval.json')):
        if os.path.exists(cand):
            me = CL.load_json(cand)
            break
    existing = {'source': 'functional/migration-eval.json（三阶段严格轨道产物，只读聚合）'}
    if me:
        fc, be, tp = me.get('featureCoverage') or {}, me.get('behaviorEquivalence') or {}, \
            me.get('trackingParity') or {}
        existing['featureCoverage'] = {k: fc.get(k) for k in
                                      ('ratioStrict', 'ratioLoose', 'ratioStrictExPlatform',
                                       'full', 'part', 'none', 'denominator')}
        existing['behaviorEquivalence'] = {k: be.get(k) for k in
                                          ('ratio', 'equivalent', 'denominator', 'blocked')}
        existing['trackingParity'] = {k: tp.get(k) for k in
                                      ('ratioStrict', 'ratioLoose', 'equivalent', 'partial',
                                       'missing', 'denominator')}
        existing['acceptance'] = me.get('acceptance')
    else:
        existing['na'] = 'MIGRATION_EVAL_MISSING（functional/migration-eval.json 未生成）'

    # 分类优先读取契约（category-metrics-v2）：既有产物全文嵌入规范键位
    me_full = me or {}
    cov_full = {}
    for cand in (os.path.join(pt.out_root, 'functional', 'coverage.json'),
                 os.path.join(pt.art, 'functional', 'coverage.json'),
                 os.path.join(pt.art, 'functional', 'align', 'functional', 'coverage.json')):
        if os.path.exists(cand):
            cov_full = CL.load_json(cand) or {}
            break
    out = {
        'schema': 'category-metrics-v2',
        'category': CATEGORY,
        'generatedAt': time.strftime('%Y-%m-%dT%H:%M:%S'),
        'note': '准备态候选指标（不进报告 KPI 面板，组合待确认）；'
                'migrationEval/coverage=既有产物全文（分类优先读取契约）',
        'migrationEval': me_full,
        'coverage': cov_full,
        'existing': existing,
        'candidates': candidates,
    }
    os.makedirs(pt.metrics, exist_ok=True)
    out_path = os.path.join(pt.metrics, 'functional.json')
    json.dump(out, open(out_path, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(json.dumps({'out': out_path, 'category': CATEGORY,
                      'apiContractRules': candidates['apiContract'].get('normalizationRules'),
                      'navGraphJaccard': candidates['navGraph'].get('jaccard'),
                      'trackingConcordance': candidates['trackingOrder'].get('orderConcordance')},
                     ensure_ascii=False))
    return out


def _self_test():
    import tempfile
    tmp = tempfile.mkdtemp(prefix='metrics-functional-selftest-')
    # apiContract：规则文件 + 假冻结包
    art = os.path.join(tmp, 'art')
    os.makedirs(os.path.join(art, 'recordings', 's1', 'frozen-bundle'), exist_ok=True)
    json.dump([{'op': 'strip', 'path': 'parameters.appId'}],
              open(os.path.join(art, 'work') if os.path.exists(os.path.join(art, 'work'))
                   else os.path.join(tmp, 'norm.json'), 'w'))
    os.makedirs(os.path.join(art, 'work'), exist_ok=True)
    json.dump([{'op': 'strip', 'path': 'parameters.appId'}],
              open(os.path.join(art, 'work', 'normalizations.json'), 'w'))
    json.dump({'states': [{'requests': [
        {'request': {'parameters': {'functionId': 'f1'}}},
        {'request': {'parameters': {'functionId': 'f2'}}}]}]},
        open(os.path.join(art, 'recordings', 's1', 'frozen-bundle', 'bundle.json'), 'w'))
    r = X.api_contract(os.path.join(art, 'work', 'normalizations.json'), art)
    assert r['normalizationRules'] == 1 and r['frozenRequests'] == 2 \
        and r['distinctFunctionIds'] == 2, r
    # navGraph：双端各一个同 des → jaccard 1.0
    pa, pb = os.path.join(tmp, 'pa'), os.path.join(tmp, 'pb')
    for root, des in ((pa, 'ExampleRoute'), (pb, 'ExampleRoute')):
        os.makedirs(os.path.join(root, 'src'), exist_ok=True)
        open(os.path.join(root, 'src', 'x.ts'), 'w').write(
            "const j = {des: '%s'};\n" % des)
    g = X.nav_graph(pa, pb)
    assert g['jaccard'] == 1.0 and g['missingInTarget'] == [], g
    # trackingOrder：同序 1.0 / 逆序 <1.0（复用既有口径）
    trk = os.path.join(tmp, 'trk.jsonl')
    with open(trk, 'w', encoding='utf-8') as f:
        for i in range(4):
            f.write(json.dumps({'name': 't%d' % i, 'source': 'src/a.ts:%d' % (i * 10),
                                'target': 'tgt/a.ts:%d' % (i * 10 + 100)}) + '\n')
    assert X.tracking_order(trk)['orderConcordance'] == 1.0
    with open(trk, 'w', encoding='utf-8') as f:
        for i in range(4):
            f.write(json.dumps({'name': 't%d' % i, 'source': 'src/a.ts:%d' % (i * 10),
                                'target': 'tgt/a.ts:%d' % ((3 - i) * 10 + 100)}) + '\n')
    assert X.tracking_order(trk)['orderConcordance'] < 1.0
    # 精确导航图：双端同一导航目标 → Jaccard 1.0、无悬空路由
    g2, na2 = X.nav_graph_precise(pa)
    assert g2['targets'] == ['ExampleRoute'] and na2 is None, (g2, na2)
    cmp, _ = X.nav_graph_compare(X.nav_graph_precise(pa)[0], X.nav_graph_precise(pb)[0])
    assert cmp['jaccard'] == 1.0 and cmp['targetDanglingRoutes'] == 0, cmp
    # 功能类聚合入口：逐页面态行 + 工程级导航图（未配置工程路径时记 N/A，不上抛）
    class _Pt:
        end_dir = staticmethod(lambda end: os.path.join(tmp, end))
    _Pt.art = art
    fm = X.guard_value(X.functional_metrics, _Pt(), {})
    assert [r['state'] for r in fm['perState']] == ['s1'] and 'requestSequenceNA' in fm['perState'][0], fm
    assert fm['navGraphPrecise']['sourceNA'] == 'PROJECT_PATH_MISSING', fm
    # UI 测试迁移覆盖率：缺任一端的汇总时记空；双端齐全时给出保留率
    cov = lambda total, covered: json.dumps({'total': {'statements': {'total': total, 'covered': covered}}})
    cs, ct = os.path.join(tmp, 'cov-s.json'), os.path.join(tmp, 'cov-t.json')
    open(cs, 'w').write(cov(1000, 604))
    assert X.coverage_parity(cs, None)[1].startswith('COVERAGE_SUMMARY_MISSING')
    open(ct, 'w').write(cov(1000, 597))
    tc, na = X.coverage_parity(cs, ct)
    assert na is None and tc == {'sourcePct': 60.4, 'targetPct': 59.7, 'deltaPp': -0.7, 'retention': round(59.7 / 60.4, 4)}, tc
    print('METRICS-FUNCTIONAL SELF-TEST PASS')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config')
    ap.add_argument('--normalizations', default=None)
    ap.add_argument('--trk', default=None)
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    if args.self_test:
        return _self_test()
    if not args.config:
        ap.error('--config 必填（或 --self-test）')
    run(args.config, args)
    return 0


if __name__ == '__main__':
    sys.exit(main())
