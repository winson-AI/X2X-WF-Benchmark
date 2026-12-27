#!/usr/bin/env python3
"""x2x-eval · 不稳定项分诊（批量采集之后：按成因归类，逐项给出处置方向）。

为什么需要：批量清单里「不稳定」只有一种写法（settleMode=timeout），实际至少四种成因，
处置方向完全不同——启动页未跳转要直接补采；宿主占位画面要查宿主映射或留 N/A；
画面持续变化要走动画同步；内容行数不足要按实测调整就绪阈值。不分类就逐项看图、
另行量测，一轮几十项要花掉几十分钟，还容易把启动页误当成「内容太少」而留成 N/A。

做法（只读，不碰设备，不改任何判定）：
  1. 读双端 capture-manifest，补齐每行的诊断信号（旧清单缺字段时从截图现算）；
  2. 同端不同 fixture 画面相同 → 分组（至少一个没渲染出自己的主体）；
  3. 每个不稳定项按双端原因归入一个类别，给出处置方向。

类别 → 处置方向：
  launch-or-host    任一端未就绪 / 启动页 / 图片未到齐 → 直接补采该项；反复出现先查启动通道与宿主
  host-fallback-after-ready 页面已就绪并绑定，短等待时是组件自身的极少量内容，等待加长后才被宿主的
                    加载兜底画面（占位头像 / 品牌页）替换 → 补采必然复现，不要当启动失败反复补采；
                    确认组件可见主体极小后记 N/A 并保留根因
  animating         任一端画面在观察窗内持续变化 → 动画同步 / 缩短确认超时，或按动画类留 N/A
  not-rendered      双端都没渲染出自己的主体 → 查宿主模板映射与 fixture 判别字段；确无可见主体则留 N/A
  render-asymmetry  一端稳定、另一端不稳定且原因在内容 → 核对两端是否走了不同渲染分支
  low-content       双端画面静止且已就绪、有可见内容，但内容就绪行数不足 → 按双端实测行数配置阈值后重采
  no-visible-content 双端画面静止且已绪，但内容为空或极小 → 确认隔离宿主内有无可见主体；没有则留 N/A
  unclassified      信号不足以归类（多为清单缺字段或截图缺失）

附带两项风险提示（针对已判稳定的行，同样只提示不改判定）：
  scored-splash-risk    稳定但高饱和色满屏：疑似启动页被当成正式帧计分
  scored-duplicate      多个稳定项画面相同：疑似空白壳/占位画面被当成不同 fixture 计分

用法：
  python3 live_capture_unstable_triage.py --config eval-config.json [--out <回执路径>] [--self-test]
产物：receipts/unstable-triage.json（contract live-capture-unstable-triage-v1）
退出码：0=已完成分诊（是否有不稳定项见回执）/ 1=运行错误。本脚本不做门禁：分诊结果须人工确认后处置。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import live_capture_lib as L  # noqa: E402

CONTRACT = 'live-capture-unstable-triage-v1'
ENDS = ('source', 'target')
LAUNCH_REASONS = ('ready-missing', 'splash-like', 'media-pending')
# 就绪之后才可能出现的原因：就绪前的启动页/占位（ready-missing）不在此列
POST_READY_REASONS = ('splash-like', 'duplicate-frame', 'blank-or-tiny', 'low-content', 'unknown')
NOT_REACHED = ('ready-missing', 'unbound')      # 全量预检里表示「没到达组件页面」的标记


def _end_row(row, p, duplicate_of):
    """取分诊所需的端内信号；旧清单缺字段时补默认值（不现算，现算由 collect 负责）。"""
    reason = row.get('unstableReason')
    if not row.get('stable') and not reason:
        reason = L.unstable_reason(row, p, duplicate_of or ())['reason']
    return {
        'stable': bool(row.get('stable')),
        'reason': None if row.get('stable') else reason,
        'contentRun': row.get('contentRun'),
        'contentRunMin': row.get('contentRunOverride') or p['contentRunMin'],
        'saturatedShare': row.get('saturatedShare'),
        'duplicateOf': sorted(duplicate_of or []),
        'nonBlank': bool(row.get('nonBlank')),
        'ready': bool(row.get('ready')),
        'bound': bool(row.get('fixtureBound')),
    }


def late_fallback(x, pf):
    """该端是否属于「就绪后才被宿主兜底画面替换」：批量里页面已就绪并绑定数据、原因只会出现在就绪之后，
    且全量预检（短等待单帧）同一项到达过组件页面。pf 为该项的全量预检行，None 表示没有预检记录。"""
    return bool(x and not x['stable'] and x['ready'] and x['bound']
                and x['reason'] in POST_READY_REASONS
                and pf is not None and not (set(pf.get('flags') or []) & set(NOT_REACHED)))


def classify(src, tgt, pf=None):
    """按双端信号归入一个类别。返回 (category, action)。src/tgt 为 _end_row 的输出或 None（该端无此行）；
    pf={end: 该端的全量预检行或 None}，用于区分「没到达组件页面」和「到达后被宿主兜底画面替换」。"""
    sides = [x for x in (src, tgt) if x]
    reasons = {x['reason'] for x in sides if not x['stable']}
    if not reasons:
        return ('unclassified', '该项双端均已稳定，无需分诊')
    pf = pf or {}
    if all(late_fallback(x, pf.get(e)) for e, x in zip(ENDS, (src, tgt)) if x and not x['stable']):
        return ('host-fallback-after-ready', '页面已就绪并绑定，短等待时是组件自身的极少量内容，等待加长后才被'
                '宿主的加载兜底画面（占位头像 / 品牌页）替换：补采会得到同样的画面，不要当启动失败反复补采；'
                '确认组件在隔离宿主内可见主体极小后记 N/A 并保留此根因，不要为通过而关闭内容就绪带')
    if any(x['reason'] in LAUNCH_REASONS for x in sides if not x['stable']):
        return ('launch-or-host', '启动通道/宿主问题，不是 fixture 数据问题：直接补采该项（--resume）；'
                '同一项反复出现时先查启动方式与宿主闪屏，不要调整数据或阈值')
    if 'still-changing' in reasons:
        return ('animating', '画面在观察窗内持续变化：配置动画同步或逐项缩短确认超时；'
                '无法同步的动画类按 N/A 留分母并写明原因')
    unstable = [x for x in sides if not x['stable']]
    if reasons & {'duplicate-frame', 'subject-blank'}:
        if any(x['stable'] for x in sides):
            return ('render-asymmetry', '一端稳定、另一端没有渲染出自己的主体：核对 fixture 的判别字段'
                    '与两端宿主的分支映射（是否有一端渲染了另一端没有的内容）后再定处置')
        return ('not-rendered', '双端都没有渲染出自己的主体：查隔离宿主的模板映射与 fixture 判别字段；'
                '组件在隔离宿主内确实没有可见主体时记 N/A 并保留此根因')
    runs = {e: x.get('contentRun') for e, x in zip(ENDS, (src, tgt)) if x}
    floor = max((x.get('contentRunMin') or 0 for x in sides), default=0)
    if 'low-content' in reasons and len(runs) == len(sides) and min(runs.values()) < floor:
        if all(isinstance(v, int) and v > 0 for v in runs.values()):
            return ('low-content', '内容已渲染但深色行数低于全局就绪阈值（双端实测行数见 contentRun）：'
                    '按「占位帧行数 < N ≤ 双端内容行数最小值」配置内容就绪阈值覆写（附实测来源）后重采；'
                    '行数无法与占位帧区分的留 N/A')
        return ('low-content', '不稳定端在就绪带内的行数为 0，阈值覆写无法适用（下限须 ≥1）：'
                '先核对该单元的内容带与就绪带口径是否一致并重新量测；仍无法与占位帧区分的留 N/A')
    if any(x['stable'] for x in sides):
        return ('render-asymmetry', '一端稳定、另一端不稳定且原因在内容：核对两端是否拿到同一份数据、'
                '走了同一渲染分支，再决定是补采还是调整阈值')
    if src and tgt and reasons <= {'blank-or-tiny', 'low-content', 'unknown'}:
        return ('no-visible-content', '双端画面静止且已就绪，但内容为空/极小或就绪行数为 0，内容就绪带无法满足：'
                '确认组件在隔离宿主内是否有可见主体；确无可见主体的记 N/A 并保留根因，'
                '不要为通过而关闭内容就绪带')
    return ('unclassified', '该项双端均已稳定，无需分诊')


def load_preflight(paths):
    """{end: {fixtureId: 全量预检行}}；没有分片回执时为空字典。"""
    out = {}
    for end in ENDS:
        d = L.load_json(os.path.join(paths.receipts, 'preflight-%s.json' % end), None) or {}
        out[end] = {r['fixtureId']: r for r in (d.get('rows') or [])}
    return out


def collect(cfg, paths, manifests, preflight=None):
    """manifests={end: manifest} → 分诊回执 dict。缺字段/缺字段的行从截图补算信号。
    preflight={end: {fixtureId: 全量预检行}}，缺省为空（此时不会归入 host-fallback-after-ready）。"""
    preflight = preflight or {}
    out = {'contract': CONTRACT, 'roundId': paths.run_id, 'rows': [], 'scoredRisks': []}
    sig = {}
    for end in ENDS:
        rows = (manifests.get(end) or {}).get('rows') or []
        p = L.live_params(cfg, end)
        png_of = {r['fixtureId']: os.path.join(paths.end_dir(end), r['fixtureId'] + '.png') for r in rows}
        for r in rows:
            if r.get('saturatedShare') is None and os.path.exists(png_of[r['fixtureId']]):
                s = L.saturated_color_share(png_of[r['fixtureId']])
                r['saturatedShare'] = round(s, 3) if s is not None else None
        groups = L.duplicate_frame_groups(list(png_of.items()))
        dup_of = {fid: [x for x in g if x != fid] for g in groups for fid in g}
        sig[end] = {r['fixtureId']: _end_row(r, p, dup_of.get(r['fixtureId'])) for r in rows}
        stable = {fid for fid, x in sig[end].items() if x['stable']}
        for fid in sorted(stable):
            x = sig[end][fid]
            if x['saturatedShare'] is not None and x['saturatedShare'] >= L.SPLASH_SATURATED_SHARE:
                out['scoredRisks'].append({'end': end, 'fixtureId': fid, 'risk': 'scored-splash-risk',
                                           'saturatedShare': x['saturatedShare']})
        for g in groups:
            if set(g) <= stable:
                out['scoredRisks'].append({'end': end, 'risk': 'scored-duplicate', 'fixtures': g})
    out['preflightUsed'] = {e: bool(preflight.get(e)) for e in ENDS}
    ids = sorted(set(sig.get('source', {})) | set(sig.get('target', {})))
    for fid in ids:
        s, t = sig.get('source', {}).get(fid), sig.get('target', {}).get(fid)
        if (s is None or s['stable']) and (t is None or t['stable']):
            continue
        cat, action = classify(s, t, {e: preflight.get(e, {}).get(fid) for e in ENDS})
        out['rows'].append({'fixtureId': fid, 'category': cat, 'action': action,
                            'source': s, 'target': t})
    out['summary'] = {k: sorted(r['fixtureId'] for r in out['rows'] if r['category'] == k)
                      for k in sorted({r['category'] for r in out['rows']})}
    out['semantics'] = ('分诊只归类原因并给出处置方向，不改任何判定；low-content 的阈值覆写须附双端实测来源，'
                        'N/A 须保留根因；处置后重跑批量并再次分诊')
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config')
    ap.add_argument('--out', default=None)
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    if args.self_test:
        return _selftest()
    if not args.config:
        print('需要 --config（或 --self-test）', file=sys.stderr)
        return 1
    cfg = L.load_json(args.config)
    paths = L.RoundPaths(cfg, args.config)
    manifests = {}
    for end in ENDS:
        mp = os.path.join(paths.end_dir(end), 'capture-manifest.json')
        manifests[end] = L.load_json(mp, None) or {}
        if not manifests[end].get('rows'):
            print('  [triage] 警告：%s 端没有采集清单（%s）' % (end, mp), file=sys.stderr)
    rec = collect(cfg, paths, manifests, load_preflight(paths))
    if not any(rec['preflightUsed'].values()):
        print('  [triage] 提示：没有全量预检分片，无法区分「没到达组件页面」与「就绪后被宿主兜底画面替换」',
              file=sys.stderr)
    out = args.out or os.path.join(paths.receipts, 'unstable-triage.json')
    L.receipt_write(out, rec)
    for k, ids in rec['summary'].items():
        print('  [triage] %-18s %2d  %s' % (k, len(ids), ', '.join(ids[:8]) + (' …' if len(ids) > 8 else '')))
    for x in rec['scoredRisks']:
        print('  [triage] 风险提示 %s' % json.dumps(x, ensure_ascii=False))
    print('-> %s' % out)
    return 0


def _selftest():
    fails = []

    def ck(name, cond):
        print('  %s %s' % ('ok ' if cond else 'FAIL', name))
        if not cond:
            fails.append(name)

    def row(fid, **kw):
        base = {'fixtureId': fid, 'unit': 'component', 'stable': True, 'nonBlank': True,
                'ready': True, 'mediaPendingAtCapture': None, 'stableStreakSec': 20.0,
                'contentRun': 40, 'saturatedShare': 0.01, 'subjectBlank': False}
        return dict(base, **kw)

    p = dict(L.DEFAULTS)
    s = lambda r: _end_row(r, p, r.get('duplicateFrameOf'))
    cases = [
        ('launch-or-host', row('a', stable=False, saturatedShare=0.8), row('a')),
        ('launch-or-host', row('b'), row('b', stable=False, ready=False)),
        ('animating', row('c', stable=False, stableStreakSec=0.0), row('c', stable=False)),
        ('not-rendered', row('d', stable=False, duplicateFrameOf=['e']), row('d', stable=False)),
        ('render-asymmetry', row('e', stable=False, duplicateFrameOf=['d']), row('e')),
        ('low-content', row('f', stable=False, contentRun=3, contentRunOverride=3), row('f', stable=False, contentRun=4)),
        ('low-content', row('g', stable=False, contentRun=3), row('g')),          # 另一端稳定但同为浅内容
        ('render-asymmetry', row('g0', stable=False, nonBlank=False), row('g0')),   # 一端空白、一端正常
        ('no-visible-content', row('h0', stable=False, nonBlank=False), row('h0', stable=False, nonBlank=False)),
        ('unclassified', None, row('h', stable=False, unstableReason='unknown')),
    ]
    for want, a, b in cases:
        cat, act = classify(s(a) if a else None, s(b) if b else None)
        ck('%s + %s → %s' % ('src' if a else '∅', 'tgt' if b else '∅', want), cat == want and bool(act))
    ok_pf = {'source': {'flags': []}, 'target': {'flags': ['blank']}}
    miss_pf = {'source': {'flags': ['ready-missing']}, 'target': {'flags': []}}
    j_src = s(row('j', stable=False, saturatedShare=0.9, ready=True, fixtureBound=True))
    j_tgt = s(row('j', stable=False, duplicateFrameOf=['k'], ready=True, fixtureBound=True))
    ck('就绪后被宿主兜底画面替换（双端，有全量预检记录）→ host-fallback-after-ready',
       classify(j_src, j_tgt, ok_pf)[0] == 'host-fallback-after-ready')
    ck('没有全量预检记录 → 不能断定是就绪后替换，仍归 launch-or-host',
       classify(j_src, j_tgt)[0] == 'launch-or-host'
       and classify(j_src, j_tgt, {})[0] == 'launch-or-host')
    ck('全量预检里该项未到达组件页面 → 仍是启动通道问题', classify(j_src, j_tgt, miss_pf)[0] == 'launch-or-host')
    ck('批量里该端未就绪（未到达）→ 仍是启动通道问题',
       classify(s(row('j', stable=False, ready=False)), j_tgt, ok_pf)[0] == 'launch-or-host')
    cat, _ = classify(s(row('i')), s(row('i')))
    ck('双端稳定 → unclassified（collect 中不会输出该项）', cat == 'unclassified')

    # collect：不稳定项成行、稳定行的高饱和与同画面风险被列出
    import tempfile
    from PIL import Image
    with tempfile.TemporaryDirectory() as td:
        os.makedirs(os.path.join(td, 'source'))
        os.makedirs(os.path.join(td, 'target'))
        for end in ENDS:
            for fid in ('x1', 'x2', 'x3'):
                im = Image.new('RGB', (1080, 2400), (250, 250, 250))
                for x in range(100 * int(fid[1]), 100 * int(fid[1]) + 300):    # 各不相同的画面
                    for y in range(400, 520):
                        im.putpixel((x, y), (200, 30, 30))
                im.save(os.path.join(td, end, fid + '.png'))
            Image.new('RGB', (1080, 2400), (242, 53, 72)).save(os.path.join(td, end, 'x4.png'))
            Image.new('RGB', (1080, 2400), (242, 53, 72)).save(os.path.join(td, end, 'x5.png'))
            Image.new('RGB', (1080, 2400), (250, 250, 250)).save(os.path.join(td, end, 'x6.png'))
            Image.new('RGB', (1080, 2400), (250, 250, 250)).save(os.path.join(td, end, 'x7.png'))
        ms = {'source': {'rows': [row('x1', stable=False, contentRun=0, saturatedShare=None),
                                  row('x2', stable=False, contentRun=5, saturatedShare=None),
                                  row('x3'), row('x4', saturatedShare=None), row('x5', saturatedShare=None),
                                  row('x6', stable=False, contentRun=0), row('x7', stable=False, contentRun=0)]},
              'target': {'rows': [row('x1', stable=False, ready=False),
                                  row('x2', stable=False, contentRun=2),
                                  row('x3'), row('x4', saturatedShare=None), row('x5', saturatedShare=None),
                                  row('x6', stable=False, contentRun=0), row('x7', stable=False, contentRun=0)]}}
        paths = L.RoundPaths({'run': {'id': 'r1', 'outputRoot': td}}, os.path.join(td, 'cfg.json'))
        rec = collect({'liveCapture': {'endsDir': td}}, paths, ms)
        by = {r['fixtureId']: r['category'] for r in rec['rows']}
        ck('collect：x1 归 launch-or-host（目标端未就绪）', by.get('x1') == 'launch-or-host')
        ck('collect：x2 归 low-content（缺的高饱和占比已从截图补算）', by.get('x2') == 'low-content')
        ck('collect：x6/x7 双端不稳定且画面相同 → not-rendered', by.get('x6') == 'not-rendered'
           and by.get('x7') == 'not-rendered')
        ck('collect：稳定的 x3/x4/x5 不进入分诊行', 'x3' not in by and 'x4' not in by and 'x5' not in by)
        # 全量预检到达过、批量里已就绪但画面被兜底替换 → 不再误归为启动通道问题
        for end in ENDS:
            ms[end]['rows'].append(row('x8', stable=False, contentRun=0, ready=True, fixtureBound=True))
        ms['target']['rows'][-1]['saturatedShare'] = 0.9
        paths_pf = L.RoundPaths({'run': {'id': 'r1', 'outputRoot': td}}, os.path.join(td, 'cfg.json'))
        for end in ENDS:
            L.receipt_write(os.path.join(paths_pf.receipts, 'preflight-%s.json' % end),
                            {'rows': [{'fixtureId': 'x8', 'flags': ['blank']}]})
        rec2 = collect({'liveCapture': {'endsDir': td}}, paths, ms, load_preflight(paths_pf))
        by2 = {r['fixtureId']: r['category'] for r in rec2['rows']}
        ck('collect：读入全量预检分片后 x8 归 host-fallback-after-ready', by2.get('x8') == 'host-fallback-after-ready'
           and rec2['preflightUsed'] == {'source': True, 'target': True})
        ck('collect：不传全量预检时 x8 保持 launch-or-host',
           {r['fixtureId']: r['category'] for r in collect({'liveCapture': {'endsDir': td}}, paths, ms)['rows']}.get('x8')
           == 'launch-or-host')
        risks = {(x['end'], x['risk']) for x in rec['scoredRisks']}
        ck('collect：稳定的高饱和满屏帧被标为 scored-splash-risk', ('source', 'scored-splash-risk') in risks)
        ck('collect：画面相同的稳定项被标为 scored-duplicate',
           any(x['risk'] == 'scored-duplicate' and x['fixtures'] == ['x4', 'x5'] for x in rec['scoredRisks']))
    print('SELF-TEST %s（%d 项失败）' % ('PASS' if not fails else 'FAIL', len(fails)))
    return 0 if not fails else 1


if __name__ == '__main__':
    sys.exit(main())
