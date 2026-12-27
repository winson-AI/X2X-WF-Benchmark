#!/usr/bin/env python3
"""功能迁移评估的确定性抽取/契约库（被 static_alignment_round.py 调用）。

- 分母：源端 feature 文件（组件 index.tsx / 页面入口 / hooks / request / utils / common）
- 枚举：同一确定性抽取器的三种独立视角（top-down / bottom-up / taxonomy），
  三份 feature-contract 过 enumeration_gate；分母取三视角交集（共识核心）。
- P2：按目标端目录/文件结构做确定性匹配，三种宽严规则作为 K=3 判定 pass。
- 显式断言：每条 TC 都由当轮证据直接给出 pass/fail，不再用 result=null 交给 gating。
- 埋点：三通道（literal/callsite/params）证据在 alignment_instruments.py，这里只做合成。

本模块不读取任何既有评估目录；输出目录由编排器负责新建。
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

SKILL = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SKILL)
import feature_identity as FI          # noqa: E402
import enumeration_gate as EG         # noqa: E402
import measurement_lock as ML         # noqa: E402

CODE_EXTENSIONS = ('.ts', '.tsx', '.js', '.jsx', '.mjs', '.vue', '.html', '.kt',
                   '.java', '.swift', '.ets', '.dart', '.py')


def log(m):
    print(f'[gen-round] {m}', file=sys.stderr)


def die(m):
    print(f'[gen-round] FAIL {m}', file=sys.stderr)
    sys.exit(2)


def sha_of(obj):
    return ML.sha256_obj(obj)


def rel_files(root, prefix='src'):
    out = []
    base = os.path.join(root, prefix)
    for b, dirs, files in os.walk(base):
        dirs[:] = sorted(d for d in dirs if d not in ('.git', 'node_modules', 'dist', 'pack'))
        for f in sorted(files):
            out.append(os.path.relpath(os.path.join(b, f), root).replace(os.sep, '/'))
    return out


def humanize(name):
    parts = re.findall(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+', name)
    return ' '.join(p.lower() for p in parts) if parts else name


def module_of(path, module_map):
    for prefix, mod in module_map:
        if path.startswith(prefix):
            return mod
    return 'CORE'


def feature_files(root, kind='source'):
    """Use the same discovery rules for both roles."""
    return [p for p in rel_files(root, 'src' if os.path.isdir(os.path.join(root, 'src')) else '')
            if p.endswith(CODE_EXTENSIONS) and not p.endswith('.d.ts')]


def target_dirs(root):
    return sorted({os.path.dirname(p) for p in feature_files(root)})


def dsegs(path):
    if '.' in path.rsplit('/', 1)[-1]:
        path = path.rsplit('/', 1)[0]
    return [s.lower() for s in path.split('/')
            if s and s not in ('src', 'components', 'base', 'pages')]


def match_target(src_path, tdirs, policy):
    ss = dsegs(src_path)
    pairs = [(d, dsegs(d)) for d in tdirs]
    for d, ts in pairs:
        if ts == ss:
            return 'full', d, 'exact-path'
    if policy != 'strict':
        for d, ts in pairs:
            if len(ss) >= 2 and ts[-2:] == ss[-2:]:
                return 'full', d, 'two-segment'
        for d, ts in pairs:
            if ss and ts and ss[-1] == ts[-1]:
                return 'full', d, 'basename'
    best = (0.0, None)
    for d, ts in pairs:
        a, b = set(ss), set(ts)
        j = len(a & b) / len(a | b) if (a | b) else 0.0
        if j > best[0]:
            best = (j, d)
    if policy == 'lenient' and best[1] and best[0] >= 0.6:
        bs = dict(pairs)[best[1]]
        # 宽松规则只能在“同名叶子目录”或“目标端更深且包含源端全部目录段”时判
        # full。目标端若只是源端的父目录/共享目录，该目录里第一个 TS 文件不是
        # 子组件的实现证据；这种“父目录升级”会把 part 误判成 full，是边界 κ 的
        # 主要系统性分歧源（见 scripts/boundary_diagnostics.py）。父目录匹配最多给 part。
        leaf_ok = bool(bs) and bool(ss) and bs[-1] == ss[-1]
        deeper_ok = (bool(bs) and bool(ss) and len(bs) >= len(ss)
                     and set(ss) <= set(bs))
        if leaf_ok or deeper_ok:
            return 'full', best[1], f'lenient-token-full={best[0]:.2f}'
        return 'part', best[1], f'lenient-parent-part={best[0]:.2f}'
    thr = {'strict': 0.65, 'balanced': 0.5, 'lenient': 0.4}[policy]
    if best[1] and best[0] >= thr:
        return 'part', best[1], f'token-overlap={best[0]:.2f}'
    return 'none', None, 'no-structural-match'


def first_code(tdir, target_root):
    p = os.path.join(target_root, tdir)
    for b, dirs, files in os.walk(p):
        dirs[:] = sorted(dirs)
        for f in sorted(files):
            if f.endswith(CODE_EXTENSIONS):
                return os.path.relpath(os.path.join(b, f), target_root).replace(os.sep, '/')
    return None


def status_for(path, tdirs, policy, target_root):
    st, d, why = match_target(path, tdirs, policy)
    if st in ('full', 'part') and d:
        ts = first_code(d, target_root)
        return st, (f'{ts}:1' if ts else None), why
    return st, None, why


def infer_trigger_observable(path, name):
    if '/pages/' in path and path.endswith(('index.tsx', 'index.ts')):
        return 'route', 'ui'
    if '/request/' in path or 'request' in name.lower():
        return 'network', 'request'
    if 'track' in path.lower() or 'mta' in path.lower():
        return 'state', 'tracking'
    if name.startswith('use'):
        return 'mount', 'state'
    if '/components/' in path:
        return 'mount', 'ui'
    return 'other', 'state'


def assign_ids(items, variant):
    if variant == 'reverse':
        key = lambda x: (x['symbol'].lower(), x['path'], x['module'])
    elif variant == 'module':
        key = lambda x: (x['module'], x['symbol'][::-1].lower(), x['path'])
    else:
        key = lambda x: (x['path'], x['symbol'], x['module'])
    ordered = sorted(items, key=key)
    seq = {}
    for it in ordered:
        m = it['module']
        seq[m] = seq.get(m, 0) + 1
        it['id'] = f'FP-{m}-{seq[m]:03d}'
    return items


def build_universe(src_root, module_map, variant):
    items = []
    for p in feature_files(src_root, 'source'):
        sym = p.rsplit('/', 1)[-1].split('.')[0]
        if sym == 'index':
            sym = p.rsplit('/', 2)[-2]
        trig, obs = infer_trigger_observable(p, sym)
        items.append({
            'id': None,
            'module': module_of(p, module_map),
            'title': humanize(sym),
            'symbol': sym,
            'path': p,
            'sourceEvidence': f'{p}:1',
            'trigger': trig,
            'observable': obs,
            'acceptance': f'{humanize(sym)} {"reachable" if trig == "route" else "renders and behaves"}',
        })
    return assign_ids(items, variant)


def contract_rows(items):
    return FI.build_contract(items, 'fp')


def write_jsonl(path, rows, header=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        if header:
            f.write(json.dumps(header, ensure_ascii=False) + '\n')
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')


def views_of(items):
    top, bottom, tax = [], [], []
    for it in items:
        p = it['path']
        kind = it.get('kind')
        if (kind in ('page', 'page-capability', 'component')
                or '/pages/' in p or it.get('_importRefs', 0) > 0):
            top.append(it)
        if (it.get('_refs', 0) > 0 or it.get('_importRefs', 0) > 0
                or it.get('_wired') or it.get('behaviorAnchors')):
            bottom.append(it)
        cat = taxonomy(it)
        if cat != 'internal':
            tax.append(it)
    return {'top-down': top, 'bottom-up': bottom, 'taxonomy': tax}


KIND_TAXONOMY = {
    'page': 'page', 'page-capability': 'state', 'component': 'ui',
    'hook': 'state', 'request': 'network', 'util': 'util', 'common': 'bridge',
}


def taxonomy(it):
    kind = it.get('kind')
    if kind in KIND_TAXONOMY:
        return KIND_TAXONOMY[kind]
    p = it['path'].lower()
    n = it['symbol'].lower()
    if '/pages/' in p:
        return 'page'
    if 'feeds' in p or 'feed' in n or 'card' in n:
        return 'feed'
    if 'nav' in p or 'navbar' in n:
        return 'nav'
    if 'track' in p or 'mta' in p or n.startswith('report'):
        return 'tracking'
    if '/request/' in p or 'request' in n:
        return 'network'
    if n.startswith('use') or '/hooks/' in p:
        return 'state'
    if 'bridge' in p or 'container' in n:
        return 'bridge'
    if '/utils/' in p or 'util' in n or 'format' in n:
        return 'util'
    return 'internal'


def attach_census_refs(items, census_rows):
    idx = {}
    for r in census_rows:
        if r.get('path'):
            idx.setdefault(r['path'], []).append(r)
    for it in items:
        rs = idx.get(it['path'], [])
        it['_refs'] = sum((r.get('strongRefs') or 0) for r in rs)
        it['_importRefs'] = sum((r.get('importRefs') or 0) for r in rs)
        it['_wired'] = any(r.get('wired') for r in rs)
    return items


def judge_fp(it, tdirs, policy, target_root):
    st, ev, why = status_for(it['path'], tdirs, policy, target_root)
    row = dict(it)
    row['status'] = st
    row['targetEvidence'] = ev
    row['note'] = why
    return row


def run(cmd, log_path=None):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if log_path:
        with open(log_path, 'a', encoding='utf-8') as f:
            f.write('$ ' + ' '.join(cmd) + '\n' + r.stdout + r.stderr)
    if r.returncode != 0:
        die(f"命令失败({r.returncode}): {' '.join(cmd)}\n{r.stdout}\n{r.stderr}")
    return r.stdout


def sha_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def tree_hash(root, exclude_prefixes=()):
    h = hashlib.sha256()
    for p in rel_files(root):
        if any(p.startswith(x) for x in exclude_prefixes):
            continue
        h.update(p.encode('utf-8') + b'\0')
        with open(os.path.join(root, p), 'rb') as f:
            h.update(f.read())
        h.update(b'\0')
    return h.hexdigest()


def git_dirty(root):
    if not os.path.isdir(os.path.join(root, '.git')):
        return {'git': False, 'head': None, 'dirty': []}
    head = subprocess.run(['git', '-C', root, 'rev-parse', 'HEAD'],
                          capture_output=True, text=True).stdout.strip() or None
    out = subprocess.run(['git', '-C', root, 'status', '--porcelain'],
                         capture_output=True, text=True).stdout
    dirty = [ln[3:].strip() for ln in out.splitlines() if ln.strip()]
    return {'git': True, 'head': head, 'dirty': sorted(dirty)}


def _norm_paths(txt, out, src, tgt):
    txt = txt.replace(src, '{src}').replace(tgt, '{tgt}')
    return txt.replace(out, '{out}')


def norm_sha(path, out, src, tgt):
    txt = _norm_paths(open(path, encoding='utf-8', errors='replace').read(), out, src, tgt)
    return hashlib.sha256(txt.encode('utf-8')).hexdigest()


def norm_config_sha(path, out, src, tgt):
    obj = json.load(open(path, encoding='utf-8'))
    run = obj.get('run') or {}
    run.pop('id', None)
    run.pop('outputRoot', None)
    txt = _norm_paths(json.dumps(obj, ensure_ascii=False, sort_keys=True), out, src, tgt)
    return hashlib.sha256(txt.encode('utf-8')).hexdigest()


def write_manifest(out, round_name, variant, src, tgt, src_mods, tgt_mods,
                   proto, pass_metas, gate, adjudication):
    excluded = ['src/pages/probe/']
    judgemeta = [json.load(open(p, encoding='utf-8')) for p in pass_metas]
    judge_policy_digest = sha_of([
        {k: x.get(k) for k in ('model', 'promptHash', 'contextHash',
                               'temperature', 'passOrder', 'role', 'policy')}
        for x in judgemeta])
    inputs = {
        'sourceTreeHash': tree_hash(src, excluded),
        'targetTreeHash': tree_hash(tgt, excluded),
        'sourceGit': git_dirty(src),
        'targetGit': git_dirty(tgt),
        'excludedPaths': excluded,
        'moduleMapSourceSha256': sha_file(os.path.join(out, 'config/module-map-source.json')),
        'moduleMapTargetSha256': sha_file(os.path.join(out, 'config/module-map-target.json')),
        'p3ConfigSha256': norm_config_sha(os.path.join(out, 'config/p3-config.json'),
                                          out, src, tgt),
        'fullConfigSha256': norm_config_sha(os.path.join(out, 'config/full-config.json'),
                                            out, src, tgt),
        'protocolSha256': sha_file(proto),
        'judgePolicyDigest': judge_policy_digest,
        'contractVersion': 'mc-1', 'formulaVersion': 'mv-1',
        'identityVersion': 'fk-1', 'protocolVersion': 'mp-1',
    }
    round_id = sha_of(inputs)[:16]
    art = {}

    def art_sha(p):
        if p.endswith(('.json', '.jsonl', '.html', '.log', '.md', '.txt')):
            return norm_sha(p, out, src, tgt)
        return sha_file(p)

    for base, dirs, files in os.walk(out):
        dirs[:] = sorted(d for d in dirs if d not in ('__pycache__',))
        for f in sorted(files):
            p = os.path.join(base, f)
            rel = os.path.relpath(p, out).replace(os.sep, '/')
            if rel.startswith(('census/', 'enum/', 'passes/', 'rejudge/', 'functional/',
                               'config/')) or rel in ('round-summary.json',
                                                      'report-functional.html',
                                                      'run-manifest.json'):
                if rel == 'run-manifest.json':
                    continue
                art[rel] = art_sha(p)
    report_path = os.path.join(out, 'report-functional.html')
    if not os.path.exists(report_path):
        report_path = os.path.join(out, 'functional/report-functional.html')
    report_norm = None
    if os.path.exists(report_path):
        report_norm = norm_sha(report_path, out, src, tgt)
    m = json.load(open(os.path.join(out, 'functional/migration-eval.json'), encoding='utf-8'))
    lock = ((m.get('measurement') or {}).get('lock') or {})
    fk_sets, decisions = {}, {}
    for kind, field in (('fp', 'status'), ('tc', 'result'), ('trk', 'status')):
        rows = [json.loads(ln) for ln in open(
            os.path.join(out, f'rejudge/{kind}.final.jsonl'), encoding='utf-8') if ln.strip()]
        pairs = [(r.get('featureKey') or FI.feature_key(r, kind), r.get(field))
                 for r in rows]
        fk_sets[kind] = sorted({k for k, _ in pairs})
        decisions[kind] = sorted((k, str(v)) for k, v in pairs)
    identity_digest = sha_of({k: sha_of(v) for k, v in fk_sets.items()})
    decision_digest = sha_of({k: sha_of(v) for k, v in decisions.items()})
    content = {
        'denominator': {k: (v or {}).get('count')
                        for k, v in (lock.get('denominator') or {}).items()},
        'identityDigest': identity_digest,
        'decisionDigest': decision_digest,
        'featureCoverage': {k: m['featureCoverage'].get(k) for k in
                            ('denominator', 'full', 'part', 'none', 'ratioStrict', 'ratioLoose')},
        'behaviorEquivalence': {k: m['behaviorEquivalence'].get(k) for k in
                                ('denominator', 'ratio', 'autoDerived')},
        'trackingParity': {k: m['trackingParity'].get(k) for k in
                           ('denominator', 'equivalent', 'partial', 'missing',
                            'ratioStrict', 'ratioLoose')},
        'metricEnvelope': {k: m.get('metricEnvelope', {}).get(k) for k in
                           ('featureCoverage', 'behaviorEquivalence', 'trackingAccuracy',
                            'reliability')},
        'gate': {k: gate.get(k) for k in ('verdict', 'blockers', 'warnings')},
        'gateMetrics': {k: (gate.get('metrics') or {}).get(k) for k in
                        ('counts', 'unionKeys', 'unmatchedMass', 'meanJaccard',
                         'minPairJaccard', 'moduleCountCv', 'mergeSplitRate',
                         'moduleDisagreement')},
        'adjudication': {k: adjudication.get(k) for k in
                         ('decision', 'intersection', 'excluded', 'releaseEligible')},
        'judgeMeta': [{k: x.get(k) for k in ('model', 'promptHash', 'contextHash',
                                             'temperature', 'passOrder', 'role', 'policy')}
                      for x in judgemeta],
    }
    manifest = {
        'schema': 'round-manifest-1',
        'roundId': round_id,
        'roundName': round_name,
        'variant': variant,
        'contractVersions': {'measurement': 'mc-1', 'formula': 'mv-1',
                             'protocol': 'mp-1', 'identity': 'fk-1'},
        'inputs': inputs,
        'artifacts': art,
        'contentDigest': sha_of(content),
        'identityDigest': identity_digest,
        'decisionDigest': decision_digest,
        'reportNormalizedSha256': report_norm,
        'judgeMeta': judgemeta,
        'gateVerdict': gate.get('verdict'),
        'releaseEligible': adjudication.get('releaseEligible') and gate.get('verdict') == 'PASS',
    }
    manifest['manifestDigest'] = sha_of(manifest)
    with open(os.path.join(out, 'run-manifest.json'), 'w', encoding='utf-8') as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1, sort_keys=True)
    return manifest


# ─────────────────── 显式断言：把 gating 推断替换为可回查判定 ───────────────────
# 设计：每条 TC 都带显式 result（pass/fail）与目标端证据，不再用 result=null
# 交给 gating 推断。三个 pass 使用同一 claim、不同证据通道/严格度，κ 才有意义。

SRC_SCOPE_TC = ('src/',)          # 默认全部源端产品代码；调用方可传更窄范围


def build_trk_base(inventory, module_map, source_scope=None):
    """埋点分母：只取指定源端范围内有源码锚点的埋点。"""
    scope = tuple(source_scope or SRC_SCOPE_TC)
    trk = inventory['categories']['tracking']['source']
    out = []
    for i, (sid, anchors) in enumerate(sorted(trk.items()), 1):
        sa = [a for a in anchors if a.split(':')[0].startswith(scope)]
        if not sa:
            continue
        path = sa[0].split(':')[0]
        out.append({
            'id': f'TRK-{i:03d}', 'name': sid, 'group': module_of(path, module_map),
            'source': sa[0], 'target': None, 'status': None,
            'dimensions': {'call': None, 'id': None, 'params': None},
            'note': '待三通道显式判定',
        })
    return out


def combine_trk(base, status_by_id, policy):
    """把三通道证据合成一条显式状态（ok/part/miss），不猜前缀、不猜相似。"""
    out = []
    for row in base:
        ev = status_by_id.get(row['id']) or {}
        lit = ev.get('literal') == 'ok'
        call = ev.get('callsite') == 'ok'
        par = ev.get('params') == 'ok'
        if policy == 'strict':
            st = 'ok' if (lit and call and par) else ('part' if lit else 'miss')
        elif policy == 'balanced':
            st = 'ok' if (lit and call) else ('part' if lit else 'miss')
        else:
            st = 'ok' if lit else ('part' if (call or par) else 'miss')
        # miss 没有目标端证据：不能把源端锚点回填到 target（否则快照会把它当目标端漂移）
        best = ev.get('_evidence') if st != 'miss' else None
        out.append({**row, 'status': st, 'target': best,
                    'dimensions': {'call': call, 'id': lit, 'params': par},
                    'note': f'{policy}:literal={lit},callsite={call},params={par}'})
    return out


def _txt(idx, rel):
    return idx.text.get(rel) or []


def event_present(eid, idx, policy):
    """交互事件是否存在：严格=同名处理器；平衡=绑定语法；宽松=任意字面量。"""
    rx_name = re.compile(r'\b' + re.escape(eid) + r'\b')
    if policy == 'strict':
        pat = re.compile(r'\b' + re.escape(eid) + r'\s*[:(=]')
        hits = idx.grep(pat)
    elif policy == 'balanced':
        pat = re.compile(r'(?:bind|catch|on)[A-Za-z]*\s*[=:]\s*["\']?' + re.escape(eid)
                         + r'|' + re.escape(eid) + r'\s*[:(=]')
        hits = idx.grep(pat)
    else:
        hits = idx.grep(rx_name)
    if not hits:
        return 'fail', None, 'event-absent'
    rel, no, _ = hits[0]
    return 'pass', f'{rel}:{no} ' + (idx.text.get(rel, [''])[no - 1].strip().split() or [''])[0], 'event-present'


def network_present(fid, idx, tgt_net, policy):
    """网络接口是否存在：严格=请求层；平衡=src 任一处；宽松=含测试/产物。"""
    if policy == 'strict':
        hits = [h for h in idx.grep(re.escape(fid))
                if h[0].startswith(('src/request/', 'src/utils/'))]
    elif policy == 'balanced':
        hits = idx.grep(re.escape(fid))
    else:
        hits = idx.grep(re.escape(fid)) or ([('inventory.target', 1, '')] if fid in tgt_net else [])
    if not hits:
        return 'fail', None, 'functionId-absent'
    rel, no, _ = hits[0]
    tok = ((idx.text.get(rel, [''])[no - 1].strip().split() or [''])[0]
           if idx.text.get(rel) else fid)
    return 'pass', f'{rel}:{no} {tok}'.strip(), 'functionId-present'


def build_tc_explicit(fp_rows, inventory, idx, policy, trk_rows):
    """每个 FP / 事件 / 接口 / 埋点一条显式用例；result 由当轮证据直接判定。

    身份稳定性：`note` 只写策略无关的断言说明，策略/判定细节放 `detail`；
    `symbolId`/`anchors`/`sourceEvidence` 均取源端稳定锚点。否则同一条用例在
    不同 pass 保留的代表行（如 strict 的 status=none 与 balanced 的 status=part）
    会得到不同 featureKey，跨 ID 编排复算时表现为伪“漂移”。
    """
    tcs = []
    seq = {}
    for fp in sorted(fp_rows, key=lambda x: x['id']):
        m = fp['module']
        seq[m] = seq.get(m, 0) + 1
        ok = fp.get('status') == 'full'
        tcs.append({
            'id': f'TC-{m}-A{seq[m]:02d}',
            'module': m,
            'symbolId': f"fp:{fp['path']}",
            'anchors': [fp['path']],
            'sourceEvidence': fp.get('sourceEvidence') or f"{fp['path']}:1",
            'title': f'{m} {fp["title"]} · 功能语义断言',
            'type': '正常', 'fps': [fp['id']],
            'result': 'pass' if ok else 'fail',
            'evidence': fp.get('targetEvidence'),
            'note': '显式断言：目标端功能语义状态见 result，证据见 evidence',
            'detail': f'（{policy}）目标端功能语义状态={fp.get("status")}；'
                      f'证据 {fp.get("targetEvidence") or "无"}',
        })
    # 路由
    routes = inventory['categories']['routes']
    tgt_routes = routes['target']
    for i, (rid, anchors) in enumerate(sorted(routes['source'].items()), 1):
        src_file = anchors[0].split(':')[0]
        frow = next((f for f in fp_rows if f['path'] == src_file), None)
        if not frow:
            continue
        present = rid in tgt_routes or rid.split('/')[-1] in tgt_routes
        tcs.append({'id': f'TC-ROUTE-{i:03d}', 'module': frow['module'],
                    'symbolId': f'route:{rid}', 'anchors': [src_file],
                    'sourceEvidence': anchors[0],
                    'title': f'route {rid}',
                    'type': '正常', 'fps': [frow['id']],
                    'result': 'pass' if present else 'fail',
                    'evidence': (tgt_routes.get(rid) or [None])[0],
                    'note': '显式断言：目标端路由存在性'})
    # 网络
    net = inventory['categories']['network']
    for i, (fid, anchors) in enumerate(sorted(net['source'].items()), 1):
        src_file = anchors[0].split(':')[0]
        frow = next((f for f in fp_rows if f['path'] == src_file), None)
        if not frow:
            continue
        res, ev, why = network_present(fid, idx, net['target'], policy)
        tcs.append({'id': f'TC-NET-{i:03d}', 'module': frow['module'],
                    'symbolId': f'network:{fid}', 'anchors': [src_file],
                    'sourceEvidence': anchors[0],
                    'title': f'network {fid}', 'type': '正常',
                    'fps': [frow['id']], 'result': res, 'evidence': ev,
                    'note': '显式断言：目标端网络能力',
                    'detail': f'（{policy}）{why}'})
    # 事件
    ev = inventory['categories']['events']
    for i, (eid, anchors) in enumerate(sorted(ev['source'].items()), 1):
        src_file = anchors[0].split(':')[0]
        frow = next((f for f in fp_rows if f['path'] == src_file), None)
        if not frow:
            continue
        res, evd, why = event_present(eid, idx, policy)
        tcs.append({'id': f'TC-EVT-{i:03d}', 'module': frow['module'],
                    'symbolId': f'event:{eid}', 'anchors': [src_file],
                    'sourceEvidence': anchors[0],
                    'title': f'event {eid}', 'type': '正常',
                    'fps': [frow['id']], 'result': res, 'evidence': evd,
                    'note': '显式断言：目标端事件能力',
                    'detail': f'（{policy}）{why}'})
    # 埋点
    for i, row in enumerate(sorted(trk_rows, key=lambda x: x['id']), 1):
        ok = row.get('status') == 'ok'
        src_file = (row.get('source') or '').split(':')[0]
        # 埋点必须挂到其所在组件的功能点（C1/C4 要求 fps 非空且可解析）
        frow = next((f for f in fp_rows if f['path'] == src_file), None)
        if frow is None:
            d = src_file.rsplit('/', 1)[0]
            while frow is None and d.count('/') >= 2:
                cands = [f for f in fp_rows if f['path'].startswith(d + '/')]
                if cands:
                    frow = min(cands, key=lambda f: len(f['path']))
                d = d.rsplit('/', 1)[0]
        tcs.append({'id': f'TC-TRK-{i:03d}',
                    'module': row.get('group') or (frow or {}).get('module') or 'CORE',
                    'symbolId': f'tracking:{row["name"]}', 'anchors': [src_file],
                    'sourceEvidence': row.get('source') or f'{src_file}:1',
                    'title': f'埋点 {row["name"]}', 'type': '正常',
                    'fps': [frow['id']] if frow else [], 'result': 'pass' if ok else 'fail',
                    'evidence': row.get('target'),
                    'note': '显式断言：埋点三通道状态见 result，证据见 evidence',
                    'detail': f'（{policy}）埋点状态={row.get("status")}'
                              f'（call/id/params）'})
    return tcs


# ─────────────────────────── 自检 ───────────────────────────

def _self_test():
    """确定性抽取/显式断言的结构自检（不依赖真实工程）。"""
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        tgt = os.path.join(td, 'tgt')
        os.makedirs(os.path.join(tgt, 'src/pages/p/components/Alpha'), exist_ok=True)
        open(os.path.join(tgt, 'src/pages/p/components/Alpha/index.ts'),
             'w').write('Component({})\n')
        tdirs = target_dirs(tgt)
        assert match_target('src/pages/p/components/Alpha/index.tsx',
                            tdirs, 'strict')[0] == 'full'
        assert match_target('src/pages/p/components/Beta/index.tsx',
                            tdirs, 'strict')[0] == 'none'
        assert status_for('src/pages/p/components/other/Alpha/index.tsx',
                          tdirs, 'strict', tgt)[0] != 'full'

        # 宽松 pass 的反例：目标端只是源端的父目录（父目录里第一个 TS 不是子组件
        # 实现）。父目录不能证明子组件已实现。
        os.makedirs(os.path.join(tgt, 'src/pages/p/components/parent/Alpha'),
                    exist_ok=True)
        open(os.path.join(tgt, 'src/pages/p/components/parent/Alpha/index.ts'),
             'w').write('Component({})\n')
        # 正例：目标端更深且包含源端全部目录段，宽松 pass 仍可判 full。
        os.makedirs(os.path.join(tgt, 'src/pages/p/components/Feature/Sub/Inner'),
                    exist_ok=True)
        open(os.path.join(tgt, 'src/pages/p/components/Feature/Sub/Inner/index.ts'),
             'w').write('Component({})\n')
        tdirs2 = target_dirs(tgt)
        st, _, why = match_target(
            'src/pages/p/components/parent/Alpha/Child/index.tsx', tdirs2, 'lenient')
        assert st == 'part' and why.startswith('lenient-parent-part'), (st, why)
        st, _, why = match_target(
            'src/pages/p/components/Feature/Sub/index.tsx', tdirs2, 'lenient')
        assert st == 'full' and why.startswith('lenient-token-full'), (st, why)

        fp = [{'id': 'FP-M-001', 'module': 'M', 'title': 'Alpha',
               'symbol': 'Alpha', 'path': 'src/pages/p/components/Alpha/index.tsx',
               'status': 'full', 'targetEvidence': 'src/pages/p/components/Alpha/index.ts:1 Component'}]
        trk = [{'id': 'TRK-001', 'name': 'a.b.c', 'group': 'M',
                'source': 'src/pages/p/components/Alpha/tracking.ts:3 track(',
                'status': 'ok', 'target': 'src/pages/p/components/Alpha/tracking.ts:3 track('}]
        inv = {'categories': {k: {'source': {}, 'target': {}} for k in
                              ('routes', 'network', 'events')}}
        tcs = build_tc_explicit(fp, inv, None, 'strict', trk)
        assert tcs and all(t.get('fps') and t.get('result') in ('pass', 'fail')
                           for t in tcs), tcs
        assert next(t for t in tcs if t['id'] == 'TC-TRK-001')['fps'] == ['FP-M-001']

        base = [{'id': 'TRK-001', 'name': 'a.b.c', 'group': 'M',
                 'source': 'src/pages/p/components/Alpha/tracking.ts:3 track('}]
        miss = combine_trk(base, {'TRK-001': {'literal': 'miss', 'callsite': 'miss',
                                              'params': 'miss', '_evidence': None}}, 'strict')
        assert miss[0]['status'] == 'miss' and miss[0]['target'] is None, miss[0]
        ok = combine_trk(base, {'TRK-001': {'literal': 'ok', 'callsite': 'ok',
                                            'params': 'ok', '_evidence': 'x.ts:3 track('}},
                         'strict')
        assert ok[0]['status'] == 'ok' and ok[0]['target'] == 'x.ts:3 track('
        assert ok[0]['dimensions'] == {'call': True, 'id': True, 'params': True}
    print('[static-alignment] SELF-TEST PASS（语义判定/平台排除/显式 TC/三通道合成）')
    return 0


if __name__ == '__main__':
    import sys
    if '--self-test' in sys.argv:
        sys.exit(_self_test())
    print('static_alignment.py 是库模块；请用 static_alignment_round.py --out <新目录> 执行一轮')
