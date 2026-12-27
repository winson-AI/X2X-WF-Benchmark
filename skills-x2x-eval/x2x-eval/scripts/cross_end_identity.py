#!/usr/bin/env python3
"""跨端同数据身份核验（双端同一份归一规则，外部身份函数重算）。

目的：证明「目标端实际发出的请求」与「源端冻结请求」在**同一归一规则**下身份同一——
这是同数据回放的数学证据（比回执计数更强：逐条身份级比对），并检测规则过宽
（两条不同源请求塌缩为同一身份 = 规则须收窄）。

证据输入：
  - 冻结包：<frozenBundlePattern>/<stateId> 的 bundle.json（含冻结请求与声明的归一规则）；
  - 目标端真实请求回显：echo 日志（行内 `[<PREFIX>] {"method","functionId","data"}`，
    前缀可配 dataContract.echoPrefix，缺省匹配 `\\[[A-Z0-9_]+REQ_ECHO\\] `）。
方法：对目标端每条实际请求，按冻结包声明的规则施加后用外部 replay_bundle.request_identity
重算，与「同一冻结包、同一规则下」的源端身份集合比对：
  HIT → 该请求回放的是这条冻结响应（同数据成立）；NO_MATCH → 冻结集内无对应（留痕）。
产物：receipts/cross-end-identity-<stateId>.json；任一 NO_MATCH / 规则碰撞 → pass=false（退出码 2）。
用法：python3 cross_end_identity.py --config eval-config.json --state <stateId> --echo-log <path>
"""
import argparse
import json
import os
import re
import sys

import external_inputs as inputs
import live_capture_lib as L


ECHO_AUTO = re.compile(r'\[([A-Z0-9_]+REQ_ECHO)\]\s*')


def page_state(cfg, state):
    for s in (cfg.get('stateMatrix') or []):
        if state in (s.get('state'), s.get('id'), s.get('replayState')):
            return s
    return {'id': state}


def parse_echo(path, prefix=None):
    rows = []
    pat = re.compile(re.escape(prefix)) if prefix else None
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            k = None
            if pat:
                m = pat.search(line)
                k = m.end() if m else None
            else:
                m = ECHO_AUTO.search(line)
                k = m.end() if m else None
            if k is None:
                continue
            rest = line[k:].strip()
            try:
                rows.append(json.loads(rest[:rest.rindex('}') + 1]))
            except Exception:
                try:
                    rows.append(json.loads(rest))
                except Exception:
                    continue
    return rows


def check(cfg, cfg_path, state, echo_log, out_path=None, replay=None):
    replay = replay or inputs.load_replay(cfg, cfg_path)
    paths = L.RoundPaths(cfg, cfg_path)
    art = paths.art
    sd = (cfg.get('dataContract') or {}).get('sameDataCheck') or {}
    pattern = sd.get('frozenBundlePattern') or 'recordings/<stateId>/frozen-bundle'
    bp = os.path.join(art, pattern.replace('<stateId>', state).lstrip(os.sep)) \
        if not os.path.isabs(pattern) else pattern.replace('<stateId>', state)
    b = json.load(open(os.path.join(bp, 'bundle.json'), encoding='utf-8'))
    rules = b.get('normalizations') or []
    compiled = replay.validate_normalizations(rules)
    requests = [r['request'] for st in b['states'] for r in st['requests']]
    if not requests:
        L.fail('冻结包无请求，无法核验身份', 2)
    # 完整请求可直接核验。简写回显只允许从唯一的 SDK 签名或配置补齐公共字段。
    template = (cfg.get('dataContract') or {}).get('echoTemplate') or {}
    functions = {r.get('function') for r in requests if r.get('kind') == 'sdk'}
    hosts = {(r.get('parameters') or {}).get('host') for r in requests}
    rows, by_id, collisions = [], {}, []
    for s in b['states']:
        for r in s['requests']:
            nid = replay.request_identity(replay.apply_normalizations(r['request'], compiled))
            if nid in by_id:
                collisions.append({'requestId': nid, 'a': by_id[nid]['requestId'], 'b': r['requestId']})
            by_id[nid] = r
            rows.append({'side': 'source', 'functionId': (r['request'].get('parameters') or {}).get('functionId'),
                         'frozenRequestId': r['requestId'], 'identityAfterRules': nid})
    echo_prefix = (cfg.get('dataContract') or {}).get('echoPrefix')
    tgt_rows, hits, misses = [], [], []
    for t in parse_echo(echo_log, echo_prefix):
        if 'kind' in t:
            req = t
        else:
            function = template.get('function') or (next(iter(functions)) if len(functions) == 1 else None)
            if not function:
                L.fail('简写回显缺少唯一 SDK 函数，请提供完整请求或 dataContract.echoTemplate.function', 2)
            params = dict(template.get('parameters') or {})
            if len(hosts) == 1 and None not in hosts:
                params.setdefault('host', next(iter(hosts)))
            params.update(t)
            req = {'kind': 'sdk', 'function': function, 'parameters': params}
        raw = replay.request_identity(req)
        nid = replay.request_identity(replay.apply_normalizations(req, compiled))
        m = by_id.get(nid)
        row = {'side': 'target', 'functionId': t.get('functionId'), 'rawIdentity': raw,
               'identityAfterRules': nid, 'matchedFrozenRequestId': m['requestId'] if m else None,
               'status': 'HIT' if m else 'NO_MATCH',
               'responseSha256': m['response']['sha256'] if m else None}
        (hits if m else misses).append(row)
        tgt_rows.append(row)
    out = {'contract': 'cross-end-identity-v1', 'roundId': paths.run_id, 'stateId': state,
           'normalizations': rules, 'normalizationCount': len(rules),
           'frozenRecords': len(rows), 'frozenIdentityCollisions': collisions,
           'targetRequests': len(tgt_rows), 'targetHits': len(hits), 'targetNoMatch': len(misses),
           'frozenNotRequestedByTarget': sorted({r['identityAfterRules'] for r in rows}
                                                - {r['identityAfterRules'] for r in hits}),
           'pass': bool(tgt_rows) and not misses and not collisions,
           'target': tgt_rows, 'source': rows,
           'semantics': 'HIT=目标请求按同一规则重算的身份命中冻结身份（同数据成立）；碰撞=规则过宽'
                        '（两条源请求塌缩同身份，须收窄）；NO_MATCH 留痕不得计同数据。'}
    if out_path:
        L.receipt_write(out_path if os.path.isabs(str(out_path)) else os.path.join(art, out_path), out)
    return out


def _selftest(replay):
    import tempfile
    failures = []
    tmp = tempfile.mkdtemp(prefix='cei-')
    art = tmp
    os.makedirs(art + '/recordings/p1/frozen-bundle/bytes')
    os.makedirs(art + '/ends')
    rules = [{'op': 'strip', 'path': 'parameters.data.bodyUuid'}]
    req = {'kind': 'sdk', 'function': 'example.request',
           'parameters': {'method': 'post', 'host': 'api.example.test', 'functionId': 'fn1',
                          'data': {'bodyUuid': 'x', 'page': 1}}}
    req2 = dict(req, parameters=dict(req['parameters'], data={'bodyUuid': 'y', 'page': 2}))
    bundle = {'readiness': 'READY', 'normalizations': rules, 'states': [
        {'stateId': 'p1', 'requests': [
            {'requestId': replay.request_identity(replay.apply_normalizations(req, replay.validate_normalizations(rules))),
             'request': req, 'response': {'sha256': 'a' * 64, 'file': 'bytes/a', 'outcome': 'success'}},
            {'requestId': replay.request_identity(replay.apply_normalizations(req2, replay.validate_normalizations(rules))),
             'request': req2, 'response': {'sha256': 'c' * 64, 'file': 'bytes/c', 'outcome': 'success'}}]}]}
    json.dump(bundle, open(art + '/recordings/p1/frozen-bundle/bundle.json', 'w'))
    cfg = {'run': {'id': 't', 'outputRoot': art + '/ends'},
           'stateMatrix': [{'id': 'p1', 'kind': 'page', 'unit': 'page'}]}
    cfgp = art + '/eval-config.json'
    json.dump(cfg, open(cfgp, 'w'))
    echo = tmp + '/echo.log'
    with open(echo, 'w') as f:
        f.write('[APP_REQ_ECHO] {"method":"post","functionId":"fn1","data":{"bodyUuid":"zz","page":1}}\n')
        f.write('noise line\n')
        f.write('[APP_REQ_ECHO] {"method":"post","functionId":"fn1","data":{"bodyUuid":"q","page":2}}\n')
    d = check(cfg, cfgp, 'p1', echo, replay=replay)
    if not d['pass'] or d['targetHits'] != 2:
        failures.append('双命中应 PASS：%s' % json.dumps({k: d[k] for k in ('pass', 'targetHits', 'targetNoMatch')}))
    # 破坏：目标多一条未冻结请求
    with open(echo, 'a') as f:
        f.write('[APP_REQ_ECHO] {"method":"post","functionId":"fn9","data":{"page":9}}\n')
    d2 = check(cfg, cfgp, 'p1', echo, replay=replay)
    if d2['pass'] or d2['targetNoMatch'] != 1:
        failures.append('NO_MATCH 未被检出')
    # 碰撞：规则过宽（strip 掉区分字段后两条源请求同身份）
    wide = [{'op': 'strip', 'path': 'parameters.data'}]
    bundle_w = json.loads(json.dumps(bundle))
    for r in bundle_w['states'][0]['requests']:
        r['requestId'] = 'z' * 64
    bundle_w['normalizations'] = wide
    json.dump(bundle_w, open(art + '/recordings/p1/frozen-bundle/bundle.json', 'w'))
    d3 = check(cfg, cfgp, 'p1', echo, replay=replay)
    if len(d3['frozenIdentityCollisions']) != 1 or d3['pass']:
        failures.append('规则过宽碰撞未被检出：%r' % d3['frozenIdentityCollisions'])
    print('[cross_end_identity] SELF-TEST %s' % ('PASS（双命中/NO_MATCH/规则碰撞）' if not failures
                                                 else 'FAILED: ' + '; '.join(failures)))
    return 0 if not failures else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config')
    ap.add_argument('--state')
    ap.add_argument('--echo-log')
    ap.add_argument('--out', default=None)
    ap.add_argument('--self-test', action='store_true')
    ap.add_argument('--replay-bundle', help='显式指定 replay_bundle.py，优先于 externalInputs.replayBundle')
    args = ap.parse_args()
    if not args.self_test and not (args.config and args.state and args.echo_log):
        ap.error('--config/--state/--echo-log 必填（或 --self-test）')
    try:
        cfg = inputs.read_config(args.config)
        replay = inputs.load_replay(cfg, args.config, args.replay_bundle)
    except inputs.InputError as exc:
        ap.error(str(exc))
    if args.self_test:
        return _selftest(replay)
    out = args.out or ('receipts/cross-end-identity-%s.json' % args.state)
    doc = check(cfg, args.config, args.state, args.echo_log, out, replay=replay)
    print(json.dumps({k: doc[k] for k in ('stateId', 'normalizationCount', 'frozenRecords', 'targetRequests',
                                          'targetHits', 'targetNoMatch', 'pass')}
                     | {'collisions': len(doc['frozenIdentityCollisions'])}, ensure_ascii=False))
    return 0 if doc['pass'] else 2


if __name__ == '__main__':
    sys.exit(main())
