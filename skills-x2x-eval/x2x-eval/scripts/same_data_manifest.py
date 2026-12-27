#!/usr/bin/env python3
"""按页面核对冻结包的输入身份、响应摘要和归一化规则。

dataContract.sameDataCheck 声明输入文件。可选核对内嵌状态表、部署回执和入口产物摘要。
未执行的项目在回执单列。检查不符时返回退出码 2。
产物：receipts/same-data-manifest.json。
用法：python3 same_data_manifest.py --config eval-config.json [--out <path>] [--self-test]
"""
import argparse
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import live_capture_lib as L  # noqa: E402

DEFAULTS = {
    'frozenBundlePattern': 'recordings/<stateId>/frozen-bundle',
    'freezeSummaryReceipt': 'receipts/freeze-summary.json',
    'sourceFrozenModule': None,          # 缺省不检（披露 SKIPPED）
    'sourceDevpackReceipt': None,        # 缺省不检（披露 SKIPPED）
    'targetPreparePattern': 'receipts/target-replay-prepare-<stateId>.json',
    'targetInstallTailReceipt': None,    # 缺省不检（披露 SKIPPED）
    'normalizationsFile': None,          # 可选第三方规则锚（冻结包为准）
}


def sha_file(p):
    with open(p, 'rb') as f:
        return hashlib.sha256(f.read()).hexdigest()


def _load(p):
    with open(p, encoding='utf-8') as f:
        return json.load(f)


def _rel(art, p):
    p = str(p)
    return p if os.path.isabs(p) else os.path.join(art, p)


def _norm_page(p):
    """统一页面目录键：剥 'dist/' 前缀与结尾 '/index'（launchTemplate 提取值与安装回执 pageDir 对齐）。"""
    p = str(p)
    if p.startswith('dist/'):
        p = p[5:]
    if p.endswith('/index'):
        p = p[:-6]
    return p


def page_states(cfg):
    return [dict(s, id=s.get('id') or s.get('state')) for s in cfg.get('stateMatrix', [])
            if s.get('unit') == 'page' or s.get('kind') == 'page'
            or str(s.get('id', '')).startswith('page:')]


def check(cfg, cfg_path, out_path):
    paths = L.RoundPaths(cfg, cfg_path)
    art = paths.art
    sd = dict(DEFAULTS)
    sd.update((cfg.get('dataContract') or {}).get('sameDataCheck') or {})
    states = page_states(cfg)
    if not states:
        return {'contract': 'same-data-manifest-v1', 'roundId': paths.run_id, 'states': [],
                'skipped': [{'reason': 'NO_PAGE_STATES', 'detail': 'stateMatrix 无 kind=page 态（组件轮）'}],
                'pass': True, 'note': '页面回放通道不适用：无页面态，回执留空通过'}
    skipped = []
    fs = _load(_rel(art, sd['freezeSummaryReceipt'])) if sd['freezeSummaryReceipt'] \
        and os.path.isfile(_rel(art, sd['freezeSummaryReceipt'])) else None
    if fs is None:
        skipped.append({'reason': 'FREEZE_SUMMARY_MISSING', 'path': sd['freezeSummaryReceipt']})
    src_ts = open(_rel(art, sd['sourceFrozenModule']), encoding='utf-8').read() \
        if sd['sourceFrozenModule'] and os.path.isfile(_rel(art, sd['sourceFrozenModule'])) else None
    if src_ts is None and sd['sourceFrozenModule']:
        skipped.append({'reason': 'SOURCE_MODULE_MISSING', 'path': sd['sourceFrozenModule']})
    dep = None
    if sd['sourceDevpackReceipt'] and os.path.isfile(_rel(art, sd['sourceDevpackReceipt'])):
        dep = _load(_rel(art, sd['sourceDevpackReceipt']))
    elif sd['sourceDevpackReceipt']:
        skipped.append({'reason': 'SOURCE_DEVPACK_RECEIPT_MISSING', 'path': sd['sourceDevpackReceipt']})
    tail = None
    if sd['targetInstallTailReceipt'] and os.path.isfile(_rel(art, sd['targetInstallTailReceipt'])):
        tail = _load(_rel(art, sd['targetInstallTailReceipt']))
    elif sd['targetInstallTailReceipt']:
        skipped.append({'reason': 'INSTALL_TAIL_RECEIPT_MISSING', 'path': sd['targetInstallTailReceipt']})
    rules_anchor = _load(_rel(art, sd['normalizationsFile'])) if sd['normalizationsFile'] \
        and os.path.isfile(_rel(art, sd['normalizationsFile'])) else None
    src_states = {}
    if src_ts is not None:
        m = re.search(r'export const FROZEN_STATES[^=]*=\s*(\{.*?\});\n', src_ts, re.S)
        src_states = json.loads(src_ts) if src_ts.lstrip().startswith('{') else (json.loads(m.group(1)) if m else {})
    tail_sha = {}
    if tail:
        for r in (tail.get('rows') or []):
            if r.get('indexJsSha256') and r.get('pageDir'):
                tail_sha[_norm_page(str(r['pageDir']))] = r['indexJsSha256']
    page_dirs = sd.get('targetPageDirs') or {}
    tgt_root = ((cfg.get('dataContract') or {}).get('sameDataCheck') or {}).get('targetPageRoot')
    if not tgt_root:
        tgt_root = os.path.join((cfg.get('ends') or {}).get('target', {}).get('project') or '', 'dist')
    tgt_root = _rel(art, tgt_root)
    rows, ok = [], dep is None or (dep.get('status') == 'DEPLOYED' and dep.get('singleVersion') and dep.get('shaMatch'))
    if dep is None:
        skipped.append({'reason': 'SOURCE_DEVPACK_CHECK_SKIPPED', 'detail': '未声明或回执缺失，源端包完整性未核'})
    for st in states:
        sid = st['id']
        if not sid:
            rows.append({'stateId': None, 'pass': False, 'reason': 'STATE_ID_MISSING'})
            ok = False
            continue
        bd = _rel(art, sd['frozenBundlePattern'].replace('<stateId>', sid))
        bjp = os.path.join(bd, 'bundle.json')
        if not os.path.isfile(bjp):
            rows.append({'stateId': sid, 'pass': False, 'reason': 'BUNDLE_MISSING', 'path': bjp})
            ok = False
            continue
        b = _load(bjp)
        bsha = sha_file(bjp)
        n_req = sum(len(x['requests']) for x in b.get('states', []))
        row = {'stateId': sid, 'bundleSha256': bsha,
               'frozenRequests': n_req, 'normalizationsInBundle': b.get('normalizations'),
               'normalizationsEqualAnchor': (rules_anchor is None) or (b.get('normalizations') == rules_anchor)}
        fs_row = None
        if fs:
            fs_row = next((s for s in fs.get('states', []) if s.get('stateId') == sid), None)
        row['bundleShaMatchesFreezeSummary'] = (fs_row is None) or (bsha == fs_row.get('bundleSha256')) \
            if fs_row else None
        # B：源端内嵌
        if src_ts is not None:
            src_set = {(r['requestId'], r['sha']) for r in src_states.get(sid, [])}
            want_set = {(r['requestId'], r['response']['sha256']) for x in b['states'] for r in x['requests']}
            row['sourceEmbeddedRecords'] = len(src_set)
            row['sourceRecordsByteExact'] = src_set == want_set
        else:
            row['sourceRecordsByteExact'] = None
            row['sourceCheckSkipped'] = True
        # 核对回放准备结果和配置入口文件的实际摘要
        pp = _rel(art, sd['targetPreparePattern'].replace('<stateId>', sid))
        if os.path.isfile(pp):
            tp = _load(pp)
            row['targetPreparedRecords'] = (tp.get('config') or {}).get('records')
            row['targetRecordsMatch'] = row['targetPreparedRecords'] == n_req
            row['targetNormalizationsEqual'] = (tp.get('normalizations') or []) == (b.get('normalizations') or [])
            row['targetDataKey'] = (tp.get('config') or {}).get('dataKey')
            if tail and sid not in page_dirs:
                row['targetIndexJsMissing'] = '缺少 targetPageDirs 映射'
            if sid in page_dirs:
                idx = os.path.join(tgt_root, page_dirs[sid], sd.get('targetEntry', 'index.js'))
                if os.path.isfile(idx):
                    cur = sha_file(idx)
                    row['targetIndexJsSha256'] = cur
                    key = _norm_page(page_dirs[sid])
                    row['targetIndexJsUnchangedSinceInstallTail'] = \
                        cur == tail_sha.get(key) if tail else None
                else:
                    row['targetIndexJsMissing'] = idx
        else:
            row['targetPrepareMissing'] = pp
        checks = [row.get('normalizationsEqualAnchor'),
                  row.get('bundleShaMatchesFreezeSummary'), row.get('sourceRecordsByteExact'),
                  row.get('targetRecordsMatch'), row.get('targetNormalizationsEqual'),
                  row.get('targetIndexJsUnchangedSinceInstallTail')]
        hard = [c for c in checks if c is False]
        row['pass'] = not hard and not row.get('targetIndexJsMissing') and not row.get('targetPrepareMissing')
        ok = ok and row['pass']
        rows.append(row)
    out = {'contract': 'same-data-manifest-v1', 'roundId': paths.run_id,
           'sourceDevpack': ({k: dep.get(k) for k in ('version', 'packSha256', 'cacheSha256', 'status', 'singleVersion')}
                             if dep else None),
           'states': rows, 'skipped': skipped, 'pass': bool(ok),
           'semantics': 'pass 仅约束「已执行」的检查项（False 即失败）；None/SKIPPED 为未声明输入，'
                        '逐项披露于 skipped，不臆造通过。页面通道与 fixture 通道的 binding_proof 互补：'
                        '本回执覆盖页面级回放（冻结包↔源内嵌↔目标适配器三方），binding_proof 覆盖组件夹具。'}
    if out_path:
        L.receipt_write(_rel(art, out_path) if not os.path.isabs(str(out_path)) else out_path, out)
    return out


def _selftest():
    import tempfile
    failures = []
    tmp = tempfile.mkdtemp(prefix='sdm-')
    art = tmp
    os.makedirs(os.path.join(art, 'recordings', 'p1', 'frozen-bundle', 'bytes'), exist_ok=True)
    os.makedirs(os.path.join(art, 'receipts'), exist_ok=True)
    os.makedirs(os.path.join(art, 'ends'), exist_ok=True)
    bundle = {'readiness': 'READY', 'normalizations': [{'op': 'strip', 'path': 'parameters.appId'}],
              'states': [{'stateId': 'p1', 'requests': [
                  {'requestId': 'a' * 64, 'request': {'kind': 'sdk', 'parameters': {}},
                   'response': {'sha256': 'b' * 64, 'file': 'bytes/x', 'outcome': 'success'}}]}]}
    json.dump(bundle, open(os.path.join(art, 'recordings', 'p1', 'frozen-bundle', 'bundle.json'), 'w'))
    json.dump({'states': [{'stateId': 'p1', 'bundleSha256': sha_file(
        os.path.join(art, 'recordings', 'p1', 'frozen-bundle', 'bundle.json'))}]},
        open(os.path.join(art, 'receipts', 'freeze-summary.json'), 'w'))
    os.makedirs(os.path.join(art, 'work'), exist_ok=True)
    ts = ("export const FROZEN_STATES = " + json.dumps(
        {'p1': [{'requestId': 'a' * 64, 'sha': 'b' * 64}]}) + ";\n"
        "export const NORMALIZATIONS = " + json.dumps(bundle['normalizations']) + ";\n")
    open(os.path.join(art, 'work', 'frozen.ts'), 'w').write(ts)
    json.dump({'status': 'DEPLOYED', 'singleVersion': True, 'shaMatch': True, 'version': 'v1',
               'packSha256': 'p', 'cacheSha256': 'p'},
              open(os.path.join(art, 'receipts', 'devpack.json'), 'w'))
    json.dump({'config': {'records': 1, 'dataKey': 'dk'}, 'normalizations': bundle['normalizations']},
              open(os.path.join(art, 'receipts', 'target-replay-prepare-p1.json'), 'w'))
    json.dump({'rows': [{'stateId': 'p1', 'indexJsSha256': 'c' * 64}]},
              open(os.path.join(art, 'receipts', 'tail.json'), 'w'))
    proj = os.path.join(art, 'proj')
    os.makedirs(os.path.join(proj, 'dist', 'pages', 'pg1', 'index'))
    open(os.path.join(proj, 'dist', 'pages', 'pg1', 'index', 'index.js'), 'w').write('x' * 10)
    import hashlib as _h
    cur_sha = _h.sha256(b'x' * 10).hexdigest()
    json.dump({'rows': [{'stateId': 'p1', 'pageDir': 'dist/pages/pg1/index', 'indexJsSha256': cur_sha}]},
              open(os.path.join(art, 'receipts', 'tail.json'), 'w'))
    cfg = {'run': {'id': 't', 'outputRoot': os.path.join(art, 'ends')},
           'stateMatrix': [{'id': 'p1', 'kind': 'page', 'unit': 'page'}],
           'ends': {'target': {'project': proj}},
           'dataContract': {'sameDataCheck': {
               'sourceFrozenModule': 'work/frozen.ts',
               'sourceDevpackReceipt': 'receipts/devpack.json',
               'targetInstallTailReceipt': 'receipts/tail.json',
               'targetPageDirs': {'p1': 'pages/pg1/index'},
               'targetPageRoot': os.path.join(proj, 'dist')}}}
    cfgp = os.path.join(art, 'eval-config.json')
    json.dump(cfg, open(cfgp, 'w'))
    doc = check(cfg, cfgp, None)
    if not doc['pass']:
        failures.append('干净态应 PASS：%s' % json.dumps(doc['states'], ensure_ascii=False)[:300])
    r = doc['states'][0]
    if r.get('sourceRecordsByteExact') is not True or r.get('targetRecordsMatch') is not True:
        failures.append('三方一致字段未全部成立：%r' % r)
    # 破坏 1：源内嵌记录数不符
    open(os.path.join(art, 'work', 'frozen.ts'), 'w').write(ts.replace('a' * 64, 'd' * 64))
    d2 = check(cfg, cfgp, None)
    if d2['pass'] or d2['states'][0].get('sourceRecordsByteExact') is not False:
        failures.append('源内嵌错版本未被检出')
    open(os.path.join(art, 'work', 'frozen.ts'), 'w').write(ts)
    # 破坏 2：目标 prepare 规则不一致
    json.dump({'config': {'records': 1, 'dataKey': 'dk'}, 'normalizations': []},
              open(os.path.join(art, 'receipts', 'target-replay-prepare-p1.json'), 'w'))
    d3 = check(cfg, cfgp, None)
    if d3['pass']:
        failures.append('目标规则不一致未被检出')
    json.dump({'config': {'records': 1, 'dataKey': 'dk'}, 'normalizations': bundle['normalizations']},
              open(os.path.join(art, 'receipts', 'target-replay-prepare-p1.json'), 'w'))
    # 破坏 3：index.js 被二次改动
    open(os.path.join(proj, 'dist', 'pages', 'pg1', 'index', 'index.js'), 'w').write('y' * 10)
    d4 = check(cfg, cfgp, None)
    if d4['pass'] or d4['states'][0].get('targetIndexJsUnchangedSinceInstallTail') is not False:
        failures.append('index.js 二次改动未被检出')
    # 无页面态：留空通过
    cfg2 = dict(cfg, stateMatrix=[])
    json.dump(cfg2, open(cfgp, 'w'))
    d5 = check(cfg2, cfgp, None)
    if not d5['pass'] or d5['states']:
        failures.append('无页面态应留空通过')
    print('[same_data_manifest] SELF-TEST %s' % ('PASS（三方一致/源错版本/目标规则漂移/二次改动/无页面态）'
          if not failures else 'FAILED: ' + '; '.join(failures)))
    return 0 if not failures else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config')
    ap.add_argument('--out', default='receipts/same-data-manifest.json')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    if args.self_test:
        return _selftest()
    if not args.config:
        ap.error('--config 必填')
    cfg = L.load_json(args.config)
    doc = check(cfg, args.config, args.out)
    print(json.dumps({'pass': doc['pass'], 'states': len(doc['states']),
                      'skipped': [s.get('reason') for s in doc.get('skipped', [])]},
                     ensure_ascii=False))
    return 0 if doc['pass'] else 2


if __name__ == '__main__':
    sys.exit(main())
