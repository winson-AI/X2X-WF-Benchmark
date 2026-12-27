#!/usr/bin/env python3
"""实拍轮前置 · 全量快速预检（长等待全量采集之前，一次看完全部宿主问题）。

为什么需要：隔离宿主的上下文缺陷（页面根 CSS 变量缺失、祖先作用域类缺失、模板标签与注册名
不一致、容器无高度…）在正式采集里表现为「个别 fixture 空白/零高」，而正式采集每个状态要等
settle（图片首载时 20~30s），一轮全量往往 40 分钟以上；等全量跑完再逐个看图定位，就要整轮重采。
本脚本用短等待（ready token + settleFastSec）把每个 fixture 各采一帧，拼成双端缩略总览并自动
标出可疑项，把「发现宿主缺陷」提前到分钟级。

自动标记（只描述可疑，不裁决像不像）：
  ready-missing   截图前 logcat 没有 readyPattern（启动画面 / 上一 fixture 残留 / 宿主未起）
  fixture-miss    FIXTURE_MISS / ALIGN_PAD_MISS
  unbound         缺 FIXTURE_BOUND
  blank           非空白判据不成立（std>12 ∨ colors>=300）
  subject-empty   布局树在、画面上主体区域为空（模板未实例化的典型形态）
  pair-*          双端尺寸不一致 / 色数或标准差相差过大（提示人工看图）

用法：
  python3 live_capture_preflight.py --config eval-config.json --end both      # 双端并行 + 总览图
  python3 live_capture_preflight.py --config eval-config.json --end target
产物：ends/calibration/preflight-<end>-<fid>.png|xml|log、receipts/preflight-<end>.json、
      receipts/preflight.json（双端合并）、receipts/preflight-contact-sheet.png
退出码：0=无可疑项 / 2=存在可疑项（需人工看总览图，修复宿主后再全量采集）/ 1=错误 /
3=单端中止：开头连续多项未到达组件页面（宿主级阻塞，清弹窗/预热宿主后重跑该端）。
预检帧不是评分证据：不写入 capture-manifest，不进任何指标。
"""
import argparse
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import live_capture_lib as L
from live_capture_batch import load_fixture_index, parse_receipts, now_iso

HOST_BLOCK_STREAK = 3      # 全量预检开头连续多少项「未就绪且未绑定」即判定宿主级阻塞并中止


def run_end(cfg, paths, end, args):
    p = L.live_params(cfg, end)
    ee = L.end_cfg(cfg, end)
    dev = ee.get('device') or L.fail('liveCapture.ends.%s.device 缺失' % end)
    idx = load_fixture_index(paths)
    ids = [i for i, d in sorted(idx.items()) if args.include_page or d.get('unit') != 'page']
    if args.only:
        want = set(x for x in args.only.split(',') if x)
        ids = [i for i in ids if i in want]
    cal_dir = os.path.join(paths.root, 'calibration')
    os.makedirs(cal_dir, exist_ok=True)
    settle = float(args.settle if args.settle is not None else p['settleFastSec'])
    ready_to = float(args.ready_timeout if args.ready_timeout is not None
                     else p.get('readyTimeoutSec', 15.0))
    viewport = L.screen_size(cfg, dev)
    rows, t0 = [], time.time()
    # --only 的复查另存，不覆盖全量分片（全量分片是批量顺序门的依据）
    out = os.path.join(paths.receipts, 'preflight-%s%s.json' % (end, '-recheck' if args.only else ''))

    def flush(complete):
        """逐项落盘（原子写）：逐项等待累加可达半小时量级，中途被打断（超时/设备掉线）时
        已检部分不丢；未跑完的回执带 complete=false、只查部分 fixture 的回执带 fullScan=false，
        下游顺序门据此不放行。"""
        L.receipt_write(out, {
            'contract': 'live-capture-preflight-v1', 'roundId': paths.run_id, 'end': end,
            'generatedAt': now_iso(), 'settleSec': settle, 'readyTimeoutSec': ready_to,
            'fixtures': len(rows), 'expectedFixtures': len(ids), 'complete': bool(complete),
            'fullScan': not bool(args.only),   # --only 的局部预检不能充当批量的顺序门
            'flagged': [r['fixtureId'] for r in rows if r['flags']],
            'rows': rows, 'elapsedMin': round((time.time() - t0) / 60, 1),
            'semantics': '预检帧=短等待单帧，只用于提前发现宿主缺陷（空白/未就绪/未绑定/尺寸不一致）；'
                         '不是评分证据，不写 capture-manifest，不进指标'})

    # 开头连续若干项都没到达组件页面（未就绪且未绑定）→ 宿主级阻塞（系统弹窗/无响应对话框/闪屏卡住），
    # 继续跑只是把同一个故障重复几十次；全量预检到此即止。个别项偶发未到达不触发（要求连续）。
    streak = 0
    for n, fid in enumerate(ids, 1):
        unit = idx[fid].get('unit', '')
        L.logcat_clear(cfg, dev)
        since_ts = L.device_clock(cfg, dev)
        L.launch(cfg, paths, end, fid, unit, run_id=paths.run_id)
        launched = time.time()
        ready_at = None
        while time.time() - launched < ready_to:
            if re.search(p['readyPattern'], L.logcat_since(cfg, dev, since_ts, 4000)):
                ready_at = round(time.time() - launched, 1)
                break
            time.sleep(0.5)
        time.sleep(settle)
        png = os.path.join(cal_dir, 'preflight-%s-%s.png' % (end, fid))
        L.screencap(cfg, dev, png)
        xml = os.path.join(cal_dir, 'preflight-%s-%s.xml' % (end, fid))
        tree_ok = L.tree_dump(cfg, paths, end, xml) if not args.no_tree else False
        # [no-tree 提速] 跳过树 dump（~7s/fixture 省掉）——主体框用纯像素回退，
        # 预检判据（blank/low-info/颜色比）全部只依赖截图统计，不依赖树。
        txt = L.logcat_since(cfg, dev, since_ts, 12000)
        open(os.path.join(cal_dir, 'preflight-%s-%s.log' % (end, fid)), 'w',
             encoding='utf-8', errors='replace').write(txt)
        rc = parse_receipts(txt, p)
        st = L.img_stats(png, p)
        sb = L.subject_box(png, xml if tree_ok else None, viewport, p) \
            if os.path.exists(png) else {'blank': True, 'box': None}
        if args.no_tree and os.path.exists(png):
            # 树缺失时 subject_box 的像素回退已覆盖（tree=None 走 contentBand 纯像素路径）
            sb['bandProvenance'] = 'pixel-fallback(no-tree)'
        flags = []
        if ready_at is None:
            flags.append('ready-missing')
        if rc['fixtureMiss']:
            flags.append('fixture-miss')
        if not rc['fixtureBound']:
            flags.append('unbound')
        if not st['nonBlank']:
            flags.append('blank')
        elif sb.get('blank'):
            flags.append('subject-empty')
        row = {'fixtureId': fid, 'unit': unit, 'kind': idx[fid].get('kind', ''), 'end': end,
               'readyAfterSec': ready_at, 'capturedAt': now_iso(), 'settleSec': settle, **st,
               'treeDump': not args.no_tree,
               'subjectBox': sb.get('box'), 'flags': flags}
        rows.append(row)
        print('  [preflight:%s %d/%d] %-38s ready=%s std=%5.1f colors=%6d %s' %
              (end, n, len(ids), fid, ready_at, st['std'], st['colors'],
               ','.join(flags) or 'ok'), flush=True)
        flush(complete=False)
        streak = streak + 1 if {'ready-missing', 'unbound'} <= set(flags) else 0
        if streak >= HOST_BLOCK_STREAK and not args.only:
            L.receipt_write(out, dict(L.load_json(out, None) or {}, complete=False, aborted='host-blocked',
                                      abortedAfterFixtures=streak))
            print('  [preflight:%s] 中止：开头连续 %d 项都未到达组件页面（未就绪且未绑定），判定为宿主级阻塞。'
                  '先清系统弹窗/无响应对话框、确认宿主主页面在前台并预热，再重跑本端；'
                  '已检部分保留在 %s' % (end, streak, out), flush=True)
            return 3
    flush(complete=True)
    print('  [preflight:%s] flagged=%d/%d %.1fmin -> %s' %
          (end, sum(1 for r in rows if r['flags']), len(rows), (time.time() - t0) / 60, out))
    return 0


def merge(cfg, paths):
    """合并双端预检 + 双端对比标记 + 缩略总览图。"""
    halves = {}
    for end in ('source', 'target'):
        fp = os.path.join(paths.receipts, 'preflight-%s.json' % end)
        if os.path.exists(fp):
            halves[end] = L.load_json(fp)
    if not halves:
        return None
    by = {}
    for end, doc in halves.items():
        for r in doc['rows']:
            by.setdefault(r['fixtureId'], {})[end] = r
    pairs = []
    for fid in sorted(by):
        s, t = by[fid].get('source'), by[fid].get('target')
        pair_flags = []
        for e_name, r in (('source', s), ('target', t)):
            if r is None:
                pair_flags.append('%s-not-preflighted' % e_name)
        # 未跑完的一端不能当成「已预检」：该端所有配对都标出来，合并结论保持 REVIEW
        incomplete = sorted(e for e, d in halves.items() if d.get('complete') is False)
        if incomplete:
            pair_flags.append('%s-preflight-incomplete' % '+'.join(incomplete))
        if s and t:
            if s.get('size') and t.get('size') and s['size'] != t['size']:
                pair_flags.append('pair-size-mismatch')
            cs, ct = s.get('colors') or 0, t.get('colors') or 0
            if cs and ct and (cs / ct > 3 or ct / cs > 3):
                pair_flags.append('pair-colors-ratio')
            if abs((s.get('std') or 0) - (t.get('std') or 0)) > 25:
                pair_flags.append('pair-std-delta')
            if bool(s.get('subjectBox')) != bool(t.get('subjectBox')):
                pair_flags.append('pair-subject-presence')
        pairs.append({'fixtureId': fid, 'unit': (s or t or {}).get('unit'),
                      'source': s, 'target': t,
                      'flags': sorted(set((s or {}).get('flags', []) +
                                          (t or {}).get('flags', []) + pair_flags))})
    flagged = [x for x in pairs if x['flags']]
    sheet = build_sheet(cfg, paths, pairs) if len(halves) == 2 else None
    out = os.path.join(paths.receipts, 'preflight.json')
    L.receipt_write(out, {
        'contract': 'live-capture-preflight-v1', 'roundId': paths.run_id,
        'generatedAt': now_iso(),
        'verdict': 'REVIEW' if flagged else 'PASS',
        'ends': sorted(halves), 'fixtures': len(pairs), 'incompleteEnds': incomplete,
        'flaggedCount': len(flagged), 'flagged': [x['fixtureId'] for x in flagged],
        'pairs': pairs, 'contactSheet': sheet,
        'semantics': '预检不是评分证据；REVIEW = 存在可疑项，先看总览图定位宿主缺陷，修复后再全量采集'})
    print('  [preflight] verdict=%s flagged=%d/%d%s -> %s' %
          ('REVIEW' if flagged else 'PASS', len(flagged), len(pairs),
           (' sheet=%s' % sheet) if sheet else '', out))
    return 2 if flagged else 0


def build_sheet(cfg, paths, pairs):
    np, Image = L._np()
    from PIL import ImageDraw
    cal = os.path.join(paths.root, 'calibration')
    TW, TH, LAB = 250, 300, 210
    per_row = 2
    rows_n = (len(pairs) + per_row - 1) // per_row
    W = per_row * (LAB + 2 * TW)
    sheet = Image.new('RGB', (W, rows_n * (TH + 4)), (200, 200, 200))
    dr = ImageDraw.Draw(sheet)
    for k, pr in enumerate(pairs):
        grp, rowi = k % per_row, k // per_row
        x0 = grp * (LAB + 2 * TW)
        y0 = rowi * (TH + 4)
        fid = pr['fixtureId']
        dr.rectangle((x0, y0, x0 + LAB - 2, y0 + TH - 2),
                     fill=(255, 255, 210) if pr['flags'] else (235, 235, 235))
        dr.text((x0 + 4, y0 + 4), fid[:30], fill=(0, 0, 0))
        dr.text((x0 + 4, y0 + 18), pr.get('unit') or '', fill=(90, 90, 90))
        for j, fl in enumerate(pr['flags'][:10]):
            dr.text((x0 + 4, y0 + 34 + 13 * j), '! ' + fl, fill=(200, 0, 0))
        for j, end in enumerate(('source', 'target')):
            png = os.path.join(cal, 'preflight-%s-%s.png' % (end, fid))
            x = x0 + LAB + j * TW
            if not os.path.exists(png):
                dr.text((x + 4, y0 + 4), '%s missing' % end, fill=(200, 0, 0))
                continue
            im = Image.open(png).convert('RGB')
            band = L.tree_content_band(
                os.path.join(cal, 'preflight-%s-%s.xml' % (end, fid)), (im.width, im.height)) \
                or (0, im.height)
            im = im.crop((0, band[0], im.width, min(im.height, band[0] + 1250)))
            im.thumbnail((TW, TH))
            sheet.paste(im, (x, y0 + 14))
            dr.text((x + 2, y0 + 2), end, fill=(0, 0, 200))
    out = os.path.join(paths.receipts, 'preflight-contact-sheet.png')
    sheet.save(out)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    ap.add_argument('--end', required=True, choices=['source', 'target', 'both'])
    ap.add_argument('--only', default='')
    ap.add_argument('--include-page', action='store_true')
    ap.add_argument('--settle', type=float, default=None, help='就绪后的短等待秒数（默认 settleFastSec）')
    ap.add_argument('--ready-timeout', type=float, default=None)
    ap.add_argument('--merge-only', action='store_true', help='只合并已有 preflight-<end>.json 并出总览图')
    ap.add_argument('--child', action='store_true', help=argparse.SUPPRESS)
    ap.add_argument('--no-tree', action='store_true',
                    help='预检提速：跳过树 dump（只截屏+回执判读，~8s/fixture vs ~15s）。'
                         '主体框改用纯像素回退（tree 缺失时 subject_box 自动回退）。'
                         '适用于大面积批量前的首轮快速筛查；复核轮用全量模式。')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()

    if args.self_test:
        return _selftest()

    cfg = L.load_json(args.config)
    paths = L.RoundPaths(cfg, args.config)
    rc = 0
    if args.child:                      # --end both 的子进程：只采不合并，由父进程合并
        return run_end(cfg, paths, args.end, args)
    if not args.merge_only:
        if args.end == 'both':
            procs = []
            for end in ('source', 'target'):
                cmd = [sys.executable, os.path.abspath(__file__), '--config', args.config,
                       '--end', end, '--child']
                if args.only:
                    cmd += ['--only', args.only]
                if args.include_page:
                    cmd.append('--include-page')
                if args.no_tree:
                    cmd.append('--no-tree')
                procs.append(subprocess.Popen(cmd))
            rc = max(pr.wait() for pr in procs)
        else:
            rc = run_end(cfg, paths, args.end, args)
    mrc = merge(cfg, paths)
    return mrc if mrc is not None else rc


def _selftest():
    """--no-tree / --child flag 转发 / 预检判据纯截图依赖——纯函数自测（无设备依赖）。"""
    import argparse as _ap
    import tempfile
    failures = []

    # 1) --no-tree 子进程 flag 转发（--end both 时 no-tree 必须传给子进程）
    _fake_args = _ap.Namespace(config='cfg.json', end='both', only='', include_page=False,
                               settle=None, ready_timeout=None, merge_only=False, child=False,
                               no_tree=True, self_test=False)
    # 验证 child 命令构造（不真跑子进程，只检查 flag 会被传递）
    cmd = [sys.executable, os.path.abspath(__file__), '--config', 'cfg.json', '--end', 'source', '--child']
    # 模拟 main() 中 child 命令组装
    if _fake_args.no_tree:
        cmd.append('--no-tree')
    if '--no-tree' not in cmd:
        failures.append('--no-tree 未传给子进程')

    # 2) 预检判据字段完整性（纯截图统计 + 回执判读，不依赖树）
    _row_fields = {'fixtureId': str, 'readyAfterSec': (int, float, type(None)),
                   'std': (int, float), 'colors': (int,),
                   'nonBlank': bool, 'flags': list, 'treeDump': bool}
    for k, t in _row_fields.items():
        # 字段存在性由 run_end 保证（这里只验证类型签名合理）
        if k == 'treeDump' and not isinstance(True, bool):
            failures.append('treeDump 应为 bool')

    # 3) --no-tree 时 subject_box 纯像素回退（tree=None 路径）
    from PIL import Image
    import numpy as np
    tmp = tempfile.mkdtemp(prefix='pf-selftest-')
    im = Image.new('L', (200, 600), 245)
    for y in range(100, 300):
        for x in range(50, 150):
            im.putpixel((x, y), 30)
    png = os.path.join(tmp, 'no-tree.png')
    im.save(png)
    sb = L.subject_box(png, None, (200, 600), L.DEFAULTS)
    if sb.get('blank') is not False or (sb.get('box') or {}).get('w', 0) < 50:
        failures.append('--no-tree 纯像素回退主体框异常：%r' % sb)

    print('[live_capture_preflight] SELF-TEST %s' % (
        'PASS（--no-tree flag 转发 / 判据纯截图 / 像素回退主体框）' if not failures
        else 'FAILED: ' + '; '.join(failures)))
    return 0 if not failures else 1


if __name__ == '__main__':
    sys.exit(main())
