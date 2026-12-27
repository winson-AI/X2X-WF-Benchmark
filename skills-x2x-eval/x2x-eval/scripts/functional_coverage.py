#!/usr/bin/env python3
"""功能还原度四项（methodology §4）：跨框架跨语言。

用法：functional_coverage.py --config eval-config.json

  1. 迁移清单完整度 = 已迁移页面/路由/接口数 ÷ 源端实际总数
     输入：functional.routeManifest.{source,target} —— 清单文件（每行一条标识；
     可由脚本抽取双端 pages/路由/接口清单后人工确认产出）
     或：functional.inventory —— functional_inventory.py 程序分析产物
     （无人工输入时基于程序分析提供分母全集合，优先级低于显式清单）
  2. 功能覆盖率 = 目标端已实现且可达的功能点数 ÷ 功能点总数
     输入：functional.checklist（功能点清单，含 implemented 标记）
          + 驱动回执（可达性证明：summary 命中记录或交互回执）
          或：inventory（网络接口/事件处理器/埋点 → 功能点，代码级存在即 implemented）
  3. 行为等价率 = 双端结果一致的用例数 ÷ 完成测试用例数
     输入：functional.cases（用例库：{case, expected, resultSource, resultTarget}）
     或：testcase-gen 输出的测试意图（intents 格式自动适配：未执行的用例
          计入分母但不计入等价分子，N/A 单列）
     阈值由对应功能点的覆盖状态提供
  4. 埋点一致率 = 双端一致事件数 ÷ 事件总数
     输入：tracking.mode=extract（源码抽取清单）| manual（人工输入）
     或：inventory.tracking（程序分析：SPM 码 + report/track 调用点）
     命名不可对齐项（跨引擎命名差异）单列，不算入一致分子

语义边界：完整度看"迁没迁"、覆盖率看"能不能用"、行为等价看"用起来一致吗"
——三者分母不同，禁止互相混算。代码级存在 ≠ 可达：inventory 的 implemented
只是必要条件，可达性仍由回执证明（覆盖率口径不因库存来源放宽）。

输出：outputRoot/functional/coverage.json
"""
import argparse
import json
import os

import eval_lib as L


def load_lines(path):
    if not path or not os.path.exists(path):
        return None
    items = []
    for line in open(path):
        line = line.strip()
        if line and not line.startswith('#'):
            items.append(line)
    return items


def load_jsonl(path):
    if not path or not os.path.exists(path):
        return None
    return [json.loads(x) for x in open(path) if x.strip() and not x.strip().startswith('#')]


def load_inventory(cfg, dirs):
    """程序分析库存（functional_inventory.py 产物）；显式 config 输入优先。"""
    fn = cfg.get('functional', {})
    path = fn.get('inventory') or f'{dirs["functional"]}/inventory.json'
    if not fn.get('inventory') and not os.path.exists(path):
        return None
    if not os.path.exists(path):
        raise SystemExit(f'functional.inventory 指定的库存不存在: {path}')
    return json.load(open(path))


def intents_to_cases(intents):
    """testcase-gen 测试意图（intents）→ 用例库形态适配：
    有双端执行结果的才计入行为等价分母；未执行计入 pending 用例数披露。"""
    cases, pending = [], 0
    for it in intents or []:
        results = it.get('results') or {}
        rs, rt = results.get('source'), results.get('target')
        if rs is None or rt is None:
            pending += 1
            continue
        cases.append({'case': it.get('intentId') or it.get('case'),
                      'expected': it.get('expected'),
                      'resultSource': rs, 'resultTarget': rt})
    return cases, pending


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    args = ap.parse_args()
    cfg = L.load_config(args.config)
    dirs = L.out_dirs(cfg)
    fn = cfg.get('functional', {})
    inv = load_inventory(cfg, dirs)
    inv_src = (inv or {}).get('categories', {})

    # 1. 迁移清单完整度（显式 routeManifest > inventory.routes > N/A）
    completeness = {'na': 'routeManifest 未提供'}
    src = load_lines((fn.get('routeManifest') or {}).get('source'))
    tgt = load_lines((fn.get('routeManifest') or {}).get('target'))
    source_of_inventory = None
    if src is None and 'routes' in inv_src:
        r = inv_src['routes']
        src, tgt = sorted(r['source']), sorted(r['target'])
        source_of_inventory = 'functional_inventory.routes'
    if src is not None:
        tgt_set = set(tgt or [])
        complete = [x for x in src if x in tgt_set]
        missing = [x for x in src if x not in tgt_set]
        completeness = {
            'denominator': len(src),
            'migrated': len(complete),
            'missing': missing,
            'ratio': round(len(complete) / len(src), 5) if src else None,
            'note': '分母=源端实际总数；表明整体完整度',
            **({'source': source_of_inventory} if source_of_inventory else {}),
        }

    # 2. 功能覆盖率（已实现 ∧ 可达）（显式 checklist > inventory > N/A）
    coverage = {'na': 'checklist 未提供'}
    checklist = load_jsonl(fn.get('checklist'))
    checklist_from = None
    if checklist is None and inv_src:
        checklist = []
        for cat in ('network', 'events'):
            for rid in sorted(inv_src[cat]['source']):
                checklist.append({
                    'featureId': f'{cat}:{rid}', 'category': cat,
                    'implemented': rid in inv_src[cat]['target'],
                    'evidence': inv_src[cat]['source'][rid],
                })
        checklist_from = 'functional_inventory(network+events)'
    if checklist is not None:
        # 可达性证据：双端 summary 的命中记录 ∪ 交互回执
        reach = set()
        for end in ('source', 'target'):
            s = L.load_summary(f'{dirs[end]}/summary.json')
            for state, r in s.items():
                reach.update(r.get('hitIds', []))
                reach.update(t.get('receiptId') for t in r.get('tabs', []) if t.get('ok'))
        done = [c for c in checklist
                if c.get('implemented') and (not c.get('proofId') or c['proofId'] in reach)]
        by_cat = {}
        for c in checklist:
            cat = c.get('category', 'general')
            e = by_cat.setdefault(cat, {'denominator': 0, 'implementedAndReachable': 0})
            e['denominator'] += 1
            if c in done or (c.get('implemented') and (not c.get('proofId') or c['proofId'] in reach)):
                e['implementedAndReachable'] += 1
        coverage = {
            'denominator': len(checklist),
            'implementedAndReachable': len(done),
            'ratio': round(len(done) / len(checklist), 5) if checklist else None,
            'byCategory': by_cat,
            'note': '分母=功能点总数；proofId 未命中回执即视为不可达。跨引擎'
                    '标识不可直接对齐的类别（事件处理器命名/埋点函数名）需人工'
                    '对齐表，未对齐项保持 miss 不漂白',
            **({'source': checklist_from} if checklist_from else {}),
        }

    # 3. 行为等价率（显式 cases > testcase-gen intents 适配 > N/A）
    equivalence = {'na': 'cases 未提供'}
    cases = load_jsonl(fn.get('cases'))
    intents_pending = 0
    if cases is None:
        intents = load_jsonl(fn.get('intents'))
        if intents is not None:
            cases, intents_pending = intents_to_cases(intents)
    if cases is not None:
        executed = [c for c in cases if c.get('resultSource') is not None
                    and c.get('resultTarget') is not None]
        agree = [c for c in executed if c['resultSource'] == c['resultTarget']]
        equivalence = {
            'denominator': len(executed),
            'executed': len(executed),
            'equivalent': len(agree),
            'ratio': round(len(agree) / len(executed), 5) if executed else None,
            'note': '分母=完成测试用例数；阈值由对应功能点覆盖状态提供',
            **({'intentsNotExecuted': intents_pending} if intents_pending else {}),
        }

    # 4. 埋点一致率（显式 manifest > inventory.tracking > N/A）
    tracking = {'na': 'tracking.manifest 未提供'}
    trk = fn.get('tracking', {})
    events = load_jsonl((trk or {}).get('manifest'))
    tracking_from = None
    if events is None and 'tracking' in inv_src:
        t = inv_src['tracking']
        # 值语义：present/absent —— missing 项不满足相等，也不被 both 过滤
        events = [{'id': rid, 'source': 'present',
                   'target': 'present' if rid in t['target'] else 'absent'}
                  for rid in sorted(t['source'])]
        tracking_from = 'functional_inventory.tracking'
    if events is not None:
        both = [e for e in events if e.get('source') and e.get('target')]
        same = [e for e in both if e['source'] == e['target']]
        tracking = {
            'mode': trk.get('mode', 'manual'),
            'denominator': len(both),
            'equivalent': len(same),
            'ratio': round(len(same) / len(both), 5) if both else None,
            'note': '存量抽取或人工输入；作为行为等价的一类。跨引擎命名不可直接'
                    '对齐的调用点（reportXxx vs trackXxx）需人工对齐表，未对齐'
                    '项保持 miss 不漂白',
            **({'source': tracking_from} if tracking_from else {}),
        }

    out = {'migrationCompleteness': completeness, 'featureCoverage': coverage,
           'behaviorEquivalence': equivalence, 'trackingParity': tracking}
    json.dump(out, open(f'{dirs["functional"]}/coverage.json', 'w'),
              ensure_ascii=False, indent=1)
    for k, v in out.items():
        print(k, '->', v.get('ratio', v.get('na')))


if __name__ == '__main__':
    main()
