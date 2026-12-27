#!/usr/bin/env python3
"""x2x-eval · L1.5 目标回放预检（单态先行，miss 归因 → 归一规则建议）。

单态回放，对未命中的请求执行字段删减诊断。只验证请求身份，不验证业务层是否消费响应。

用法：
  python3 target_replay_preflight.py --config <eval-config.json> [--state <stateId>]
      [--launch-cmd-file <file>]   # 可选：外部生成好的启动命令（缺省用配置 page:<state> 模板）
产物：receipts/target-replay-preflight.json
退出码：0=零 miss / 2=有 miss（附归因与建议；修复 normalizations 后重冻结再跑，建议 ≤2 轮）
        / 1=运行错误（设备/发射失败等）。
"""
import argparse
import json
import os
import sys

import external_inputs as inputs
import live_capture_lib as L
import receipts_summary as RS


def frozen_records(bd_path):
    b = L.load_json(os.path.join(bd_path, 'bundle.json'), None) or {}
    if b.get('readiness') != 'READY':
        return None, 'bundle readiness=%r 非 READY' % b.get('readiness')
    recs = []
    for st in b.get('states') or []:
        for r in st.get('requests') or []:
            recs.append(r)
    return (b, recs), None


def drop_variants(req, rules, replay):
    """单字段删减变体（路径限 parameters.* 两层内；深层/数组不动，防组合爆炸）。"""
    out = []
    req = replay.apply_normalizations(req, rules)
    par = (req.get('parameters') or {})
    for k in list(par.keys()):
        v = json.loads(json.dumps(req))
        del v['parameters'][k]
        out.append(('parameters.%s' % k, v))
    data = par.get('data')
    if isinstance(data, dict):
        for k in list(data.keys()):
            v = json.loads(json.dumps(req))
            del v['parameters']['data'][k]
            out.append(('parameters.data.%s' % k, v))
    return out


def triage(miss_id, bundle, recs, replay):
    """miss → {code, detail}；单字段删减命中给出 strip 规则建议。"""
    rules = replay.validate_normalizations(bundle.get('normalizations') or [])
    for r in recs:
        req = replay.apply_normalizations(r.get('request') or {}, rules)
        try:
            if replay.request_identity(req) == miss_id:
                return {'code': 'FROZEN_BUT_MISS', 'detail': '身份一致却 miss：检查回放页数据装载/verify'}
        except Exception:
            continue
        for path, variant in drop_variants(r.get('request') or {}, rules, replay):
            try:
                if replay.request_identity(variant) == miss_id:
                    return {'code': 'SHAPE_DIFF_STRIP_SUGGEST',
                            'detail': '删 %s 后与 miss 身份一致' % path,
                            'suggestedRule': {'op': 'strip', 'path': path}}
            except Exception:
                continue
    return {'code': 'EXTRA_REQUEST_OR_VALUE_DIFF', 'detail': '无单字段删减命中：值差异或目标端多发请求'
            '（人工比对目标端请求构造）'}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    ap.add_argument('--state', default='')
    ap.add_argument('--launch-cmd-file', default='')
    ap.add_argument('--wait-sec', type=float, default=25.0)
    ap.add_argument('--replay-bundle', help='显式指定 replay_bundle.py，优先于 externalInputs.replayBundle')
    args = ap.parse_args()

    try:
        cfg = inputs.read_config(args.config)
        replay = inputs.load_replay(cfg, args.config, args.replay_bundle)
    except inputs.InputError as exc:
        ap.error(str(exc))
    paths = L.RoundPaths(cfg, args.config)
    lc = cfg.get('liveCapture') or {}
    ee = lc.get('ends', {}).get('target') or L.fail('liveCapture.ends.target 缺失')
    dev = ee.get('device') or L.fail('ends.target.device 缺失')
    tmpls = ee.get('launchTemplates') or {}
    state = args.state or next(
        (s.get('id') or s.get('state') for s in cfg.get('stateMatrix', []) if 'page' in (s.get('unit'), s.get('kind'))), '')
    state or L.fail('stateMatrix 无页面态，且未给 --state')
    key = 'page:%s' % state if 'page:%s' % state in tmpls else 'page'
    tmpl = tmpls.get(key) or L.fail('目标缺 launchTemplates.%s（先 prepare 回放页并回填 config）' % key)

    # art（轮根）= receipts 的上一级（RoundPaths 口径，config 相对 outputRoot 亦可解析）
    bd = os.path.join(os.path.dirname(paths.receipts), 'recordings', state, 'frozen-bundle')
    got, err = frozen_records(bd)
    if err:
        L.fail('冻结包不可用（%s）：%s' % (bd, err))
    bundle, recs = got
    try:
        replay.validate_normalizations(bundle.get('normalizations') or [])
    except ValueError as exc:
        ap.error(f'冻结包 normalizations 无效: {exc}')

    if args.launch_cmd_file:
        cmd = open(args.launch_cmd_file, encoding='utf-8').read().strip()
    else:
        cmd = L.render_launch(tmpl, L.launch_vars(cfg, paths, 'target', state, 'page',
                                                  run_id='preflight-%s' % paths.run_id,
                                                  state=state))
    L.logcat_clear(cfg, dev)
    L.adb_sh(cfg, dev, 'shell %s' % __import__('shlex').quote(cmd), timeout=90)
    import time
    time.sleep(args.wait_sec)
    txt = L.logcat_dump(cfg, 'target', dev)
    logp = os.path.join(paths.receipts, 'target-replay-preflight.log')
    open(logp, 'w', encoding='utf-8', errors='replace').write(txt)
    events, anom = RS.parse_events(txt, (cfg.get('ends', {}).get('target') or {}).get('receipts'))
    if anom or not any(e.get('phase') in ('replay.hit', 'replay.miss') for e in events):
        L.fail('未采到完整的回放命中或缺失回执，无法验证', 2)
    phases = {}
    for e in events:
        phases[e.get('phase', '?')] = phases.get(e.get('phase', '?'), 0) + 1
    misses = [e for e in events if e.get('phase') == 'replay.miss']
    rows = []
    for e in misses:
        mid = (e.get('summary') or {}).get('requestId')
        t = triage(mid, bundle, recs, replay)
        row = {'requestId': mid, 'reason': (e.get('summary') or {}).get('reason')}
        row.update(t)
        rows.append(row)
    hook = next((e.get('summary') for e in events if e.get('phase') == 'replay.hook'), None)
    doc = {
        'contract': 'target-replay-preflight-v1', 'roundId': paths.run_id, 'stateId': state,
        'launchTemplate': key, 'frozenRecords': len(recs),
        'phases': phases, 'echoAnomalies': anom, 'hook': hook, 'misses': rows,
        'suggestedNormalizations': [r['suggestedRule'] for r in rows if r.get('suggestedRule')],
        'nextStep': ('零 miss：进入全链路（双端构建/部署/自检）。仍须页面态回执+像素/树指标验证'
                     '业务层消费（envelope 解包 app-specific）'
                     if not misses else
                     '有 %d 条 miss：按 suggestedNormalizations 增补 work normalizations → 重新冻结 '
                     '→ 重跑本预检（建议 ≤2 轮）→ 再进全链路；VALUE_DIFF/EXTRA_REQUEST 须人工归因'
                     % len(misses)),
        'boundary': '本门只前移请求身份/形态问题；不验证业务层解包（见 references/pitfalls.md 传输包装坑）',
        'log': os.path.relpath(logp, os.path.dirname(paths.receipts)),
    }
    out = os.path.join(paths.receipts, 'target-replay-preflight.json')
    L.receipt_write(out, doc)
    print(json.dumps({'misses': len(rows), 'suggested': len(doc['suggestedNormalizations']),
                      'phases': phases, 'out': out}, ensure_ascii=False))
    return 0 if not misses else 2


if __name__ == '__main__':
    sys.exit(main())
