#!/usr/bin/env python3
"""三粒度 pair compare 抽取器（report 层展现口径）。

用法：pair_compare_extract.py --config eval-config.json

产出（供 build_report.py 可选消费；本脚本不改动任何计分口径）：
  metrics/pair-compare.json
    - floors: 边缘对齐 region（像素行能量安静带吸附）+ 组合数据（冻结响应抽取）
    - components: 代码层卡片抽取（三方证据链：组件源码字段引用 × 冻结响应值 ×
      dom 文本命中，按 functionId→楼层收敛）
  metrics/video-previews.json + metrics/video-previews/
    - poster 首帧 + filmstrip 抽帧带（ffmpeg；缺失则跳过并披露）

原则：
  - region 统一归一化 [x, y, w, h]（宽高制，与 units_metrics/discover_units 同口径）
  - 组件 region 由证据链定界，未命中如实 N/A 给原因，不虚构区域
  - previewSsim 是预览层参考，不入 units 计分（计分口径 STATE_UNBOUND 等如实保留）

config 可选块 pairCompare（全部字段缺省时优雅降级）：
  sourceRoot      源工程根（组件 sourceEvidence 相对解析；缺省→组件全部 N/A）
  bundleDir       冻结包目录（含 bundle.json + bytes/；缺省→无组合数据）
  functionFloorMap {functionId: floor:unitId}（楼层归属声明）
  genericKeys     过泛字段黑名单（覆盖默认）
  pad/clusterMaxSpan/ffmpeg   抽取参数与工具路径
"""
import argparse
import json
import os
import re
import shutil
import subprocess

try:
    import numpy as np
    from PIL import Image
    _HAS_NUMPY_PIL = True
except ImportError:
    _HAS_NUMPY_PIL = False

import eval_lib as L

DEFAULT_GENERIC_KEYS = {'name', 'title', 'subtitle', 'message', 'code', 'tab',
                        'text', 'id', 'content', 'class', 'success'}
DEFAULT_PAD = 0.012
DEFAULT_SPAN = 0.35


def norm_text(s):
    return re.sub(r'\s+', '', str(s or ''))


def load_json(p):
    return json.load(open(p)) if p and os.path.exists(p) else None


def walk_texts(o, out, key=None, depth=0):
    """收集响应中的中文字符串值（带字段名），列表取前 8 项。"""
    if depth > 5:
        return
    if isinstance(o, dict):
        for k, v in o.items():
            if isinstance(v, str):
                s = v.strip()
                if 2 <= len(s) <= 24 and any('\u4e00' <= c <= '\u9fff' for c in s):
                    out.append({'key': k, 'value': s})
            else:
                walk_texts(v, out, k, depth + 1)
    elif isinstance(o, list):
        for v in o[:8]:
            walk_texts(v, out, key, depth + 1)


def ssim_gray(a, b):
    """窗口 SSIM（灰度，动态范围 255；常数必须按 0.01·255/0.03·255 缩放）。"""
    from numpy.lib.stride_tricks import sliding_window_view
    win = 7
    if a.shape[0] < win or a.shape[1] < win:
        return 1.0 - float(np.abs(a - b).mean()) / 255
    mu_a = sliding_window_view(a, (win, win)).mean(axis=(2, 3))
    mu_b = sliding_window_view(b, (win, win)).mean(axis=(2, 3))
    sa = sliding_window_view(a, (win, win)).std(axis=(2, 3))
    sb = sliding_window_view(b, (win, win)).std(axis=(2, 3))
    cov = sliding_window_view(a, (win, win)) - mu_a[..., None, None]
    cov = cov * (sliding_window_view(b, (win, win)) - mu_b[..., None, None])
    cov = cov.mean(axis=(2, 3))
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    return float((((2 * mu_a * mu_b + c1) * (2 * cov + c2)) /
                  ((mu_a ** 2 + mu_b ** 2 + c1) * (sa ** 2 + sb ** 2 + c2))).mean())


def region_ssim(pa, pb, region, max_w=400):
    ims = []
    for p in (pa, pb):
        im = Image.open(p).convert('L')
        W, H = im.size
        x, y, w, h = region
        im = im.crop((round(x * W), round(y * H), round((x + w) * W), round((y + h) * H)))
        if im.width > max_w:
            im = im.resize((max_w, max(1, round(im.height * max_w / im.width))))
        ims.append(np.asarray(im, dtype=np.float64))
    a, b = ims
    if a.shape != b.shape:
        hh = min(a.shape[0], b.shape[0])
        a, b = a[:hh], b[:hh]
    return ssim_gray(a, b)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    args = ap.parse_args()
    cfg = L.load_config(args.config)
    dirs = L.out_dirs(cfg)
    pc_cfg = cfg.get('pairCompare') or {}
    notes = []

    src_root = pc_cfg.get('sourceRoot')
    bundle_dir = pc_cfg.get('bundleDir')
    fn_floor = pc_cfg.get('functionFloorMap') or {}
    generic = set(pc_cfg.get('genericKeys') or DEFAULT_GENERIC_KEYS)
    pad = float(pc_cfg.get('pad', DEFAULT_PAD))
    span_max = float(pc_cfg.get('clusterMaxSpan', DEFAULT_SPAN))
    ffmpeg = pc_cfg.get('ffmpeg') or L.find_bin('ffmpeg')

    metrics = load_json(f'{dirs["metrics"]}/metrics.json')
    units_json = load_json(f'{dirs["root"]}/units.json')
    if units_json is None:
        raise SystemExit('units.json 未生成（先跑 discover_units.py）')
    states = [r['state'] for r in (metrics or {}).get('perState', [])] or \
        [s.get('state') for s in cfg.get('stateMatrix', []) if s.get('state')]
    if not states:
        raise SystemExit('无状态可处理（metrics.json / stateMatrix 均为空）')
    st0 = states[0]

    # ---------------------------------------------------------------- dom 文本
    dom = load_json(f'{dirs["source"]}/{st0}.dom.json')
    text_nodes = [n for n in (dom or {}).get('nodes', []) if n.get('text')]
    for n in text_nodes:
        n['_t'] = norm_text(n['text'])

    def dom_nodes_with_text(value):
        v = norm_text(value)
        return [n for n in text_nodes
                if v == n['_t'] or (len(v) >= 3 and v in n['_t'])
                or (len(n['_t']) >= 3 and n['_t'] in v)]

    def union_bbox(nodes):
        x0 = min(n['bounds'][0] for n in nodes)
        y0 = min(n['bounds'][1] for n in nodes)
        x1 = max(n['bounds'][0] + n['bounds'][2] for n in nodes)
        y1 = max(n['bounds'][1] + n['bounds'][3] for n in nodes)
        return [x0, y0, x1 - x0, y1 - y0]

    # ---------------------------------------------------------------- 冻结包请求
    reqs = []
    bundle = load_json(f'{bundle_dir}/bundle.json' if bundle_dir else None)
    if bundle:
        for state in bundle.get('states', []):
            for r in state.get('requests', []):
                p = (r.get('request') or {}).get('parameters', {})
                fid = p.get('functionId') or p.get('data', {}).get('functionId')
                rf = (r.get('response') or {}).get('file')
                resp = load_json(f'{bundle_dir}/{rf}') if rf else None
                if resp is None:
                    continue
                texts = []
                walk_texts(resp.get('data', {}).get('body', {}), texts)
                reqs.append({'fid': fid, 'requestId': r.get('requestId'), 'texts': texts})
    else:
        notes.append('bundleDir 未配置或不可读 → 组合数据/组件数据绑定缺失（楼层仍可边缘对齐）')

    # ---------------------------------------------------------------- 1. 楼层边缘对齐
    shot_a = L.shot_path(dirs['source'], st0)
    bands = []
    if _HAS_NUMPY_PIL and os.path.exists(shot_a):
        im = np.asarray(Image.open(shot_a).convert('L'), dtype=np.float64)
        H = im.shape[0]
        row_std = im.std(axis=1)
        quiet = row_std < 10
        y = 0
        while y < H:
            if quiet[y]:
                y2 = y
                while y2 < H and quiet[y2]:
                    y2 += 1
                if y2 - y >= 4:
                    bands.append((y / H, y2 / H))
                y = y2
            else:
                y += 1

    def snap_edge(v, win=0.05):
        cands = [e for a, b in bands for e in (a, b) if abs(e - v) <= win]
        return min(cands, key=lambda e: abs(e - v)) if cands else v

    floors = {}
    for u in units_json.get('units', []):
        if u.get('level') != 'floor' or not u.get('region'):
            continue
        reg = u['region']  # [x,y,w,h]
        if bands:
            y0 = snap_edge(reg[1])
            y1 = snap_edge(reg[1] + reg[3])
            aligned = [reg[0], max(0, y0), reg[2], min(1, y1) - max(0, y0)]
        else:
            aligned = reg
            if not _HAS_NUMPY_PIL:
                notes.append('numpy/PIL 缺失 → 楼层边缘对齐降级为声明 region')
        inside = [n for n in text_nodes
                  if reg[1] <= n['bounds'][1] + n['bounds'][3] * 0.5 <= reg[1] + reg[3]]
        floors[u['unitId']] = {
            'declaredRegion': [round(v, 4) for v in reg],
            'alignedRegion': [round(v, 4) for v in aligned],
            'alignedFrom': ('像素行能量安静带吸附（行 std<10、连续≥4 行、±0.05 窗口）'
                            f'；区域内 dom 文本元素 {len(inside)} 个'),
        }

    for q in reqs:  # 组合数据
        fl = fn_floor.get(q['fid'])
        if not fl or fl not in floors:
            continue
        comp = floors[fl].setdefault('composition', {
            'functionId': q['fid'], 'requestId': q['requestId'], 'texts': []})
        seen = set(comp['texts'])
        for t in q['texts']:
            if t['value'] not in seen and len(comp['texts']) < 12:
                comp['texts'].append(t['value'])
                seen.add(t['value'])

    # ---------------------------------------------------------------- 2. 组件代码层抽取
    comps = [u for u in units_json.get('units', []) if u.get('level') == 'component']
    out_comps = []
    shot_b = L.shot_path(dirs['target'], st0)
    for u in comps:
        files, src = [], ''
        for rel in (u.get('sourceEvidence') or []):
            p = os.path.join(src_root, rel) if src_root else rel
            if os.path.exists(p):
                src += open(p, encoding='utf-8', errors='ignore').read()
                files.append(rel)
        if not src_root:
            out_comps.append({'unitId': u['unitId'], 'region': None,
                              'reason': 'pairCompare.sourceRoot 未配置 → 代码层抽取不可用'})
            continue
        if not src:
            out_comps.append({'unitId': u['unitId'], 'region': None,
                              'reason': '源码证据文件缺失（sourceEvidence 不可读）'})
            continue
        hits = []  # (floor, dom node, key, fid, value)
        for q in reqs:
            fl = fn_floor.get(q['fid'])
            if not fl:
                continue
            for t in q['texts']:
                if t['key'] in generic or len(t['key']) < 4:
                    continue
                if not re.search(r'\b' + re.escape(t['key']) + r'\b', src):
                    continue
                for n in dom_nodes_with_text(t['value']):
                    hits.append((fl, n, t['key'], q['fid'], t['value']))
        if not hits:  # 源码硬编码文本兜底（仅命中即用，无楼层约束收敛）
            for m in re.findall(r'\'([\u4e00-\u9fff][\u4e00-\u9fffA-Za-z0-9·、，]{1,11})\''
                                r'|"([\u4e00-\u9fff][\u4e00-\u9fffA-Za-z0-9·、，]{1,11})"', src):
                lit = m[0] or m[1]
                for n in dom_nodes_with_text(lit):
                    hits.append(('(code)', n, '(code literal)', '(source)', lit))
        if not hits:
            out_comps.append({'unitId': u['unitId'], 'region': None, 'sourceFiles': files,
                              'reason': '代码字段引用与硬编码文本均未在当前态 dom/OCR 命中'
                                        '（弹层组件或非首屏态渲染，不虚构区域）'})
            continue
        by_floor = {}
        for h in hits:
            by_floor.setdefault(h[0], []).append(h)
        fl, fl_hits = max(by_floor.items(), key=lambda kv: len(kv[1]))
        bbox = union_bbox([h[1] for h in fl_hits])
        if bbox[3] > span_max:
            out_comps.append({'unitId': u['unitId'], 'region': None, 'sourceFiles': files,
                              'matchedTexts': sorted({h[4] for h in fl_hits})[:8],
                              'reason': f'锚文本 y 跨度 {bbox[3]:.2f} 超上限'
                                        f'（跨楼层/错配嫌疑），不虚构区域'})
            continue
        region = [max(0, bbox[0] - pad), max(0, bbox[1] - pad),
                  min(1, bbox[0] + bbox[2] + 2 * pad) - max(0, bbox[0] - pad),
                  min(1, bbox[1] + bbox[3] + 2 * pad) - max(0, bbox[1] - pad)]
        pv = {'unitId': u['unitId'], 'region': [round(v, 4) for v in region],
              'sourceFiles': files, 'floor': fl,
              'matchedTexts': sorted({h[4] for h in fl_hits})[:8],
              'dataBinding': sorted({h[3] for h in fl_hits if h[3] != '(source)'}),
              'matchedKeys': sorted({h[2] for h in fl_hits if h[2] != '(code literal)'})}
        if _HAS_NUMPY_PIL:
            try:
                pv['previewSsim'] = round(region_ssim(shot_a, shot_b, region), 5)
            except Exception as e:
                pv['previewSsimError'] = str(e)[:80]
        out_comps.append(pv)

    # ---------------------------------------------------------------- 3. 录屏预览帧
    vp_states = {}
    if ffmpeg:
        vp_dir = f'{dirs["metrics"]}/video-previews'
        os.makedirs(vp_dir, exist_ok=True)
        for st in states:
            entry = {}
            for side, tag in (('source', 'a'), ('target', 'b')):
                mp4 = f'{dirs[side]}/{st}.mp4'
                if not os.path.exists(mp4):
                    continue
                poster, strip = f'{vp_dir}/{st}.{tag}.poster.jpg', f'{vp_dir}/{st}.{tag}.filmstrip.png'
                try:
                    if not os.path.exists(poster):
                        subprocess.run([ffmpeg, '-y', '-loglevel', 'error', '-i', mp4,
                                        '-frames:v', '1', '-vf', 'scale=270:-1', poster],
                                       check=True)
                    if not os.path.exists(strip):
                        subprocess.run([ffmpeg, '-y', '-loglevel', 'error', '-i', mp4,
                                        '-vf', 'fps=1/0.7,scale=170:-1,tile=6x1',
                                        '-frames:v', '1', strip], check=True)
                    entry[tag] = {'poster': f'video-previews/{st}.{tag}.poster.jpg',
                                  'filmstrip': f'video-previews/{st}.{tag}.filmstrip.png',
                                  'mp4': f'../{side}/{st}.mp4'}
                except subprocess.CalledProcessError as e:
                    notes.append(f'录屏预览帧抽取失败 {st}.{tag}: {e}')
            if entry:
                vp_states[st] = entry
    else:
        notes.append('ffmpeg 不可用 → 录屏预览帧（poster/filmstrip）跳过（视频仍由 '
                     'build_report 内嵌，黑盒可辨识性降级）')

    out = {
        'version': 1,
        'generatedBy': 'pair_compare_extract.py（skill 资产）',
        'note': ('report 层展现口径：组件 region 由「源码字段引用×冻结响应值×dom 文本命中」'
                 '三方证据链定界并按楼层收敛；previewSsim 为预览层参考，不入 units 计分'),
        'notes': notes,
        'floors': floors,
        'components': out_comps,
        'componentSummary': {
            'total': len(comps),
            'withRegion': sum(1 for c in out_comps if c.get('region')),
            'na': sum(1 for c in out_comps if not c.get('region')),
        },
    }
    json.dump(out, open(f'{dirs["metrics"]}/pair-compare.json', 'w'),
              ensure_ascii=False, indent=1)
    json.dump({'version': 1, 'states': vp_states},
              open(f'{dirs["metrics"]}/video-previews.json', 'w'),
              ensure_ascii=False, indent=1)
    print(f'pair-compare: floors {len(floors)} (aligned'
          f'{"+composition" if reqs else ""}), components '
          f'{out["componentSummary"]["withRegion"]}/{len(comps)} with region')
    print(f'video-previews: {list(vp_states) or "跳过"}')
    for n in notes:
        print(f'  note: {n}')


if __name__ == '__main__':
    main()
