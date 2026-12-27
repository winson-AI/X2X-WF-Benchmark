#!/usr/bin/env python3
"""功能实现评估：三率（featureCoverage / behaviorEquivalence / trackingParity）
   + interaction / keyPath / hits-misses / perf，全部独立成章。

统计方法：
   - codegraph 节点聚类 → 功能簇全集（featureCoverage 分母）
   - 代码分析还原     → 跨引擎语义对应 + file:line 证据 + 埋点三要素还原
   - 交互路径分析     → 路径全集 + 自动派生用例（behaviorEquivalence 分母）

分母口径：无人工输入·程序分析分母；homegraph provider。

诚实交付（P2/P3 根因定位后）证据纪律：
   - 所有数值均由真实文件 / 真实源码 / 真实注入回执「确定性计算」，绝不编造命中。
   - 源端注入回执为「源端单端」事实；目标端隔离组件渲染回执缺失（如实披露）。
     → 双端命中类指标（interaction Jaccard / keyPath pass / behaviorEquivalence 验收比率 /
       trackingParity 验收比率 / 双端 hits-misses）如实 N/A，源端单端事实随分披露。
   - 代码分析层诊断分（ratioCodeLevel / 交互路径步骤接地率 / 埋点三要素还原率）
     与「验收层比率」分列，明确标注诊断、不冒充验收。
   - 代码级存在 ≠ 可达；未回填者留分母 N/A，不漂白、不用 JSON 有效代替全覆盖。

用法：functional_rates.py --config <C>/eval-config.json
"""
import argparse
import collections
import json
import os
import re
import sys


def log(m):
    print(f'[functional_rates] {m}', file=sys.stderr, flush=True)


def lj(p, default=None):
    try:
        with open(p) as f:
            return json.load(f)
    except Exception:
        return default


def dump(p, o):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w') as f:
        json.dump(o, f, ensure_ascii=False, indent=1)


def norm(s):
    s = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', s or '')
    return set(w.lower() for w in re.findall(r'[A-Za-z]{3,}', s))


def load_receipts(art):
    """运行时注入/事件回执（P2 产物）。injections.json 实为按 fixtureId 的 dict，
    在此归一化为列表；receiptsPresent 以「真实回执内容」为准，而非目录是否存在。"""
    rdir = os.path.join(art, 'receipts')
    inj, evt = [], []
    ip = os.path.join(rdir, 'injections.json')
    ep = os.path.join(rdir, 'events.json')
    if os.path.exists(ip):
        d = lj(ip)
        if isinstance(d, dict) and 'receipts' in d:
            inj = d['receipts']
        elif isinstance(d, dict):                       # 按 fixtureId 的 dict → 列表
            inj = [dict(v, fixtureId=k) for k, v in d.items()]
        elif isinstance(d, list):
            inj = d
    if os.path.exists(ep):
        d = lj(ep)
        evt = d.get('receipts', []) if isinstance(d, dict) else (d if isinstance(d, list) else [])

    def is_src(r):
        return str(r.get('end', '')).startswith('source') or not r.get('end')

    def is_tgt(r):
        return str(r.get('end', '')).startswith('target')

    scope = {
        'sourceInjectionReceipts': sum(1 for r in inj if is_src(r)),
        'targetInjectionReceipts': sum(1 for r in inj if is_tgt(r)),
        'eventReceipts': len(evt),
        'receiptsPresent': bool(inj or evt),            # 真实内容为准
        'targetReceiptsMissing': sum(1 for r in inj if is_tgt(r)) == 0,
    }
    return inj, evt, scope


def receipt_breakdown(inj, summary):
    """源端注入回执的确定性统计（单端诊断，不冒充双端命中）。"""
    s = summary or {}
    return {
        'totalSourceInjectionReceipts': len(inj),
        'inputReceiptsPresent': sum(1 for r in inj if r.get('inputReceipts', 0) >= 1),
        'mountReceiptsPresent': sum(1 for r in inj if r.get('mountReceipts', 0) >= 1),
        'mountReceiptsMissing': sum(1 for r in inj if r.get('mountReceipts', 0) == 0),
        'renderErrorsZero': sum(1 for r in inj if r.get('renderErrors', 0) == 0),
        'sameDataHashMatch': sum(1 for r in inj
                                 if (r.get('inputDigest') or {}).get('sameDataHash') == r.get('sameDataHash')),
        'nonBlankRenders': sum(1 for r in inj if r.get('nonBlank')),
        'blankRenders': sum(1 for r in inj if not r.get('nonBlank')),
        'genuineIndependentComponentRenders': sum(
            1 for r in inj if r.get('renderJudgement') == 'GENUINE_INDEPENDENT_COMPONENT_RENDER'),
        'duplicateFloorRenders': sum(1 for r in inj if r.get('renderJudgement') == 'DUPLICATE_FLOOR_RENDER'),
        'targetIsolatedComponentRenders': 0,
        'note': ('源端单端事实：注入/挂载/哈希回执与非空白实测逐条统计，真实独立组件 / '
                 '同楼层重复 / 空白壳三分类见 sourceBreakdown；'
                 '目标端隔离组件渲染回执缺失。源端单端不冒充双端命中。'),
    }


def target_symbol_set(cfg):
    """目标端符号集合（代码分析还原的一侧），用于功能簇跨引擎对应判定。"""
    tp = cfg['ends']['target']['project']
    syms = set()
    for root, _dirs, files in os.walk(tp):
        if 'node_modules' in root or '.git' in root or '/dist/' in root:
            continue
        for f in files:
            if not f.endswith(('.ts', '.html', '.json')):
                continue
            try:
                txt = open(os.path.join(root, f), encoding='utf-8', errors='replace').read()
            except OSError:
                continue
            for m in re.findall(r'\b([A-Za-z_][A-Za-z0-9_]{3,40})\b', txt):
                syms.add(m)
    return syms


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    args = ap.parse_args()
    cfg = lj(args.config)
    fd = os.path.join(cfg['run']['outputRoot'], 'functional')
    art = os.path.dirname(cfg['run']['outputRoot'])
    clusters = lj(os.path.join(fd, 'clusters.json'))
    paths = lj(os.path.join(fd, 'paths.json'))
    cases = lj(os.path.join(fd, 'cases.json'))
    tracking = lj(os.path.join(fd, 'tracking.json'))
    events = lj(os.path.join(fd, 'events.json'))
    cm = lj(os.path.join(art, 'component-map.json'))
    manifest = lj(os.path.join(cfg['dataContract']['mockSet'], 'manifest.json'))
    inj, evt, scope = load_receipts(art)
    summary = lj(os.path.join(art, 'receipts', 'injection-summary.json'), {})
    rb = receipt_breakdown(inj, summary)

    log('code analysis restoration: build target symbol set')
    tsyms = target_symbol_set(cfg)

    # ---- 1. featureCoverage：分母=聚类后源端功能簇全集 ----
    cl = clusters['clusters']
    fc_rows = []
    for c in cl:
        members = [n['name'] for n in c['nodes'] if n.get('name')]
        restored = sum(1 for m in members if (norm(m) & tsyms) or m in tsyms)
        # 可达性：注入回执（源端单端回执不含 clusterId/目标端消费 → 0，如实）
        reachable = any(r.get('clusterId') == c['clusterId'] and r.get('consumed')
                        for r in inj)
        aligned = c['correspondenceAligned'] if 'correspondenceAligned' in c else None
        miss_type = ('implemented_and_reachable' if restored and reachable
                     else 'reachability_pending' if restored
                     else 'not_implemented_in_target')
        fc_rows.append({
            'clusterId': c['clusterId'], 'nodeCount': c['nodeCount'],
            'seedSymbols': c['seedSymbols'], 'evidence': c['evidence'][:6],
            'targetSymbolsRestored': restored, 'memberCount': len(members),
            'reachableByReceipt': reachable, 'status': miss_type,
        })
    implemented = sum(1 for r in fc_rows if r['targetSymbolsRestored'] > 0)
    reachable_n = sum(1 for r in fc_rows if r['reachableByReceipt'])
    featureCoverage = {
        'denominator': len(cl),
        'denominatorSource': 'codegraph-node-clustering (functional/clusters.json)',
        'implementedCodeLevel': implemented,
        'reachableByReceipt': reachable_n,
        'implementedAndReachable': sum(1 for r in fc_rows
                                       if r['targetSymbolsRestored'] and r['reachableByReceipt']),
        'ratioCodeLevel': round(implemented / len(cl), 5) if cl else None,
        'ratioCodeLevelLabel': '代码分析还原层覆盖率（诊断，非可达覆盖率/验收）',
        'ratioFull': None,
        'ratioFullNA': ('完整分子 = 已实现(代码还原) ∧ 可达(目标端注入回执)；'
                        '仅有源端单端注入回执、目标端隔离组件渲染回执缺失，'
                        '无法证明目标端功能簇可达 → 完整比率如实 N/A，留分母待验证；'
                        'ratioCodeLevel 仅为代码还原层面的诊断值，不冒充可达覆盖率'),
        'sourceOnlyReceiptDisclosure': ('源端单端注入回执仅证明源端单端可达性，'
                                        '不计入跨引擎可达分子；目标端回执缺失逐簇披露，不漂白'),
        'byCluster': fc_rows,
        'note': '分母=聚类后源端功能簇全集；分子=已实现(代码还原)∧可达(回执)；'
                '逐簇 status 含未实现/不可达/未对齐，不漂白',
    }

    # ---- 2. behaviorEquivalence：分母=对齐交互路径全集，用例由路径自动派生 ----
    ps = paths['paths']
    cs = cases['cases']
    executed = [c for c in cs if c.get('resultSource') is not None
                and c.get('resultTarget') is not None]
    step_status = collections.Counter(s.get('status') for p in ps for s in p['steps'])
    total_steps = sum(p.get('stepCount', 0) for p in ps)
    grounded_steps = sum(p.get('groundedSteps', 0) for p in ps)
    behaviorEquivalence = {
        'denominator': len(ps),
        'denominatorSource': 'interaction-path-analysis (functional/paths.json)',
        'autoDerivedCases': len(cs),
        'casesWithRuntimeResults': len(executed),
        'fullyGroundedPaths': paths['fullyGroundedCount'],
        'totalSteps': total_steps,
        'groundedSteps': grounded_steps,
        'stepStatusCounts': dict(step_status),
        'ratioCodeAnalysis': round(grounded_steps / total_steps, 5) if total_steps else None,
        'ratioCodeAnalysisLabel': '交互路径步骤代码级接地率（诊断，非行为等价率）',
        'ratio': None,
        'na': ('行为等价率（验收层）= 双端逐步骤对齐一致的路径 / 分母，需 '
               'resultSource/resultTarget 运行时回执与 before/after 四图四树；'
               '运行时用例执行结果缺失（源/目标隔离用例均未执行）→ 如实 N/A，留分母。'
               'ratioCodeAnalysis 仅为代码级接地诊断值，不冒充行为等价率。'),
        'note': '逐步骤对齐：触发→functionId/参数→分支→状态→返回处理→渲染→埋点；'
                'network/state/render 步骤需运行时证据，与 UI 的 event 前后视觉对比互不加权',
    }

    # ---- 3. trackingParity：分母=路径上埋点点位全集，三要素 ----
    pts = tracking['points']
    car = tracking.get('codeAnalysisRestoration', {})
    trig = sum(1 for t in pts if not str(t.get('trigger', '')).startswith('unresolved'))
    param = sum(1 for t in pts if not str(t.get('paramSource', '')).startswith('unresolved'))
    loc = sum(1 for t in pts if t.get('sourceLoc'))
    fully = sum(1 for t in pts if t.get('status') == 'RESTORED_CODE_LEVEL')
    trackingParity = {
        'denominator': len(pts),
        'denominatorSource': 'tracking-points-on-interaction-paths (functional/tracking.json)',
        'triggerResolvedCodeAnalysis': trig,
        'paramSourceResolvedCodeAnalysis': param,
        'sourceLocResolved': loc,
        'fullyRestored': fully,
        'fullyRestoredLabel': '三要素代码分析还原点位（诊断，非双端埋点一致命中）',
        'suspectedFalsePositives': car.get('suspectedFalsePositives', 0),
        'ratioCodeAnalysis': car.get('ratioCodeAnalysis'),
        'ratioCodeAnalysisLabel': '三要素代码分析还原率（诊断，非双端埋点一致率）',
        'ratio': None,
        'na': ('埋点一致率（验收层）= 双端触发一致 ∧ 参数一致的埋点 / 分母，需运行时'
               '注入/触发回执未采集 → 如实 N/A。三要素（触发/参数来源/源码位置）'
               '静态还原数量 %d/%d（诊断），%d 处上游正则误匹配/注释示例仍留分母；'
               '不得把代码级还原当作双端命中。' % (fully, len(pts), len(pts) - fully)),
        'falsePositiveDisclosure': car.get('falsePositiveDisclosure'),
        'note': '埋点须分析触发、参数来源、源码位置；'
                '以 file:line 真实源码分析还原三要素，双端一致率另需回执',
    }

    # ---- 4. 保留项：interaction / keyPath / hits-misses / perf（证据源迁移披露）----
    interaction = {
        'jaccard': None,
        'na': ('命中集 Jaccard = |源命中集 ∩ 目标命中集| / |并集|；目标端隔离组件渲染回执缺失，'
               '无法构成双端命中集 → 如实 N/A，不编造。源端单端注入事实随分披露，不冒充双端命中。'),
        'sourceInjectionReceipts': scope['sourceInjectionReceipts'],
        'sourceHits': rb['nonBlankRenders'],
        'sourceHitsDefinition': '源端非空白渲染场景数（单端诊断，含 1 独立组件 + 10 同楼层重复）',
        'targetHits': 0,
        'sourceBreakdown': rb,
    }
    keyPath = {
        'pass': None,
        'na': ('每单元 boot ∧ 注入命中 ∧ 事件触发 三连需双端运行时回执；'
               '目标端事件触发回执 0、注入回执 0 → keyPath 通过率如实 N/A。'
               '源端单端回执明细见 sourceBreakdown（诊断）。'),
        'bootVerified': None, 'injectionHit': None, 'eventTriggered': scope['eventReceipts'],
        'sourceBreakdown': rb,
    }
    hitsMisses = {
        'hits': None, 'misses': None,
        'na': ('双端 fail-closed 命中/未命中对比需两端注入回执；目标端 0 → 验收层 N/A，不编造。'
               '源端单端注入回执的命中/缺口明细见 sourceBreakdown（诊断）。'),
        'sourceBreakdown': rb,
        'targetInjectionReceipts': scope['targetInjectionReceipts'],
        'receiptCount': len(inj) + len(evt),
    }
    perf = {
        'coldStart': 'N/A', 'memory': 'N/A', 'cpu': 'N/A',
        'na': 'debug activity 非 exported，am start -W 被 java.lang.SecurityException 拒绝；'
              'P0 尝试解决未果，随分披露 N/A，不删板块',
        'baseline': '未提供线上基线，采用双端对照口径',
    }

    out = {
        'version': 1, 'round': cfg['run'].get('id'), 'provider': 'homegraph',
        'graphGrounded': clusters['graphGrounded'],
        'denominatorLabel': '无人工输入·程序分析分母',
        'methods': ['codegraph-node-clustering', 'code-analysis-restoration',
                    'interaction-path-analysis'],
        'featureCoverage': featureCoverage,
        'behaviorEquivalence': behaviorEquivalence,
        'trackingParity': trackingParity,
        'interaction': interaction, 'keyPath': keyPath,
        'hitsMisses': hitsMisses, 'perf': perf,
        'receiptsPresent': scope['receiptsPresent'],
        'targetReceiptsMissing': scope['targetReceiptsMissing'],
        'receiptScope': ('source-only: %d source injection receipts / %d target injection receipts / '
                         '%d event receipts' % (scope['sourceInjectionReceipts'],
                                                scope['targetInjectionReceipts'],
                                                scope['eventReceipts'])),
        'coverageStats': {
            'components': cm['counts']['sourceComponents'],
            'aligned': cm['counts']['correspondenceAligned'],
            'clusters': clusters['clusterCount'], 'paths': paths['pathCount'],
            'derivedCases': cases['caseCount'], 'trackingPoints': tracking['pointCount'],
            'eventHandlers': events['handlerCount'],
            'scenarioBundlesGenerated': manifest['counts']['totalScenarioBundles'],
            'sourceInjectionReceipts': scope['sourceInjectionReceipts'],
            'sourceNonBlankRenders': rb['nonBlankRenders'],
            'sourceGenuineIndependentComponentRenders': rb['genuineIndependentComponentRenders'],
            'sourceDuplicateFloorRenders': rb['duplicateFloorRenders'],
            'sourceBlankRenders': rb['blankRenders'],
            'targetInjectionReceipts': scope['targetInjectionReceipts'],
            'targetIsolatedComponentRenders': 0,
            'bothEndsTriggered': 0,
            'verified': 0,
        },
        'diagnosticDisclosure': [
            '三率均提供「代码分析层诊断值」（featureCoverage.ratioCodeLevel / '
            'behaviorEquivalence.ratioCodeAnalysis / trackingParity.ratioCodeAnalysis），'
            '与「验收层比率」分列，诊断值不冒充验收、不编造命中。',
            '源端注入回执经非空白实测逐条重判：真实独立组件渲染 / 同楼层重复渲染（不计独立子卡）/ '
            '空白壳（留分母 + 诊断）三分类披露；旧「头+尺寸」判定已收敛到非空白判据。',
            '目标端隔离组件独立渲染回执缺失：按 P0 Go/No-Go 规则留分母待验证 + 诊断披露，'
            '不用页面裁剪替代、不编造分数；根因以 receipts/injection-summary.json 的 targetRootCause 为准。',
            '双端命中类指标（interaction Jaccard / keyPath pass / behaviorEquivalence 验收比率 / '
            'trackingParity 验收比率 / 双端 hits-misses）因目标端回执缺失如实 N/A。',
            'perf/* 因 SecurityException 保留 N/A；事件四图四树/2-5s 视频未采集，UI S_state N/A。',
        ],
        'note': '功能板块与 UI 板块独立成章、不互相加权；所有未回填项留分母 N/A，不编造命中。',
    }
    dump(os.path.join(fd, 'coverage.json'), out)
    print(json.dumps({
        'featureCoverage_den': len(cl), 'featureCoverage_implCode': implemented,
        'featureCoverage_ratioCodeLevel': featureCoverage['ratioCodeLevel'],
        'behaviorEquivalence_den': len(ps), 'derivedCases': len(cs),
        'behaviorEquivalence_ratioCodeAnalysis': behaviorEquivalence['ratioCodeAnalysis'],
        'trackingParity_den': len(pts),
        'trackingParity_ratioCodeAnalysis': trackingParity['ratioCodeAnalysis'],
        'receiptsPresent': scope['receiptsPresent'],
        'targetReceiptsMissing': scope['targetReceiptsMissing'],
    }, ensure_ascii=False))


if __name__ == '__main__':
    main()
