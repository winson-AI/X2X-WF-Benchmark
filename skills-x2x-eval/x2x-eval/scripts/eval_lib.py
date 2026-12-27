#!/usr/bin/env python3
"""x2x-eval 共享库：配置装载 + 度量核心。

所有轮次相关输入（路径/状态集/阈值/权重）来自 eval-config.json；
本库不含任何具体评估轮次的表述与数据。

度量口径（与 references/methodology.md §3 一致）：
  DOM    = OCR 文本元素（归一化串）匹配 F1，同串多元素按中心最近贪心配对
  文本   = 字符 bigram 多重集 F1
  布局   = 匹配元素中心距≤40px ∧ 宽比∈[0.6,1.67]；对齐口径先去全局中位偏移
  样式   = 字形紧采样色差ΔRGB≤60 ∧ 字高比∈[0.7,1.43]
  偏移画像 = 中位偏移 + 纵向缩放拟合 + 符号构成 + 深度单调性
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unicodedata
from collections import Counter
from fractions import Fraction

import numpy as np
from PIL import Image

from capture_evidence import load_evidence
import geometry_contract as geometry
import metric_contract as MC

# ---------------------------------------------------------------- config


def load_config(path):
    with open(path, encoding='utf-8') as stream:
        cfg = load_evidence(stream.read())
    for key in ('run', 'ends', 'dataContract', 'stateMatrix'):
        if key not in cfg:
            raise SystemExit(f'eval-config 缺少必填段: {key}（见 config/eval-config.schema.md）')
    if not cfg['dataContract'].get('failClosed', False):
        raise SystemExit('数据契约必须 failClosed=true（references/methodology.md §2）')
    if cfg.get('handoffProtocol') or 'handoffSnapshot' in (cfg.get('comparabilityGate') or {}):
        from handoff_evidence import verify_config
        verify_config(cfg)
    return cfg


def out_dirs(cfg):
    """标准产物目录布局（SKILL.md 输出契约）。"""
    root = cfg['run']['outputRoot']
    d = {'root': root, 'metrics': f'{root}/metrics',
         'source': f'{root}/source', 'target': f'{root}/target',
         'functional': f'{root}/functional', 'perf': f'{root}/perf'}
    for v in d.values():
        os.makedirs(v, exist_ok=True)
    return d


def derived_states(cfg, config_path=None):
    """由 mock-set manifest / 实拍清单派生的状态（静态 + 交互 after）。

    口径与报告层 / comparability 门禁同一规则：manifest fixtures（interactive 派生 #after）
    + 实拍清单出现而 manifest 未登记的单元（页面级状态常见，unit 取实拍行）。
    stateMatrix 的合并由 states_of 负责；本函数只做派生，保证单一实现不漂移。
    """
    import live_capture_lib as CL
    pt = CL.RoundPaths(cfg, config_path or 'eval-config.json')
    manifest = CL.load_json(pt.manifest, {}) or {}
    iv = (CL.load_json(pt.interactivity, {}) or {}).get('byFixture') or {}
    fixtures = [f for f in (manifest.get('fixtures') or []) if isinstance(f, dict) and f.get('id')]
    known = {f['id'] for f in fixtures}
    for end in ('source', 'target'):
        mp = os.path.join(pt.end_dir(end), 'capture-manifest.json')
        for r in ((CL.load_json(mp, {}) or {}).get('rows') or []):
            fid = r.get('fixtureId')
            if fid and fid not in known:
                known.add(fid)
                fixtures.append({'id': fid, 'unit': r.get('unit', 'component'),
                                 'kind': r.get('kind', '')})
    out = []
    for f in fixtures:
        fid = f['id']
        unit = f.get('unit', 'component')
        inter = iv.get(fid) == 'interactive' or bool(f.get('interactive')) \
            or f.get('protocol') == 'interactive'
        out.append({'state': fid, 'unit': unit, 'kind': f.get('kind', ''),
                    'phase': 'static', 'interactive': inter,
                    'provenance': f.get('provenance', f.get('standard', 'synthetic'))})
        if inter:
            out.append({'state': fid + '#after', 'unit': unit, 'kind': f.get('kind', ''),
                        'phase': 'after', 'interactive': True,
                        'provenance': f.get('provenance', 'synthetic')})
    return out


def states_of(cfg, config_path=None):
    """状态分母：stateMatrix 优先 + manifest/实拍派生并入。

    为什么：stateMatrix 只列页面态的轮次里，像素/DOM/视频/结构层若只取 stateMatrix，
    已实拍的 card/floor/component 会整体漏出指标层（perState 仅页面态），
    报告均值/判定分布与评分层分母打架。派生单元缺截图时各指标层记 MISSING/NA 留分母。
    """
    out = [s['state'] for s in (cfg.get('stateMatrix') or [])]
    if cfg.get('handoffProtocol'):
        return out
    seen = set(out)
    for st in derived_states(cfg, config_path):
        if st['state'] not in seen:
            seen.add(st['state'])
            out.append(st['state'])
    return out


def shot_path(end_dir, state):
    return f'{end_dir}/{state}.png'


def find_bin(name):
    """查找外部二进制（PATH 优先，回退 Homebrew/本地常用路径，避免全局改 PATH 遮蔽受管 python3）。"""
    found = shutil.which(name)
    if found:
        return found
    for d in ('/opt/homebrew/bin', '/usr/local/bin'):
        cand = os.path.join(d, name)
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def index_gate_rows(rows, allow_aliases=True):
    # A fixture alias must never hide an exact state's N/A verdict.
    indexed = {r['state']: r for r in rows if r.get('state')}
    if allow_aliases:
        for row in rows:
            if row.get('fixtureId'):
                indexed.setdefault(row['fixtureId'], row)
    return indexed


def _receipts(folder, state, end=None):
    """A dedicated after receipt supplements, never masks, the base binding."""
    if not folder or not state:
        return
    for key in ([state[:-6], state] if state.endswith('#after') else [state]):
        path = Path(folder) / (key + '.capture.json')
        if not path.is_file():
            continue
        with path.open(encoding='utf-8') as stream:
            data = load_evidence(stream.read())
        if not isinstance(data, dict) or data.get('state', key) != key:
            raise ValueError(f'invalid capture receipt {path}')
        if end and data.get('end', end) != end:
            raise ValueError(f'capture end mismatch: {path}')
        if data.get('status') == 'FAILED':
            raise ValueError(f'failed capture: {path}')
        yield data, key != state


def _receipt_geometry(data):
    evidence = data.get('evidence')
    nested = evidence.get('captureSpace') if isinstance(evidence, dict) else None
    return _merge_space(_merge_space(None, data.get('captureSpace')), nested)


def read_capture_space(end_dir, state, manifest_row=None):
    """Resolve every declared coordinate system for this image."""
    result = _merge_space(None, (manifest_row or {}).get('captureSpace'))
    for data, _ in _receipts(end_dir, state):
        result = _merge_space(result, _receipt_geometry(data))
    return result


def capture_mode(cs):
    if isinstance(cs, dict):
        if cs.get('mode') or cs.get('space'):
            return cs.get('mode') or cs.get('space')
        if type(cs.get('preCropped')) is bool:
            return 'app-content' if cs['preCropped'] else 'full-screen'
    return cs if isinstance(cs, str) else None


def is_precrop_content_space(cs):
    """判断是否已预裁剪为 app-content 坐标空间（去状态栏/系统栏，禁止二次裁带）。"""
    return capture_mode(cs) == 'app-content' and (
        not isinstance(cs, dict) or cs.get('preCropped', True) is True)


def _merge_space(current, declared):
    """Allow mode-only standalone receipts, never contradictory units or offsets."""
    if declared is None:
        return current
    mode = capture_mode(declared)
    if mode not in ('app-content', 'full-screen'):
        raise ValueError('invalid capture mode')
    if current is not None and capture_mode(current) != mode:
        raise ValueError('conflicting screenshot spaces')
    if isinstance(declared, str):
        return current or declared
    if declared.get('preCropped', mode == 'app-content') is not (mode == 'app-content'):
        raise ValueError('invalid preCropped flag, synchronize App Content before scoring')
    if any(k in declared for k in ('contentBounds', 'rawViewport', 'artifactViewport', 'contentViewport')):
        declared = geometry.validate_space(declared)
    else:
        # Older captures may declare just the mode. Do not accept partial
        # contradictory claims as if they were those legacy declarations.
        expected = dict(unit='px', rectFormat='xywh',
                        coordinateSpace='app-content' if mode == 'app-content' else 'raw-screen')
        if any(k in declared and declared[k] != v for k, v in expected.items()):
            raise ValueError('incomplete or contradictory capture geometry')
    if isinstance(current, dict):
        for key in ('rawViewport', 'contentBounds', 'statusBarPx', 'preCropped', 'unit', 'rectFormat', 'coordinateSpace'):
            if key in current and key in declared and current[key] != declared[key]:
                raise ValueError('conflicting screenshot ' + key)
        return {**current, **declared}
    return declared


def _check_channel_bytes(data, channel, path):
    from capture_evidence import digest
    expected = []
    native = data.get('captures', {})
    if not isinstance(native, dict):
        raise ValueError('invalid capture digests')
    if channel in native:
        expected.append(native[channel])
    for row in (data, data.get('channels')):
        if isinstance(row, dict) and isinstance(row.get(channel), dict) and 'sha256' in row[channel]:
            expected.append(row[channel]['sha256'])
    for row in (data, data.get('evidence')):
        space = row.get('captureSpace') if isinstance(row, dict) else None
        captures = space.get('captures') if isinstance(space, dict) else None
        if isinstance(captures, dict) and channel in captures:
            expected.append(captures[channel])
    if expected and set(map(str, expected)) != {digest(Path(path))}:
        raise ValueError(f'{channel} digest mismatch')


def scoring_dom(path, state, end, space):
    """Only a frozen tree in the same measured space can describe this image."""
    import dom_adapter
    path = Path(path)
    for data, after in _receipts(path.parent, state, end):
        _check_channel_bytes(data, 'afterDom' if after else 'dom', path)
    try:
        dom = dom_adapter.load_dom(path)
    except (SystemExit, KeyError, TypeError, AttributeError) as exc:
        raise ValueError('invalid frozen DOM') from exc
    if dom.get('stateId', state) != state:
        raise ValueError('DOM state mismatch')
    expected = 'app-content' if is_precrop_content_space(space) else 'raw-screen'
    space_name = dom.get('coordinateSpace', expected)
    # Older adapter names describe normalized values or a raw device origin.
    if space_name == 'device-px':
        space_name = 'raw-screen'
    if space_name not in (expected, 'normalized'):
        raise ValueError('DOM and screenshot coordinate spaces differ')
    size = geometry.viewport(dom.get('viewport'))
    if isinstance(space, dict) and space.get('artifactViewport', size) != size:
        raise ValueError('DOM viewport differs from captureSpace')
    image_path = path.parent / (state + '.png')
    if image_path.is_file():
        with Image.open(image_path) as image:
            if list(image.size) != size:
                raise ValueError('DOM viewport differs from screenshot size')
    return dom


def screenshot_spaces(cfg, state, dirs, ends=('source', 'target'), manifest_rows=None, images=None):
    """Use the same declared geometry for gate, pixel and video evaluation."""
    entries = (cfg.get('comparabilityGate') or cfg).get('states') or []
    entry = next((row for row in entries if isinstance(row, dict) and row.get('state') == state), {})
    evidence = entry.get('evidence') or {}
    specs = {row['state']: row for row in cfg.get('stateMatrix') or []}
    spec = specs.get(state) or (specs.get(state[:-6]) if state.endswith('#after') else None) or {}
    spec_space = spec.get('captureSpace')
    spaces = {}
    for end in ends:
        row = (manifest_rows or {}).get(end) or {}
        png = Path((images or {}).get(end) or shot_path(dirs[end], state))
        receipts = list(_receipts(png.parent, png.stem, end))
        planned = spec_space.get(end, spec_space) if isinstance(spec_space, dict) else spec_space
        if (isinstance(planned, dict) and planned.get('mode') == 'app-content'
                and planned.get('preCropped') is False):
            # An active Hook takes a raw image and publishes a verified derivative.
            from capture_hook import active
            if active(cfg):
                raw = geometry.validate_space(planned)
                planned = geometry.capture_space(raw['rawViewport'], raw['contentBounds'],
                                                 status_bar_px=raw['statusBarPx'], pre_cropped=True)
                if not any(_receipt_geometry(data) for data, _ in receipts):
                    raise ValueError('missing app-content receipt')
        cs = None
        for declared in (planned, (evidence.get(end) or {}).get('captureSpace'),
                         row.get('captureSpace')):
            cs = _merge_space(cs, declared)
        for data, after in receipts:
            cs = _merge_space(cs, _receipt_geometry(data))
            if png.is_file():
                _check_channel_bytes(data, 'after' if after else 'screenshot', png)
        if png.is_file():
            if isinstance(cs, dict) and 'artifactViewport' in cs:
                with Image.open(png) as image:
                    if list(image.size) != cs['artifactViewport']:
                        raise ValueError('screenshot size differs from captureSpace')
        spaces[end] = cs
    if len({is_precrop_content_space(cs) for cs in spaces.values()}) > 1:
        raise ValueError('mixed screenshot spaces')
    return spaces


def video_content_box(video, frame_size, screenshot_space=None, receipt_path=None):
    """Resolve XYWH in decoded video pixels, once, before any resize or ROI."""
    movie = Path(video)
    path = Path(receipt_path) if receipt_path else movie.with_suffix('.capture.json')
    interaction = movie.parent.parent.name == 'interaction' and movie.stem in ('source', 'target')
    if interaction and not receipt_path:
        base = movie.parent.parent.parent / movie.stem / (movie.parent.name + '.capture.json')
        if base.is_file():
            path = base
    receipt = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    if not isinstance(receipt, dict):
        raise ValueError('invalid video capture receipt')
    if path == movie.with_suffix('.capture.json'):
        _check_channel_bytes(receipt, 'video', movie)
    elif interaction and 'interactionDigests' in receipt:
        from capture_evidence import digest
        if (receipt.get('interactionDigests') or {}).get(movie.name) != digest(movie):
            raise ValueError('interaction recording digest mismatch')
    cs = _merge_space(screenshot_space, _receipt_geometry(receipt))
    vs = receipt.get('videoCaptureSpace')
    size = geometry.viewport(frame_size)
    if vs is not None:
        vs = geometry.validate_space(vs)
        if size != vs['artifactViewport']:
            raise ValueError('decoded frame does not match videoCaptureSpace')
    if is_precrop_content_space(cs):
        if not isinstance(cs, dict) or 'contentBounds' not in cs:
            # Legacy mode-only declarations cannot establish a raw offset.
            if vs and vs['mode'] != 'app-content':
                raise ValueError('conflicting video and screenshot spaces')
            still = path.with_name(path.name[:-len('.capture.json')] + '.png')
            if not vs and (not still.is_file() or geometry.verify_png(still) != size):
                raise ValueError('unverified app-content video viewport')
            return vs['contentBounds'] if vs and not vs['preCropped'] else [0, 0, *size]
        cs = geometry.validate_space(cs)
        if vs and any(cs[k] != vs[k] for k in ('mode', 'rawViewport', 'contentBounds', 'statusBarPx')):
            raise ValueError('conflicting video and screenshot geometry')
        if size == cs['contentViewport']:
            return [0, 0, *size]
        if size != cs['rawViewport']:
            raise ValueError('decoded frame matches neither content nor raw viewport')
        return cs['contentBounds']
    if isinstance(cs, dict) and 'artifactViewport' in cs and size != cs['artifactViewport']:
        raise ValueError('decoded frame differs from screenshot viewport')
    if vs and vs['mode'] == 'app-content':
        if cs:
            raise ValueError('conflicting video and screenshot spaces')
        return [0, 0, *size] if vs['preCropped'] else vs['contentBounds']
    return None


def prepare_video_frames(video, frames, screenshot_space=None):
    """Normalize extracted frames before the individual metric's sampling step."""
    if not frames:
        raise ValueError('no decoded video frames')
    with Image.open(frames[0]) as first:
        content = video_content_box(video, first.size, screenshot_space)
    crop_video_frames(frames, content)
    return content


def crop_video_frames(frames, content=None, subject=None):
    """Crop extracted temporary frames. The subject is relative to the content."""
    if not frames or (content is None and subject is None):
        return frames
    with Image.open(frames[0]) as first:
        viewport = first.size
    x, y, w, h = geometry.xywh(content if content is not None else [0, 0, *viewport], pixels=True)
    if x < 0 or y < 0 or x+w > viewport[0] or y+h > viewport[1]:
        raise ValueError('video content outside frame')
    if subject is not None:
        a, b, sw, sh = geometry.xywh(subject, pixels=True)
        if a < 0 or b < 0 or a+sw > w or b+sh > h:
            raise ValueError('video subject outside content')
        x, y, w, h = x+a, y+b, sw, sh
    region = (x, y, x+w, y+h)
    for name in frames:
        with Image.open(name) as image:
            if image.size != viewport:
                raise ValueError('video frame size changed')
            if (w, h) == viewport:
                continue
            cropped = image.crop(region)
        cropped.save(name)
    return frames


# ---------------------------------------------------------------- OCR 通道（同法测量的实现）

_OCR_CACHE = {}


def ocr_elements(png, venv_py=None, w=1080, h=2400, use_cache=True):
    """OCR 截图 → [(normText, cx, cy, w, h)]，像素坐标、原点左上。

    坐标系陷阱（pitfalls C）：OCR 引擎原点在左下，此处统一换算为左上原点。
    venv_py：OCR 依赖所在的解释器（与宿主不同环境时指定）。
    """
    key = (png, w, h)
    if use_cache and key in _OCR_CACHE:
        return list(_OCR_CACHE[key])
    py = venv_py or sys.executable
    code = (
        "from ocrmac.ocrmac import OCR\n"
        "from PIL import Image\n"
        "import json\n"
        f"im = Image.open({png!r})\n"
        'res = OCR(im, language_preference=["zh-Hans"]).recognize()\n'
        "out = []\n"
        "for text, conf, box in res:\n"
        "    x, y, bw, bh = box\n"
        f"    x0, x1 = x * {w}, (x + bw) * {w}\n"
        f"    cy = (1 - y - bh / 2) * {h}\n"
        f"    out.append((text, round((x0 + x1) / 2), round(cy), round(x1 - x0), round(bh * {h})))\n"
        "print(json.dumps(out, ensure_ascii=False))\n")
    try:
        r = subprocess.run([py, '-c', code], capture_output=True, text=True, timeout=180)
        raw = json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        return []
    out = [(norm_text(t), cx, cy, w2, h2) for t, cx, cy, w2, h2 in raw]
    if use_cache:
        _OCR_CACHE[key] = list(out)
    return out


def norm_text(t):
    t = unicodedata.normalize('NFKC', t)
    return ''.join(ch for ch in t if not ch.isspace() and ch not in '。，、·:：;；|')


# ---------------------------------------------------------------- 文本/DOM


def bigrams(s):
    return [s[i:i + 2] for i in range(len(s) - 1)] if len(s) > 1 else [s]


def multiset_f1(list_a, list_b):
    ca, cb = Counter(list_a), Counter(list_b)
    inter = sum((ca & cb).values())
    if inter == 0:
        return 0.0
    return 2 * inter / (sum(ca.values()) + sum(cb.values()))


def text_metrics(ea, eb):
    """文本一致率：字符 bigram F1（主）+ 元素串 F1（辅）。"""
    ca = [t for t, *_ in ea]
    cb = [t for t, *_ in eb]
    return {
        'textCharF1': multiset_f1(
            [g for t in ca for g in bigrams(t)], [g for t in cb for g in bigrams(t)]),
        'textElemF1': multiset_f1(ca, cb),
    }


def match_elements(ea, eb):
    """按归一化串贪心配对（同串多元素按中心最近配）。"""
    used_b = set()
    pairs = []
    for ta, cxa, cya, wa, ha in ea:
        cands = [(j, tb, cx, cy, w, h) for j, (tb, cx, cy, w, h) in enumerate(eb)
                 if tb == ta and j not in used_b]
        if not cands:
            continue
        j, tb, cxb, cyb, wb, hb = min(
            cands, key=lambda c: abs(c[3] - cya) + abs(c[2] - cxa))
        used_b.add(j)
        pairs.append({'ta': ta, 'ax': cxa, 'ay': cya, 'aw': wa, 'ah': ha,
                      'bx': cxb, 'by': cyb, 'bw': wb, 'bh': hb})
    return pairs


def dom_metrics(ea, eb, pairs):
    inter = len(pairs)
    return {'dom': 2 * inter / (len(ea) + len(eb)) if ea and eb else 0.0,
            'domElements': {'a': len(ea), 'b': len(eb), 'matched': inter}}


# ---------------------------------------------------------------- 布局 + 偏移画像


def layout_metrics(pairs, dist=40, wratio=(0.6, 1.67)):
    """布局（严格 + 对齐后）+ 偏移分布画像。

    反向偏移相消假象（pitfalls C）：位置类指标强制附偏移画像，
    含符号构成与随深度单调性，禁止仅凭中位数下结论。
    """
    if not pairs:
        return None
    lo, hi = wratio
    ok = sum(1 for p in pairs
             if abs(p['ax'] - p['bx']) <= dist and abs(p['ay'] - p['by']) <= dist
             and lo <= p['aw'] / max(p['bw'], 1) <= hi)
    dys = sorted(p['ay'] - p['by'] for p in pairs)
    dxs = sorted(p['ax'] - p['bx'] for p in pairs)
    dy_med = dys[len(dys) // 2]
    dx_med = dxs[len(dxs) // 2]
    ok_al = sum(1 for p in pairs
                if abs(p['ax'] - p['bx'] - dx_med) <= dist
                and abs(p['ay'] - p['by'] - dy_med) <= dist
                and lo <= p['aw'] / max(p['bw'], 1) <= hi)
    # 纵向缩放拟合 dy = a + b*depth（depth 用源端 y 代理）
    ys = np.array([p['ay'] for p in pairs], dtype=float)
    d = np.array([p['ay'] - p['by'] for p in pairs], dtype=float)
    if len(pairs) >= 3 and ys.std() > 1:
        b = float(np.polyfit(ys, d, 1)[0])
        a = float(np.mean(d - b * ys))
        resid = float(np.std(d - (a + b * ys)))
    else:
        b, a, resid = 0.0, float(np.mean(d)), 0.0
    # 符号构成 + 深度单调性
    pos = float(np.mean(d > 0))
    neg = float(np.mean(d < 0))
    # Constant offsets have zero variance. Pearson correlation is undefined.
    mono = None
    if len(pairs) >= 3 and ys.std() > 1 and np.ptp(d) > 0:
        mono = round(float(abs(np.corrcoef(ys, d)[0, 1])), 3)
    return {
        'layout': ok / len(pairs),
        'layoutAligned': ok_al / len(pairs),
        'offsetMedian': {'dx': dx_med, 'dy': dy_med},
        'vScaleSlope': round(b, 5), 'vScaleResidual': round(resid, 2),
        'offsetProfile': {'posFrac': round(pos, 3), 'negFrac': round(neg, 3),
                          'depthCorrelation': mono},
        'centerDistMean': round(float(np.mean(
            [max(abs(p['ax'] - p['bx']), abs(p['ay'] - p['by'])) for p in pairs])), 1),
        'n': len(pairs),
    }


# ---------------------------------------------------------------- 样式


def load_rgb(png, w=1080, h=2400):
    im = Image.open(png).convert('RGB')
    if im.size != (w, h):
        im = im.resize((w, h), Image.LANCZOS)
    return np.asarray(im)


def _glyph_color(img, cx, cy, w, h):
    x0, x1 = max(0, int(cx - 10)), min(w, int(cx + 10))
    y0, y1 = max(0, int(cy - 8)), min(h, int(cy + 8))
    if x1 <= x0 or y1 <= y0:
        return None
    return img[y0:y1, x0:x1].reshape(-1, 3).mean(axis=0)


def style_metrics(pairs, imga, imgb, delta=60, hratio=(0.7, 1.43), wh=(1080, 2400)):
    """样式：字形紧采样平均色差 ≤delta ∧ 字高比窗口。"""
    if not pairs:
        return None
    lo, hi = hratio
    sok, deltas = 0, []
    for p in pairs:
        va = _glyph_color(imga, p['ax'], p['ay'], *wh)
        vb = _glyph_color(imgb, p['bx'], p['by'], *wh)
        if va is None or vb is None:
            continue
        dd = float(np.abs(va - vb).mean())
        hr = p['ah'] / max(p['bh'], 1)
        deltas.append(dd)
        if dd <= delta and lo <= hr <= hi:
            sok += 1
    if not deltas:
        return None
    return {'style': sok / len(deltas),
            'glyphDeltaMean': round(float(np.mean(deltas)), 1), 'n': len(deltas)}


# ---------------------------------------------------------------- 交互 / 关键路径


def interaction_metrics(sa, sb):
    """交互一致率：交互结果一致性（双成功/双失败计一致）+ requestId 命中集 Jaccard。"""
    ta, tb = sa.get('tabs', []), sb.get('tabs', [])
    parts = []
    if ta or tb:
        n = max(len(ta), len(tb))
        agree = 0
        for i in range(n):
            # A missing action has no outcome. Only explicit paired failures agree.
            if i >= len(ta) or i >= len(tb):
                continue
            oa, ob = ta[i].get('ok'), tb[i].get('ok')
            if type(oa) is bool and oa is ob:
                agree += 1
        parts.append(agree / n)
    ha, hb = set(sa.get('hitIds', [])), set(sb.get('hitIds', []))
    if ha or hb:
        parts.append(len(ha & hb) / len(ha | hb))
    score = raw_mean(parts) if (ta or ha) else None
    return score, len(ha), len(hb), len(ha & hb)


def _boot_observation(row):
    """Both capture summaries and replay logs can attest startup."""
    boot = row.get('boot')
    if type(boot) is bool:
        return boot
    if not isinstance(boot, dict) or not str(boot.get('phase', '')).endswith('.boot'):
        return None
    detail = boot.get('summary', {})
    if not isinstance(detail, dict):
        return None
    for part in (boot, detail):
        if 'stateId' in part and row.get('state') != part['stateId']:
            return None
        for key in ('ok', 'verified', 'success'):
            if key in part and part[key] is not True:
                return False if part[key] is False else None
    return True


def key_path_result(sa, sb, min_hits=4):
    """Missing observations stay outside the comparable count, inside the planned count."""
    checks = []
    for row in (sa, sb):
        started, hits = _boot_observation(row), row.get('hits')
        if started is None or type(hits) is not int or hits < 0:
            return None
        if 'hitIds' in row:
            ids = row['hitIds']
            if (not isinstance(ids, list) or not all(isinstance(v, str) and v.strip() for v in ids)
                    or len(set(ids)) != hits):
                return None
        checks.append(started and hits >= min_hits)
    return all(checks)


def key_path_pass(sa, sb, min_hits=4):
    return key_path_result(sa, sb, min_hits) is True


# ---------------------------------------------------------------- 汇总


def raw_mean(values):
    # Preserve threshold equality even for repeated decimal values such as 0.95.
    return float(sum(map(MC.number, values)) / len(values)) if values else None


def mean_agg(rows, key, nd=5):
    vals = [r[key] for r in rows if isinstance(r.get(key), (int, float))]
    return {'mean': raw_mean(vals) if nd is None else (round(float(np.mean(vals)), nd) if vals else None),
            'n': len(vals), 'na': len(rows) - len(vals)}


# ---------------- 主体裁剪（A1）+ 按面积/单元类型的阈值（A2） ----------------
# 隔离单元渲染在大面积留白画布上：整图 std/色数被留白稀释，稀疏小部件（定位栏、回顶按钮）
# 过不了整页阈值而被判「低信息量」。口径修正：门禁的 std/色数在各端自身主体框上计算；
# 色数阈值随裁剪面积缩放（colors ∝ area^colorsExp）并按单元类型给系数。裁剪框与生效阈值
# 逐状态写进回执，报告披露。
#
# 像素评分的比较区域（scoreAlign）：
#   own = 各端按自身主体框裁剪，左上角对齐后比较交集区域。宿主偏移由起点门禁校验。
#       两端主体框的位置/尺寸差作为诊断量（subjectDelta）单独披露，不计入分数。
#   union = 并集框、两端同一坐标（位置不同时逐位置取最差），保留供比对。

CROP_DEFAULTS = {
    'cropTo': 'subject-bbox',       # subject-bbox | none（none = 整图旧口径）
    'minCropAreaRatio': 0.0005,     # 并集框面积/整图 < 此值 → 主体过小，回退整图并注明
    'colorsExp': 0.5,               # 色数阈值随面积缩放的指数
    'colorsFloor': 150.0,           # 缩放下限（避免小部件阈值趋近 0）
    'unitFactor': {'component': 0.6, 'floor': 0.8, 'group': 0.8, 'card': 1.0, 'page': 1.0},
    'blankMinStd': 8.0,             # 裁剪区 std 低于此值 = 空白
    'blankMinColors': 50,           # 裁剪区去重色数低于此值 = 空白
    'disjointIou': 0.1,             # 两端自身主体框 IoU 低于此值 = 位置不同 → own-boxes-min（仅 union）
    'scoreAlign': 'own',            # 像素评分比较区域：own | union | diff-bbox
    'minCompareSide': 8,            # own：两端主体框交集边长低于此值 → 无法比较（NA）
    'subjectDeltaFlagPx': 8,        # 主体框位置/尺寸差超过此值的状态在摘要里单列（诊断）
    'pageCrop': 'full-screen',      # page 粒度比较口径：full-screen（默认，全屏整图不裁剪，
                                    #   状态栏等 OS chrome 如实入图入分）| content-band（旧内容带口径）
}


def _iou(a, b):
    x1, y1 = max(a['x'], b['x']), max(a['y'], b['y'])
    x2 = min(a['x'] + a['w'], b['x'] + b['w'])
    y2 = min(a['y'] + a['h'], b['y'] + b['h'])
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    union = a['w'] * a['h'] + b['w'] * b['h'] - inter
    return inter / union if union > 0 else 0.0


def crop_boxes(crop):
    """union 口径的裁剪框列表：subject-bbox → [并集框]；own-boxes-min → [源端自身框, 目标端自身框]
    （两个位置各比一次，逐指标取最差：一端有部件另一端是空白的位置会得到低分，位置错误不被
    并集框里的留白稀释）；full-frame → [None]。own 口径见 score_candidates。"""
    if not crop:
        return [None]
    if crop.get('mode') == 'subject-bbox':
        return [crop['box']]
    if crop.get('mode') == 'own-boxes-min':
        return list(crop['boxes'])
    return [None]


def crop_cfg(cfg):
    """normalization.cropTo / normalization.crop 合并默认值。"""
    n = cfg.get('normalization') or {}
    c = dict(CROP_DEFAULTS)
    c['unitFactor'] = dict(CROP_DEFAULTS['unitFactor'])
    c.update(n.get('crop') or {})
    if n.get('cropTo'):
        c['cropTo'] = n['cropTo']
    return c


def subject_delta(boxes):
    """两端主体框的位置/尺寸差（目标端 − 源端，设备像素）与 IoU。诊断量，不计入像素分。"""
    a, b = boxes[0], boxes[1]
    return {'dx': b['x'] - a['x'], 'dy': b['y'] - a['y'],
            'dw': b['w'] - a['w'], 'dh': b['h'] - a['h'],
            'iou': round(_iou(a, b), 4)}


def clip_box_to_band(box, band):
    """裁剪框 ∩ 内容带（纵向）：剔除状态栏/导航栏等 OS chrome；交集为空 → None。
    状态栏不是项目代码，任何比较区域不得包含（content-origin-v1）。"""
    if not box or not band:
        return box
    y0 = max(int(box['y']), int(band[0]))
    y1 = min(int(box['y']) + int(box['h']), int(band[1]))
    if y1 <= y0:
        return None
    return {'x': box['x'], 'y': y0, 'w': box['w'], 'h': y1 - y0}


def bands_intersection(bands, default=None):
    """双端内容带纵向交集（同坐标比较区）；任一端缺带 → default（如实回退并披露）。"""
    bs = list((bands or {}).values())
    if not bs or any(not b for b in bs):
        return default
    y0, y1 = max(int(b[0]) for b in bs), min(int(b[1]) for b in bs)
    return [y0, y1] if y1 > y0 else default


def band_mismatch(bands):
    """双端内容带是否不一致（同一区间剔除状态栏的前提下，两端宿主内容起点不同 → 如实披露）。"""
    a, b = (bands or {}).get('source'), (bands or {}).get('target')
    return bool(a and b and [int(a[0]), int(a[1])] != [int(b[0]), int(b[1])])


def pair_content_band(png_a, png_b):
    """一对截图的共同内容带（双端内容带交集；任一端无带 → None）。

    像素类整图判定的前置裁剪入口：先以同一区间剔除状态栏，再做整图统计。"""
    import live_capture_lib as LC
    bands = {}
    for end, png in (('source', png_a), ('target', png_b)):
        xml = '%s.xml' % png
        bands[end] = LC.content_band(png, xml if os.path.exists(xml) else None)[0]
    return bands_intersection(bands)


def diff_bbox_arr(a, b, band=None):
    """diff-bbox（diff-bbox-aligned-v2，与 diff_crop_report.diff_bbox 同一策略，作用于已加载数组）：
    RGB 逐通道最大绝对差 → 非全 0 的首/末行、首/末列围成包围盒。
    band=[y0,y1]（整图坐标）：先剔状态栏/导航栏再求差（状态栏属 OS chrome，不入比较区）；
    返回框为整图坐标（y 已加回 band 起点）。返回 (box|None, identical, diffAreaRatio)。"""
    import numpy as np
    if a.shape != b.shape:
        from PIL import Image as _PILImage
        b = np.asarray(_PILImage.fromarray(b.astype(np.uint8)).resize(
            (a.shape[1], a.shape[0])), dtype=np.int16)
    yoff = 0
    if band:
        yoff = int(band[0])
        a, b = a[yoff:int(band[1])], b[yoff:int(band[1])]
    d = np.abs(a.astype(np.int16) - b.astype(np.int16)).max(axis=2)
    nz = d > 0
    rows = np.where(nz.any(axis=1))[0]
    cols = np.where(nz.any(axis=0))[0]
    area = float(nz.mean())
    if len(rows) == 0 or len(cols) == 0:
        return None, True, 0.0
    y0, y1 = int(rows[0]) + yoff, int(rows[-1]) + yoff
    x0, x1 = int(cols[0]), int(cols[-1])
    return {'x': x0, 'y': y0, 'w': x1 - x0 + 1, 'h': y1 - y0 + 1}, False, area


def comparison_crop(crop, sizes, canvas):
    """Project native XYWH boxes and content bands onto the scoring canvas.

    Edges are rounded outwards with exact integer arithmetic. Subject deltas
    stay in the original pixels for layout diagnostics.
    """
    if not crop or all(list(size) == list(canvas) for size in sizes.values()):
        return crop
    w, h = geometry.viewport(canvas)

    def projected(box, end):
        if not box:
            return None
        width, height = sizes[end]
        x, y, r, b = geometry.ltrb([box[k] for k in ('x', 'y', 'w', 'h')])
        x, y = x*w//width, y*h//height
        return dict(x=x, y=y, w=(r*w+width-1)//width-x, h=(b*h+height-1)//height-y)

    def band(values, end):
        if not values:
            return None
        height = sizes[end][1]
        # Keep only pixels lying entirely inside the valid content.
        return [(values[0]*h+height-1)//height, values[1]*h//height]

    ends = {e: dict(v, box=projected(v.get('box'), e))
            for e, v in (crop.get('ends') or {}).items()}
    bands = {e: band(v, e) for e, v in (crop.get('bands') or {}).items()}
    cb = bands_intersection(bands, band(crop.get('contentBand'), 'source'))
    own = [ends.get(e, {}).get('box') for e in ('source', 'target')]
    result = dict(crop, ends=ends, bands=bands, contentBand=cb)
    if crop.get('box'):
        if all(own):
            from live_capture_lib import union_box
            result['box'] = union_box(*own)
        else:
            result['box'] = projected(crop['box'], 'source')
    if crop.get('boxes'):
        result['boxes'] = [projected(box, e) for box, e in
                           zip(crop['boxes'], ('source', 'target'))]
    return result


def has_ssim_window(image):
    """The existing SSIM filter discards six boundary pixels on every edge."""
    return min(image.shape[:2]) > 12


def score_candidates(full_a, full_b, crop, cfg=None):
    """像素评分用的待比区域列表（每个候选 a/b 形状相同）；调用方逐候选计算后取最差。

    裁剪顺序：① 先以双端共同内容带（contentBand，双端内容带交集）在两端裁掉同一区间的
      状态栏；② 再按 crop 口径四边定界（own / union）；③ 对 ①② 之后的区域做像素比较。
    own（默认）：各端按自身主体框裁剪（框已限定在共同内容带内），左上角对齐，比较交集 →
      恒为 1 个候选；
      meta.subjectDelta 披露两端主体框的位置/尺寸差（不计入分数）。
    union：crop_boxes 的每个框两端同一坐标裁剪 → 候选数 = 框数。
    整图回退 / cropTo=none：1 个整图候选（强制裁到双端内容带交集 contentBand，状态栏不入比较区）。
    page 全屏（pageCrop=full-screen，默认）：page 粒度状态不裁剪——1 个全屏整图候选
      （mode=page-full-frame，状态栏等 OS chrome 如实入图入分）。
    候选 a 为 None 表示交集过小无法比较（meta.tooSmall=True）→ 调用方记 NA。"""
    cc = crop_cfg(cfg or {})
    ends = (crop or {}).get('ends') or {}
    sd = crop.get('subjectDelta') if crop else None
    if not crop or crop.get('mode') in ('full-frame', 'page-full-frame') \
            or not (crop.get('box') or crop.get('boxes')):
        # page-full-frame：全屏整图候选（含状态栏；page 粒度不裁剪——contentBand 不生效）
        cb = None if (crop or {}).get('pageFullFrame') else (crop or {}).get('contentBand')
        a, b = full_a, full_b
        if cb:
            a, b = full_a[cb[0]:cb[1]], full_b[cb[0]:cb[1]]
        return [{'a': a, 'b': b,
                 'meta': {'mode': (crop or {}).get('mode') or 'full-frame', 'box': None, 'boxes': None,
                          'compare': {'w': int(a.shape[1]), 'h': int(a.shape[0])},
                          'contentBand': cb, 'subjectDelta': None,
                          'areaRatio': round((cb[1] - cb[0]) / float(full_a.shape[0]), 5) if cb else 1.0,
                          'reason': (crop or {}).get('reason')}}]
    cc = crop_cfg(cfg or {})
    if cc['scoreAlign'] == 'diff-bbox':
        # 共同比较区间 = 双端像素差非全 0 的包围盒（首/末行、首/末列；先剔状态栏）。
        # 双端同框同坐标；差异区外完全一致的边缘不参与指标。回退两例如实标注：
        #   diff-empty（双端逐像素一致）→ 整图（带内）；差异区 < minCompareSide → 主体并集框
        cb = (crop or {}).get('contentBand')
        # diff_bbox_arr 自带 band 处理（内部先裁带再求差、返回整图坐标）：传全图数组，勿预先裁带
        box, identical, area = diff_bbox_arr(full_a, full_b, band=cb)
        ba, bb = (full_a, full_b) if not cb else (full_a[cb[0]:cb[1]], full_b[cb[0]:cb[1]])
        reason, mode = None, 'diff-bbox'
        if identical:
            box, mode, reason = None, 'full-frame', (
                'diff-empty：双端逐像素一致（无非零行/列）→ 回退整图（内容带内）')
        elif box and min(int(box['w']), int(box['h'])) < int(cc['minCompareSide']):
            u = clip_box_to_band(crop.get('box'), cb)
            if u:
                box, reason = u, ('diff-too-small：差异区边长 < %s px → 回退双端主体框并集'
                                  % cc['minCompareSide'])
        a, b = full_a, full_b
        if box:
            a = full_a[box['y']:box['y'] + box['h'], box['x']:box['x'] + box['w']]
            b = full_b[box['y']:box['y'] + box['h'], box['x']:box['x'] + box['w']]
        elif cb:
            a, b = ba, bb               # diff-empty 回退：整图=内容带内（状态栏仍不入比较区）
        return [{'a': a, 'b': b,
                 'meta': {'mode': mode, 'box': box, 'boxes': crop.get('boxes'),
                          'compare': {'w': int(a.shape[1]), 'h': int(a.shape[0])},
                          'contentBand': cb, 'subjectDelta': crop.get('subjectDelta'),
                          'areaRatio': crop.get('areaRatio'),
                          'diffAreaRatio': round(area, 5),
                          'reason': reason or crop.get('reason')}}]
    own = {e: clip_box_to_band((ends.get(e) or {}).get('box'),
                               (crop.get('contentBand') or (crop.get('bands') or {}).get(e)))
           for e in ('source', 'target')}
    # 两端主体框基本不相交（IoU < disjointIou）= 部件渲染在了不同位置（如悬浮按钮落在不同角落），
    # 这是真实缺陷而非亚像素偏移：不进入 own 对齐，沿用逐位置各比一次取最差（own-boxes-min）
    disjoint = bool(sd) and float(sd.get('iou', 1.0)) < float(cc['disjointIou'])
    if cc['scoreAlign'] == 'own' and all(own.values()) and not disjoint:
        ea = full_a[own['source']['y']:own['source']['y'] + own['source']['h'],
                  own['source']['x']:own['source']['x'] + own['source']['w']]
        eb = full_b[own['target']['y']:own['target']['y'] + own['target']['h'],
                  own['target']['x']:own['target']['x'] + own['target']['w']]
        h, w = min(ea.shape[0], eb.shape[0]), min(ea.shape[1], eb.shape[1])
        meta = {'mode': 'own-boxes', 'box': None, 'boxes': [own['source'], own['target']],
                'compare': {'w': w, 'h': h}, 'subjectDelta': sd,
                'areaRatio': crop.get('areaRatio'), 'reason': crop.get('reason')}
        if min(h, w) < int(cc['minCompareSide']):
            meta['tooSmall'] = True
            return [{'a': None, 'b': None, 'meta': meta}]
        return [{'a': ea[:h, :w], 'b': eb[:h, :w], 'meta': meta}]
    out = []
    for bx in crop_boxes(crop):
        bx = clip_box_to_band(bx, crop.get('contentBand'))
        a, b = full_a, full_b
        if bx:
            a = a[bx['y']:bx['y'] + bx['h'], bx['x']:bx['x'] + bx['w']]
            b = b[bx['y']:bx['y'] + bx['h'], bx['x']:bx['x'] + bx['w']]
        h, w = min(a.shape[0], b.shape[0]), min(a.shape[1], b.shape[1])
        out.append({'a': a[:h, :w], 'b': b[:h, :w],
                    'meta': {'mode': crop.get('mode'), 'box': bx, 'boxes': crop.get('boxes'),
                             'compare': {'w': w, 'h': h}, 'subjectDelta': sd,
                             'areaRatio': crop.get('areaRatio'), 'reason': crop.get('reason')}})
    return out


def crop_from_pair(png_a, png_b, xml_a=None, xml_b=None, cfg=None):
    """任意一对截图 → subject_crop_box 同构的 crop 字典（噪声底标定用：pairsDir 内无状态名/树）。
    xml 缺失时主体框按全图（不含无法确定的内容带）计算，并在 ends.<end>.bandless 标明。"""
    import live_capture_lib as LC
    boxes, detail, bands = [], {}, {}
    # 第一遍：各端先按自身内容带求主体框，收集各自的带（cb 需双端带求交，不能先用）
    raw = []
    for end, png, xml in (('source', png_a, xml_a), ('target', png_b, xml_b)):
        sb = LC.subject_box(png, xml, None, LC.DEFAULTS, band=None)
        raw.append((end, sb))
        bands[end] = sb.get('band')
    cb = bands_intersection(bands)
    # 第二遍：按双端共同内容带裁剪主体框，保证同区间口径
    for end, sb in raw:
        bx = clip_box_to_band(sb.get('box'), cb or sb.get('band'))
        detail[end] = {'box': bx, 'blank': bool(sb.get('blank')),
                       'bandless': sb.get('band') is None, 'ownBand': bands[end],
                       'band': sb.get('band'), 'bandProvenance': sb.get('bandProvenance')}
        boxes.append(bx)
    if any(b is None for b in boxes):
        return {'box': None, 'mode': 'full-frame', 'reason': 'subject-blank-one-end',
                'ends': detail, 'areaRatio': 1.0, 'bands': bands, 'contentBand': cb,
             'bandMismatch': band_mismatch(bands)}
    with Image.open(png_a) as im:
        W, H = im.size
    box = clip_box_to_band(LC.union_box(*boxes), cb)
    return {'box': box, 'boxes': boxes, 'mode': 'subject-bbox', 'reason': None, 'ends': detail,
            'areaRatio': round((box['w'] * box['h']) / float(W * H), 5) if box else 0.0,
            'subjectDelta': subject_delta(boxes), 'bands': bands, 'contentBand': cb,
             'bandMismatch': band_mismatch(bands)}


def threshold_basis(cfg, metrics_dir):
    """阈值口径说明：噪声底回执（metrics/noise-floor.json）是否已按计分的比较区域标定。

    裁剪口径（cropTo≠none）下，整图标定的阈值/噪声底不能直接套用；这里按回执如实分三种情况。
    """
    if crop_cfg(cfg or {})['cropTo'] == 'none':
        return '验收阈值与噪声底为整图口径（与计分一致）'
    nf = {}
    p = os.path.join(metrics_dir, 'noise-floor.json')
    if os.path.exists(p):
        try:
            nf = json.load(open(p, encoding='utf-8')) or {}
        except (OSError, ValueError):
            nf = {}
    if not nf.get('calibrated'):
        return ('验收阈值（thresholds）与噪声底按整图标定；噪声底未按裁剪口径标定，按阈值判定的通过与否'
                '只作参考，须用 noise_floor.py 重标')
    st = nf.get('suggestedThresholds') or {}
    sug = ' / '.join('%s %s %s' % (k, '&lt;' if k == 'lpips' else '≥', v) for k, v in st.items() if k in ('ssim', 'lpips'))
    head = ('噪声底已标定（%s 对，%s，比较区域 %s）' % (nf.get('scoredPairs') or nf.get('pairs'),
             {'same-end-repeat': '同一 fixture 同一端重复截图', 'repeatRuns': '同一 fixture 同一端重复截图',
             'pairsDir': '人工确认合格对'}.get(
                 nf.get('pairKind'), nf.get('pairKind') or '口径未注明'), '、'.join(nf.get('scoringBasis') or [])))
    if not nf.get('basisConsistent', True):
        return head + '，<b>与计分比较区域 %s 不一致</b>：建议阈值不可用，按阈值判定的通过与否只作参考' % \
            nf.get('scoringBasisExpected')
    tail = ('建议阈值 %s；按阈值判定的通过与否可用（验收阈值以 config.thresholds 为准）' % (sug or '见 noise-floor.json'))
    if nf.get('pairKind') in ('same-end-repeat', 'repeatRuns'):
        tail += '。重复截图只量采集噪声，不含跨端渲染差异：过线说明「差异不是采集噪声」，不过线不代表还原不合格'
    return head + '，与计分口径一致；' + tail


def subject_delta_summary(deltas, cfg=None):
    """逐状态 subjectDelta → 摘要（最大偏移 + 超过 subjectDeltaFlagPx 的状态清单）。"""
    cc = crop_cfg(cfg or {})
    flag = float(cc['subjectDeltaFlagPx'])
    items = [(st, d) for st, d in (deltas or {}).items() if d]
    if not items:
        return None
    mag = lambda d: max(abs(d[k]) for k in ('dx', 'dy', 'dw', 'dh'))
    return {'states': len(items), 'flagPx': flag,
            'maxAbs': {k: max(abs(d[k]) for _, d in items) for k in ('dx', 'dy', 'dw', 'dh')},
            'positionMismatch': [{'state': st, **d} for st, d in items
                                 if float(d.get('iou', 1.0)) < float(cc['disjointIou'])],
            'overPosition': [{'state': st, **d} for st, d in items
                             if max(abs(d['dx']), abs(d['dy'])) > flag],
            'overSize': [{'state': st, **d} for st, d in items
                         if max(abs(d['dw']), abs(d['dh'])) > flag]}


def subject_crop_box(cfg, state, dirs, ends=('source', 'target'), unit=None, manifest_rows=None, images=None):
    """双端主体外接框并集（设备像素）。

    返回 {'box': {x,y,w,h}|None, 'mode': 'subject-bbox'|'own-boxes-min'|'full-frame'|'page-full-frame',
    'reason', 'ends', 'areaRatio', 'subjectDelta'}。
    box=None 的情形：cropTo=none / 任一端缺 png 或布局树 / 任一端主体空白 / 主体过小。
    每端主体框 = 宿主内容带内与背景色不同的像素外接矩形（live_capture_lib.subject_box）。
    page 粒度（pageCrop=full-screen，默认）：不裁剪、不做内容带/主体框定界——全屏整图
    （mode=page-full-frame，状态栏等 OS chrome 如实入图入分）；pageCrop=content-band
    为旧口径（主体框 ∩ 内容带）。unit 可由调用方显式传入（门禁条目/清单行已知时），
    缺省由 state_unit（stateMatrix > capture-manifest > mock-set > unitByFixture）解析。"""
    cc = crop_cfg(cfg)
    images = images or {end: shot_path(dirs[end], state) for end in ends}
    cap_spaces = screenshot_spaces(cfg, state, dirs, ends, manifest_rows, images)
    precrop_both = len(ends) >= 2 and all(is_precrop_content_space(cap_spaces.get(e)) for e in ends)

    def _with_cs(res):
        if any(cap_spaces.values()):
            res['captureSpace'] = cap_spaces
        if precrop_both:
            res['preCropped'] = True
        return res

    # 页面比较完整的已声明截图。同步后的图像始终只包含 App Content。
    if cc.get('pageCrop') != 'content-band' and (unit or state_unit(cfg, state, dirs)) == 'page':
        return _with_cs({'box': None, 'boxes': None, 'mode': 'page-full-frame',
                         'reason': 'page-app-content' if precrop_both else 'page-full-screen-v1（page 粒度不裁剪）', 'ends': {},
                         'areaRatio': 1.0, 'bands': {}, 'contentBand': None,
                         'bandMismatch': None, 'pageFullFrame': True})
    import live_capture_lib as LC
    # 内容原点（截图操作记录/树实测）：所有裁剪框强制 ∩ 内容带，状态栏不入比较区；
    # 若双端已声明预裁剪 app-content 空间，跳过 content_band 避免二次裁掉应用顶部内容
    bands = {}
    if not precrop_both:
        for end in ends:
            png = images[end]
            xml = str(Path(png).with_suffix('.xml'))
            if os.path.exists(png):
                b, _prov = LC.content_band(png, xml if os.path.exists(xml) else None, None)
                bands[end] = b
    cb = None if precrop_both else bands_intersection(bands)
    if cc['cropTo'] == 'none':
        return _with_cs({'box': None, 'mode': 'full-frame', 'reason': 'cropTo=none', 'ends': {},
                         'areaRatio': 1.0, 'bands': bands, 'contentBand': cb,
                         'bandMismatch': band_mismatch(bands)})
    boxes, detail = [], {}
    for end in ends:
        png = images[end]
        xml = str(Path(png).with_suffix('.xml'))
        tree = Path(png).with_suffix('.dom.json')
        has_tree = os.path.isfile(xml)
        if not has_tree and precrop_both and tree.is_file():
            # Synchronized App Content has no need for an Android window tree
            # to infer bars. Keep the tree requirement via the frozen adapter.
            scoring_dom(tree, state, end, cap_spaces[end])
            has_tree = True
        if not (os.path.exists(png) and has_tree):
            return _with_cs({'box': None, 'mode': 'full-frame', 'reason': '%s-png-or-tree-missing' % end,
                             'ends': {}, 'areaRatio': 1.0, 'bands': bands, 'contentBand': cb,
                             'bandMismatch': band_mismatch(bands)})
        if precrop_both:
            with Image.open(png) as _im:
                _h = _im.size[1]
            sb = LC.subject_box(png, xml, None, LC.DEFAULTS, band=[0, _h], pre_cropped=True)
            bx = sb.get('box')
        else:
            sb = LC.subject_box(png, xml, None, LC.DEFAULTS, band=cb)
            bx = clip_box_to_band(sb.get('box'), cb or sb.get('band'))
        detail[end] = {'box': bx, 'blank': bool(sb.get('blank')),
                       'band': sb.get('band'), 'bandProvenance': sb.get('bandProvenance'),
                       'ownBand': bands.get(end)}
        boxes.append(bx)
    if any(b is None for b in boxes):
        return _with_cs({'box': None, 'mode': 'full-frame', 'reason': 'subject-blank-one-end',
                         'ends': detail, 'areaRatio': 1.0, 'bands': bands, 'contentBand': cb,
                         'bandMismatch': band_mismatch(bands)})
    with Image.open(images[ends[0]]) as im:
        W, H = im.size
    own_ratio = max(round((b['w'] * b['h']) / float(W * H), 5) for b in boxes)
    if own_ratio < float(cc['minCropAreaRatio']):
        return _with_cs({'box': None, 'mode': 'full-frame', 'reason': 'subject-too-small',
                         'ends': detail, 'areaRatio': own_ratio, 'bands': bands, 'contentBand': cb,
                         'bandMismatch': band_mismatch(bands)})
    if _iou(*boxes) < float(cc['disjointIou']):
        # 两端把同一部件渲染在不同位置：并集框大部分是留白，会再次稀释；union 口径改为逐位置
        # 对比取最差（own 口径本就各端按自身框裁剪，不受影响）
        return _with_cs({'box': None, 'boxes': boxes, 'mode': 'own-boxes-min',
                         'reason': 'subject-position-mismatch(iou<%s)' % cc['disjointIou'],
                         'ends': detail, 'areaRatio': own_ratio, 'subjectDelta': subject_delta(boxes),
                         'bands': bands, 'contentBand': cb,
                         'bandMismatch': band_mismatch(bands)})
    box = LC.union_box(*boxes) if precrop_both else clip_box_to_band(LC.union_box(*boxes), cb)
    return _with_cs({'box': box, 'mode': 'subject-bbox', 'reason': None, 'ends': detail,
                     'areaRatio': round((box['w'] * box['h']) / float(W * H), 5) if box else 0.0,
                     'subjectDelta': subject_delta(boxes), 'bands': bands, 'contentBand': cb,
                     'bandMismatch': band_mismatch(bands)})


def crop_region(path, box):
    """读图并裁到 box（None = 整图）→ float64 RGB 数组。"""
    im = Image.open(path).convert('RGB')
    if box:
        im = im.crop((box['x'], box['y'], box['x'] + box['w'], box['y'] + box['h']))
    return np.asarray(im, dtype=np.float64)


# ---------------- 交互可观测变化（interaction-effect-v1） ----------------
# 交互有效性判据的度量原语：交互前后必须有可观测变化（像素 / DOM / 数据任一通道非平凡），
# 否则该交互样本不构成验证证据（「点了但什么都没发生」= 空确认）。三通道口径：
#   Δpixel：同端 before/after 灰度 MAE 与差异像素占比（阈值 = max(固定小阈值, 噪声底建议)，
#           basis 随行披露——无噪声底标定时用固定阈值并注明，不冒充已标定）；
#   ΔDOM：  归一 dom.json 规范化串或节点数变化（缺文件 → 通道 N/A 披露，不冒充「无变化」）；
#   Δdata： 调用方传入（事件回执负载 / after 数据身份变化）；None = 通道不可用。
INTERACTION_EFFECT_DEFAULTS = {
    'pixelMaeMin': 1.0,           # 同端 before/after 灰度 MAE ≥ 此值 = 像素有变化（灰阶单位）
    'pixelDiffRatioMin': 0.0005,  # 差异像素占比 ≥ 此值亦判有变化（防纯抗锯齿抖动的备用通道）
}


def interaction_effect_cfg(cfg):
    """interactionEffect 阈值合并默认值（eval-config 顶层 interactionEffect 块可覆写）。"""
    c = dict(INTERACTION_EFFECT_DEFAULTS)
    override = (cfg or {}).get('interactionEffect', {})
    if not isinstance(override, dict):
        raise ValueError('interactionEffect must be an object')
    c.update(override)
    for key in INTERACTION_EFFECT_DEFAULTS:
        if type(c[key]) not in (int, float) or not 0 < c[key] < float('inf'):
            raise ValueError(f'invalid interactionEffect.{key}')
    if c['pixelDiffRatioMin'] > 1:
        raise ValueError('interactionEffect.pixelDiffRatioMin must be a ratio')
    return c


def interaction_pixel_rule(cfg=None, noise_floor=None):
    """Resolve once, using the same effective thresholds for G13 and event scoring."""
    cc = interaction_effect_cfg(cfg)
    threshold = float(cc['pixelMaeMin'])
    basis = 'fixed-threshold(pixelMaeMin=%s, 未按噪声底标定)' % threshold
    root = ((cfg or {}).get('run') or {}).get('outputRoot')
    if noise_floor is None and root:
        path = Path(root) / 'metrics' / 'noise-floor.json'
        if path.is_file():
            noise_floor = load_evidence(path.read_text(encoding='utf-8'))
    if noise_floor is not None and not isinstance(noise_floor, dict):
        raise ValueError('invalid interaction noise floor')
    if noise_floor and any(type(noise_floor.get(k, True)) is not bool
                           for k in ('calibrated', 'basisConsistent')):
        raise ValueError('invalid interaction calibration flags')
    if noise_floor and noise_floor.get('calibrated', True) and noise_floor.get('basisConsistent', True):
        suggested = noise_floor.get('suggestedThresholds') or {}
        if not isinstance(suggested, dict):
            raise ValueError('invalid suggested thresholds')
        value = suggested.get('interactionMae', suggested.get('mae'))
        if value is not None:
            if type(value) not in (int, float) or not 0 <= value < float('inf'):
                raise ValueError('invalid interaction MAE noise floor')
            if value > threshold:
                threshold = float(value)
                basis = 'noise-floor(mae=%s)' % threshold
    return dict(maeMin=threshold, diffRatioMin=float(cc['pixelDiffRatioMin']), basis=basis)


def interaction_pixel_measure(before, after, rule):
    """Paired grayscale images, with thresholds applied before presentation rounding."""
    if before.ndim != 2 or before.shape != after.shape or not before.size:
        raise ValueError('invalid interaction pixel shape')
    delta = np.abs(after.astype(np.int16) - before.astype(np.int16))
    changed = int(np.count_nonzero(delta))
    mae = Fraction(int(delta.sum()), delta.size)
    ratio = Fraction(changed, delta.size)
    return dict(rule, mae=float(mae), diffRatio=float(ratio), diffPixels=changed, checkedPixels=delta.size,
                changed=MC.passes(mae, '>=', rule['maeMin']) or MC.passes(ratio, '>=', rule['diffRatioMin']))


def interaction_effect(before_png, after_png, dom_before=None, dom_after=None,
                       data_changed=None, cfg=None, noise_floor=None):
    """同端交互可观测变化三通道度量；返回度量与 changed 判定（任一通道非平凡 = True）。

    像素阈值口径：noise_floor 给了 mae/interactionMae 建议值且大于固定阈值时用建议值
    （basis=noise-floor），否则用固定小阈值（basis=fixed-threshold）；两者都随行披露。
    缺图（before/after 任一不存在）→ 像素通道 N/A（na 留原因，不冒充无变化）。"""
    rule = interaction_pixel_rule(cfg, noise_floor)
    out = {'pixel': None, 'dom': None, 'data': data_changed,
           'changed': False, 'channels': [], 'na': [], 'basis': None}
    a, b = None, None
    if before_png and os.path.exists(str(before_png)) and after_png and os.path.exists(str(after_png)):
        try:
            with Image.open(str(before_png)) as ia, Image.open(str(after_png)) as ib:
                a = np.asarray(ia.convert('L'), dtype=np.int16)
                b = np.asarray(ib.convert('L'), dtype=np.int16)
            p = interaction_pixel_measure(a, b, rule)
            out['pixel'] = dict(mae=round(p['mae'], 4), diffRatio=round(p['diffRatio'], 6),
                                maeMin=p['maeMin'], diffRatioMin=p['diffRatioMin'])
            out['basis'] = p['basis']
            if p['changed']:
                out['channels'].append('pixel')
        except Exception as e:
            out['na'].append('pixel-read-failed(%s)' % e)
    else:
        out['na'].append('pixel-before-or-after-missing')
    # ΔDOM：归一 dom.json 规范化比较（缺文件 → 通道 N/A）
    def _dom_doc(path):
        if not path:
            return None
        try:
            doc = load_evidence(Path(path).read_text(encoding='utf-8'))
            if isinstance(doc, list):
                doc = {'nodes': doc}
            if not isinstance(doc, dict) or not isinstance(doc.get('nodes'), list):
                return None
            if 'version' in doc:
                import dom_adapter
                dom_adapter.validate_dom(doc, path)
            return doc
        except (OSError, ValueError, TypeError):
            return None

    da, db = _dom_doc(dom_before), _dom_doc(dom_after)
    if da is None or db is None:
        out['na'].append('dom-before-or-after-missing')
    elif (any(da.get(k) != db.get(k) for k in ('viewport', 'coordinateSpace', 'rectFormat', 'unit'))
          or db.get('stateId') not in (da.get('stateId'), str(da.get('stateId')) + '#after')):
        out['na'].append('dom-state-or-space-mismatch')
    else:
        # Capture metadata, inferred summaries and the #after suffix are not node changes.
        changed = json.dumps(da['nodes'], sort_keys=True) != json.dumps(db['nodes'], sort_keys=True)
        out['dom'] = {'changed': changed, 'nodeDelta': len(db['nodes']) - len(da['nodes'])}
        if changed:
            out['channels'].append('dom')
    if data_changed is True:
        out['channels'].append('data')
    out['changed'] = bool(out['channels'])
    return out


def interaction_effect_data_changed(input_shas, after_shas):
    """Δdata 通道输入：交互回执身份集合是否发生新变化（after 出现 before 未见的身份）。"""
    import re
    for values in (input_shas, after_shas):
        if (not isinstance(values, list) or not values
                or any(not isinstance(v, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', v) for v in values)):
            return None
    return bool({v.lower() for v in after_shas} - {v.lower() for v in input_shas})


def interaction_receipt_data(receipt):
    """Only legacy receipts without either digest field can reuse a cached data verdict."""
    if 'inputSha256s' in receipt or 'afterInputSha256s' in receipt:
        return interaction_effect_data_changed(receipt.get('inputSha256s'), receipt.get('afterInputSha256s'))
    cached = receipt.get('interactionEffect')
    value = cached.get('data') if isinstance(cached, dict) else None
    return value if type(value) is bool else None


def effective_min_colors(cfg, unit, crop, min_colors):
    """按裁剪面积与单元类型缩放后的色数阈值（A2）。整图回退时 = 原阈值。"""
    cc = crop_cfg(cfg)
    base = float(min_colors if min_colors is not None else 3000)
    if not crop or not crop.get('box'):
        return base
    scaled = max(float(cc['colorsFloor']), base * (float(crop['areaRatio']) ** float(cc['colorsExp'])))
    return round(scaled * float(cc['unitFactor'].get(unit or 'component', 1.0)), 1)


def crop_stats(png, box):
    """裁剪区 std / 去重色数 / 空白判定（判据取 crop_cfg 的 blankMinStd/blankMinColors）。"""
    import live_capture_lib as LC
    return LC.crop_stats(png, box, LC.DEFAULTS)


def is_crop_blank(cstats, cfg):
    cc = crop_cfg(cfg)
    return bool(cstats['std'] < float(cc['blankMinStd']) and cstats['colors'] < int(cc['blankMinColors']))


def unit_of(row, entry=None, cfg=None):
    """状态的单元类型：清单行 unit > 门禁条目 unit > 配置 unitByFixture > component。"""
    for src in (entry or {}, row or {}):
        if src.get('unit'):
            return src['unit']
    fid = ((entry or {}).get('fixtureId') or (row or {}).get('fixtureId') or '')
    return ((cfg or {}).get('unitByFixture') or {}).get(fid) or 'component'


def state_unit(cfg, state, dirs=None):
    """状态名 → 单元类型（page 全屏口径的判定入口；与报告层 unit 归并同源）。

    解析优先级：stateMatrix 条目 unit > 双端 capture-manifest 行 unit（fixtureId =
    state 去掉 #after）> mock-set manifest fixtures unit > 配置 unitByFixture；
    'page-' 前缀的状态名（页面级命名约定）直接判 page；缺省 component。"""
    st = str(state)
    if st.startswith('page-'):
        return 'page'
    for s in (cfg.get('stateMatrix') or []):
        if isinstance(s, dict) and s.get('state') == st and s.get('unit'):
            return s['unit']
    fid = st.replace('#after', '')
    for end_dir in (dirs or {}).values():
        mp = os.path.join(str(end_dir), 'capture-manifest.json')
        try:
            doc = json.load(open(mp, encoding='utf-8')) or {}
            for r in doc.get('rows', []):
                if r.get('fixtureId') == fid and r.get('unit'):
                    return r['unit']
        except (OSError, ValueError, TypeError):
            continue
    mock_set = (cfg.get('dataContract') or {}).get('mockSet')
    if mock_set:
        try:
            doc = json.load(open(os.path.join(str(mock_set), 'manifest.json'),
                                 encoding='utf-8')) or {}
            for f in doc.get('fixtures') or []:
                if isinstance(f, dict) and f.get('id') == fid and f.get('unit'):
                    return f['unit']
        except (OSError, ValueError, TypeError):
            pass
    return ((cfg.get('unitByFixture') or {}).get(fid)) or 'component'


# ---------------- 指标产物目录 lint（A5） ----------------

def metrics_files_lint(cfg):
    """outputRoot 下 *-metrics.json / ui-scores.json 必须只在 <outputRoot>/metrics。
    散落在别处的指标文件会被误读成最新结果，此处列出告警。
    返回 {'ok': bool, 'expectedDir': …, 'stray': [paths]}。"""
    root = cfg['run']['outputRoot']
    expected = os.path.join(root, 'metrics')
    stray = []
    for dp, dns, fns in os.walk(root):
        if os.path.abspath(dp) == os.path.abspath(expected):
            dns[:] = [d for d in dns if d not in ('interaction',)]
            continue
        for fn in fns:
            if fn.endswith('-metrics.json') or fn in ('ui-scores.json',):
                stray.append(os.path.join(dp, fn))
    return {'ok': not stray, 'expectedDir': expected, 'stray': sorted(stray)}


def warn_stray_metrics(cfg):
    lint = metrics_files_lint(cfg)
    if not lint['ok']:
        print('WARN 指标文件不在统一目录 %s：' % lint['expectedDir'], file=sys.stderr)
        for p in lint['stray']:
            print('WARN   stray: %s' % p, file=sys.stderr)
    return lint


def load_summary(path):
    """兼容 list rows 与 dict-by-state 两种 summary 形状。"""
    if not os.path.exists(path):
        return {}
    from aggregation_policy import by_state
    with open(path, encoding='utf-8') as stream:
        d = load_evidence(stream.read())
    if isinstance(d, dict):
        if any(not name.strip() or not isinstance(row, dict) or row.get('state', name) != name
               for name, row in d.items()):
            raise ValueError('invalid summary state')
        return {name: dict(row, state=name) for name, row in d.items()}
    return by_state(d)
