#!/usr/bin/env python3
"""mock 工厂（P1）：同一份数据、两类来源、全有效分支、事件结果、保留 mock。

消费：eval-config.json、component-map.json、functional/*.json、冻结包。
产出（全部保留在 <art>/mock-set/）：
  manifest.json                     分母清单 + 来源统计 + 覆盖统计（已生成/双端已触发/已验证/通过失败）
  bundles/<comp>/<variant>.json    每个场景 bundle（静态 mock + 事件结果 mock + hash + provenance + 注入规格）
  event-results/<comp>/<event>.json 刷新后/下一页/下拉后 事件结果 mock（fail-closed，无实时数据）
  schema-adapters.json              同一份归一化 mock → 两套框架输入的适配映射（差异披露）

输入类型：
  A 类 frozen:<requestId>#<jsonPath>  —— 冻结包真实响应按组件数据契约切片（真实业务数据）
  B 类 synthetic:<file>:<branch>      —— 冻结包无对应数据时按组件源码 prop/分支合成（可加载输入）
  不可见/条件分支组件必造合成数据，来源显式标注 synthetic·不可见。

硬约束：mock 是渲染输入，绝不把页面截图裁剪后当作组件渲染效果；颗粒度是完整组件。
直接注入；同一份数据双端注入同一 hash；事件结果数据同样来自保留 mock（fail-closed）。

用法：mock_factory.py --config <C>/eval-config.json
"""
import argparse
import hashlib
import itertools
import json
import os
import re
import sys

# discover_units.py 的文件级组件抽取（程序分析分母来源之一）
COMPONENT_DIR_RE = re.compile(r'src/pages/(.+)/components/(.+)\.(tsx|ts|html)$')
PROP_RE = re.compile(r'\b(?:props|properties)\??\s*[.:]\s*(\w+)|\b(\w+)\s*:\s*\{[^}]*value\s*:', re.I)
DEFAULT_RE = re.compile(r'\b(\w+)\s*:\s*\{\s*(?:type\s*:[^,]+,\s*)?value\s*:\s*([^,}]+)', re.I)
CONDITIONAL_RE = re.compile(r'\b(if|switch|ternary|\?)\b|contentType|item\.type|variant|isShow|visible|hidden', re.I)

VARIANTS = ['default', 'empty', 'error', 'fallback', 'hidden', 'adaptive',
            'default×longText', 'default×dark']
EVENT_KINDS = ['refresh', 'pull-down', 'scroll', 'tap', 'tab-switch', 'reach-bottom']

# ---------------------------------------------------------------------------
# 全量矩阵口径（config.mockMatrix，见 references/mock-matrix.md）
# dataState 轴取值 → 合成分支语义（null 独立于 empty：item=null vs item={}）
DATA_STATE_BRANCH = {'normal': 'default', 'empty': 'empty', 'null': 'null',
                     'fail': 'error', 'hidden': 'hidden', 'fallback': 'fallback'}


def resolve_variants(cfg):
    """轴系 → 场景变体表。

    config.mockMatrix.enabled 且 axes 非空：返回轴系笛卡尔组合
    [(key, axes_dict), ...]，key 形如 'dataState-normal__theme-light'
    （canonical default = 各轴首值组合，优先用真实冻结切片）。
    未启用：回退 [(v, None) for v in VARIANTS]（行为与旧版完全一致）。
    仅对源码证明的互斥组合可在 config mockMatrix.excludedCombos 声明剔除
    （带 reason 留痕）；不声明不得抽样缩分母。
    """
    mm = (cfg.get('mockMatrix') or {})
    axes = {a: vs for a, vs in (mm.get('axes') or {}).items()
            if isinstance(vs, list) and vs}
    if not (mm.get('enabled') and axes):
        return [(v, None) for v in VARIANTS]
    names = sorted(axes)
    excluded = {}
    for e in (mm.get('excludedCombos') or []):
        axes_e = e.get('axes') if isinstance(e, dict) else e
        excluded[names_key(axes_e)] = e
    out = []
    for vals in itertools.product(*[axes[a] for a in names]):
        combo = dict(zip(names, vals))
        key = '__'.join('%s-%s' % (a, combo[a]) for a in names)
        if names_key(combo) in excluded:
            continue
        out.append((key, combo))
    if not out:
        log('mockMatrix axes produced 0 combos — fallback to VARIANTS')
        return [(v, None) for v in VARIANTS]
    return out


def names_key(combo):
    return json.dumps(combo, ensure_ascii=False, sort_keys=True)


def canonical_default_key(cfg):
    mm = (cfg.get('mockMatrix') or {})
    axes = {a: vs for a, vs in (mm.get('axes') or {}).items()
            if isinstance(vs, list) and vs}
    if not (mm.get('enabled') and axes):
        return 'default'
    names = sorted(axes)
    combo = {a: axes[a][0] for a in names}
    return '__'.join('%s-%s' % (a, combo[a]) for a in names)


def apply_axes(cid, comp, contracts, axes):
    """轴组合 → 合成 mock（在 dataState 分支语义上叠加修饰轴）。"""
    ds = axes.get('dataState') or 'normal'
    branch = DATA_STATE_BRANCH.get(ds, 'default')
    sm = synth_mock(cid, comp, contracts, branch)
    data = sm['data']
    # 修饰轴叠加（与既有 default×longText / default×dark 同语义）
    if axes.get('textLen') == 'long' and isinstance(data.get('item'), dict):
        data['item']['contentTitle'] = '超长标题' * 12
    if axes.get('theme') == 'dark':
        data['theme'] = 'dark'
    if axes.get('variant'):
        data['variant'] = axes['variant']
    if axes.get('width') in ('narrow', 'adaptive'):
        data['width'] = 96
        data['layout'] = {'widthRx': 320, 'heightRx': 720}
        data['adaptive'] = True
    sm['provenance'] = '%s:matrix[%s]' % (
        sm['provenance'], '__'.join('%s=%s' % kv for kv in sorted(axes.items())))
    return sm


def log(m):
    print(f'[mock_factory] {m}', file=sys.stderr, flush=True)


def sha(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def load_json(p):
    with open(p) as f:
        return json.load(f)


def dump(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'w') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def norm_key(cid):
    """统一目录级 / 文件级 / comp: 前缀组件 id 为规范相对目录键。"""
    c = cid.replace('comp:', '').strip('/')
    c = re.sub(r'/index$', '', c)
    c = re.sub(r'\.(tsx|ts|html)$', '', c)
    return c


def canonical_components(source_project, cm, events):
    """程序分析全集合分母 = component_map 目录级 ∪ discover_units 文件级 ∪ homegraph 不可见/条件分支。"""
    comps = {}
    # 1) component_map 目录级（含对应状态/动态分类）
    for c in cm['correspondence']:
        cid = norm_key(c['componentId'])
        comps[cid] = {
            'componentId': cid,
            'sources': ['component_map:dir'],
            'correspondence': c['correspondence'],
            'status': c['status'],
            'sourceDir': (c['source'] or {}).get('dir'),
            'targetDir': (c['target'] or {}).get('dir'),
            'sourceEntry': (c['source'] or {}).get('entry'),
        }
    # 2) discover_units 文件级（canonical 89 口径）；规范键后与目录级合并
    for root, _dirs, files in os.walk(source_project):
        for f in files:
            rel = os.path.relpath(os.path.join(root, f), source_project)
            m = COMPONENT_DIR_RE.search(rel.replace(os.sep, '/'))
            if not m:
                continue
            cid = norm_key('comp:' + m.group(2))
            if cid in comps:
                if 'discover_units:file' not in comps[cid]['sources']:
                    comps[cid]['sources'].append('discover_units:file')
            else:
                comps[cid] = {'componentId': cid, 'sources': ['discover_units:file'],
                              'correspondence': 'source-only', 'status': 'PENDING_VERIFICATION',
                              'sourceDir': os.path.dirname(rel), 'targetDir': None,
                              'sourceEntry': rel, 'invisibleCandidate': True}
    # 3) homegraph 事件/路径中出现的组件（不可见/条件分支补足）
    by_comp = {norm_key(k): v for k, v in events.get('byComponent', {}).items()}
    for key, v in by_comp.items():
        if key not in comps:
            comps[key] = {'componentId': key, 'sources': ['homegraph:events'],
                          'correspondence': 'source-only', 'status': 'PENDING_VERIFICATION',
                          'sourceDir': None, 'targetDir': None, 'sourceEntry': None,
                          'invisibleCandidate': True}
        comps[key]['eventHandlerCount'] = v.get('count', 0)
    # 标注不可见/条件分支（无 sourceDir 或事件数=0 的默认态未渲染者）
    for cid, c in comps.items():
        c.setdefault('eventHandlerCount', by_comp.get(cid, {}).get('count', 0))
        c['invisible'] = bool(c.get('invisibleCandidate')) or c['eventHandlerCount'] == 0
        c['needsSyntheticInvisible'] = c['invisible']
    return comps


def load_frozen_slices(bundle_path):
    """A 类：解析冻结响应，抽取真实卡片/楼层/组合子对象，记录 requestId + jsonPath。"""
    b = load_json(os.path.join(bundle_path, 'bundle.json'))
    slices = []
    for st in b['states']:
        for r in st['requests']:
            rid = r['requestId']
            params = r['request'].get('parameters', {})
            fid = params.get('functionId') or params.get('data', {}).get('functionId', '?')
            raw = open(os.path.join(bundle_path, 'bytes', r['response']['sha256']),
                       encoding='utf-8', errors='replace').read()
            try:
                d = json.loads(raw)
            except json.JSONDecodeError:
                continue
            body = (d.get('data') or {}).get('body') or {}
            inner = body.get('data')

            def emit(obj, path, kind, tag):
                slices.append({
                    'sliceId': f'frozen:{rid}#{path}',
                    'provenance': 'frozen', 'requestId': rid, 'functionId': fid,
                    'jsonPath': path, 'kind': kind, 'tag': tag, 'data': obj,
                    'sha256': sha(obj),
                })

            # 顶层组合数据（页面/楼层）
            if isinstance(inner, dict):
                emit(inner, '$.data.body.data', 'composition', fid)
                for k, v in inner.items():
                    if isinstance(v, list) and v and isinstance(v[0], dict):
                        # 每个数组元素 = 一个真实卡片/楼层子对象
                        for i, item in enumerate(v[:12]):
                            ct = (item.get('contentType') or item.get('class')
                                  or item.get('type') or 'item')
                            emit(item, f'$.data.body.data.{k}[{i}]', 'card',
                                 f'{k}:{ct}')
            elif isinstance(inner, list):
                for i, item in enumerate(inner[:12]):
                    emit(item, f'$.data.body.data[{i}]', 'card', 'ranking')
    return slices


def match_slices(comps, slices):
    """按组件名 token 与真实切片 tag/contentType/字段做语义匹配（不靠精确字符串）。

    camelCase / 路径 / 冒号 / 下划线全部拆词，避免 CustomBannerItem 被当成单一 token。
    """
    # 通用词不足以证明「真实切片对应此组件数据契约」，必须排除
    STOP = {'data', 'item', 'items', 'class', 'content', 'name', 'type', 'value',
            'body', 'list', 'code', 'success', 'message', 'icon', 'image', 'title',
            'com', 'dp', 'index', 'card', 'get', 'home', 'page', 'info', 'result',
            'dto', 'status', 'default', 'and', 'the', 'for', 'with'}
    # 组件专属强特征（单词命中即可认定为真实切片匹配）
    STRONG = {'banner', 'ranking', 'signin', 'signboard', 'tablist', 'feed', 'feeds',
              'graphic', 'video', 'review', 'topic', 'live', 'circle', 'navbar',
              'waterfall', 'swiper', 'author', 'highlight', 'empty', 'webview'}

    def tokens(s):
        s = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', s or '')
        s = re.sub(r'[^A-Za-z0-9]+', ' ', s)
        return set(w.lower() for w in re.findall(r'[A-Za-z]{3,}', s)) - STOP
    tags = {}
    for sl in slices:
        data = sl.get('data') or {}
        ctype = str(data.get('contentType') or data.get('class') or data.get('type') or '')
        key_str = ' '.join(list(data.keys())[:20]) + ' ' + ctype
        tags[sl['sliceId']] = (tokens(sl['tag']) | tokens(key_str)
                               | tokens(json.dumps(data, ensure_ascii=False)[:300]))
    out = {}
    for cid in comps:
        ct = tokens(cid)
        scored = []
        for sl in slices:
            inter = ct & tags[sl['sliceId']]
            strong = bool(inter & STRONG)
            score = len(inter)
            # 门槛：≥2 个非通用 token，或 1 个组件专属强特征 token
            if score >= 2 or strong:
                scored.append((score, sl))
        scored.sort(key=lambda x: -x[0])
        out[cid] = [s for _, s in scored[:6]]
    return out


def extract_source_contract(source_project, comp):
    """B 类：从组件源码抽取可加载 prop 契约与条件分支证据（file:line）。"""
    entry = comp.get('sourceEntry')
    contracts = []
    if not entry:
        return contracts
    p = os.path.join(source_project, entry)
    if not os.path.exists(p):
        return contracts
    try:
        lines = open(p, encoding='utf-8', errors='replace').readlines()
    except OSError:
        return contracts
    props = {}
    conds = []
    for i, ln in enumerate(lines, 1):
        for m in DEFAULT_RE.finditer(ln):
            props[m.group(1)] = m.group(2).strip()[:40]
        if CONDITIONAL_RE.search(ln):
            conds.append({'file': entry, 'line': i, 'snippet': ln.strip()[:80]})
    contracts.append({'file': entry, 'props': props, 'conditionals': conds[:10],
                      'conditionalCount': len(conds)})
    return contracts


def synth_mock(cid, comp, contracts, variant):
    """按 prop 契约/分支合成可加载输入；来源 synthetic:<file>:<branch>。"""
    contract = contracts[0] if contracts else {'file': 'unknown', 'props': {}}
    props = dict(contract.get('props') or {})
    base = {
        'componentId': cid,
        'variant': variant,
        'item': {},
        'width': 176,
        'layout': {'widthRx': 375, 'heightRx': 800},
        'theme': 'light',
        'animation': False,
        'props': props,
    }
    if variant == 'empty':
        base['item'] = {}
        base['list'] = []
        base['empty'] = True
    elif variant == 'null':
        # dataState=null：item 为 null（区别于 empty 的 {}）——空值边界态
        base['item'] = None
        base['list'] = None
        base['null'] = True
    elif variant == 'error':
        base['code'] = -1
        base['error'] = True
        base['message'] = 'mock-error'
    elif variant == 'fallback':
        base['fallback'] = True
        base['item'] = {'contentType': 'unknown'}
    elif variant == 'hidden':
        base['visible'] = False
        base['hidden'] = True
    elif variant == 'adaptive':
        base['width'] = 96
        base['layout'] = {'widthRx': 320, 'heightRx': 720}
        base['adaptive'] = True
    elif variant == 'default×longText':
        base['item'] = {'contentTitle': '超长标题' * 12, 'contentType': 'graphic'}
    elif variant == 'default×dark':
        base['theme'] = 'dark'
    else:
        base['item'] = {'contentType': 'default'}
    branch = variant.replace('×', '_')
    src = f"synthetic:{contract.get('file')}:{branch}"
    return {'data': base, 'provenance': src}


def event_result_mock(cid, comp, slices_for_comp, event):
    """事件结果数据：刷新后/下一页/下拉后优先取真实切片变体，否则合成。fail-closed。"""
    if slices_for_comp:
        sl = slices_for_comp[0]
        d = json.loads(json.dumps(sl['data']))
        d['__eventResult'] = event
        return {'data': {'eventResult': d, 'event': event},
                'provenance': f"{sl['sliceId']}#event:{event}",
                'fromFrozen': True}
    return {'data': {'eventResult': {'items': [], 'page': 2, 'event': event},
                     'event': event},
            'provenance': f'synthetic:event-results:{event}', 'fromFrozen': False}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    args = ap.parse_args()
    cfg = load_json(args.config)
    sp = cfg['ends']['source']['project']
    art = os.path.dirname(cfg['run']['outputRoot'])
    cm = load_json(os.path.join(art, 'component-map.json'))
    bundle = cfg['dataContract']['frozenBundle']
    events = load_json(os.path.join(cfg['run']['outputRoot'], 'functional', 'events.json'))
    dyn = load_json(os.path.join(cfg['run']['outputRoot'], 'functional', 'dynamic.json'))
    ms = cfg['dataContract']['mockSet']
    bundles_dir = os.path.join(ms, 'bundles')
    ev_dir = os.path.join(ms, 'event-results')
    os.makedirs(bundles_dir, exist_ok=True)
    os.makedirs(ev_dir, exist_ok=True)

    log('reconcile program-analysis denominators')
    comps = canonical_components(sp, cm, events)
    log(f'denominator components={len(comps)}')

    log('load real frozen slices (A-class)')
    slices = load_frozen_slices(bundle)
    log(f'frozen slices={len(slices)}')
    matched = match_slices(comps, slices)
    a_class = sum(1 for c in comps if matched.get(c))

    log('resolve scenario variants (mockMatrix or built-in)')
    variants_resolved = resolve_variants(cfg)
    default_key = canonical_default_key(cfg)
    matrix_mode = variants_resolved[0][1] is not None
    log(f'variants={len(variants_resolved)} matrixMode={matrix_mode} '
        f'canonicalDefault={default_key}')

    manifest_units = []
    a_count = b_count = 0
    invis_count = 0
    adapter_rows = []
    for cid, comp in sorted(comps.items()):
        contracts = extract_source_contract(sp, comp)
        sl = matched.get(cid, [])
        dclass = (dyn['source'].get(cid, {}).get('classification') or
                  dyn['source'].get(cid.replace('comp:', ''), {}).get('classification')
                  or 'static')
        variants_out = []
        for v, axes in variants_resolved:
            # A 类：canonical default 优先用真实切片（若命中），其余分支在真实切片上派生或直接合成
            if v == default_key and sl:
                mock = {'data': sl[0]['data'],
                        'provenance': sl[0]['sliceId'], 'fromFrozen': True}
                a_count += 1
            elif axes is not None:
                sm = apply_axes(cid, comp, contracts, axes)
                mock = {'data': sm['data'], 'provenance': sm['provenance'],
                        'fromFrozen': False}
                b_count += 1
            else:
                sm = synth_mock(cid, comp, contracts, v)
                mock = {'data': sm['data'], 'provenance': sm['provenance'],
                        'fromFrozen': False}
                b_count += 1
            # 矩阵口径：variant 携带轴取值（评分/报告按 dataState 分账的依据）
            if axes is not None:
                mock['axes'] = axes
            # 不可见组件强制标注来源
            if comp.get('needsSyntheticInvisible') and not mock['fromFrozen']:
                mock['provenance'] = 'synthetic·不可见:' + mock['provenance']
                invis_count += 1
            injection = {
                'mode': 'direct-injection',
                'sourceHost': cfg['ends']['source'].get('probeRoot'), 'targetHost': cfg['ends']['target'].get('probeRoot'),
                'componentId': cid, 'variant': v,
                'sameDataHash': sha(mock['data']),
                'failClosed': True,
            }
            bd = {
                'scenarioId': f'{cid}/{v}', 'componentId': cid, 'variant': v,
                'granularity': 'component', 'dynamicClass': dclass,
                'correspondence': comp['correspondence'],
                'mock': mock, 'injectionSpec': injection,
                'coverageStatus': {
                    'generated': True, 'bothEndsTriggered': False,
                    'verified': False, 'passFail': 'PENDING',
                    'pendingReason': '待 P2 双端隔离宿主注入渲染回执回填',
                },
                'sourceEvidence': (comp.get('sourceEntry') or comp.get('sourceDir')),
            }
            safe = re.sub(r'[^A-Za-z0-9_.-]', '_', cid)
            dump(os.path.join(bundles_dir, safe, f'{v}.json'), bd)
            variants_out.append({'variant': v, 'scenarioId': bd['scenarioId'],
                                 'provenance': mock['provenance'],
                                 'fromFrozen': mock['fromFrozen'],
                                 'mockHash': injection['sameDataHash']})
            if v == default_key:
                adapter_rows.append({
                    'componentId': cid, 'normalizedMockHash': injection['sameDataHash'],
                    **{side + 'Input': {cfg['ends'][side].get('inputKey', 'data'): mock['data'],
                                        'framework': cfg['ends'][side].get('framework')}
                       for side in ('source', 'target')},
                    'mapping': '使用各端声明的输入字段传递同一份数据',
                    'contractAligned': comp['correspondence'] == 'aligned',
                })
        # 事件结果 mock（源码事件处理器全集合，刷新/下拉/scroll 必含）
        ev_out = []
        comp_events = (events['byComponent'].get(cid, {}).get('handlers', []))
        ev_names = list(dict.fromkeys([e['name'] for e in comp_events])) or EVENT_KINDS[:3]
        for m in ('refresh', 'pull-down', 'scroll'):
            if m not in ev_names:
                ev_names.append(m)
        for e in ev_names:
            erm = event_result_mock(cid, comp, sl, e)
            safe_e = re.sub(r'[^A-Za-z0-9_.-]', '_', e)
            dump(os.path.join(ev_dir, re.sub(r'[^A-Za-z0-9_.-]', '_', cid),
                              f'{safe_e}.json'),
                 {'componentId': cid, 'event': e, 'eventResult': erm,
                  'failClosed': True, 'note': '事件结果数据来自保留 mock 集，绝不打实时网关'})
            ev_out.append({'event': e, 'provenance': erm['provenance'],
                           'fromFrozen': erm['fromFrozen']})
        manifest_units.append({
            'componentId': cid, 'sources': comp['sources'],
            'correspondence': comp['correspondence'], 'status': comp['status'],
            'invisible': comp['invisible'], 'dynamicClass': dclass,
            'eventHandlerCount': comp.get('eventHandlerCount', 0),
            'frozenSliceMatches': len(sl),
            'variants': variants_out, 'eventResults': ev_out,
            'sourceEvidence': comp.get('sourceEntry') or comp.get('sourceDir'),
        })

    dump(os.path.join(ms, 'schema-adapters.json'), {
        'method': 'schema/format 适配对齐层', 'rowCount': len(adapter_rows),
        'rows': adapter_rows,
        'note': '同一份归一化 mock 映射为两套框架各自输入；契约实质不同者标不可直接对齐，不漂白',
    })

    manifest = {
        'version': 1, 'round': cfg['run'].get('id'), 'paradigm': 'isolated-component-mock-injection',
        'denominatorLabel': '无人工输入·程序分析分母',
        'sameData': True, 'failClosed': True, 'directInjection': True,
        'frozenBundle': bundle,
        'matrixMode': matrix_mode,
        'axesMode': matrix_mode,
        'counts': {
            'components': len(comps),
            'variantsPerComponent': len(variants_resolved),
            'totalScenarioBundles': len(comps) * len(variants_resolved),
            'aClassFrozenSlices': a_count,
            'bClassSynthetic': b_count,
            'invisibleSyntheticScenarios': invis_count,
            'frozenSlicePool': len(slices),
            'componentsWithFrozenMatch': a_class,
            'eventResultFiles': sum(len(u['eventResults']) for u in manifest_units),
        },
        'provenancePolicy': {
            'A': 'frozen:<requestId>#<jsonPath> —— 冻结包真实响应切片（真实业务数据）',
            'B': 'synthetic:<file>:<branch> —— 组件源码 prop/分支合成（可加载输入）',
            'invisible': 'synthetic·不可见 —— 默认态未渲染/条件分支组件，视觉结论单列',
            'eventResults': '刷新/下拉/scroll 结果数据来自保留 mock 集（fail-closed，无实时数据）',
        },
        'coverageStats': {
            'generated': len(comps) * len(variants_resolved),
            'bothEndsTriggered': 0, 'verified': 0,
            'pass': 0, 'fail': 0, 'pending': len(comps) * len(variants_resolved),
            'note': '已生成/双端已触发/已验证/通过失败 分别统计；'
                    '缺输入/能力/环境的有效分支继续留在分母，不能用 JSON 有效代表全覆盖；'
                    '矩阵口径下分母 = 组件数 × 轴组合数（全笛卡尔，剔除须带源码理由留痕）；'
                    '运行时回执由 P2 回填，未回填者均为 PENDING',
        },
        'units': manifest_units,
    }
    dump(os.path.join(ms, 'manifest.json'), manifest)
    print(json.dumps(manifest['counts'], ensure_ascii=False))
    print(json.dumps(manifest['coverageStats'], ensure_ascii=False))


if __name__ == '__main__':
    main()
