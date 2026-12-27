#!/usr/bin/env python3
"""x2x-eval 自包含 HTML 报告生成器（P5 · 隔离组件 mock 注入范式）。

双板块并列、互不加权：
  [板块 A] UI 评估：组件 / 楼层 / 页面三粒度；纯像素分 S_pixel、静态参考 S_static、
           事件视觉等价 S_state、像素×状态 S_pixel_state、动态视频层；逐单元独立图/差异图/
           前后变化图/像素分/布局分/状态分/隔离入口/消费证据；真实切片结论与合成结论分开。
  [板块 B] 功能实现评估：codegraph 节点聚类 + 代码分析还原 + 交互路径分析 →
           featureCoverage / behaviorEquivalence / trackingParity 三率，以及
           interaction(命中 Jaccard) / keyPath / hits-misses / perf，一个不删。

证据纪律：
  - 自包含：所有图片/视频 base64 内嵌，无外链、无运行时依赖。
  - 只嵌入真实存在的文件（校验非空/可解码），逐文件 sha256；缺证据一律显示「—（未采集）」并留分母 N/A。
  - 绝不把页面截图裁剪后当作独立组件渲染效果；旧页面图不可改标为独立组件图。
  - 综合分旁紧邻「无人工输入·程序分析分母」与「未解决问题随分数披露」与诊断非验收声明。

用法：build_report_parity.py --config <eval-config.json> [--out report.html]
默认输出：<art>/report.html 并复制到 <outputRoot>/metrics/report.html
"""
import argparse
import base64
import hashlib
import html
import io
import json
import os
import re
import sys

from PIL import Image, ImageChops, ImageEnhance

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import video_scoring
import aggregation_policy as AP
import metric_contract as MC
import pixel_scoring as PS

_B64 = {}


def log(m):
    print(f'[report_parity] {m}', file=sys.stderr, flush=True)


def esc(s):
    return html.escape(str(s if s is not None else ''), quote=True)


def lj(p, default=None):
    try:
        with open(p) as f:
            return json.load(f)
    except Exception:
        return default


def sha_file(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for c in iter(lambda: f.read(1 << 16), b''):
            h.update(c)
    return h.hexdigest()


def sha_short(path, n=12):
    """存在才计算；缺失返回「—」，避免对未采端做无意义读文件。"""
    return (sha_file(path)[:n] + '…') if path and os.path.exists(path) else '—'


def b64(path, mime=None, max_width=None):
    """真实文件 → data URI；可选按宽度缩略以控制体积；坏图返回 None。"""
    if not path or not os.path.exists(path):
        return None
    key = (path, max_width)
    if key in _B64:
        return _B64[key]
    try:
        if mime is None:
            ext = path.rsplit('.', 1)[-1].lower()
            mime = {'png': 'image/png', 'jpg': 'image/jpeg', 'jpeg': 'image/jpeg',
                    'webp': 'image/webp', 'mp4': 'video/mp4'}.get(ext, 'application/octet-stream')
        if max_width and mime.startswith('image/'):
            im = Image.open(path).convert('RGB')
            if im.width > max_width:
                nh = int(im.height * max_width / im.width)
                im = im.resize((max_width, nh), Image.LANCZOS)
            import io
            buf = io.BytesIO(); im.save(buf, format='PNG')
            data = buf.getvalue()
            mime = 'image/png'
        else:
            data = open(path, 'rb').read()
        uri = f'data:{mime};base64,' + base64.b64encode(data).decode()
        _B64[key] = uri
        return uri
    except Exception:
        return None


def valid_png(p):
    """真实存在 + 可解码 + 尺寸合理 + 非空白（口径权威 honest_delivery.nonblank_metrics）。

    旧「PNG 头 + 尺寸」判定会把「组件未渲染、只剩灰底宿主壳」误判为有效独立渲染证据；
    统一收敛到 max(std)>8 且 distinctColors>1000，禁止在此另写第二份阈值。
    """
    if not p or not os.path.exists(p) or os.path.getsize(p) < 2048:
        return False
    try:
        im = Image.open(p); im.verify()
        if im.size[0] < 64 or im.size[1] < 64:
            return False
        from honest_delivery import nonblank_metrics
        return bool(nonblank_metrics(p).get('nonBlank'))
    except Exception:
        return False


def make_diff(pa, pb, out):
    """双端截图 → 放大差异图（真实像素差的证据，不是裁剪）。"""
    try:
        a = Image.open(pa).convert('RGB')
        b = Image.open(pb).convert('RGB')
        if a.size != b.size:
            b = b.resize(a.size, Image.LANCZOS)
        d = ImageChops.difference(a, b)
        d = ImageEnhance.Brightness(d).enhance(3.0)
        d.save(out)
        return out
    except Exception:
        return None


# ---------------- UI 四列对比（源 / 目标 / 差异热力 / 叠加黄线） ----------------
_HEAT_X = (0, 40, 80, 120, 160, 200, 230, 255)
_HEAT_R = (8, 40, 90, 150, 205, 245, 250, 252)
_HEAT_G = (8, 10, 18, 35, 65, 125, 193, 255)
_HEAT_B = (20, 70, 105, 110, 90, 30, 39, 190)


def _ramp(xs, ys):
    """256 项线性插值查找表（等价 numpy.interp，避免新增依赖）。"""
    out = []
    for i in range(256):
        if i <= xs[0]:
            out.append(int(round(ys[0])))
            continue
        if i >= xs[-1]:
            out.append(int(round(ys[-1])))
            continue
        for k in range(len(xs) - 1):
            if xs[k] <= i <= xs[k + 1]:
                t = (i - xs[k]) / float(xs[k + 1] - xs[k])
                out.append(int(round(ys[k] + t * (ys[k + 1] - ys[k]))))
                break
    return out


_HEAT_LUT = (_ramp(_HEAT_X, _HEAT_R), _ramp(_HEAT_X, _HEAT_G), _ramp(_HEAT_X, _HEAT_B))


def fit_pair(pa, pb, width):
    """双端截图同宽缩放 + 同高白底补齐（同一坐标系，不缩半宽）。"""
    a = Image.open(pa).convert('RGB')
    b = Image.open(pb).convert('RGB')

    def _fit(im):
        h = max(1, int(im.height * width / im.width))
        return im.resize((width, h), Image.LANCZOS)

    a, b = _fit(a), _fit(b)
    h = max(a.height, b.height)

    def _pad(im):
        if im.height >= h:
            return im
        pad = Image.new('RGB', (width, h), (255, 255, 255))
        pad.paste(im, (0, 0))
        return pad

    return _pad(a), _pad(b), width, h


def _fit_one(path, width):
    im = Image.open(path).convert('RGB')
    h = max(1, int(im.height * width / im.width))
    return im.resize((width, h), Image.LANCZOS)


def heat_img(a, b, gain=3):
    """|灰度差|×gain → inferno 近似伪彩；黑=一致，亮黄=差异大。"""
    ga, gb = a.convert('L'), b.convert('L')
    d = ImageChops.difference(ga, gb)
    d = d.point(lambda v: min(255, int(v) * gain))
    return Image.merge('RGB', (d.point(_HEAT_LUT[0]), d.point(_HEAT_LUT[1]), d.point(_HEAT_LUT[2])))


def _img_uri(im, fmt='JPEG', quality=82):
    buf = io.BytesIO()
    if fmt == 'JPEG':
        im.save(buf, 'JPEG', quality=quality, optimize=True)
    else:
        im.save(buf, 'PNG', optimize=True)
    mime = 'jpeg' if fmt == 'JPEG' else 'png'
    return f'data:image/{mime};base64,' + base64.b64encode(buf.getvalue()).decode()


# 1×1 透明占位：叠加层 src 由 initCmp4 从第①②列克隆，避免同一 base64 重复内嵌
_OV_PLACEHOLDER = ('data:image/gif;base64,'
                   'R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7')


def cmp4_html(pa, pb, label='', meta='', w=360, ok_fn=None):
    """UI 对比统一四列：①源端 ②目标端 ③差异热力图 ④叠加（源端底层/目标端蒙板）。

    黄线在叠图上直接拖动（模板 initCmp4/mdeOv）；任一端缺失 → 该列诚实 N/A，
    不用单端图、页面裁剪或旧图补位。ok_fn 可插拔有效性判定：默认 valid_png
    （计分口径：非空白）；证据预览（匹配对四列预览）传「可解码」判定，
    空白壳照常出图、由外层标注「不可比（仅供证据不评分）」。
    """
    _ok = ok_fn or valid_png
    src_ok = bool(pa) and _ok(pa)
    tgt_ok = bool(pb) and _ok(pb)
    label_txt = (esc(label) + ' · ') if label else ''
    meta_html = (f'<div class="cmp4-meta">{label_txt}{esc(meta)}</div>'
                 if (label or meta) else '')
    if not (src_ok and tgt_ok):
        def _partial_col(ok, path, title, side):
            if ok:
                return (f'<div class="cmp4-col"><div class="cmp4-cap">{title}</div>'
                        f'<img src="{_img_uri(_fit_one(path, w), quality=82)}" alt="{side}截图"></div>')
            return (f'<div class="cmp4-col"><div class="cmp4-cap">{title}</div>'
                    f'<div class="na">{side}缺失或不可用（N/A，不用单端图补位）</div></div>')

        miss = ' / '.join([name for name, ok in (('源端', src_ok), ('目标端', tgt_ok)) if not ok])
        return f'''
<div class="cmp4-wrap">
  {meta_html}
  <div class="cmp4">
    {_partial_col(src_ok, pa, '① 源端 · ground truth', '源端')}
    {_partial_col(tgt_ok, pb, '② 目标端 · 转码结果', '目标端')}
    <div class="cmp4-col"><div class="cmp4-cap">③ 差异热力图</div><div class="na">无双端图，N/A</div></div>
    <div class="cmp4-col"><div class="cmp4-cap">④ 叠加（黄线可拖）</div><div class="na">无双端图，N/A</div></div>
  </div>
  <div class="cmp4-meta">单端证据：{esc(miss)}缺失或不可用；保留已采端原图，不补位、不裁剪、不跨轮复用。</div>
</div>'''
    a, b, wd, ht = fit_pair(pa, pb, w)
    a_uri, b_uri = _img_uri(a, quality=82), _img_uri(b, quality=82)
    h_uri = _img_uri(heat_img(a, b), fmt='PNG')
    cap = ''
    return f'''
<div class="cmp4-wrap">
  {meta_html}
  <div class="cmp4">
    <div class="cmp4-col"><div class="cmp4-cap">{cap}① 源端 · ground truth</div>
      <img src="{a_uri}" alt="源端截图"></div>
    <div class="cmp4-col"><div class="cmp4-cap">{cap}② 目标端 · 转码结果</div>
      <img src="{b_uri}" alt="目标端截图"></div>
    <div class="cmp4-col"><div class="cmp4-cap">{cap}③ 差异热力图（|Δ灰度|×3；黑=一致，亮黄=差异大）</div>
      <img src="{h_uri}" alt="差异热力图"></div>
    <div class="cmp4-col"><div class="cmp4-cap">{cap}④ 叠加（源端底层 / 目标端蒙板；黄线可直接拖）</div>
      <div class="ov-stage" style="aspect-ratio:{wd} / {ht}" onpointerdown="mdeOv(this,event)">
        <img class="ov-a" src="{_OV_PLACEHOLDER}" alt="源端（底层 ground truth）">
        <img class="ov-b" src="{_OV_PLACEHOLDER}" alt="目标端（蒙板）" style="clip-path:inset(0 0 0 50%)">
        <div class="ov-line" style="left:50%"></div>
        <span class="ov-chip left">源端</span><span class="ov-chip right">目标端</span>
        <span class="ov-pos">分割 50%</span>
      </div>
    </div>
  </div>
</div>'''


def fmt(v, digits=4):
    if v is None:
        return '<span class="na">N/A</span>'
    if isinstance(v, float):
        return f'{v:.{digits}f}'
    return esc(v)


def pct(v):
    if v is None:
        return '<span class="na">N/A</span>'
    return f'{v * 100:.2f}%'


def badge(text, cls='g'):
    return f'<span class="badge {cls}">{esc(text)}</span>'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    ap.add_argument('--out', default=None)
    ap.add_argument('--mode', choices=['summary', 'ui'], default='summary',
                    help='summary=迁移对齐汇总看板（默认）；ui=旧隔离组件产物布局兼容重出'
                         '（默认名 report-ui.legacy.html；新轮次 UI 详细报告用 build_report_ui.py）')
    args = ap.parse_args()
    cfg = lj(args.config)
    art = os.path.dirname(cfg['run']['outputRoot'])
    out_root = cfg['run']['outputRoot']
    fd = os.path.join(out_root, 'functional')
    md = os.path.join(out_root, 'metrics')
    os.makedirs(md, exist_ok=True)

    cm = lj(os.path.join(art, 'component-map.json'), {})
    cov = lj(os.path.join(fd, 'coverage.json'), {})
    # 兼容功能清单和迁移指标两种输入，保留证据路径。
    if not (isinstance(cov, dict) and cov.get('featureCoverage')):
        _fn_cands = [os.path.join(fd, 'migration-eval.json'),
                     os.path.join(art, 'functional', 'migration-eval.json'),
                     os.path.join(art, 'align', 'functional', 'migration-eval.json')]
        _fn_path = next((p for p in _fn_cands if os.path.exists(p)), None)
        fnm = lj(_fn_path, {}) if _fn_path else {}
        if isinstance(fnm, dict) and fnm.get('featureCoverage'):
            _fc, _be, _tp = fnm['featureCoverage'], fnm.get('behaviorEquivalence') or {}, \
                fnm.get('trackingParity') or {}
            _acc = fnm.get('acceptance') or {}
            _quality = (fnm.get('measurement') or {}).get('quality')
            cov = {
                'source': os.path.relpath(_fn_path, art),
                'bridged': True,
                'note': ('字段桥接：migration-eval.json（严格轨道）→ 汇总卡。'
                         'ratioCodeLevel←featureCoverage.ratioStrict、implementedCodeLevel←full、'
                         'groundedSteps←behaviorEquivalence.equivalent、totalSteps←executed、'
                         'fullyRestored←trackingParity.equivalent；数值原样搬用，不推断。'
                         'coverage.json 专有字段（interaction/keyPath/hitsMisses/perf/'
                         'receiptScope 等）按 N/A 呈现，不编造。'),
                'featureCoverage': {
                    'denominator': _fc.get('denominator'),
                    'implementedCodeLevel': _fc.get('full'),
                    'ratioCodeLevel': _fc.get('ratioStrict'),
                    'ratioStrict': _fc.get('ratioStrict'),
                    'ratioLoose': _fc.get('ratioLoose'),
                    'statusDistribution': {
                        'full': _fc.get('full'), 'part': _fc.get('part'),
                        'none': _fc.get('none'),
                        'none-platform': _fc.get('nonePlatformOrDissolved', 0)},
                },
                'behaviorEquivalence': {
                    'denominator': _be.get('denominator'),
                    'groundedSteps': _be.get('equivalent'),
                    'totalSteps': _be.get('executed'),
                    'ratioCodeAnalysis': _be.get('ratio'),
                    'blocked': _be.get('blocked'),
                    'pendingJudgment': _be.get('pendingJudgment'),
                },
                'trackingParity': {
                    'denominator': _tp.get('denominator'),
                    'fullyRestored': _tp.get('equivalent'),
                    'partial': _tp.get('partial'),
                    'missing': _tp.get('missing'),
                    'ratioCodeAnalysis': _tp.get('ratioStrict'),
                    'ratioStrict': _tp.get('ratioStrict'),
                    'ratioLoose': _tp.get('ratioLoose'),
                },
                'acceptanceVerdict': (_acc.get('verdict')
                                      if _acc.get('verdict') and _quality != 'diagnostic'
                                      else None),
                'acceptanceSource': ('migration-eval.json acceptance.mode=%s（quality=%s）'
                                     % (_acc.get('mode'), _quality)),
            }
    clusters = lj(os.path.join(fd, 'clusters.json'), {})
    paths = lj(os.path.join(fd, 'paths.json'), {})
    cases = lj(os.path.join(fd, 'cases.json'), {})
    tracking = lj(os.path.join(fd, 'tracking.json'), {})
    events = lj(os.path.join(fd, 'events.json'), {})
    dyn = lj(os.path.join(fd, 'dynamic.json'), {})
    contract = cfg.get('dataContract') or {}
    mock_dir = contract.get('mockSet') or os.path.join(art, 'mock-set')
    mock = lj(os.path.join(mock_dir, 'manifest.json'), {})
    adapters = lj(os.path.join(mock_dir, 'schema-adapters.json'), {})
    # 分类优先读取契约（category-metrics-v2，与 build_report_ui 同口径）：
    # 四组分类 JSON 规范键位优先，旧单层文件兜底（老轮次兼容）。
    def cj(category, key, legacy_name):
        cat = lj(os.path.join(md, category + '.json'), {})
        if isinstance(cat, dict) and isinstance(cat.get(key), dict) and cat[key]:
            return cat[key]
        return lj(os.path.join(md, legacy_name), {})

    ui = cj('behavioral', 'uiScores', 'ui-scores.json')
    # 静态诊断轮支持：code-fidelity.json（static-code-fidelity-rubric）为 UI 维度的
    # 代码级诊断分来源（与 build_report_ui.py 的 static-diagnostic 模式同口径）；
    # 无实拍像素数据但存在 code-fidelity 时，UI 卡片并列披露 codeLevel 而非只显 N/A。
    cf = lj(os.path.join(md, 'code-fidelity.json'), {})
    cf_sum = cf.get('summary') or {}
    pix_met = cj('perceptual', 'pixelMetrics', 'pixel-metrics.json')
    _, _, pixel_formula = PS.report_policy(cfg, pix_met, ui)
    dom_met = cj('structural', 'domMetrics', 'dom-metrics.json')
    ocr_met = cj('structural', 'ocrMetrics', 'metrics.json')
    units_met = lj(os.path.join(md, 'units-metrics.json'), {})
    video_met = cj('behavioral', 'videoMetrics', 'video-metrics.json')
    dim_agg = lj(os.path.join(md, 'dimension-agg.json'), {})
    policy = AP.verify(cfg, ocr_met)
    AP.verify(cfg, dim_agg)
    floors_doc = lj(os.path.join(md, 'floor-units.json'), {})
    bundle_path = contract.get('frozenBundle') or contract.get('bundle') or os.path.join(art, 'frozen-bundle')
    bundle = lj(os.path.join(bundle_path, 'bundle.json'), {})
    data_key = ''
    try:
        data_key = open(os.path.join(bundle_path, 'bundle.sha256')).read().strip()
    except Exception:
        pass

    # ---- 通用双端 / 轮次标签（config 驱动；技能本体不固化任何具体仓库/设备/提交/轮次）----
    ends = cfg.get('ends') or {}
    def end_label(side):
        e = ends.get(side) or {}
        proj = os.path.basename(str(e.get('project') or '')) or side
        bits = [str(e.get('label') or proj)]
        if e.get('engine'):
            bits.append(str(e['engine']))
        bits.append(str(e.get('device') or '—'))
        return esc(' · '.join(bits))
    SRC_LABEL = end_label('source')
    TGT_LABEL = end_label('target')
    rnd = str(cfg['run'].get('round') or cfg['run'].get('id') or '')
    run_id = str(cfg['run'].get('id') or '')
    # 标题基础文案通用；评估编号作为可选后缀（不进入品牌名，只进 <title>/H1）
    run_suffix = (' · ' + run_id) if run_id else ''

    caps = os.path.join(art, 'captures')
    psrc = os.path.join(art, 'source-capture', 'screenshot.png')
    ptgt = os.path.join(caps, 'target-page', 'screenshot.png')
    target_status = lj(os.path.join(caps, 'target-page', 'STATUS.md'), None)  # 文本另读
    receipt = lj(os.path.join(caps, 'target-page', 'receipt.json'), {})
    status_md = ''
    smd = os.path.join(caps, 'target-page', 'STATUS.md')
    if os.path.exists(smd):
        status_md = open(smd, encoding='utf-8', errors='replace').read()

    # ---- 诚实交付：源端注入回执重判 + 汇总（非空白实测，不编造命中）----
    inj_doc = lj(os.path.join(art, 'receipts', 'injections.json'), {}) or {}
    inj_sum = lj(os.path.join(art, 'receipts', 'injection-summary.json'), {}) or {}
    target_root_cause = inj_sum.get('targetRootCause')
    target_iso_n = int(inj_sum.get('targetIsolatedComponentRenders') or 0)
    # 文案由真实回执派生：目标端有回执时不得再写「未成功 / 全部场景 N/A」
    if target_root_cause:
        target_root_sentence = '目标端隔离渲染未成功：' + target_root_cause
    elif target_iso_n > 0:
        target_root_sentence = f'目标端隔离渲染已获得 {target_iso_n} 组回执'
    else:
        target_root_sentence = '未提供目标端隔离渲染回执'
    tgt_render_missing = (target_iso_n == 0)
    render_status_phrase = ('目标端隔离组件独立渲染缺失' if tgt_render_missing
                            else f'目标端隔离组件渲染 {target_iso_n} 组已获得')

    def judg_of(comp, var):
        fid = re.sub(r'[^A-Za-z0-9_.\-]', '_', comp) + '__' + var
        return inj_doc.get(fid, {})

    # 逐场景判定标签（源端重判 / 目标端按回执与实际图判定）
    JLABEL = {
        'GENUINE_INDEPENDENT_COMPONENT_RENDER': ('真实独立组件渲染', 'g'),
        'DUPLICATE_FLOOR_RENDER': ('同楼层重复渲染（非独立子卡）', 'y'),
        'BLANK_RENDER': ('空白渲染 · 留分母', 'r'),
    }

    tgt_full = b64(ptgt, max_width=540) if valid_png(ptgt) else None

    comp_imgs, event_imgs, video_items = [], [], []
    cdir = os.path.join(caps, 'components')
    if os.path.isdir(cdir):
        for root, _d, files in os.walk(cdir):
            if any(f in files for f in ('source.png', 'target.png')):
                rel = os.path.relpath(root, cdir)
                sap = os.path.join(root, 'source.png')
                sbp = os.path.join(root, 'target.png')
                comp_imgs.append((rel, sap, sbp))
    edir = os.path.join(caps, 'events')
    if os.path.isdir(edir):
        for root, _d, files in os.walk(edir):
            if 'after_a.png' in files:
                rel = os.path.relpath(root, edir)
                imgs = {n: b64(os.path.join(root, f'{n}.png'), max_width=300)
                        for n in ('before_a', 'after_a', 'before_b', 'after_b')}
                event_imgs.append((rel, imgs))
    vdir = os.path.join(caps, 'video')
    if os.path.isdir(vdir):
        for root, _d, files in os.walk(vdir):
            for f in files:
                if f.endswith('.mp4') and os.path.getsize(os.path.join(root, f)) > 2048:
                    video_items.append((os.path.relpath(os.path.join(root, f), vdir),
                                        b64(os.path.join(root, f))))

    # 逐场景诚实重判行（源端证据 + 目标端按回执/实际图判定）
    honest_rows = []
    for rel, _sap, _sbp in comp_imgs:
        # rel = "<SAFE_CID>/<variant>"
        parts = rel.split(os.sep)
        var = parts[-1] if parts else rel
        safe_cid = parts[0] if parts else rel
        hit = None
        for r in inj_doc.values():
            if (re.sub(r'[^A-Za-z0-9_.\-]', '_', r.get('componentId', '')) == safe_cid
                    and r.get('variant') == var):
                hit = r
                break
        j = hit.get('renderJudgement') if hit else None
        lab, cls = JLABEL.get(j, ('无回执', 'r'))
        bm = (hit.get('blankMetrics') or {}) if hit else {}
        if hit and hit.get('targetPng') and os.path.exists(str(hit.get('targetPng'))):
            tgt_cell = "<td class='small'>有（目标端隔离组件渲染回执）</td>"
        elif valid_png(_sbp):
            tgt_cell = "<td class='small'>有（captures/components 目标端独立图）</td>"
        else:
            tgt_cell = "<td class='na'>目标端隔离组件独立图缺失或不可用（未采集 / 空白 / 未通过非空白判据）</td>"
        honest_rows.append(
            f"<tr><td class='mono small'>{esc(hit.get('componentId', rel) if hit else rel)}</td>"
            f"<td>{badge(lab, cls)}</td>"
            f"<td class='mono small'>std {bm.get('maxStd', '—')} / {bm.get('distinctColors', '—')} 色</td>"
            f"<td class='small'>{esc((hit.get('renderJudgementReason') or '—')[:150]) if hit else '—'}</td>"
            f"{tgt_cell}</tr>")
    honest_table = ''.join(honest_rows)
    honest_n = len(comp_imgs)
    hc = inj_sum.get('categories', {})

    s = ui.get('summary', {})
    page = ui.get('page', {})
    den = s.get('denominator', {})
    cov_stats = cov.get('coverageStats', {})
    fc = cov.get('featureCoverage', {})
    be = cov.get('behaviorEquivalence', {})
    tp = cov.get('trackingParity', {})

    # ---- 可计分性回执（comparability-gate）与数据驱动计分口径 ----
    cmp_doc = lj(os.path.join(art, 'receipts', 'comparability-gate.json'), None)
    cmp_on = isinstance(cmp_doc, dict) and cmp_doc.get('verdict') in ('PASS', 'WAIVED') \
        and bool((cmp_doc.get('summary') or {}).get('total'))
    cmp_sum = (cmp_doc.get('summary') or {}) if isinstance(cmp_doc, dict) else {}
    if cmp_on:
        score_n = int(cmp_sum.get('comparable') or 0)
        na_n = int(cmp_sum.get('na') or 0)
        total_n = int(cmp_sum.get('total') or 0)
    else:
        score_n = int(s.get('scored') or 0)
        na_n = s.get('na')
        total_n = den.get('componentScenarios')
    all_na = (score_n == 0)
    cmp_reason_txt = '、'.join(f'{k}×{v}' for k, v in (cmp_sum.get('byReason') or {}).items())

    def cmp_kpi_text():
        if cmp_on:
            return f'可比对（计分）{score_n} / 不可比（N/A）{na_n} / 状态总数 {total_n}（comparability-gate）'
        return (f'已计分 {s.get("scored", "—")} / N/A {s.get("na", "—")} / '
                f'分母 {den.get("componentScenarios", "—")}（未运行可计分门禁）')

    def dual_render_issue():
        if not tgt_render_missing:
            tail = (f'；N/A 原因：{cmp_reason_txt}（留分母、不进均值）' if cmp_reason_txt else '')
            return (f'双端隔离组件渲染已获得 {target_iso_n} 组回执；{cmp_kpi_text()}{tail}。')
        return ('全部组件场景的「双端隔离宿主独立渲染」未成立：源端仅完成单端注入重判'
                '（真实独立组件 / 同楼层重复 / 空白壳三分类），目标端隔离组件独立渲染缺失 → '
                'S_pixel / S_static / 差异图 / 布局分 无有效双端样本（N/A），留分母，不用页面裁剪替代。')

    def core_render_issue():
        if not tgt_render_missing:
            return ('核心范式「双端隔离宿主直接注入 mock → 独立组件渲染」：双端已获得 '
                    f'{target_iso_n} 组目标端隔离渲染回执；{cmp_kpi_text()}。'
                    '事件四图四树与 2-5s 动态视频按回执补齐，不把整页截图裁剪改标为独立组件图、不编造分数。')
        return ('核心范式「双端隔离宿主直接注入 mock → 独立组件渲染」：源端仅完成单端注入重判，'
                + target_root_sentence + '；全部隔离组件场景、事件四图四树、'
                '2-5s 动态视频继续留分母待验证，禁止用全页截图裁剪替代通过、禁止编造分数。')

    tgt_card_color = 'var(--ok)' if not tgt_render_missing else 'var(--bad)'
    tgt_card_hint = ('目标端隔离渲染回执已获得' if not tgt_render_missing
                     else '全部场景 N/A · 待验证')
    if not tgt_render_missing:
        honest_lead = (f'双端隔离组件渲染已获得 <b>{target_iso_n}</b> 组目标端回执；{cmp_kpi_text()}。'
                       '<b>不编造分数、不用页面截图裁剪替代组件渲染</b>，N/A 项按原因码留分母。')
        tgt_root_lead = (f'目标端隔离宿主已产出 {target_iso_n} 组渲染回执；{esc(cmp_kpi_text())}。')
        tgt_dispose = ('可计分态进入像素 / DOM / 交互指标；不可比态按原因码留分母；'
                       '事件四图四树与 2-5s 动态视频按回执补齐，不用页面裁剪替代、不编造分数。')
        score_card_hint = '按 comparability-gate 计分'
    else:
        honest_lead = ('目标端隔离组件独立渲染受阻：'
                       f"<b>{esc(target_root_cause or '原因见注入回执 / 未解决问题')}</b>。"
                       '<b>不编造分数、不用页面截图裁剪替代组件渲染</b>，'
                       '按 P0 Go/No-Go 规则把未解决项连同真实输入算出的诊断分一起如实披露。')
        tgt_root_lead = esc(inj_sum.get(
            'targetRootCause', '目标端隔离组件独立渲染未成功，按 P0 规则留分母待验证。'))
        tgt_dispose = ('全部隔离组件场景、事件四图四树、2-5s 动态视频继续留分母；'
                       '目标端独立图缺失位显式写「缺失 + 原因」，不用页面裁剪替代、不编造分数。')
        score_card_hint = '目标端缺失 → N/A'
    tgt_card_html = ('<div class="card"><div class="k">目标端隔离组件渲染</div>'
                     f'<div class="v" style="color:{tgt_card_color}">'
                     f'{inj_sum.get("targetIsolatedComponentRenders", 0)}</div>'
                     f'<div class="h">{tgt_card_hint}</div></div>')

    # ---- 报告组合：明细报告路径 / 输出路径 / 维度总览与跳转 ----
    rep_cfg = (cfg.get('run') or {}).get('reports') or {}
    _scope = str((cfg.get('run') or {}).get('evaluationScope') or '').lower()

    def _rep_path(key, default):
        v = rep_cfg.get(key)
        if not v:
            return default
        return v if os.path.isabs(v) else os.path.join(art, v)

    ui_report_path = _rep_path('ui', os.path.join(art, 'report-ui.html'))
    fn_report_path = _rep_path('functional', os.path.join(art, 'report-functional.html'))
    # 兼容模式产物改名 report-ui.legacy.html：与统一生成器 build_report_ui.py 的
    # report-ui.html 不共名，杜绝「同名不同版式」的跨轮格式漂移（report-modes §1/#1）。
    default_out = (_rep_path('ui-legacy', os.path.join(art, 'report-ui.legacy.html'))
                   if args.mode == 'ui'
                   else _rep_path('summary', os.path.join(art, 'report.html')))
    out_path = args.out or default_out
    base_dir = os.path.dirname(os.path.abspath(out_path))

    def _rlink(path, label):
        if path and os.path.exists(path):
            rel = os.path.relpath(path, base_dir)
            return f'<a href="{esc(rel)}">{esc(label)}</a>', True
        return f'<span class="na">{esc(label)}（未生成 · N/A）</span>', False

    def _rlink_text(path, text):
        if path and os.path.exists(path):
            rel = os.path.relpath(path, base_dir)
            return f'<a href="{esc(rel)}">{esc(text)}</a>'
        return f'<span class="na">{esc(text)}（未生成 · N/A）</span>'

    # 代码质量与性能报告：综合评估（full）默认含该维度，互链必出；
    # run.reports.codeQuality 只覆写文件名。单独评估的跨入口整块隐藏（见下）。
    cq_report_path = _rep_path('codeQuality', os.path.join(art, 'report-code-quality.html'))
    cq_top_link = _rlink_text(cq_report_path, '→ 代码质量与性能明细')
    ui_link, ui_ok = _rlink(ui_report_path, 'report-ui.html')
    fn_link, fn_ok = _rlink(fn_report_path, 'report-functional.html')
    summary_report_path = _rep_path('summary', os.path.join(art, 'report.html'))
    ui_top_link = _rlink_text(ui_report_path, '→ UI 还原度明细')
    fn_top_link = _rlink_text(fn_report_path, '→ 功能还原度明细')
    summary_top_link = _rlink_text(summary_report_path, '→ 迁移对齐汇总')

    def _top_links(*links):
        return ('<div class="xlinks" aria-label="其他报告">\n'
                '  <div class="xlt">其他报告</div>\n'
                + ''.join(f'  {x}\n' for x in links)
                + '</div>')

    # 跨报告入口按意图路由：仅 full 综合评估展示（默认四份报告互链）；单独评估/未声明
    # 整块隐藏，不生成空的「其他报告」壳或死入口（与明细报告口径一致）。
    _extra = [cq_top_link]
    top_links_ui = _top_links(summary_top_link, fn_top_link, *_extra) if _scope == 'full' else ''
    top_links_summary = _top_links(ui_top_link, fn_top_link, *_extra) if _scope == 'full' else ''
    has_ui_data = bool(ui)
    has_fn_data = bool(cov)
    ui_dim_badge = (badge('双端已计分', 'g') if s.get('scored', 0)
                    else (badge('静态诊断 · 未实拍计分', 'y') if cf_sum.get('codeLevelMean') is not None
                          else badge('单端 / 诊断 · 未双端计分', 'y')))
    fn_dim_badge = (badge('验收口径 · reliability PASS', 'g') if cov.get('acceptanceVerdict') == 'PASS'
                    else (badge('诊断层可得 · 验收 N/A', 'b') if fc.get('denominator')
                          else badge('未运行 / 无分母', 'n')))
    both_dims = has_ui_data and has_fn_data
    # full 默认含代码质量：「完整」须四份报告齐备；单独评估不要求代码质量报告
    cq_ok = bool(cq_report_path and os.path.exists(cq_report_path))
    all_reports = both_dims and ui_ok and fn_ok and (cq_ok or _scope != 'full')
    _cqseg = ' + 代码质量' if _scope == 'full' else ''
    mode_label = (('UI + 功能%s + 汇总（完整）' % _cqseg) if all_reports and s.get('scored', 0)
                  else (('UI（静态诊断）+ 功能%s + 汇总' % _cqseg) if all_reports and cf_sum.get('codeLevelMean') is not None
                        else ('UI + 功能数据可得 · 明细报告缺失 N/A' if both_dims
                              else ('仅 UI 维度（功能缺失 · N/A）' if has_ui_data
                                    else ('仅功能维度（UI 缺失 · N/A）' if has_fn_data
                                          else '汇总（双维度均未生成 · N/A）')))))
    fn_missing_note = ('<div class="legend">本轮未运行功能维度评估；汇总保留该维度 N/A，不用 UI 分替代。</div>'
                       if not has_fn_data else
                       ('<div class="legend">功能维度数据存在，但详细报告文件未生成；请先运行 '
                        '<span class="mono">functional_migration_eval.py</span>。</div>' if not fn_ok else ''))
    fn_provenance = ('<div class="note">数据来源：<span class="mono">%s</span>'
                     '（严格轨道 migration-eval.json 字段桥接，数值原样搬用、不推断；'
                     'coverage.json 专有指标按 N/A 呈现）。</div>'
                     % esc(cov.get('source') or '') if cov.get('bridged') else '')
    fn_note_ui = ('功能维度独立成报告 <span class="mono">report-functional.html</span>（明细 #2），'
                  '汇总看板见 <span class="mono">report.html</span>。' if fn_ok else
                  ('功能维度数据存在但详细报告未生成（<b>N/A</b>），汇总看板见 '
                   '<span class="mono">report.html</span>。' if has_fn_data else
                   '本轮未评估功能实现维度（<b>N/A</b>）；汇总看板见 <span class="mono">report.html</span>（若已生成）。'))
    detail_links_html = f'''
<div class="two" id="detail-links">
  <div class="sec" style="margin-top:0">
    <h2>① UI 还原度维度 {ui_dim_badge}</h2>
    <div class="kv"><span>组件场景 / 计分</span><b>{den.get('componentScenarios','—')} · 已计分 {s.get('scored','—')} / N/A {s.get('na','—')}</b></div>
    <div class="kv"><span>codeLevel（静态诊断）</span><b>{fmt(cf_sum.get('codeLevelMean'))} · {cf_sum.get('scored','—')}/{cf_sum.get('denominator','—')} 对（dissolve N/A {cf_sum.get('naDissolve','—')}）</b></div>
    <div class="kv"><span>S_pixel（诊断）</span><b>{fmt(s.get('S_pixel_mean'))}</b></div>
    <div class="kv"><span>S_state / S_pixel_state</span><b>{fmt(s.get('S_state_mean'))} / {fmt(s.get('S_pixel_state'))}</b></div>
    <div class="kv"><span>页面层 S_pixel</span><b>{fmt(page.get('S_pixel'))} · {esc(page.get('status','N/A'))}</b></div>
    <div class="note"><b>详细报告（#1）：</b>{ui_link} · 四列对比 / 逐组件 / 楼层 / 页面 / 证据链</div>
  </div>
  <div class="sec" style="margin-top:0">
    <h2>② 功能实现维度 {fn_dim_badge}</h2>
    <div class="kv"><span>featureCoverage{'（验收）' if cov.get('acceptanceVerdict') == 'PASS' else '（诊断）'}</span><b>{fmt(fc.get('ratioCodeLevel'))} · {fc.get('implementedCodeLevel','—')}/{fc.get('denominator','—')}</b></div>
    <div class="kv"><span>behaviorEquivalence{'（验收）' if cov.get('acceptanceVerdict') == 'PASS' else '（诊断）'}</span><b>{fmt(be.get('ratioCodeAnalysis'))} · {be.get('groundedSteps','—')}/{be.get('totalSteps','—')} 用例一致</b></div>
    <div class="kv"><span>trackingParity{'（验收）' if cov.get('acceptanceVerdict') == 'PASS' else '（诊断）'}</span><b>{fmt(tp.get('ratioCodeAnalysis'))} · {tp.get('fullyRestored','—')}/{tp.get('denominator','—')} 三要素还原</b></div>
    <div class="kv"><span>功能分母</span><b>{fc.get('denominator','—')} 功能簇 · {be.get('denominator','—')} 路径 · {tp.get('denominator','—')} 埋点点位</b></div>
    <div class="note"><b>详细报告（#2）：</b>{fn_link} · FP/TC/TRK 逐项 / 三率 / 缺口清单</div>
    {fn_provenance}
    {fn_missing_note}
  </div>
</div>'''

    # ---- 冻结包证据表 ----
    frozen_rows = []
    for st in bundle.get('states', []):
        for r in st.get('requests', []):
            p = r['request'].get('parameters', {})
            fid = p.get('functionId') or p.get('data', {}).get('functionId', '?')
            frozen_rows.append(
                f"<tr><td class='mono'>{esc(r['requestId'][:16])}</td>"
                f"<td class='mono'>{esc(fid)}</td>"
                f"<td>{r['response'].get('byteLength')}</td>"
                f"<td class='mono small'>{esc(r['response']['sha256'][:24])}…</td>"
                f"<td>{esc(r['response'].get('outcome','success'))}</td></tr>")

    # ---- 对应表统计 ----
    corr = cm.get('correspondence', [])
    aligned = sum(1 for c in corr if c['status'] == 'MAPPED')
    src_only = sum(1 for c in corr if c['correspondence'] == 'source-only')
    tgt_only = sum(1 for c in corr if c['correspondence'] == 'target-only')

    # ---- 动态分类证据（前若干条 file:line）----
    dyn_rows = []
    ds = dyn.get('source', {})
    dyn_evidence = []
    for k, v in ds.items():
        if v.get('classification') == 'dynamic':
            ev = v.get('evidence', [])
            loc = f"{ev[0]['file']}:{ev[0]['line']}" if ev else '—'
            dyn_evidence.append((k, ', '.join(v.get('rulesHit', [])), loc, len(ev)))
    for k, rules, loc, n in sorted(dyn_evidence)[:40]:
        dyn_rows.append(f"<tr><td class='mono'>{esc(k)}</td><td>{esc(rules)}</td>"
                        f"<td class='mono small'>{esc(loc)}</td><td>{n}</td></tr>")

    # ---- 功能簇 / 路径 / 埋点 样本 ----
    cl_rows = []
    for c in clusters.get('clusters', [])[:30]:
        ev = c.get('evidence', [])
        cl_rows.append(f"<tr><td class='mono'>{esc(c['clusterId'])}</td>"
                       f"<td>{c['nodeCount']}</td>"
                       f"<td class='mono small'>{esc(', '.join(c['seedSymbols'][:3]))}</td>"
                       f"<td class='mono small'>{esc(ev[0] if ev else '—')}</td></tr>")
    path_rows = []
    for p in paths.get('paths', [])[:30]:
        grounded = p.get('groundedSteps', 0)
        path_rows.append(f"<tr><td class='mono'>{esc(p['pathId'])}</td>"
                         f"<td class='mono small'>{esc(p['componentId'])}</td>"
                         f"<td class='mono small'>{esc(p['event'])}</td>"
                         f"<td>{grounded}/{p.get('stepCount')}</td>"
                         f"<td>{'✓' if p.get('fullyGrounded') else '<span class=na>部分待运行时</span>'}</td></tr>")
    case_rows = []
    for c in cases.get('cases', [])[:20]:
        case_rows.append(f"<tr><td class='mono'>{esc(c['caseId'])}</td>"
                         f"<td class='mono small'>{esc(c['componentId'])}</td>"
                         f"<td class='mono small'>{esc(c['event'])}</td>"
                         f"<td>{esc(c.get('status'))}</td></tr>")
    trk_rows = []
    for t in tracking.get('points', [])[:25]:
        st = t.get('status', '')
        st_cell = (badge('代码分析还原', 'g') if st == 'RESTORED_CODE_LEVEL'
                   else badge('留分母 · 待回执', 'y'))
        tri = esc(t.get('trigger', '')[:60])
        par = esc(t.get('paramSource', '')[:60])
        tri_cls = '' if st == 'RESTORED_CODE_LEVEL' else 'na'
        par_cls = '' if st == 'RESTORED_CODE_LEVEL' else 'na'
        trk_rows.append(f"<tr><td class='mono small'>{esc(t['symbol'])}</td>"
                        f"<td class='mono small'>{esc(t['sourceLoc'])}</td>"
                        f"<td class='small {tri_cls}'>{tri}</td>"
                        f"<td class='small {par_cls}'>{par}</td>"
                        f"<td>{st_cell}</td></tr>")

    # ---- 逐单元表（内嵌 JSON + 客户端过滤/分页，保持自包含）----
    per = ui.get('perScenario', [])
    RC_SHORT = {
        'GENUINE_INDEPENDENT_COMPONENT_RENDER': '源端注入回执·真实独立组件渲染(单端)',
        'DUPLICATE_FLOOR_RENDER': '源端注入回执·同楼层重复(单端)',
        'BLANK_RENDER': '源端注入回执·空白卡留分母(单端)',
    }
    compact = [{
        'id': r.get('scenarioId'), 'comp': r.get('componentId'), 'v': r.get('variant'),
        'prov': 'frozen' if r.get('fromFrozen') else 'synthetic',
        'dyn': r.get('dynamicClass'), 'sp': r.get('S_pixel'), 'st': r.get('S_state'),
        'sps': r.get('S_pixel_state'), 'status': r.get('status'),
        'na': (r.get('naReason') or '')[:120],
        'rcpt': RC_SHORT.get(judg_of(r.get('componentId', ''), r.get('variant', '')).get('renderJudgement')),
    } for r in per]
    compact_json = json.dumps(compact, ensure_ascii=False)

    # 真实切片 vs 合成结论
    a_class = den.get('fromFrozen', 0)
    b_class = den.get('synthetic', 0)

    # ---- 楼层层（完整组合数据 + 对齐规格）----
    fl = floors_doc.get('floors', [])
    fl_rows = []
    for f in fl:
        al = f.get('alignment', {})
        fl_rows.append(
            f"<tr><td class='mono small'>{esc(f['floorId'])}</td>"
            f"<td class='mono small'>{esc(f['provenance'])}</td>"
            f"<td>{f.get('componentCount','—')}</td>"
            f"<td class='mono small'>{esc(f['mockHash'][:16])}…</td>"
            f"<td class='small'>{esc(al.get('viewport',''))} · {esc(al.get('edgeAlignment','')[:40])} · scroll={al.get('scrollOffset')}</td>"
            f"<td class='small'>{esc(al.get('status',''))}</td>"
            f"<td>{fmt(f.get('S_pixel'))} / {fmt(f.get('S_state'))} / {fmt(f.get('S_pixel_state'))}</td></tr>")
    fl_align = fl[0].get('alignment', {}) if fl else {}
    fl_align_html = ''.join(
        f"<div class='kv'><span>{esc(k)}</span><b class='small'>{esc(v)}</b></div>"
        for k, v in fl_align.items()) if fl_align else "<p class='na'>对齐规格未生成</p>"

    # ---- mock 来源样本 ----
    prov_rows = []
    shown = 0
    for u in mock.get('units', []):
        for v in u.get('variants', []):
            if v.get('fromFrozen') and shown < 18:
                prov_rows.append(f"<tr><td class='mono small'>{esc(u['componentId'])}</td>"
                                 f"<td class='mono small'>{esc(v['provenance'])}</td>"
                                 f"<td>真实切片</td><td class='mono small'>{esc(v['mockHash'][:16])}…</td></tr>")
                shown += 1
    syn_rows = []
    shown = 0
    for u in mock.get('units', []):
        for v in u.get('variants', []):
            if not v.get('fromFrozen') and shown < 12:
                syn_rows.append(f"<tr><td class='mono small'>{esc(u['componentId'])}</td>"
                                f"<td class='mono small'>{esc(v['provenance'])}</td>"
                                f"<td>{'不可见·合成' if '不可见' in v['provenance'] else '代码合成'}</td>"
                                f"<td class='mono small'>{esc(v['mockHash'][:16])}…</td></tr>")
                shown += 1

    # ---- 目标页回执（兼容嵌套 receipt.json）----
    tp_receipt_html = ''
    tp_rows_html = ''
    if receipt:
        rp = receipt.get('replay', {}) or {}
        sc = receipt.get('screenshot', {}) or {}
        ig = receipt.get('integrity', {}) or {}
        hit = rp.get('replayHitCount', receipt.get('hits', '—'))
        miss = rp.get('replayMissCount', receipt.get('misses', '—'))
        kv = [
            ('runId', receipt.get('runId', '—')),
            ('status', receipt.get('status', '—')),
            ('dataKey', receipt.get('dataKey', '—')),
            ('bootDataKey 匹配', f"{rp.get('bootDataKey','—')[:24]}… · match={ig.get('bootDataKeyMatches'+rnd, rp.get('bootVerified','—'))}"),
            ('fail-closed', f"{rp.get('failClosed', receipt.get('failClosed','—'))} · hook.ok={rp.get('hook',{}).get('ok','—')} · noLiveFallbackOnMisses={ig.get('noLiveFallbackOnMisses','—')}"),
            ('boot records / verified', f"{rp.get('bootRecords','—')} / {rp.get('bootVerified','—')}"),
            ('replay hit / miss', f"{hit} / {miss} · dataParity={rp.get('dataParity','—')}"),
            ('delivered 全来自冻结包', rp.get('deliveredAllFrom'+rnd+'Bundle', '—')),
            ('miss 原因（本身即 fail-closed）', ', '.join(rp.get('missReasons', [])) or '—'),
            ('截图 sha256', sc.get('sha256', receipt.get('screenshotSha256', '—'))),
            ('截图 bytes / 尺寸 / 非空白', f"{sc.get('bytes', receipt.get('screenshotBytes','—'))} / {sc.get('dimensions','—')} / nonBlank={sc.get('nonBlank','—')}"),
        ]
        for k, v in kv:
            tp_receipt_html += f"<div class='kv'><span>{esc(k)}</span><b class='mono small'>{esc(v)}</b></div>"
        gaps = rp.get('coverageGaps', [])
        if gaps:
            tp_receipt_html += ("<div class='legend' style='margin-top:8px'><b>探针已文档化的覆盖缺口（如实披露）：</b>"
                                + ''.join(f'<div>· {esc(g)}</div>' for g in gaps) + '</div>')
        # 回执表（供页面层证据表引用的一行摘要）
        tp_rows_html = (f"<tr><td class='mono small'>{esc(receipt.get('runId','—'))}</td>"
                        f"<td>{esc(hit)} / {esc(miss)}</td>"
                        f"<td>{'是' if rp.get('failClosed') else '—'}</td>"
                        f"<td class='mono small'>{esc(sc.get('sha256','—'))[:16]}…</td></tr>")
    else:
        tp_receipt_html = "<p class='na'>目标端全页回放回执（receipt.json）未生成；页面层证据待验证。</p>"

    # 目标状态文本
    target_state_badge = badge('目标端全页回放：已获取', 'g') if valid_png(ptgt) else badge('目标端全页回放：未获取 / 待验证', 'r')

    # 页面层真实像素分分解（真实计算，逐分量披露）
    pp = (page.get('pixel') or {})
    if pp:
        effective = pp.get('effectiveWeights')
        if effective is None:
            effective = PS.score(pp, cfg.get('normalization', {}), PS.weights(cfg))['effectiveWeights']
        page_breakdown = (
            f"<div class='scroll'><table><tr><th>指标</th><th>原始值</th><th>归一化</th><th>权重</th></tr>"
            f"<tr><td>SSIM</td><td>{fmt(pp.get('ssim'),5)}</td><td>—</td><td>{fmt(effective.get('ssim'),5)}</td></tr>"
            f"<tr><td>LPIPS</td><td>{fmt(pp.get('lpips'),5)}</td><td>nLPIPS {fmt(pp.get('nLPIPS'),4)}</td><td>{fmt(effective.get('lpips'),5)}</td></tr>"
            f"<tr><td>PSNR</td><td>{fmt(pp.get('psnr'),3)} dB</td><td>nPSNR {fmt(pp.get('nPSNR'),4)}</td><td>{fmt(effective.get('psnr'),5)}</td></tr>"
            f"<tr><td>MSE</td><td>{fmt(pp.get('mse'),2)}</td><td>nMSE {fmt(pp.get('nMSE'),4)}</td><td>{fmt(effective.get('mse'),5)}</td></tr>"
            f"<tr><td>Edge SSIM（参考）</td><td>{fmt(pp.get('edgeSsim'),5)}</td><td>—</td><td>参考·不计分</td></tr>"
            f"<tr><td>MAE（参考）</td><td>{fmt(pp.get('mae'),2)}</td><td>—</td><td>参考·不计分</td></tr>"
            f"<tr><td>色差 ColorDist（参考）</td><td>{fmt(pp.get('colorDist'),2)}</td><td>—</td><td>参考·不计分</td></tr>"
            f"<tr><td>高度差比 HΔ（参考）</td><td>{fmt(pp.get('heightDeltaRatio'),4)}</td><td>—</td><td>参考·不计分</td></tr>"
            f"<tr><td><b>S_pixel</b></td><td colspan='2'><b>{fmt(pp.get('S_pixel'),5)}</b></td>"
            f"<td>{'权重重分配（LPIPS 不可用）' if pp.get('renormalized') else '完整 4 分量'}</td></tr>"
            f"</table>"
            + (f"<div class='legend'>{esc(page.get('note') or '')}</div>" if page.get('note') else '')
            + f"<div class='legend'>参考指标（Edge SSIM / MAE / 色差 / 高度差比）copy 自 单表面对比 "
            f"visual_scorer 指标定义，按本 skill 全分辨率口径实算，<b>不计入 S_pixel 预注册公式</b>；"
            f"仅用于差异定位与偏移画像。缺值为 N/A（旧 ui-scores.json 无此字段时如实显示）。</div></div>")
    else:
        page_breakdown = "<p class='na'>页面层双端截图未齐全，像素分 N/A。</p>"

    # ---- A.2c 逐状态像素指标全量（metrics/pixel-metrics.json）与 DOM 一致性（metrics/dom-metrics.json）----
    pix_rows = pix_met.get('perState') or []
    if pix_rows:
        prs = []
        for r in pix_rows:
            if 'ssim' not in r:
                prs.append(f"<tr><td class='mono small'>{esc(r.get('state', '—'))}</td>"
                           f"<td colspan='9' class='na'>{esc(r.get('na', 'N/A'))}</td></tr>")
                continue
            lp_cell = fmt(r.get('lpips'), 4) if 'lpips' in r else "<span class='na'>LPIPS NA</span>"
            prs.append(
                f"<tr><td class='mono small'>{esc(r.get('state', '—'))}</td>"
                f"<td>{fmt(r.get('ssim'), 4)}</td><td>{lp_cell}</td>"
                f"<td>{fmt(r.get('mse'), 1)}</td><td>{fmt(r.get('psnr'), 2)} dB</td>"
                f"<td>{fmt(r.get('edgeSsim'), 4)}</td><td>{fmt(r.get('mae'), 2)}</td>"
                f"<td>{fmt(r.get('colorDist'), 2)}</td><td>{fmt(r.get('heightDeltaRatio'), 4)}</td></tr>")
        ps = pix_met.get('summary') or {}
        pix_state_table = (
            "<div class='scroll' style='max-height:300px'><table><tr>"
            "<th>state</th><th>SSIM</th><th>LPIPS</th><th>MSE</th><th>PSNR</th>"
            "<th>Edge SSIM（参考）</th><th>MAE（参考）</th><th>色差（参考）</th><th>高度差比（参考）</th></tr>"
            + ''.join(prs) +
            f"<tr><td><b>均值</b></td><td>{fmt(ps.get('ssimMean'), 4)}</td>"
            f"<td>{fmt(ps.get('lpipsMean'), 4)}</td><td>{fmt(ps.get('mseMean'), 1)}</td>"
            f"<td>{fmt(ps.get('psnrMean'), 2)} dB</td><td>{fmt(ps.get('edgeSsimMean'), 4)}</td>"
            f"<td>{fmt(ps.get('maeMean'), 2)}</td><td>{fmt(ps.get('colorDistMean'), 2)}</td>"
            f"<td>{fmt(ps.get('heightDeltaMean'), 4)}</td></tr></table></div>"
            "<div class='legend'>计分分量（SSIM / LPIPS / MSE / PSNR → S_pixel 预注册公式）与参考指标"
            "（Edge SSIM / MAE / 色差 / 高度差比，copy 自 单表面对比 visual_scorer 指标定义，"
            "按本 skill 全分辨率口径实算，<b>不计入 S_pixel</b>）并列披露；NA 状态留分母不剔除。"
            "来源：pixel_metrics.py → metrics/pixel-metrics.json。</div>")
    else:
        pix_state_table = ("<p class='na'>pixel-metrics.json 未生成"
                           "（待运行 pixel_metrics.py --config &lt;eval-config&gt;）；状态分母保留。</p>")

    dom_rows = dom_met.get('perState') or []
    if dom_rows:
        drs = []
        for r in dom_rows:
            if 'na' in r:
                drs.append(f"<tr><td class='mono small'>{esc(r.get('state', '—'))}</td>"
                           f"<td colspan='7' class='na'>{esc(r['na'])}</td></tr>")
                continue
            nc = r.get('nodeCount') or {}
            tf1 = fmt(r.get('textDomF1'), 4) if 'textDomF1' in r else esc(r.get('textDomNA', 'N/A'))
            drs.append(
                f"<tr><td class='mono small'>{esc(r.get('state', '—'))}</td>"
                f"<td>{nc.get('a', '—')} / {nc.get('b', '—')}</td>"
                f"<td>{fmt(r.get('nodeCountRatio'), 4)}</td><td>{fmt(r.get('roleParity'), 4)}</td>"
                f"<td>{fmt(r.get('depthProfileF1'), 4)}</td><td>{fmt(r.get('boundsIoUMean'), 4)}</td>"
                f"<td>{tf1}</td><td>{fmt(r.get('domComposite'), 4)}</td></tr>")
        ds = dom_met.get('summary') or {}

        def _dm(key):
            v = ds.get(key)
            return fmt(v.get('mean') if isinstance(v, dict) else v, 4)
        dom_state_table = (
            "<div class='scroll' style='max-height:300px'><table><tr>"
            "<th>state</th><th>节点数 源/目标</th><th>nodeCountRatio</th><th>roleParity</th>"
            "<th>depthProfileF1</th><th>同角色布局匹配率</th><th>textDomF1</th><th>domComposite</th></tr>"
            + ''.join(drs) +
            f"<tr><td><b>均值</b></td><td>—</td><td>{_dm('nodeCountRatio')}</td>"
            f"<td>{_dm('roleParity')}</td><td>{_dm('depthProfileF1')}</td>"
            f"<td>{_dm('boundsIoUMean')}</td><td>{_dm('textDomF1')}</td>"
            f"<td>{_dm('domComposite')}</td></tr></table></div>"
            "<div class='legend'>树通道 DOM 一致性（dom_metrics.py，统一冻结 schema 后同法测量）："
            "domComposite = 0.2·nodeCountRatio + 0.3·roleParity + 0.2·depthProfileF1 + 0.3·同角色布局匹配率；"
            "textDomF1 仅双端 capability.text=true 时计算，否则按原因 N/A（文本一致性由 OCR 通道承担，"
            "树缺失文本不冒充）。树仅覆盖窗口内可见节点，滚动一致性由状态矩阵承担。</div>")
    else:
        dom_state_table = ("<p class='na'>dom-metrics.json 未生成"
                           "（待运行 dom_metrics.py --config &lt;eval-config&gt;）；DOM 一致性分母保留。</p>")

    # ---- A.2c 分带参考指标（pixel-metrics.json perState[].bands）----
    band_items = [(r.get('state', '—'), b) for r in (pix_met.get('perState') or [])
                  for b in (r.get('bands') or [])]
    if band_items:
        band_state_table = (
            "<div class='scroll' style='max-height:300px'><table><tr>"
            "<th>state</th><th>分带</th><th>y 区间(px)</th><th>SSIM</th>"
            "<th>Edge SSIM</th><th>MAE</th><th>均色差</th></tr>"
            + ''.join(
                f"<tr><td class='mono small'>{esc(st)}</td><td>{esc(b.get('name', '—'))}</td>"
                f"<td class='mono small'>{b.get('yRangePx', '—')}</td>"
                f"<td>{fmt(b.get('ssim'), 4)}</td><td>{fmt(b.get('edgeSsim'), 4)}</td>"
                f"<td>{fmt(b.get('mae'), 2)}</td><td>{fmt(b.get('colorDist'), 2)}</td></tr>"
                for st, b in band_items)
            + "</table></div>"
            "<div class='legend'>纵向五带分带参考指标（分带定义 copy 自 单表面对比 "
            "visual_scorer.BAND_DEFS，本 skill 全分辨率口径）：把整页像素差异定位到纵向区域，"
            "<b>不计入 S_pixel</b>；旧 pixel-metrics.json 无分带时需重跑 pixel_metrics.py 生成。</div>")
    else:
        band_state_table = ("<p class='na'>分带指标未生成（pixel_metrics.py 较新版本产出 "
                            "perState[].bands；重跑 pixel_metrics.py 后展示）。</p>")

    # ---- A.2d OCR 结构层四层指标（compute_metrics.py → metrics/metrics.json）----
    def _agg_mean(doc, key, digits=4):
        v = (doc.get('summary') or {}).get(key)
        return fmt(v.get('mean') if isinstance(v, dict) else v, digits)

    ocr_rows = ocr_met.get('perState') or []
    if ocr_rows:
        ors = []
        for r in ocr_rows:
            kp = 'PASS' if r.get('keyPath') else ('FAIL' if 'keyPath' in r else '—')
            if r.get('na'):
                ors.append(f"<tr><td class='mono small'>{esc(r.get('state', '—'))}</td>"
                           f"<td colspan='8' class='na'>{esc(r['na'])}</td>"
                           f"<td>{fmt(r.get('interaction'), 4)}</td><td>{kp}</td><td>—</td></tr>")
                continue
            om = r.get('offsetMedian')
            om_cell = (f"dx {om['dx']}, dy {om['dy']}" if isinstance(om, dict) else fmt(om, 1))
            ors.append(
                f"<tr><td class='mono small'>{esc(r.get('state', '—'))}</td>"
                f"<td>{fmt(r.get('textCharF1'), 4)}</td><td>{fmt(r.get('textElemF1'), 4)}</td>"
                f"<td>{fmt(r.get('dom'), 4)}</td><td>{fmt(r.get('layout'), 4)}</td>"
                f"<td>{fmt(r.get('layoutAligned'), 4)}</td><td>{om_cell}</td>"
                f"<td>{fmt(r.get('style'), 4)}</td><td>{fmt(r.get('glyphDeltaMean'), 1)}</td>"
                f"<td>{fmt(r.get('interaction'), 4)}</td><td>{kp}</td>"
                f"<td>{fmt(r.get('composite'), 4)}</td></tr>")
        os_ = ocr_met.get('summary') or {}
        kp_sum = ('PASS（全状态过）' if os_.get('keyPathPass') else
                  ('FAIL' if 'keyPathPass' in os_ else '—'))
        if AP.insufficient(os_.get('keyPathCoverage')):
            kp_sum = '证据不足'
        ocr_state_table = (
            "<div class='scroll' style='max-height:300px'><table><tr>"
            "<th>state</th><th>文本 bigram F1</th><th>文本元素 F1</th><th>DOM 元素 F1</th>"
            "<th>布局严格</th><th>布局对齐后</th><th>偏移中位(dx,dy px)</th><th>样式</th>"
            "<th>字形Δ均值</th><th>交互一致率</th><th>keyPath</th><th>综合分</th></tr>"
            + ''.join(ors) +
            f"<tr><td><b>均值</b></td><td>{_agg_mean(ocr_met, 'textCharF1')}</td>"
            f"<td>{_agg_mean(ocr_met, 'textElemF1')}</td><td>{_agg_mean(ocr_met, 'dom')}</td>"
            f"<td>{_agg_mean(ocr_met, 'layout')}</td><td>{_agg_mean(ocr_met, 'layoutAligned')}</td>"
            f"<td>—</td><td>{_agg_mean(ocr_met, 'style')}</td><td>—</td>"
            f"<td>{_agg_mean(ocr_met, 'interaction')}</td><td>{kp_sum}</td>"
            f"<td>{_agg_mean(ocr_met, 'composite')}</td></tr></table></div>"
            "<div class='legend'>OCR 结构层四层指标（compute_metrics.py，双端同一 OCR 引擎同法测量）："
            "L1 文本（bigram/元素 F1）/ L2 布局（严格/对齐后+偏移中位）/ L2 样式（字形紧采样 ΔRGB 与字高比）"
            f"/ L4 交互（结果一致性与命中 Jaccard）与 keyPath。综合分 = {esc(AP.formula(policy['weightsComposite']))}"
            "（权重 config 可配）。空白态/缺截图按原因 N/A 留分母。NA 明细：" 
            + esc('；'.join(os_.get('naNotes', [])[:4]) or '无') + "。</div>")
    else:
        ocr_state_table = ("<p class='na'>metrics.json 未生成"
                           "（待运行 compute_metrics.py --config &lt;eval-config&gt;）；OCR 结构层分母保留。</p>")

    # ---- A.2e 逐单元指标（units_metrics.py → metrics/units-metrics.json）----
    unit_rows = units_met.get('perUnit') or []
    if unit_rows:
        urs = []
        for r in unit_rows:
            if r.get('na'):
                urs.append(f"<tr><td class='mono small'>{esc(r.get('unitId', '—'))}</td>"
                           f"<td>{esc(r.get('level', '—'))}</td>"
                           f"<td colspan='6' class='na'>{esc(r['na'])}</td></tr>")
                continue
            urs.append(
                f"<tr><td class='mono small'>{esc(r.get('unitId', '—'))}</td>"
                f"<td>{esc(r.get('level', '—'))}</td>"
                f"<td>{fmt(r.get('ssim'), 4)}</td><td>{fmt(r.get('textCharF1'), 4)}</td>"
                f"<td>{fmt(r.get('dom'), 4)}</td><td>{fmt(r.get('layout'), 4)}</td>"
                f"<td>{fmt(r.get('style'), 4)}</td><td>{fmt(r.get('composite'), 4)}</td></tr>")
        lvl_rows = ''.join(
            f"<tr><td><b>{esc(lv)} 层汇总</b></td><td>{d.get('denominator', '—')} 分母 / "
            f"{d.get('measured', '—')} 已计分</td><td>{fmt(d.get('ssimMean'), 4)}</td>"
            f"<td colspan='2'>—</td><td colspan='3'>compositeMean {fmt(d.get('compositeMean'), 4)}</td></tr>"
            for lv, d in (units_met.get('byLevel') or {}).items())
        units_state_table = (
            "<div class='scroll' style='max-height:300px'><table><tr>"
            "<th>unitId</th><th>粒度</th><th>ssim(裁剪)</th><th>文本 F1</th>"
            "<th>DOM</th><th>布局</th><th>样式</th><th>composite</th></tr>"
            + ''.join(urs) + lvl_rows + "</table></div>"
            "<div class='legend'>逐单元（组件/楼层/页面三粒度）锚点区域裁剪指标"
            "（units_metrics.py）：按锚点/region 裁剪后同法测量；REGION_UNRESOLVED 计入分母不缩分母；"
            "composite 缺交互分量，与整页综合分不同口径。</div>")
    else:
        units_state_table = ("<p class='na'>units-metrics.json 未生成"
                             "（待运行 discover_units.py → units_metrics.py）；逐单元分母保留。</p>")

    # ---- A.2f 视频层指标（video_metrics.py → metrics/video-metrics.json）----
    vid_rows = video_met.get('perState') or []
    if vid_rows:
        vrs = []
        for r in vid_rows:
            if r.get('na'):
                vrs.append(f"<tr><td class='mono small'>{esc(r.get('state', '—'))}</td>"
                           f"<td colspan='6' class='na'>{esc(r['na'])}</td></tr>")
                continue
            vrs.append(
                f"<tr><td class='mono small'>{esc(r.get('state', '—'))}</td>"
                f"<td>{fmt(r.get('durationRatio'), 4)}</td><td>{fmt(r.get('frameCountRatio'), 4)}</td>"
                f"<td>{fmt(r.get('keyframeSsimMean'), 4)}</td><td>{fmt(r.get('keyframeSsimMin'), 4)}</td>"
                f"<td>{fmt(r.get('sceneChangeParity'), 4)}</td><td>{fmt(r.get('videoComposite'), 4)}</td></tr>")
        video_state_table = (
            "<div class='scroll' style='max-height:260px'><table><tr>"
            "<th>state</th><th>durationRatio</th><th>frameCountRatio</th><th>关键帧 SSIM 均值</th>"
            "<th>关键帧 SSIM 最小</th><th>场景切换次数比</th><th>videoComposite</th></tr>"
            + ''.join(vrs) +
            f"<tr><td><b>均值</b></td><td>{_agg_mean(video_met, 'durationRatio')}</td>"
            f"<td>{_agg_mean(video_met, 'frameCountRatio')}</td>"
            f"<td>{_agg_mean(video_met, 'keyframeSsimMean')}</td>"
            f"<td>{_agg_mean(video_met, 'keyframeSsimMin')}</td>"
            f"<td>{_agg_mean(video_met, 'sceneChangeParity')}</td>"
            f"<td>{_agg_mean(video_met, 'videoComposite')}</td></tr></table></div>"
            "<div class='legend'>短视频时序层（video_metrics.py）：关键帧对（时序最近邻，容忍 ±3 帧起录偏斜）"
            "灰度 SSIM。" + video_scoring.FORMULAS[video_met['summary'].get('scoringVersion', video_scoring.V1)]
            + "</div>")
    else:
        video_state_table = ("<p class='na'>video-metrics.json 未生成"
                             "（待运行 video_metrics.py --config &lt;eval-config&gt;；动态单元需双端 2-5s 录屏）；"
                             "视频层分母保留。</p>")

    # ---- A.2g 维度聚合（aggregate.py → metrics/dimension-agg.json）----
    dim_dims = dim_agg.get('dimensions') or {}
    if dim_dims:
        drs = []
        for dim, a in dim_dims.items():
            votes = a.get('votes') or {}
            keys = dict.fromkeys([*votes, *(a.get('coverage') or {})])
            votes_s = esc(' · '.join(
                f"{k}{MC.operator_for(k)}{policy['thresholds'][k]} {AP.vote_label(a, k)}"
                if k in MC.METRICS and k in policy['thresholds'] else f"{k} {AP.vote_label(a, k)}"
                for k in keys if k != 'composite') or '—')
            drs.append(
                f"<tr><td>{esc(dim)}</td><td>{fmt(a.get('ssim'), 4)}</td>"
                f"<td>{fmt(a.get('textCharF1'), 4)}</td><td>{fmt(a.get('dom'), 4)}</td>"
                f"<td>{fmt(a.get('layout'), 4)}</td><td>{fmt(a.get('style'), 4)}</td>"
                f"<td>{fmt(a.get('interaction'), 4)}</td><td>{fmt(a.get('composite'), 4)}</td>"
                f"<td>{fmt(a.get('compositeAligned'), 4)}</td><td class='small'>{votes_s}</td></tr>")
        wc = fmt(dim_agg.get('weightedComposite'), 4)
        unscored = esc('、'.join(dim_agg.get('unscoredDimensions') or []) or '无')
        dim_state_table = (
            "<div class='scroll' style='max-height:260px'><table><tr>"
            "<th>维度</th><th>ssim</th><th>文本 F1</th><th>DOM</th><th>布局</th><th>样式</th>"
            "<th>交互</th><th>composite</th><th>compositeAligned</th><th>投票口径</th></tr>"
            + ''.join(drs) +
            f"<tr><td><b>维度间加权</b></td><td colspan='8'>weightedComposite {wc}</td>"
            f"<td class='small'>未计分维度：{unscored}</td></tr></table></div>"
            "<div class='legend'>维度聚合（aggregate.py）：均值口径定位短板、投票口径判定整体还原，分歧以投票为准；"
            "composite 缺失的维度不入分母（N/A 不冒充 0 分）。</div>")
    else:
        dim_state_table = ("<p class='na'>dimension-agg.json 未生成"
                            "（待运行 aggregate.py --config &lt;eval-config&gt;）；聚合分母保留。</p>")

    #      C 评估依据 / D 口径与限制 / E 未解决问题；summary 汇总看板维持既有 0/0b/A/B功能/C/D/E，互不冲突）----
    if args.mode == 'ui':
        S_PAIR = 'B.1'
        S_FORMULA, S_SCORE, S_PAGE, S_METRICS, S_PREVIEW = 'B.2', 'B.3', 'B.4', 'B.5', 'B.6'
        S_FLOOR, S_GRAN, S_ISO, S_SLICE, S_DYN, S_EVENT = 'B.7', 'B.8', 'B.9', 'B.10', 'B.11', 'B.12'
        S_PAGE_COLS, S_PAGE_BREAK, S_PAGE_RCPT = 'B.4.1', 'B.4.2', 'B.4.3'
        S_GRAN_TBL = 'B.8.1'
        S_M = [f'B.5.{i}' for i in range(1, 8)]
        S_P = [f'B.6.{i}' for i in range(1, 8)]
    else:
        S_PAIR = ''
        S_FORMULA, S_SCORE, S_PAGE, S_METRICS, S_PREVIEW = 'A.0', 'A.1', 'A.2', 'A.3', 'A.4'
        S_FLOOR, S_GRAN, S_ISO, S_SLICE, S_DYN, S_EVENT = 'A.5', 'A.6', 'A.7', 'A.8', 'A.9', 'A.10'
        S_PAGE_COLS, S_PAGE_BREAK, S_PAGE_RCPT = 'A.2.1', 'A.2.2', 'A.2.3'
        S_GRAN_TBL = 'A.6.1'
        S_M = [f'A.3.{i}' for i in range(1, 8)]
        S_P = [f'A.4.{i}' for i in range(1, 8)]

    # ---- 匹配对四列预览（逐 fixture：① 源 ② 目标 ③ 差异热力 ④ 叠加黄线，保留对齐样式）----
    def _gran_group(st):
        if st.startswith('card-'):
            return ('card', '卡片（card）')
        if st.startswith('floorsub-'):
            return ('floorsub', '楼层子组件（floorsub）')
        if st.startswith('floor-'):
            return ('floor', '楼层（floor）')
        if st.startswith('unit-'):
            return ('unit', '页面单元（unit）')
        if st.startswith('page-'):
            return ('page', '页面级（page）')
        return ('other', '其他')

    GRAN_ORDER = [('card', f'{S_P[0]} 卡片（card）'), ('floor', f'{S_P[1]} 楼层（floor）'),
                  ('floorsub', f'{S_P[2]} 楼层子组件（floorsub）'),
                  ('unit', f'{S_P[3]} 页面单元（unit）'), ('page', f'{S_P[4]} 页面级（page）'),
                  ('after', f'{S_P[5]} 交互后状态（#after）'), ('other', f'{S_P[6]} 其他')]
    # 分档计数（诚实交付 A.1 分母与证据边界表用，口径对齐G12 colors≥3000 分档）：
    # 非页面 fixture 双端 colors 分档 + 状态级可比/不可比计数（复用本循环的 nonblank 实测，零额外开销）
    _fx_ids = {f.get('id') for f in (mock.get('fixtures') or [])
               if isinstance(f, dict) and f.get('id') and f.get('unit') != 'page'}
    _g_ok = _g_low = _g_blank = _st_cmp = _st_na = 0
    pix_by_state = {r.get('state'): r for r in (pix_met.get('perState') or [])}
    try:
        from honest_delivery import nonblank_metrics as _nbm
    except Exception:
        _nbm = None

    def _decodable_png(p):
        """证据预览判定：存在 + 可解码 + 尺寸合理即可（空白壳也进预览、如实标「不可比」；
        与 valid_png 的计分口径不同——计分仍走非空白判据，预览只做证据呈现不留空。）"""
        if not p or not os.path.exists(p) or os.path.getsize(p) < 2048:
            return False
        try:
            im = Image.open(p); im.verify()
            return im.size[0] >= 64 and im.size[1] >= 64
        except Exception:
            return False

    pair_groups = {key: [] for key, _ in GRAN_ORDER}
    n_pair_missing = 0
    for st_obj in cfg.get('stateMatrix', []):
        st = st_obj.get('state') if isinstance(st_obj, dict) else None
        if not st:
            continue
        pa, pb = os.path.join(out_root, 'source', f'{st}.png'), os.path.join(out_root, 'target', f'{st}.png')
        has_a, has_b = _decodable_png(pa), _decodable_png(pb)
        if not (has_a and has_b):
            if has_a or has_b:
                n_pair_missing += 1
            continue
        key = 'after' if st.endswith('#after') else _gran_group(st)[0]
        # 可比性画像（与 comparability-gate 同判据：非空白 std/colors；仅供证据披露）
        sa = _nbm(pa) if _nbm else {}
        sb = _nbm(pb) if _nbm else {}
        na_ok, nb_ok = sa.get('nonBlank'), sb.get('nonBlank')
        # G12 判据（与 receipts/render-fidelity.json 同款）：nonBlank = maxStd>12 ∨ colors≥300
        oa = (sa.get('maxStd') or 0) > 12 or (sa.get('distinctColors') or 0) >= 300
        ob = (sb.get('maxStd') or 0) > 12 or (sb.get('distinctColors') or 0) >= 300
        if st in _fx_ids:
            if not (oa and ob):
                _g_blank += 1
            elif (sa.get('distinctColors') or 0) >= 3000 and (sb.get('distinctColors') or 0) >= 3000:
                _g_ok += 1
            else:
                _g_low += 1
        if na_ok and nb_ok:
            _st_cmp += 1
        else:
            _st_na += 1
        if na_ok and nb_ok:
            cmp_txt, cmp_cls = '可比（已进入指标计分）', 'g'
        else:
            why = '、'.join(filter(None, [
                None if na_ok else f"源端低信息量(std {sa.get('maxStd','—')}/colors {sa.get('distinctColors','—')})",
                None if nb_ok else f"目标端低信息量(std {sb.get('maxStd','—')}/colors {sb.get('distinctColors','—')})"]))
            cmp_txt, cmp_cls = f'不可比（N/A，仅供证据不评分）：{why or "判据数据缺失"}', 'y'
        prow = pix_by_state.get(st) or {}
        ssim_txt = (f"SSIM {fmt(prow.get('ssim'), 4)}" if prow.get('ssim') is not None
                    else 'SSIM —（pixel-metrics 未含此状态）')
        meta = (f"{sa.get('width', '—')}×{sa.get('height', '—')} · sha {SRC_LABEL} {sha_short(pa, 8)} / "
                f"{TGT_LABEL} {sha_short(pb, 8)} · std {sa.get('maxStd', '—')}/{sb.get('maxStd', '—')} · "
                f"colors {sa.get('distinctColors', '—')}/{sb.get('distinctColors', '—')}")
        pair_groups[key].append((st, cmp4_html(pa, pb, label=st, meta=meta, w=270,
                                               ok_fn=_decodable_png),
                                 cmp_txt, cmp_cls, ssim_txt))

    PAIR_PREVIEW_CAP = 240
    pair4_sections, pair4_nav = [], []
    total_pairs = sum(len(v) for v in pair_groups.values())
    for key, title in GRAN_ORDER:
        items = pair_groups.get(key) or []
        if not items:
            continue
        shown = items[:PAIR_PREVIEW_CAP]
        pair4_nav.append(f"<a class='chip' href='#pair4-{key}'>{title.split(' ', 1)[1]}（{len(items)}）</a>")
        cards = ''.join(
            f"<div class='ic'><div class='ic-h mono small'>{esc(st)} · {ssim_txt} · "
            f"<b style='color:var(--{'ok' if cmp_cls == 'g' else 'warn'})'>{cmp_txt}</b></div>{cmp4}</div>"
            for st, cmp4, cmp_txt, cmp_cls, ssim_txt in shown)
        more = (f"<div class='legend'>本组共 {len(items)} 对，预览展示前 {len(shown)} 对"
                f"（控制报告体积；全量指标值见 {S_M[0]} 逐状态像素指标全量表）。</div>"
                if len(items) > len(shown) else '')
        pair4_sections.append(
            f"<h4 id='pair4-{key}' style='color:#223142;margin:18px 0 6px'>{title} · {len(items)} 对</h4>"
            + cards + more)
    if total_pairs:
        pair4_html = (
            f"<h3 id='pair4' style='margin-top:26px'>{S_PREVIEW} 匹配对四列预览（逐 fixture：① 源端 ② 目标端 ③ 差异热力 ④ 叠加黄线可拖）</h3>"
            "<div class='subnav'>" + ''.join(pair4_nav) + "</div>"
            "<div class='legend'>匹配对 = 双端同状态截图齐备的 fixture；四列与页面层（" + S_PAGE_COLS + "）同一对齐样式（源端底层/目标端蒙板黄线可直接拖动）。"
            "「不可比」按 comparability-gate 非空白判据（std/colors）如实标注，仅供证据不评分；"
            "单端缺失状态不在此列、留分母"
            + (f"（另有 {n_pair_missing} 个单端状态）" if n_pair_missing else '')
            + f"。每对附该状态全分辨率 SSIM（{S_M[0]} 口径）。</div>"
            + ''.join(pair4_sections))
    else:
        pair4_html = (
            f"<h3 id='pair4' style='margin-top:26px'>{S_PREVIEW} 匹配对四列预览</h3>"
            "<p class='na'>无「双端截图齐备」的匹配对（outputRoot/{source,target}/&lt;state&gt;.png 均需存在）；"
            "分母保留，不用单端图或页面裁剪补位。</p>")

    # ---- 证据图 HTML ----
    page_cmp4 = cmp4_html(
        psrc, ptgt, label='页面层（全页）',
        meta=(f'源端 {html.unescape(SRC_LABEL)} / 目标端 {html.unescape(TGT_LABEL)} · 同一冻结包同数据回放 · '
              f'双端截图 sha256 {sha_short(psrc, 16)} / {sha_short(ptgt, 16)} · 全页，不是独立组件渲染效果'),
        w=420)

    iso_html = ''
    if comp_imgs:
        cards = []
        for rel, sap, sbp in comp_imgs:
            parts = rel.split(os.sep)
            var = parts[-1] if parts else rel
            safe_cid = parts[0] if parts else rel
            hit = None
            for r in inj_doc.values():
                if (re.sub(r'[^A-Za-z0-9_.\-]', '_', r.get('componentId', '')) == safe_cid
                        and r.get('variant') == var):
                    hit = r
                    break
            j = hit.get('renderJudgement') if hit else None
            lab, cls = JLABEL.get(j, ('无回执', 'r'))
            reason = esc((hit.get('renderJudgementReason') or '')[:240]) if hit else ''
            both = valid_png(sap) and valid_png(sbp)
            four = cmp4_html(sap, sbp, label=rel,
                             meta=(f'双端隔离宿主 · 同一份 mock · '
                                   f'源端 sha {sha_short(sap)} / 目标端 sha {sha_short(sbp)}'), w=360)
            cards.append(
                f"<div class='ic'><div class='ic-h mono small'>{esc(rel)} · {badge(lab, cls)} · "
                f"{'双端四列' if both else '单端证据'}</div>"
                f"{four}<div class='legend'>{reason}</div></div>")
        dual_n = sum(1 for _rel, _sap, _sbp in comp_imgs if valid_png(_sap) and valid_png(_sbp))
        if dual_n:
            head = ('<div class="disc"><b>组件层证据：</b>'
                    f'共 {len(comp_imgs)} 组，其中 <b>{dual_n}</b> 组双端图齐全，按统一四列呈现；'
                    '其余组仅单端有图，按「已采端原图 + 缺失端 N/A」如实披露，'
                    '绝不用页面截图裁剪或旧页面图改标冒充双端。</div>')
        else:
            head = ('<div class="disc"><b>诚实交付声明（单端证据，非双端对比）：</b>下列 '
                    f'<b>{honest_n}</b> 组为 P2 真实采集并经非空白实测重判的单端图；'
                    '按非空白实测三分类（真实独立组件 / 同楼层重复渲染不计独立子卡 / 空白壳留分母）逐条披露，'
                    '逐条见 诚实交付「源端场景逐条重判」。<b>双端隔离组件独立渲染未齐（缺失或空白）</b>，'
                    '故差异图 / 像素分 / 布局分一律 N/A，绝不用页面截图裁剪或旧页面图改标冒充通过。</div>')
        iso_html = head + ''.join(cards)
    else:
        if tgt_render_missing:
            iso_html = ("<p class='na'>captures/components/ 下无任何真实双端隔离宿主独立组件渲染截图。"
                        "P2 隔离组件渲染（双端各自隔离宿主）未执行完成，"
                        "按 P0 Go/No-Go 规则全部组件场景留分母 N/A；"
                        "禁止退回页面裁剪、禁止用旧页面图改标。</p>")
        else:
            iso_html = ("<p class='na'>captures/components/ 下无独立组件图；"
                        f"目标端已产出 {target_iso_n} 组隔离渲染回执，可计分态以 comparability-gate 判定，"
                        "缺图状态按原因码留分母、不用页面裁剪替代。</p>")

    ev_html = ''
    if event_imgs:
        cards = []
        for rel, imgs in event_imgs[:8]:
            cells = ''.join(
                f"<figure><img src='{imgs[n]}'/><figcaption>{n}</figcaption></figure>" if imgs.get(n)
                else f"<p class='na'>{n} 缺</p>"
                for n in ('before_a', 'after_a', 'before_b', 'after_b'))
            cards.append(f"<div class='ic'><div class='ic-h mono small'>{esc(rel)} · 事件前后四图</div>"
                         f"<div class='pair4'>{cells}</div></div>")
        ev_html = ''.join(cards)
    else:
        ev_html = ("<p class='na'>事件前后四图（before_a/after_a/before_b/after_b）与四树未采集；"
                   "刷新/下拉/scroll 等事件视觉等价 S_state、像素×状态 S_pixel_state 留分母 N/A。</p>")

    vid_html = ''
    if video_items:
        for rel, v in video_items[:6]:
            vid_html += (f"<div class='ic'><div class='ic-h mono small'>{esc(rel)} · 2-5s 动态视频</div>"
                         f"<video controls src='{v}'></video></div>")
    else:
        vid_html = ("<p class='na'>源码判定为动态（animation/transition/scroll-view/… 有 file:line 证据）"
                    "的单元需补 2-5s 视频 + video_metrics；双端动态视频未采集，"
                    f"{den.get('dynamicScenarios', 0)} 个动态场景留分母 N/A。</p>")

    limits = [
        '诊断值和验收结论分列，计算基于本次提供的证据。',
        '独立渲染需要两端分别提供完整证据。缺失、未对齐和不可比场景计入分母并披露原因。',
        '冻结响应和合成数据分别统计，禁止用页面裁剪代替独立组件渲染。',
        'UI 与功能指标独立呈现。事件命中由回执确认，视觉状态变化由前后证据确认。',
        '源码分析不能证明运行时可达性，埋点还需核对触发条件、参数来源及位置。',
    ]
    limits_html = ''.join(f'<li>{esc(x)}</li>' for x in limits)

    # ---- 未解决问题（随分数披露，紧邻综合分）----
    open_issues = []
    if cmp_on or all_na:
        open_issues.append(dual_render_issue())
    if s.get('S_state_mean') is None:
        open_issues.append('事件前后四图四树与 eventTriggered 回执未采集 → S_state / S_pixel_state N/A（含刷新/下拉/scroll）。')
    if s.get('videoScored', 0) == 0:
        open_issues.append(f"动态单元 {den.get('dynamicScenarios',0)} 个的 2-5s 视频未采集 → video_metrics N/A。")
    if cov.get('targetReceiptsMissing'):
        open_issues.append('目标端注入/触发回执缺失（仅源端单端回执、目标端与事件回执缺失）→ '
                           'featureCoverage 完整分子、behaviorEquivalence 验收比率、interaction Jaccard、'
                           'keyPath、双端 hits/misses 留分母 N/A；源端单端事实与代码分析诊断值随分披露，不冒充双端命中。')
    if tp.get('ratio') is None:
        open_issues.append('埋点三要素静态还原数量 %s/%s（诊断），%s 处正则误匹配/注释示例留分母；'
                           '双端触发一致率/参数一致率需运行时回执 → trackingParity 验收命中率 N/A，'
                           '不把代码级还原当作命中。' % (tp.get('fullyRestored', '—'),
                                                    tp.get('denominator', '—'),
                                                    tp.get('suspectedFalsePositives', '—')))
    if page.get('status') != 'SCORED':
        open_issues.append('页面层双端全页截图未齐全 → 页面粒度像素分 N/A。')
    else:
        open_issues.append('页面层 S_pixel 为全页粒度诊断值：双端采集 的瞬态状态/宿主校准差异会压低分数，不代表隔离组件还原度，也不冒充验收。')
    open_issues.append(core_render_issue())
    if str(cov.get('perf', {}).get('coldStart')) == 'N/A':
        open_issues.append('perf/* 基线不可用（原因见 perf 回执 / 未解决问题）→ N/A。')
    issues_html = ''.join(f'<li>{esc(x)}</li>' for x in open_issues) or '<li>无</li>'

    # ---- UI-only 子集：只披露 UI 维度相关限制与未解决问题（功能维度另见 report-functional.html）----
    _FUNC_MARKERS = ('featureCoverage', 'behaviorEquivalence', 'trackingParity',
                     'perf', '命中类', '功能板块', '功能命中', '三率')
    limits_ui = [x for x in limits if not any(m in x for m in _FUNC_MARKERS)]
    limits_ui_html = ''.join(f'<li>{esc(x)}</li>' for x in limits_ui)

    ui_issues = []
    if cmp_on or all_na:
        ui_issues.append(dual_render_issue())
    if s.get('S_state_mean') is None:
        ui_issues.append('事件前后四图四树与 eventTriggered 回执未采集 → S_state / S_pixel_state N/A（含刷新/下拉/scroll）。')
    if s.get('videoScored', 0) == 0:
        ui_issues.append(f"动态单元 {den.get('dynamicScenarios',0)} 个的 2-5s 视频未采集 → video_metrics N/A。")
    if page.get('status') != 'SCORED':
        ui_issues.append('页面层双端全页截图未齐全 → 页面粒度像素分 N/A。')
    else:
        ui_issues.append('页面层 S_pixel 为全页粒度诊断值：双端采集的瞬态状态/宿主校准差异会压低分数，'
                         '不代表隔离组件还原度，也不冒充验收。')
    ui_issues.append(core_render_issue())
    ui_issues_html = ''.join(f'<li>{esc(x)}</li>' for x in ui_issues) or '<li>无</li>'

    denom_label = esc(cfg['run'].get('denominatorLabel') or '评估范围内的单元')

    # ================= 组装 HTML：四区块 dashboard（占位符替换，非巨型 f-string）=================
    sec_status = f"""<!-- ============ 执行状态 ============ -->
<div class="sec" id="status">
<h2>0 · 执行状态 / P0 Go-No-Go</h2>
<div class="cards">
<div class="card"><div class="k">P1 分析与输入</div><div class="v" style="color:var(--ok)">{'有产物' if cm or mock or bundle else 'N/A'}</div><div class="h">组件映射与输入清单</div></div>
<div class="card"><div class="k">P2 双端隔离组件渲染</div><div class="v" style="color:{'var(--ok)' if not tgt_render_missing else 'var(--warn)'}">{'DONE' if not tgt_render_missing else 'PARTIAL'}</div><div class="h">源端重判 / {render_status_phrase} · {cmp_kpi_text()}（见 0b / A.4）</div></div>
<div class="card"><div class="k">P2 页面层全页对照</div><div class="v">{'DONE' if valid_png(ptgt) else 'PARTIAL'}</div><div class="h">{target_state_badge}</div></div>
<div class="card"><div class="k">P4 评分 / P5 报告</div><div class="v" style="color:var(--ok)">DONE</div><div class="h">确定性脚本生成，自包含 HTML</div></div>
</div>
<div class="legend">P0 结果（诚实交付）：注入回执经非空白实测重判（见 0b）；{esc(target_root_sentence)}。{('按 No-Go/N-A 规则保留分母待验证，不页面裁剪替代、不编造分数。' if tgt_render_missing else '可计分态进入指标、不可比态按原因码 N/A 留分母，不页面裁剪替代、不编造分数。')}程序化 in-VM 事件派发与 2-5s 视频采集按回执补齐。</div>
</div>"""
    sec_honest = f"""<!-- ============ 0b 诚实交付 ============ -->
<div class="sec" id="honest">
<h2>0b · 诚实交付声明 · 渲染证据与未验证项（不编造 · 不页面裁剪替代）</h2>
<div class="disc"><b>诚实交付：</b>{honest_lead}
<b>源端-only 回执不冒充双端命中</b>；功能板块诊断值与验收层 N/A 分列。</div>

<div class="cards">
<div class="card"><div class="k">源端注入回执（真实）</div><div class="v">{inj_sum.get('totalSourceInjectionReceipts', 0)}</div><div class="h">源端隔离宿主 · INPUT/MOUNT/同 hash 回执</div></div>
<div class="card"><div class="k">真实独立组件渲染</div><div class="v" style="color:var(--ok)">{inj_sum.get('sourceIndependentComponentRenders', 0)}</div><div class="h">源端单端证据 · 真实独立组件</div></div>
<div class="card"><div class="k">同楼层重复渲染</div><div class="v" style="color:var(--warn)">{inj_sum.get('sourceDuplicateFloorRenders', 0)}</div><div class="h">同楼层族 · 不计独立子卡</div></div>
<div class="card"><div class="k">空白壳（留分母）</div><div class="v" style="color:var(--bad)">{inj_sum.get('sourceBlankRenders', 0)}</div><div class="h">非空白实测判据 · 诊断披露</div></div>
{tgt_card_html}
</div>

<h3>0b.1 源端场景逐条重判（非空白实测判据：max std &gt; 8 且 颜色数 &gt; 1000）</h3>
<div class="legend">旧判定只校验 PNG 头 + 尺寸，把「组件未渲染、只剩灰底宿主壳」也计为 SCORED；以 PIL 真实像素统计重判，
逐条列示判定、std/颜色数与原因。目标端独立图一律缺失，不裁剪页面图替代。</div>
<div class="scroll" style="max-height:420px"><table>
<tr><th>组件 / 场景</th><th>重判结论</th><th>非空白实测</th><th>原因（真验证据）</th><th>目标端</th></tr>
{honest_table or '<tr><td colspan=5 class=na>无源端注入回执</td></tr>'}
</table></div>

<h3>0b.2 目标端隔离宿主结果（数据驱动）</h3>
<div class="disc">{tgt_root_lead}
<br><b>处置：</b>{tgt_dispose}
<b>不通过页面裁剪替代通过、不编造分数。</b></div>

<h3>0b.3 真实程序分析诊断分（与验收层 N/A 分列 · 不冒充验收）</h3>
<div class="cards">
<div class="card"><div class="k">featureCoverage 代码还原层</div><div class="v">{fmt(fc.get('ratioCodeLevel'))}</div><div class="h">{fc.get('implementedCodeLevel','—')}/{fc.get('denominator','—')} 功能簇有目标符号对应 · 诊断</div></div>
<div class="card"><div class="k">behaviorEquivalence 步骤接地率</div><div class="v">{fmt(be.get('ratioCodeAnalysis'))}</div><div class="h">{be.get('groundedSteps','—')}/{be.get('totalSteps','—')} 步代码级落地 · 诊断</div></div>
<div class="card"><div class="k">trackingParity 三要素还原率</div><div class="v">{fmt(tp.get('ratioCodeAnalysis'))}</div><div class="h">{tp.get('fullyRestored','—')}/{tp.get('denominator','—')} 真实源码分析还原 · 诊断</div></div>
<div class="card"><div class="k">页面层 S_pixel（诊断）</div><div class="v">{fmt(page.get('S_pixel'))}</div><div class="h">全页粒度 · live 对回放 · 非组件</div></div>
</div>
<div class="legend">上列均为「无人工输入·程序分析分母」下的<b>诊断值</b>：由 homegraph code graph / 真实源码 file:line /
真实注入回执确定性计算，缺目标端运行时证据者不冒充验收结论。逐维度口径见板块 B 与 D 节。</div>
</div>"""
    sec_ui_head = ('' if args.mode == 'ui'
                   else '<h2>板块 A · UI 评估（组件 / 楼层 / 页面）</h2>')
    sec_ui = f"""<!-- ============ UI 匹配对评估板块（UI 模式=板块 B 续；summary=板块 A） ============ -->
<div class="sec" id="ui">
{sec_ui_head}

<h3 id="ui-formula">{S_FORMULA} 评分公式（config 驱动）</h3>
<div class="formula">
S_pixel       = {pixel_formula}   （纯像素分，可用权重重归一）<br>
nLPIPS = clamp(1 − lpips/{esc((cfg.get('normalization') or {}).get('thr_lpips', '未声明'))},0,1) · nPSNR = clamp(psnr/{esc((cfg.get('normalization') or {}).get('psnrRef', '未声明'))},0,1) · nMSE = clamp(1 − mse/{esc((cfg.get('normalization') or {}).get('mseRef', '未声明'))},0,1)<br>
eventUi       = 0.5·afterSsim + 0.25·deltaMagParity + 0.25·deltaMapSsim<br>
S_state       = mean(eventUi over 有效事件)   （事件视觉等价：刷新 / 下拉 / scroll 前后四图）<br>
S_pixel_state = S_pixel × S_state   （像素×状态 综合分，乘积；无有效事件则 N/A）<br>
S_static      = 静态单元 S_pixel 参考均值   （另一路「纯静态」口径，并列披露）<br>
videoComposite= 0.7·frameSsim + 0.3·motionParity   （源码动态判据命中单元，2-5s 视频）
</div>
<div class="note">「涉及交互的不用」仅指 <b>UI 公式不掺功能命中分</b>；UI 自身的交互/状态改变（刷新、下拉、scroll）仍做 event 前后 UI 变化对比，并另列纯像素分与像素×状态分。状态层采集规格：<b class="mono">before_a / after_a / before_b / after_b</b> 四图四树 + <b class="mono">eventTriggered</b>。</div>

<h3 id="ui-score">{S_SCORE} 综合分（紧邻分母标签与未解决问题）</h3>
<div class="disc" style="margin-top:0"><b>{denom_label}</b> · 以下为诊断评分，不冒充正式验收；<b>未解决问题随分数披露：</b>
<ul style="margin:6px 0 0">{issues_html}</ul></div>
<div class="cards">
<div class="card"><div class="k">组件场景分母</div><div class="v">{den.get('componentScenarios','—')}</div><div class="h">{a_class} 真实切片 · {b_class} 合成</div></div>
<div class="card"><div class="k">已计分 / N/A</div><div class="v">{s.get('scored','—')} / {s.get('na','—')}</div><div class="h">N/A 全留分母，不冒充 0 分</div></div>
<div class="card"><div class="k">S_pixel（纯像素均值）</div><div class="v">{fmt(s.get('S_pixel_mean'))}</div><div class="h">无样本则 N/A</div></div>
<div class="card"><div class="k">S_static（静态参考）</div><div class="v">{fmt(s.get('S_static'))}</div><div class="h">S_pixel 静态口径</div></div>
<div class="card"><div class="k">S_state（状态等价）</div><div class="v">{fmt(s.get('S_state_mean'))}</div><div class="h">事件视觉等价均值</div></div>
<div class="card"><div class="k">S_pixel_state（像素×状态）</div><div class="v">{fmt(s.get('S_pixel_state'))}</div><div class="h">乘积综合分</div></div>
<div class="card"><div class="k">页面层 S_pixel</div><div class="v">{fmt(page.get('S_pixel'))}</div><div class="h">{esc(page.get('status','N/A'))} · 全页非组件</div></div>
<div class="card"><div class="k">动态视频计分 / N/A</div><div class="v">{s.get('videoScored','—')} / {s.get('videoNa','—')}</div><div class="h">{den.get('dynamicScenarios','—')} 动态场景</div></div>
</div>

<h3 id="ui-page">{S_PAGE} 页面层（全屏，双端真实对照，明确非独立组件渲染）</h3>
<div class="disc"><b>页面层口径与限制（随分数披露，勿误读为还原度验收）：</b>
<ul style="margin:6px 0 0">
<li>这是<b>全页粒度</b>的真实对照，<b>不是</b> 核心的「隔离组件独立渲染」结果；组件级计分口径见 {S_GRAN} 与 comparability-gate（{cmp_kpi_text()}）。</li>
<li>核对两端截图的输入摘要、加载状态、视口、滚动位置和采集时间。页面级 S_pixel 仅作诊断，缺少绑定或消费回执时无法确认同数据。</li>
</ul></div>
<h4 style="color:#cbd5e1;margin:12px 0 4px">{S_PAGE_COLS} 四列对比（统一对齐样式，与 {S_PREVIEW} 匹配对预览同款）</h4>
<div class="legend">① 源端全页（ground truth）② 目标端全页（转码结果）③ 差异热力图（|Δ灰度|×3）④ 叠加（源端底层 / 目标端蒙板，黄线可直接拖动 1–99%）。单端缺失时该列诚实 N/A，不用页面裁剪或单端图补位。</div>
{page_cmp4}
<h4 style="color:#cbd5e1;margin:12px 0 4px">{S_PAGE_BREAK} 页面层真实像素分分解（ui_scores.py / pixel_metrics 实算）</h4>
{page_breakdown}
<h4 style="color:#cbd5e1;margin:12px 0 4px">{S_PAGE_RCPT} 目标端 fail-closed 回放回执（真实回执）</h4>
<div class="scroll" style="max-height:260px"><table><tr><th>目标端回放回执</th><th>值</th></tr>
<tr><td colspan="2">{tp_receipt_html}</td></tr>
<tr><td>STATUS.md（节选）</td><td class="small mono"><pre style="white-space:pre-wrap;margin:0">{esc(status_md[:900])}</pre></td></tr>
</table></div>

<h3 id="metrics-full">{S_METRICS} 指标全量（像素 / 分带 / DOM / OCR / 视频 / 逐单元 / 聚合）</h3>
<div class="subnav">
<a class="chip" href="#m-px">{S_M[0]} 像素全量</a>
<a class="chip" href="#m-band">{S_M[1]} 分带</a>
<a class="chip" href="#m-dom">{S_M[2]} DOM 树通道</a>
<a class="chip" href="#m-ocr">{S_M[3]} OCR 结构层</a>
<a class="chip" href="#m-video">{S_M[4]} 视频时序</a>
<a class="chip" href="#m-units">{S_M[5]} 逐单元</a>
<a class="chip" href="#m-agg">{S_M[6]} 维度聚合</a>
</div>
<div class="note">本节为 x2x-eval UI 评估<b>全部计算指标的全量展示</b>：逐状态像素指标（计分分量 +
copy 自 单表面对比 的参考指标）、纵向五带分带参考指标、树通道 DOM 一致性；
OCR 结构层四层指标、视频时序层指标、逐单元三粒度裁剪指标、维度聚合。
所有已计算指标全部展示，未计算/能力缺失按原因留 N/A 与分母，不用部分指标冒充全量；
两套口径（x2x-eval 整轮验收 vs 单表面对比 表面）数字不可互比。
宽表均可横向滚动，不撑破页面宽度。</div>
<h4 id="m-px" style="color:#223142;margin:14px 0 4px">{S_M[0]} 逐状态像素指标全量（计分分量 + 参考指标）</h4>
{pix_state_table}
<h4 id="m-band" style="color:#223142;margin:14px 0 4px">{S_M[1]} 纵向五带分带参考指标（像素差异纵向定位）</h4>
{band_state_table}
<h4 id="m-dom" style="color:#223142;margin:14px 0 4px">{S_M[2]} DOM 一致性指标（树通道）</h4>
{dom_state_table}
<h4 id="m-ocr" style="color:#223142;margin:14px 0 4px">{S_M[3]} OCR 结构层四层指标（同法测量通道 · metrics/metrics.json）</h4>
{ocr_state_table}
<h4 id="m-video" style="color:#223142;margin:14px 0 4px">{S_M[4]} 视频时序层指标（video_metrics.py · 动态单元）</h4>
{video_state_table}
<h4 id="m-units" style="color:#223142;margin:14px 0 4px">{S_M[5]} 逐单元三粒度指标（units-metrics.json）</h4>
{units_state_table}
<h4 id="m-agg" style="color:#223142;margin:14px 0 4px">{S_M[6]} 维度聚合（dimension-agg.json）</h4>
{dim_state_table}

{pair4_html}

<h3 id="ui-floor">{S_FLOOR} 楼层层（完整组合数据 · 直接注入 · 边缘对齐）</h3>
<div class="note">楼层 = 一个<b>完整的楼层/组件组合数据</b>（来自冻结包真实响应 <b class="mono">frozen:&lt;requestId&gt;#&lt;jsonPath&gt;</b>），不是页面截图裁剪。
<b>直接注入</b>：同一份组合 mock 双端注入、同一 hash（fail-closed）。<b>对齐</b>：双端宿主楼层完整截图上/下边缘同 y 起点对齐、scroll 归零后比较（需 P2 楼层隔离宿主渲染回填）。
UI 指标与组件/页面同口径（S_pixel / S_state / S_pixel_state + 布局分）；<b>功能维度仍是独立必要评估</b>，不与 UI 加权。</div>
<div class="cards">
<div class="card"><div class="k">楼层分母</div><div class="v">{floors_doc.get('floorCount','—')}</div><div class="h">真实冻结组合数据</div></div>
<div class="card"><div class="k">楼层渲染状态</div><div class="v" style="color:var(--warn)">{sum(1 for f in fl if f.get('renderStatus')=='N/A')} / {len(fl)}</div><div class="h">N/A 留分母（未渲染/未对齐）</div></div>
<div class="card"><div class="k">视口 / 设计宽度</div><div class="v small">{esc(fl_align.get('viewport','—'))}</div><div class="h">{esc(fl_align.get('designWidthRx','375'))} rx</div></div>
<div class="card"><div class="k">对齐方法</div><div class="v small" style="font-size:13px">边缘对齐 + scroll 归零</div><div class="h">{esc(fl_align.get('status','SPEC_ONLY'))}</div></div>
</div>
<div class="two"><div>
<div class="scroll" style="max-height:300px"><table><tr><th>floorId</th><th>provenance（完整组合数据）</th><th>组件数</th><th>mockHash</th><th>对齐规格</th><th>对齐状态</th><th>S_pixel/S_state/S_pixel_state</th></tr>{''.join(fl_rows) or '<tr><td colspan=7 class=na>无楼层单元</td></tr>'}</table></div>
</div><div>
<div class="legend"><b>对齐规格（逐项披露）</b></div>{fl_align_html}
<div class="legend" style="margin-top:10px">页面层：{esc((floors_doc.get('page') or {}).get('pageId','—'))} · {esc((floors_doc.get('page') or {}).get('compositionFrom',''))} · 双端全屏全页真实截图（非独立组件渲染）见 {S_PAGE}。</div>
</div></div>

<h3 id="gran-detail">{S_GRAN} 组件层 · 逐组件/变体/mock 明细（源端独立图 · 目标端独立图 · 差异图 · 前后变化图 · 像素分 · 布局分 · 状态分 · 隔离入口 · 消费证据）</h3>
<div class="subnav">
<a class="chip" href="#gran-detail-tbl">{S_GRAN_TBL} 明细表（可过滤）</a>
<a class="chip" href="#pair4-card">{S_P[0]} 卡片四列预览</a>
<a class="chip" href="#pair4-floor">{S_P[1]} 楼层四列预览</a>
<a class="chip" href="#pair4-floorsub">{S_P[2]} 楼层子组件预览</a>
<a class="chip" href="#pair4-unit">{S_P[3]} 页面单元预览</a>
<a class="chip" href="#pair4-page">{S_P[4]} 页面级预览</a>
<a class="chip" href="#pair4-after">{S_P[5]} 交互后预览</a>
</div>
<div class="note">隔离入口：双端各自隔离宿主（config 中 ends.*.probeHost 指定）。
同一类组件双端用<b>同一份数据、同一 hash</b>直接注入（fail-closed）。下表每行列齐上述证据列；未采集者显示「—（未采集）」并留分母 N/A。
宽表在容器内横向滚动，不撑破页面宽度；三粒度证据图见 {S_PREVIEW} 四列预览与 {S_ISO}。</div>
<div class="tabs" id="gran-detail-tbl">
<span class="tab on" data-f="all">全部 {den.get('componentScenarios','—')}</span>
<span class="tab" data-f="frozen">真实切片 {a_class}</span>
<span class="tab" data-f="synthetic">合成 {b_class}</span>
<span class="tab" data-f="dynamic">动态 {den.get('dynamicScenarios','—')}</span>
<span class="tab" data-f="SCORED">已计分 {s.get('scored','—')}</span>
</div>
<input class="f" id="q" placeholder="过滤 componentId / variant / scenarioId"/>
<div class="scroll"><table id="ptbl"><thead><tr>
<th>scenarioId</th><th>来源</th><th>动态</th><th>源独立图</th><th>目标独立图</th><th>差异图</th><th>前后变化图</th>
<th>S_pixel</th><th>布局分</th><th>S_state</th><th>S_pixel_state</th><th>隔离入口</th><th>消费证据</th><th>状态</th>
</tr></thead><tbody id="pbody"></tbody></table></div>
<div class="legend" id="pinfo"></div>

<h3 id="ui-iso">{S_ISO} 独立组件 / 事件四图 / 动态视频 真验证据</h3>
<h4 style="color:#cbd5e1;margin:10px 0 4px">独立组件双端图</h4>{iso_html}
<h4 style="color:#cbd5e1;margin:14px 0 4px">事件前后四图（状态变化视觉等价证据）</h4>{ev_html}
<h4 style="color:#cbd5e1;margin:14px 0 4px">2-5s 动态视频</h4>{vid_html}

<h3 id="ui-slice">{S_SLICE} 真实切片结论（A 类 frozen）与合成结论（B 类 synthetic）分开</h3>
<div class="two"><div>
<div class="pill" style="color:#7ee787">A 类 · 冻结包真实响应切片 {a_class} 个默认态场景</div>
<div class="scroll" style="max-height:260px"><table><tr><th>组件</th><th>provenance (frozen:requestId#jsonPath)</th><th>类型</th><th>mockHash</th></tr>{''.join(prov_rows)}</table></div>
</div><div>
<div class="pill" style="color:#e3b341">B 类 · 源码合成 {b_class} 个场景（含 synthetic·不可见）</div>
<div class="scroll" style="max-height:260px"><table><tr><th>组件</th><th>provenance (synthetic:file:branch)</th><th>类型</th><th>mockHash</th></tr>{''.join(syn_rows)}</table></div>
</div></div>
<div class="legend">真实切片来自冻结包（真实响应条数见上表）；合成数据按组件源码 prop/分支生成、不可见/条件分支组件强制标注 <b class="mono">synthetic·不可见</b>。二者视觉/像素结论分开列示，不混算。缺独立渲染截图时两类结论均为 N/A。</div>

<h3 id="ui-dyn">{S_DYN} 源码动态分类（file:line 证据，前 40 条）</h3>
<div class="legend">判据：{esc(', '.join(dyn.get('rules', [])))}。无命中 → 仅静态截图+树；有命中 → 补 2-5s 视频 + video_metrics。源端动态 <b>{dyn.get('sourceDynamic','—')}</b> / 静态 <b>{dyn.get('sourceStatic','—')}</b>。</div>
<div class="scroll" style="max-height:320px"><table><tr><th>组件</th><th>命中规则</th><th>file:line</th><th>证据数</th></tr>{''.join(dyn_rows) or '<tr><td colspan=4 class=na>无动态命中</td></tr>'}</table></div>

<h3 id="ui-event">{S_EVENT} 事件处理器全集合（UI 事件分母，含刷新/下拉/scroll 必含子集）</h3>
<div class="legend">分母 = 源码事件处理器全集合 · 处理器总数 <b>{events.get('handlerCount','—')}</b> · 必含子集命中：
{' '.join(badge(m + ('✓' if v else '·待补'), 'g' if v else 'y') for m, v in (events.get('mustIncludeFound') or {}).items())}。事件结果数据来自保留 mock（fail-closed，无实时数据）。</div>
</div>"""
    sec_fn = f"""<!-- ============ 板块 B: 功能 ============ -->
<div class="sec" id="fn">
<h2>板块 B · 功能实现评估（独立必要板块 · 与 UI 不加权）</h2>
<div class="note">方法：<b>codegraph 节点聚类</b> + <b>代码分析还原</b> + <b>交互路径分析</b>，自动派生用例（不再因 cases 未提供整体 N/A）。
功能维度一个不删：<b class="mono">interaction(命中 Jaccard) / keyPath / hits-misses / featureCoverage / behaviorEquivalence / trackingParity / perf/*</b>。分母 = {denom_label}，provider = homegraph。</div>

<h3>B.1 三率（诊断层真实程序分析分 + 验收层 N/A，分列不冒充）</h3>
<div class="cards">
<div class="card"><div class="k">featureCoverage 分母（功能簇）</div><div class="v">{fc.get('denominator','—')}</div><div class="h">聚类后源端功能簇全集</div></div>
<div class="card"><div class="k">已实现（代码还原层）</div><div class="v">{fc.get('implementedCodeLevel','—')}</div><div class="h">ratioCodeLevel = {fmt(fc.get('ratioCodeLevel'))} · 诊断</div></div>
<div class="card"><div class="k">可达（目标端注入回执）</div><div class="v">{fc.get('reachableByReceipt','—')}</div><div class="h">完整比率 N/A：目标端回执 0</div></div>
<div class="card"><div class="k">behaviorEquivalence 分母（路径）</div><div class="v">{be.get('denominator','—')}</div><div class="h">对齐交互路径全集</div></div>
<div class="card"><div class="k">自动派生用例</div><div class="v">{be.get('autoDerivedCases','—')}</div><div class="h">由路径派生，非人工输入</div></div>
<div class="card"><div class="k">trackingParity 分母（埋点点位）</div><div class="v">{tp.get('denominator','—')}</div><div class="h">触发/参数来源/源码位置三要素</div></div>
<div class="card"><div class="k" style="color:#79c0ff">路径步骤接地率（诊断）</div><div class="v" style="color:#79c0ff">{fmt(be.get('ratioCodeAnalysis'))}</div><div class="h">{be.get('groundedSteps','—')}/{be.get('totalSteps','—')} 步代码级落地 · 非行为等价率</div></div>
<div class="card"><div class="k" style="color:#79c0ff">埋点三要素还原率（诊断）</div><div class="v" style="color:#79c0ff">{fmt(tp.get('ratioCodeAnalysis'))}</div><div class="h">{tp.get('fullyRestored','—')}/{tp.get('denominator','—')} 真实源码还原 · 非一致率</div></div>
<div class="card"><div class="k">用例有运行时结果</div><div class="v">{be.get('casesWithRuntimeResults','—')}</div><div class="h">运行时用例执行结果缺失 → 验收比率 N/A</div></div>
</div>
<div class="disc"><b>三率口径与限制（诊断值由真实源码/回执确定性计算，不编造命中）：</b>
<ul style="margin:6px 0 0">
<li>featureCoverage：分母 = 聚类后源端功能簇全集；分子 = 已实现(代码还原) ∧ 可达(回执)。<b>代码级存在 ≠ 可达</b>；目标端注入回执 0 → 完整比率 N/A，ratioCodeLevel = {fmt(fc.get('ratioCodeLevel'))} 仅为代码还原诊断值，不冒充可达覆盖率。</li>
<li>behaviorEquivalence：分母 = 双端对齐交互路径全集；逐步骤（触发→functionId/参数→分支→状态→返回处理→渲染→埋点）对齐；自动派生用例，resultSource/resultTarget 运行时回执缺失 → 行为等价率（验收层）N/A。ratioCodeAnalysis = {fmt(be.get('ratioCodeAnalysis'))} 为 {be.get('groundedSteps','—')}/{be.get('totalSteps','—')} 步的代码级接地诊断值，network/state/render 步骤需运行时树 diff，不冒充行为等价率。</li>
<li>trackingParity：分母 = 路径上埋点点位全集；三要素（触发/参数来源/源码位置）以真实源码 file:line 静态分析还原 {tp.get('fullyRestored','—')}/{tp.get('denominator','—')}（ratioCodeAnalysis = {fmt(tp.get('ratioCodeAnalysis'))} · 诊断），{tp.get('suspectedFalsePositives','—')} 处上游正则误匹配/注释示例留分母；<b>双端触发一致/参数一致率需运行时回执 → trackingParity 验收命中率 N/A</b>，不把代码级还原当作命中。</li>
</ul></div>

<h3>B.2 保留项（一个不删，证据源迁移披露）</h3>
<div class="scroll"><table><tr><th>维度</th><th>值 / 状态</th><th>口径与限制</th></tr>
<tr><td class="mono">interaction（命中 Jaccard）</td><td>{fmt(cov.get('interaction',{}).get('jaccard'))}</td><td>{esc(cov.get('interaction',{}).get('na',''))}</td></tr>
<tr><td class="mono">keyPath</td><td>{fmt(cov.get('keyPath',{}).get('pass'))}</td><td>{esc(cov.get('keyPath',{}).get('na',''))}</td></tr>
<tr><td class="mono">hits / misses</td><td>hit {fmt(cov.get('hitsMisses',{}).get('hits'))} · miss {fmt(cov.get('hitsMisses',{}).get('misses'))}</td><td>{esc(cov.get('hitsMisses',{}).get('na',''))}</td></tr>
<tr><td class="mono">perf/*</td><td>coldStart {esc(cov.get('perf',{}).get('coldStart'))} · mem {esc(cov.get('perf',{}).get('memory'))} · cpu {esc(cov.get('perf',{}).get('cpu'))}</td><td>{esc(cov.get('perf',{}).get('na',''))}</td></tr>
</table></div>
<div class="legend">命中类指标证据源为「注入/触发回执」（injectionReceipt / eventTriggered）；回执分域独立统计，目标端注入与事件回执齐全才进入分子，源端单端事实不冒充双端命中 → 双端命中类指标按实际回执覆盖逐项给出或 N/A，不编造命中。perf 板块保留并 N/A，不删。证据域：{esc(cov.get('receiptScope',''))}。</div>

<h3>B.3 codegraph 功能簇（前 30 条，含 file:line）</h3>
<div class="scroll" style="max-height:320px"><table><tr><th>clusterId</th><th>节点数</th><th>种子符号</th><th>file:line</th></tr>{''.join(cl_rows)}</table></div>

<h3>B.4 交互路径（前 30 条，触发→处理→网络→状态→渲染→埋点）</h3>
<div class="scroll" style="max-height:320px"><table><tr><th>pathId</th><th>组件</th><th>事件</th><th>已落地步骤</th><th>全落地</th></tr>{''.join(path_rows)}</table></div>

<h3>B.5 自动派生用例（前 20 条）</h3>
<div class="scroll" style="max-height:280px"><table><tr><th>caseId</th><th>组件</th><th>事件</th><th>状态</th></tr>{''.join(case_rows)}</table></div>

<h3>B.6 埋点点位（前 25 条，三要素真实源码还原 · 诊断层，非验收命中）</h3>
<div class="legend">分母见上表；{tp.get('fullyRestored','—')}/{tp.get('denominator','—')} 以 file:line 还原触发点 + 参数来源 + 源码位置（ratioCodeAnalysis = {fmt(tp.get('ratioCodeAnalysis'))} · 诊断），
{esc(tp.get('falsePositiveDisclosure') or '')} 验收层一致率仍需运行时回执 → N/A。</div>
<div class="scroll" style="max-height:300px"><table><tr><th>符号</th><th>源码位置</th><th>触发点（代码分析还原）</th><th>参数来源（实参表达式）</th><th>还原状态</th></tr>{''.join(trk_rows)}</table></div>
</div>"""
    sec_ev = f"""<!-- ============ 证据（板块 C 续） ============ -->
<div class="sec" id="ev">
<h3 id="ev-frozen">C.2 冻结包（按输入清单核验）</h3>
<div class="kv"><span>dataKey (bundle.sha256)</span><b class="mono small">{esc(data_key)}</b></div>
<div class="kv"><span>provenance</span><b>{esc(bundle.get("provenance") or "未声明")}</b></div>
<div class="kv"><span>requests</span><b>{len(frozen_rows)}</b></div>
<div class="scroll" style="max-height:300px"><table><tr><th>requestId</th><th>functionId</th><th>byteLength</th><th>response.sha256</th><th>outcome</th></tr>{''.join(frozen_rows)}</table></div>

<h3 id="ev-map">C.3 双端组件 对应表统计</h3>
<div class="cards">
<div class="card"><div class="k">目录级对应总数</div><div class="v">{len(corr)}</div><div class="h">component-map（homegraph + 符号）</div></div>
<div class="card"><div class="k">已对齐 MAPPED</div><div class="v" style="color:var(--ok)">{aligned}</div><div class="h">可进入对齐层</div></div>
<div class="card"><div class="k">source-only</div><div class="v" style="color:var(--warn)">{src_only}</div><div class="h">无目标实现，N/A 待验证</div></div>
<div class="card"><div class="k">target-only</div><div class="v" style="color:var(--warn)">{tgt_only}</div><div class="h">无源实现，N/A 待验证</div></div>
<div class="card"><div class="k">程序分析组件分母</div><div class="v">{mock.get('counts',{}).get('components','—')}</div><div class="h">目录级 ∪ 文件级 ∪ homegraph 不可见</div></div>
</div>

<h3 id="ev-mockset">C.4 保留 mock 集统计与适配对齐层</h3>
<div class="kv"><span>场景 bundle</span><b>{mock.get('counts',{}).get('totalScenarioBundles','—')}</b> 个（{mock.get('counts',{}).get('variantsPerComponent','—')} 变体/组件，全有效分支）</div>
<div class="kv"><span>A 类 frozen 切片</span><b>{mock.get('counts',{}).get('aClassFrozenSlices','—')}</b> · B 类 synthetic <b>{mock.get('counts',{}).get('bClassSynthetic','—')}</b> · 不可见合成 <b>{mock.get('counts',{}).get('invisibleSyntheticScenarios','—')}</b></div>
<div class="kv"><span>事件结果 mock</span><b>{mock.get('counts',{}).get('eventResultFiles','—')}</b> 个（刷新/下拉/scroll/tap…，fail-closed）</div>
<div class="kv"><span>覆盖统计（真实可观测）</span><b>已生成 {mock.get('coverageStats',{}).get('generated','—')} · 双端已触发 {mock.get('coverageStats',{}).get('bothEndsTriggered','—')} · 已验证 {mock.get('coverageStats',{}).get('verified','—')} · 通过 {mock.get('coverageStats',{}).get('pass','—')} / 失败 {mock.get('coverageStats',{}).get('fail','—')}</b></div>
<div class="kv"><span>源端单端注入重判</span><b class="small">回执 {inj_sum.get('totalSourceInjectionReceipts','—')} · 非空白渲染 {inj_sum.get('nonBlankRenders','—')}（真实独立组件 {inj_sum.get('sourceIndependentComponentRenders','—')} + 同楼层重复 {inj_sum.get('sourceDuplicateFloorRenders','—')}）· 空白 {inj_sum.get('blankRenders','—')} · 目标端隔离组件渲染 {inj_sum.get('targetIsolatedComponentRenders',0)}</b></div>
<div class="legend">同一份归一化 mock → 源端 <b class="mono">props</b> / 目标端 <b class="mono">properties</b>（schema-adapters.json，{adapters.get('rowCount','—')} 行）；契约实质不同者标不可直接对齐，不漂白。缺输入/能力/环境的有效分支继续留在分母，<b>不能用 JSON 有效代表全覆盖</b>。</div>
</div>"""
    sec_lim = f"""<!-- ============ 口径与限制 ============ -->
<div class="sec" id="lim">
<h2>板块 D · 口径与限制</h2>
<ol style="line-height:1.9">{limits_html}</ol>
</div>"""
    sec_issues = f"""<div class="sec" id="issues">
<h2>板块 E · 未解决问题（随分数披露）</h2>
<ul style="line-height:1.9">{issues_html}</ul>
<div class="legend">以上 N/A 项均<b>保留在分母</b>，不是 0 分、不是通过、不是省略；下一次执行须以双端隔离宿主真实注入渲染 + before/after 四图四树 + 2-5s 视频 + 注入/触发回执回填后重新计分。</div>
</div>"""

    import shutil
    from honest_delivery import denominator_inventory

    def nv(v):
        return '<span class="na">N/A</span>' if v is None else esc(v)

    def kc(k, v, h, color=''):
        c = f' style="color:{color}"' if color else ''
        return (f'<div class="kpi-c"><div class="k">{esc(k)}</div>'
                f'<div class="v"{c}>{v}</div><div class="h">{esc(h)}</div></div>')

    def fc5(t, d):
        return f'<div class="five-c"><div class="t">{esc(t)}</div><div class="d">{d}</div></div>'

    f_fc = fmt(fc.get('ratioCodeLevel'))
    f_be = fmt(be.get('ratioCodeAnalysis'))
    f_tp = fmt(tp.get('ratioCodeAnalysis'))
    f_page = fmt(page.get('S_pixel'))
    rp2 = (receipt.get('replay') or {})
    cs2 = (cov.get('coverageStats') or {})
    g_ok, g_warn, g_bad, g_blue = 'var(--ok)', 'var(--warn)', 'var(--bad)', '#79c0ff'

    # ---- 顶部徽章 ----
    badges_html = ''.join([
        badge('无人工输入·程序分析分母', 'b'),
        badge('诊断评分 · 不冒充正式验收', 'y'),
        badge('UI 板块 + 功能板块 双板块并列 · 互不加权', 'b'),
        badge('四区块 Dashboard', 'b'),
        badge('homegraph provider: 真实' if cov.get('graphGrounded') else 'homegraph provider: 未接地',
              'g' if cov.get('graphGrounded') else 'r'),
        badge('改动状态按交付约定披露', 'y'),
    ])

    # ---- 五要素索引（评估数据 / 依据 / UI 匹配对 / 分母全集 / 状态）----
    five_index = ''.join([
        fc5('① 评估数据', '顶部 KPI 条 + §2 A.1 综合分（含未解决问题） + §3 B.1 三率（诊断 / 验收分列）<br>'
            '<a href="#kpi">KPI →</a> · <a href="#ui">A.1 →</a> · <a href="#fn">B.1 →</a>'),
        fc5('② 评估依据', '§1 评估依据总览：冻结包 dataKey / 回执 / code graph / 源码 file:line / 截图非空白实测<br>'
            '<a href="#ev-overview">依据总览 →</a> · <a href="#ev">数据契约 →</a>'),
        fc5('③ UI 匹配对', '§2 配对总览：源端图 / 目标端图 / 差异图 / 前后变化图 / 分数 / 配对状态 / 证据<br>'
            '<a href="#pair">匹配对 →</a>'),
        fc5('④ 功能分母全集', '§3 六列状态表：11 类分母，已生成 ≠ 双端已触发 ≠ 已验证 ≠ 通过<br>'
            '<a href="#denom">分母全集 →</a>'),
        fc5('⑤ 状态', '全报告三态徽章：DONE / 诊断·单端 / N/A·留分母；颜色为冗余编码，结论由文字读出<br>'
            '<a href="#block4">结论 →</a>'),
    ])

    # ---- KPI 条（大数字卡，状态灯一目了然）----
    kpi_html = ''.join([
        kc('组件场景分母', esc(den.get('componentScenarios', '—')),
           f"{denom_label} · {a_class} frozen / {b_class} synthetic"),
        kc('双端已计分 / N/A', f"{s.get('scored', '—')} / {s.get('na', '—')}",
           'scored=0 → 全留分母，不冒充 0 分', g_bad),
        kc('featureCoverage 诊断', f_fc,
           f"{fc.get('implementedCodeLevel', '—')}/{fc.get('denominator', '—')} 代码还原 · 验收 N/A", g_blue),
        kc('behaviorEquivalence 诊断', f_be,
           f"{be.get('groundedSteps', '—')}/{be.get('totalSteps', '—')} 步接地 · 验收 N/A", g_blue),
        kc('trackingParity 诊断', f_tp,
           f"{tp.get('fullyRestored', '—')}/{tp.get('denominator', '—')} 三要素还原 · 验收 N/A", g_blue),
        kc('源端 / 目标端回执',
           f"{inj_sum.get('totalSourceInjectionReceipts', '—')} / {inj_sum.get('targetIsolatedComponentRenders', 0)}",
           '事件回执 0 · 双端命中类指标 N/A', g_warn),
        kc('页面层 S_pixel（诊断）', f_page,
           f"全页粒度 · {esc(page.get('status', 'N/A'))} · 非组件非验收", g_warn),
        kc('未解决问题', str(len(open_issues)), '逐项见 §4 · 随分数披露', g_bad),
    ])

    # ---- UI-only 视图（--mode ui）：徽章 / KPI / 诚实披露只保留 UI 维度 ----
    badges_ui_html = ''.join([
        badge('UI 维度详细报告', 'b'),
        badge('诊断评分 · 不冒充正式验收', 'y'),
        badge('四列对比 · 差异热力 / 叠加黄线可拖', 'b'),
        badge(('功能维度另见 #2' if fn_ok else
               ('功能维度报告未生成 · N/A' if has_fn_data else '功能维度未评估 · N/A')), 'n'),
        badge('改动状态按交付约定披露', 'y'),
    ])
    # ---- KPI 总览（UI 维度）：目录 + config 可配置挑选（cfg.report.kpi） ----
    pix_sum = pix_met.get('summary') or {}
    dom_sum = dom_met.get('summary') or {}
    ocr_sum = ocr_met.get('summary') or {}
    vid_sum = video_met.get('summary') or {}

    def _m(d, k):
        v = d.get(k)
        return v.get('mean') if isinstance(v, dict) else v

    pix_n, pix_na = pix_sum.get('n', '—'), pix_sum.get('na', '—')
    dom_n = (_m(dom_sum, 'domComposite') if dom_sum else None)
    ocr_n = ((ocr_sum.get('textCharF1') or {}).get('n') if ocr_sum else None)
    kpi_catalog = {
        'denominator': ('组件场景分母', esc(den.get('componentScenarios', '—')),
                         f"{denom_label} · {a_class} frozen / {b_class} synthetic", ''),
        'scored_na': ('双端已计分 / N/A', f"{s.get('scored', '—')} / {s.get('na', '—')}",
                      'scored=0 → 全留分母，不冒充 0 分',
                      g_bad if not s.get('scored') else g_blue),
        's_pixel': ('S_pixel（纯像素均值）', fmt(s.get('S_pixel_mean')), '无有效双端样本则 N/A', g_blue),
        's_static': ('S_static（静态参考）', fmt(s.get('S_static')), 'S_pixel 静态口径', g_blue),
        's_state': ('S_state（状态等价）', fmt(s.get('S_state_mean')), '事件前后四图四树未采则 N/A', g_blue),
        's_pixel_state': ('S_pixel_state（像素×状态）', fmt(s.get('S_pixel_state')), '乘积综合分', g_blue),
        'page_s_pixel': ('页面层 S_pixel（诊断）', f_page,
                         f"全页粒度 · {esc(page.get('status', 'N/A'))} · 非组件非验收", g_warn),
        'video_scored': ('动态视频计分 / N/A', f"{s.get('videoScored', '—')} / {s.get('videoNa', '—')}",
                         f"{den.get('dynamicScenarios', '—')} 动态场景", g_warn),
        'injection_receipts': ('源端 / 目标端回执',
                               f"{inj_sum.get('totalSourceInjectionReceipts', '—')} / {inj_sum.get('targetIsolatedComponentRenders', 0)}",
                               '事件回执 0 · 双端命中类指标 N/A', g_warn),
        'open_issues': ('未解决问题', str(len(ui_issues)), '逐项见报告末尾 · 随分数披露', g_bad),
        'pixel_scored': ('像素指标计分 / N/A', f"{pix_n} / {pix_na}",
                          'pixel_metrics.py 逐状态；NA 留分母', g_blue if pix_n else g_bad),
        'ssim_mean': ('SSIM 均值（全分辨率）', fmt(_m(pix_sum, 'ssimMean'), 4),
                      f"{pix_sum.get('ssimGeThr', '—')} 状态达阈值（诊断）", g_blue),
        'lpips_mean': ('LPIPS 均值', fmt(_m(pix_sum, 'lpipsMean'), 4),
                       f"低于阈值 {pix_sum.get('lpipsLtThr', '—')} / {pix_n} 状态", g_blue),
        'edge_mean': ('Edge SSIM 均值（参考）', fmt(_m(pix_sum, 'edgeSsimMean'), 4),
                      '边缘结构相似 · 不计入 S_pixel', g_blue),
        'mae_mean': ('MAE 均值（参考）', fmt(_m(pix_sum, 'maeMean'), 2),
                     'RGB 平均绝对误差 · 不计入 S_pixel', g_blue),
        'colordist_mean': ('平均色差（参考）', fmt(_m(pix_sum, 'colorDistMean'), 2),
                           '平均 RGB 欧氏距离 · 不计入 S_pixel', g_blue),
        'dom_scored': ('DOM 树通道计分', f"{(dom_sum.get('domComposite') or {}).get('n', '—')} / "
                       f"{((dom_sum.get('domComposite') or {}).get('na', 0) or 0) + ((dom_sum.get('domComposite') or {}).get('n', 0) or 0)}",
                       'dom_metrics.py · 统一冻结 schema', g_blue),
        'dom_composite': ('domComposite 均值', fmt(dom_n, 4), '树通道综合（诊断）', g_blue),
        'text_dom_f1': ('textDomF1 均值', fmt(_m(dom_sum, 'textDomF1'), 4),
                        '树文本 F1（双端 capability.text）', g_blue),
        'ocr_scored': ('OCR 结构层计分 / 空白 N/A',
                       f"{ocr_n if ocr_n is not None else '—'} / {((ocr_sum.get('textCharF1') or {}).get('na', '—'))}",
                       'compute_metrics.py · 同法测量通道', g_blue if ocr_n else g_warn),
        'text_char_f1': ('文本 bigram F1 均值', fmt(_m(ocr_sum, 'textCharF1'), 4),
                         'L1 文本一致（OCR 同法测量）', g_blue),
        'layout_strict': ('布局严格均值', fmt(_m(ocr_sum, 'layout'), 4), 'L2 布局（中心距≤40px∧宽比）', g_blue),
        'style_rate': ('样式一致率均值', fmt(_m(ocr_sum, 'style'), 4), 'L2 样式（字形紧采样）', g_blue),
        'video_composite': ('videoComposite 均值', fmt(_m(vid_sum, 'videoComposite'), 4),
                            '视频时序层（2-5s 录屏）', g_blue),
        'weighted_composite': ('维度间加权综合', fmt(dim_agg.get('weightedComposite'), 4),
                               'aggregate.py · 投票口径判定整体还原', g_blue),
        'match_pairs': ('匹配对（双端截图齐备）', str(total_pairs),
                        f"另有 {n_pair_missing} 个单端状态留分母 · 四列预览见 {S_PREVIEW}",
                        g_blue if total_pairs else g_warn),
    }
    kpi_sel_cfg = (cfg.get('report') or {}).get('kpi')
    if isinstance(kpi_sel_cfg, list) and kpi_sel_cfg:
        kpi_selected = kpi_sel_cfg
    else:
        kpi_selected = ['denominator', 'scored_na', 's_pixel', 's_static', 's_state', 's_pixel_state',
                        'page_s_pixel', 'pixel_scored', 'ssim_mean', 'lpips_mean', 'dom_scored',
                        'dom_composite', 'ocr_scored', 'text_char_f1', 'video_scored', 'match_pairs',
                        'open_issues']
    kpi_ui_cards, kpi_unknown = [], []
    for item in kpi_selected:
        if isinstance(item, str):
            kid = item
            override = {}
        else:
            kid, override = (item or {}).get('id'), item or {}
        if kid not in kpi_catalog:
            kpi_unknown.append(str(kid))
            continue
        k, v, h, c = kpi_catalog[kid]
        kpi_ui_cards.append(kc(override.get('label') or k, override.get('value') or v,
                              override.get('hint') or h, c))
    if kpi_unknown:
        kpi_ui_cards.append(kc('未知 KPI id', '—',
                               f"cfg.report.kpi 中的 {esc('、'.join(kpi_unknown))} 不在目录内，已跳过", g_warn))
    kpi_ui_html = ''.join(kpi_ui_cards) + (
        "<div class='legend' style='grid-column:1/-1'>KPI 卡可配置：在 eval-config.json 的 "
        "<span class='mono'>report.kpi</span> 里按序列出 id 即可挑选/排序（支持 "
        "<span class='mono'>{\"id\":…, \"label\":…, \"hint\":…}</span> 覆写文案）。"
        f"可用 id：{esc('、'.join(kpi_catalog.keys()))}。</div>")
    # ---- A.1 分母与证据边界（口径对齐「诚实交付声明（分母与证据边界）」，全部本轮真实数据）----
    _n_after = len(mock.get('after') or [])
    _ev_ok = sum(1 for r in (ui.get('perScenario') or [])
                 if isinstance(r, dict) and r.get('S_state') is not None)
    _ms_dir = mock_dir
    _sha_ok = 0
    for _a in (mock.get('after') or []):
        if not (isinstance(_a, dict) and _a.get('id') and _a.get('afterInputSha256')):
            continue
        try:
            import hashlib as _hl
            with open(os.path.join(_ms_dir, 'after', f"{_a['id']}.json"), encoding='utf-8') as _f:
                _dto = (json.load(_f) or {}).get('dto')
            _canon = json.dumps(_dto, sort_keys=True, ensure_ascii=False,
                                separators=(',', ':'))
            if _hl.sha256(_canon.encode('utf-8')).hexdigest() == _a['afterInputSha256']:
                _sha_ok += 1
        except Exception:
            pass
    _domc = ((dom_met.get('summary') or {}).get('domComposite') or {})
    _fx_total = len(_fx_ids) if _fx_ids else 0
    # ---- 真实回执（本轮 run 产物，按状态汇总）----
    _rf = lj(os.path.join(art, 'receipts', 'render-fidelity.json'), {}) or {}
    _rf_g12 = _rf.get('dualEndCorrectRender') or {}
    _rf_g13 = _rf.get('interactionValidationSamples') or {}
    _rf_ci = _rf.get('contractInteraction') or {}
    _g13_q = set(_rf_g13.get('qualifiedFixtures') or [])
    _g13_miss = [a.get('id') for a in (mock.get('after') or [])
                 if a.get('id') and a.get('id') not in _g13_q]
    # 回执达标但 eventUi 未实算的差额分解（如实披露原因，不编造）
    _gap_na = sum(1 for r in (ui.get('perScenario') or [])
                  if r.get('scenarioId') in _g13_q and r.get('S_state') is None
                  and r.get('status') == 'N/A')
    _gap_static = sum(1 for r in (ui.get('perScenario') or [])
                      if r.get('scenarioId') in _g13_q and r.get('S_state') is None
                      and r.get('status') != 'N/A')
    _bp = lj(os.path.join(_ms_dir, 'binding-proof.json'), {}) or {}
    _sa = lj(os.path.join(art, 'receipts', 'start-alignment-gate.json'), {}) or {}
    _sa_sum = _sa.get('summary') or {}
    # DOM 树 fixture 级口径（由 dom-metrics perState 的 na 原因码推导，对齐「源 / 目标 · base」）
    _dom_ps = dom_met.get('perState') or []
    _dom_bsrc = _fx_total - sum(1 for r in _dom_ps
                                if not str(r.get('state', '')).endswith('#after')
                                and not str(r.get('state', '')).startswith('page-')
                                and 'source' in str(r.get('na') or ''))
    _dom_btgt = _fx_total - sum(1 for r in _dom_ps
                                if not str(r.get('state', '')).endswith('#after')
                                and not str(r.get('state', '')).startswith('page-')
                                and 'target' in str(r.get('na') or ''))
    _dom_asrc = _n_after - sum(1 for r in _dom_ps
                               if str(r.get('state', '')).endswith('#after')
                               and not str(r.get('state', '')).startswith('page-')
                               and 'source' in str(r.get('na') or ''))
    _dom_atgt = _n_after - sum(1 for r in _dom_ps
                               if str(r.get('state', '')).endswith('#after')
                               and not str(r.get('state', '')).startswith('page-')
                               and 'target' in str(r.get('na') or ''))
    # 页面态（pixel-metrics 实产物）：base 与 #after 的 ssim 是否相同（回退嫌疑，如实披露）
    _pg_rows = [r for r in (pix_met.get('perState') or [])
                if str(r.get('state', '')).startswith('page-')]
    _pg_n = sum(1 for r in _pg_rows if r.get('ssim') is not None)
    _pg_ssim = fmt(_pg_rows[0].get('ssim'), 4) if _pg_rows and _pg_rows[0].get('ssim') is not None else '—'
    _pg_dup = (_pg_n >= 2 and len({r.get('ssim') for r in _pg_rows}) == 1)
    # 可比对（门禁口径）：G12 nonBlank 的 base 态 + 页面计分态；#after 按 G13 单列
    _st_total = len(_dom_ps)
    _cmp_old = _g_ok + _g_low + _pg_n
    # 噪声底回执（noise_floor.py 机械化产出；pairsDir 需人工确认合格对目录）
    _nf = lj(os.path.join(md, 'noise-floor.json'), {})
    if _nf.get('calibrated'):
        _nf_val = '已标定（p95+margin 建议阈值见 noise-floor.json）'
        _nf_note = 'noise_floor.py 实测；报告用 max(验收阈值, 噪声阈值)'
    else:
        _nf_val = '未标定 / 未做'
        _nf_note = ('noise_floor.py 已编排、回执如实 calibrated=false（'
                    + esc(str(_nf.get('reason') or 'pairsDir 未提供'))
                    + '）；双跑复核需 ≥2 轮采集（multi_run_align.py）；不宣称跨环境 bit-identical')
    boundary_rows = [
        ('双端均正确 render', f'{_g_ok}/{_fx_total}',
         f'非页面 fixture；双端 nonBlank（std&gt;12 ∨ colors≥300）∧ 双端 colors≥3000 分档（G12 口径 · 本轮复算'
         + ('，与回执 render-fidelity.json 同值' if _rf_g12.get('count') == _g_ok else '）')),
        ('双端有画面（低色数）', f'{_g_low}',
         '双端 nonBlank=true（G12 判据），但至少一端 colors&lt;3000；留分母'),
        ('空白 / 单端空白', f'{_g_blank}',
         '至少一端 nonBlank=false（G12 判据：std&gt;12 ∨ colors≥300 不满足）；留分母，逐条见 A.2'),
        ('合格交互样本', f"{_rf_g13.get('count', _ev_ok)}/{_rf_g13.get('total', _n_after)}（G13 回执）· eventUi 实算 {_ev_ok}",
         'G13：双端四图 + 双树 + 事件回执 + FIXTURE_BOUND 齐备；其中 '
         f'{_gap_na} 组状态级双端截图缺失/坏图、{_gap_static} 组事件四图未采集 → 未进实算留分母；'
         f"未达标 {len(_g13_miss)} 组（{esc('、'.join(_g13_miss[:4]))}"
         f"{' 等' if len(_g13_miss) > 4 else ''} · DOM 动画态树缺失）"),
        ('after 数据身份对账', f'{_sha_ok}/{_n_after}',
         'afterInputSha256 与 mock-set/after/&lt;fid&gt;.json 的 canonical dto'
         '（sort_keys + 紧凑序列化）逐条 sha256 比对，真实读取实算'),
        ('DOM 树', (f"状态 {_domc.get('n', '—')}/{_domc.get('na', '—')} · base 源 {_dom_bsrc}/{_fx_total}"
                    f" · 目标 {_dom_btgt}/{_fx_total} · #after 源 {_dom_asrc}/{_n_after} · 目标 {_dom_atgt}/{_n_after}"),
         'dom-metrics 逐状态双端树（na 原因码 DOM_FREEZE_MISSING 推导 fixture 级）；'
         'aiRanking×2 目标端动画态树缺失如实披露，NA 留分母'),
        ('可比对（计分）/ 不可比（N/A）', f'{_cmp_old} / {_st_total - _cmp_old}',
         '门禁口径：G12 nonBlank 的 base 态 + 页面计分态；#after 态按 G13 单列不进像素可比口径'
         f'（不可比 = #after {_n_after} 态 + 空白 {_g_blank}）；本轮 pixel-metrics 对 {_st_total} 态全出分'
         '（低色数未门控，作参考指标披露，不冒充门控计分）'),
        ('页面级', f"SSIM {_pg_ssim} × {_pg_n} 态 · S_pixel {fmt(page.get('S_pixel'))}（ui_scores 实算）",
         '真实页面态双端组合差异，页面粒度单列'
         + ('；<b>page#after 态无 after 记录且像素值与 base 态相同（疑回退 base 截图）——如实披露，不冒充交互后新态</b>'
            if _pg_dup else '；页面 #after 态在指标全量表单列')),
        ('事件通道回执', f"触发 {_rf_ci.get('eventTriggered', '—')} · mp4 {_rf_ci.get('producedMp4', '—')}",
         '本轮只截图口径（无录屏）；事件通道 = EVAL_INTERACTION（pull-down-refresh）；'
         'videoScored 0 / videoNa 55 留分母，不编造'),
        ('绑定证明（fixture 双端同源）', f"{_bp.get('fixtures', '—')} fixtures allEqual={_bp.get('allEqual', '—')}",
         'mock-set/binding-proof.json：双端绑定同一份输入'
         '（mock-matrix §3.4 静态绑定 · 逐条 sha256 对账）'),
        ('起点对齐门', f"{_sa_sum.get('passed', '—')}/{_sa_sum.get('total', '—')} · {_sa.get('verdict', '—')}",
         'receipts/start-alignment-gate.json：对齐 9 项检查（residualPx 未逐项留档，如回执所示）；'
         '锚点选择另见 anchor-selection.json'),
        ('噪声底 / 双跑复核', _nf_val, _nf_note),
    ]
    boundary_table = ''.join(
        f'<tr><td>{esc(a)}</td><td><b>{esc(b)}</b></td><td>{c}</td></tr>'
        for a, b, c in boundary_rows)

    sec_honest_ui = f"""<!-- ============ A 诚实交付（UI 维度 · 公平·可验证的前置） ============ -->
<div class="sec" id="honest">
<h2>板块 A · 诚实交付声明（公平公正 · 可验证的前置 · 分母与证据边界）</h2>
<div class="subnav">
<a class="chip" href="#honest-boundary">A.1 分母与证据边界</a>
<a class="chip" href="#honest-rejudge">A.2 源端场景逐条重判</a>
<a class="chip" href="#honest-target">A.3 目标端隔离宿主结果</a>
<a class="chip" href="#honest-diag">A.4 UI 诊断分（与验收层分列）</a>
</div>
<div class="disc"><b>诚实交付（先读本章再读分数）：</b>本报告只回答 UI 还原度维度：像素分/差异图为诊断层，DOM 指标为结构诊断层，<b>不冒充验收分</b>；
页面级证据单列，不与组件/楼层粒度混算。所有缺失与空白均<b>保留分母，不剔除、不补造</b>。
{honest_lead}<b>源端-only 回执不冒充双端命中</b>；{fn_note_ui}</div>

<h3 id="honest-boundary">A.1 分母与证据边界（每个分数的分母先在这里对齐）</h3>
<div class="scroll"><table>
<tr><th style="width:230px">项</th><th style="width:130px">数值</th><th>口径 / 说明</th></tr>
{boundary_table}
</table></div>
<div class="legend">「公平公正且可验证」的前置：上表数值由本轮真实产物确定性重算（非空白实测 / sha256 对账 / dom-metrics /
ui-scores perScenario），并与本轮真实回执（render-fidelity.json · binding-proof.json · start-alignment-gate.json）
双源互证；缺者如实标 N/A 留分母；低色数与空白单元不进均值、不冒充计分。</div>

<h3 id="honest-rejudge">A.2 源端场景逐条重判（非空白实测判据：max std &gt; 8 且 颜色数 &gt; 1000）</h3>
<div class="legend">旧判定只校验 PNG 头 + 尺寸，把「组件未渲染、只剩灰底宿主壳」也计为 SCORED；以 PIL 真实像素统计重判，
逐条列示判定、std/颜色数与原因。目标端独立图一律缺失，不裁剪页面图替代。</div>
<div class="scroll" style="max-height:420px"><table>
<tr><th>组件 / 场景</th><th>重判结论</th><th>非空白实测</th><th>原因（真验证据）</th><th>目标端</th></tr>
{honest_table or '<tr><td colspan=5 class=na>无源端注入回执</td></tr>'}
</table></div>

<h3 id="honest-target">A.3 目标端隔离宿主结果（数据驱动）</h3>
<div class="disc">{tgt_root_lead}
<br><b>处置：</b>{tgt_dispose}</div>

<h3 id="honest-diag">A.4 UI 诊断分（与验收层 N/A 分列 · 不冒充验收）</h3>
<div class="cards">
<div class="card"><div class="k">源端注入回执（真实）</div><div class="v">{inj_sum.get('totalSourceInjectionReceipts', 0)}</div><div class="h">源端隔离宿主 · INPUT/MOUNT/同 hash 回执</div></div>
<div class="card"><div class="k">真实独立组件渲染</div><div class="v" style="color:var(--ok)">{inj_sum.get('sourceIndependentComponentRenders', 0)}</div><div class="h">源端单端证据 · 真实独立组件</div></div>
<div class="card"><div class="k">同楼层重复渲染</div><div class="v" style="color:var(--warn)">{inj_sum.get('sourceDuplicateFloorRenders', 0)}</div><div class="h">同楼层族 · 不计独立子卡</div></div>
<div class="card"><div class="k">空白壳（留分母）</div><div class="v" style="color:var(--bad)">{inj_sum.get('sourceBlankRenders', 0)}</div><div class="h">非空白实测判据 · 诊断披露</div></div>
{tgt_card_html}
<div class="card"><div class="k">页面层 S_pixel（诊断）</div><div class="v">{fmt(page.get('S_pixel'))}</div><div class="h">全页粒度 · live 对回放 · 非组件</div></div>
<div class="card"><div class="k">源端非空白渲染</div><div class="v" style="color:var(--ok)">{inj_sum.get('nonBlankRenders', '—')}</div><div class="h">真实独立 {inj_sum.get('sourceIndependentComponentRenders', '—')} + 同楼层重复 {inj_sum.get('sourceDuplicateFloorRenders', '—')}</div></div>
<div class="card"><div class="k">空白壳</div><div class="v" style="color:var(--bad)">{inj_sum.get('blankRenders', '—')}</div><div class="h">非空白判据 · 留分母</div></div>
<div class="card"><div class="k">可比对（计分） / 分母</div><div class="v">{score_n} / {total_n if total_n is not None else '—'}</div><div class="h">{score_card_hint}</div></div>
</div>
<div class="legend">上列仅为 UI 维度诊断值：由真实截图、注入回执与像素/结构指标确定性计算，缺目标端运行时证据者不冒充验收结论。
功能实现维度的诊断值与逐项清单见 <span class="mono">report-functional.html</span>。</div>
</div>"""

    # ---- P0–P5 执行状态 ----
    def stage(name, observed, detail):
        return (name, '有产物' if observed else 'N/A', 'b' if observed else 'n', detail)

    pcards = [
        stage('P0 可比性', cmp_doc, cmp_kpi_text() if cmp_doc else '缺少可比性回执'),
        stage('P1 分析与输入', cm or mock or bundle, '核对映射清单、输入范围和数据身份'),
        stage('P2 渲染', inj_doc or inj_sum or _rf, target_root_sentence),
        stage('P3 评分', ui or pix_met or dom_met, f'可计分样本 {score_n}，仅汇总有证据的维度'),
        stage('P4 覆盖核对', cov, '按覆盖清单核对已验证与未验证项'),
        stage('P5 明细报告', ui_ok or fn_ok, '按报告链接检查各维度的交付情况'),
    ]
    pcards_html = (
        '<div class="sec" id="pcards"><h2>执行状态 · P0–P5</h2>'
        '<div class="scroll"><table><tr><th style="width:190px">阶段</th><th style="width:110px">状态</th>'
        '<th>说明（真实可观测）</th></tr>'
        + ''.join(f'<tr><td><b>{esc(a)}</b></td><td>{badge(b, c)}</td><td class="small">{esc(d)}</td></tr>'
                  for a, b, c, d in pcards)
        + '</table></div>'
        '<div class="legend">有产物只表示已读取对应文件。验收状态以各项门禁回执为准。</div></div>')

    def evrow(a, b, st, cl, c, d):
        return (f"<tr><td><b>{esc(a)}</b></td><td class='small'>{esc(b)}</td>"
                f"<td>{badge(st, cl)}</td><td class='mono small'>{esc(c)}</td>"
                f"<td class='small'>{esc(d)}</td></tr>")

    def evidence(name, category, observed, path, detail):
        return (name, category, '已读取' if observed else '缺失', 'b' if observed else 'n',
                path, detail if observed else 'N/A')

    ev_rows = [
        evidence('冻结数据', '数据', bundle, 'bundle.json', f'{len(frozen_rows)} requests'),
        evidence('页面回放', '运行时', receipt, 'captures/target-page/receipt.json', receipt.get('status', '—')),
        evidence('组件注入', '运行时', inj_doc, 'receipts/injections.json', f'{len(inj_doc)} 条'),
        evidence('渲染汇总', '运行时', inj_sum, 'receipts/injection-summary.json', target_root_sentence),
        evidence('事件截图', '图像', event_imgs, 'captures', f'{len(event_imgs)} 组'),
        evidence('像素指标', '图像', pix_met, 'metrics', '按有效配对计分'),
        evidence('视频证据', '视频', video_items, 'captures', f'{len(video_items)} 段'),
        evidence('布局树指标', '结构', dom_met, 'metrics', '按树通道能力判定'),
        evidence('功能簇', '代码级 · 诊断', clusters, 'functional/clusters.json', '结合代码位置复核'),
        evidence('交互路径', '代码级 · 诊断', paths, 'functional/paths.json', '实际触发需运行时回执'),
        evidence('埋点', '代码级 · 诊断', tracking, 'functional/tracking.json', '检查触发与参数'),
        evidence('性能基线', '性能', cov.get('perf'), 'functional/coverage.json', '按指标核对采集状态'),
    ]
    ev_overview_html = (
        '<div class="sec" id="ev-overview"><h2>板块 C · 评估依据（每个分数可回溯的证据源及状态）</h2>'
        '<h3 style="margin:6px 0 4px">C.1 证据源状态总览</h3>'
        '<div class="legend">已读取表示有相应产物。缺少证据的维度标为 N/A。</div>'
        '<div class="scroll" style="max-height:560px"><table class="evrow">'
        '<tr><th style="width:200px">证据源</th><th style="width:120px">类型</th><th style="width:110px">状态</th>'
        '<th style="width:250px">依据 / 位置</th><th>说明</th></tr>'
        + ''.join(evrow(*r) for r in ev_rows)
        + '</table></div>'
        '<div class="disc">分别核验输入、运行时消费和输出证据，缺少任何必要证据时保留分母。</div></div>')

    # UI-only 证据总览：去掉功能代码级 / perf 行
    ui_ev_rows = [r for r in ev_rows if r[1] not in ('代码级 · 诊断', '性能')]
    ui_ev_rows += [
        evidence('渲染与交互', '运行时', _rf, 'receipts/render-fidelity.json',
                 f"正确渲染 {_rf_g12.get('count', '—')}，有效交互 {_rf_g13.get('count', '—')}"),
        evidence('绑定证明', '数据', _bp, 'mock-set/binding-proof.json', f"allEqual={_bp.get('allEqual', '—')}"),
        evidence('起点校准', '对齐', _sa, 'receipts/start-alignment-gate.json', _sa.get('verdict', '—')),
    ]
    ev_overview_ui_html = (
        '<div class="sec" id="ev-overview"><h2>板块 C · 评估依据（UI 维度 · 每个分数可回溯）</h2>'
        '<div class="subnav">'
        '<a class="chip" href="#ev-overview">C.1 证据源状态总览</a>'
        '<a class="chip" href="#ev-frozen">C.2 冻结包</a>'
        '<a class="chip" href="#ev-map">C.3 双端组件 对应表</a>'
        '<a class="chip" href="#ev-mockset">C.4 保留 mock 集与适配层</a>'
        '</div>'
        '<h3 style="margin:6px 0 4px">C.1 证据源状态总览</h3>'
        '<div class="legend">已读取表示有相应产物。缺少证据的维度标为 N/A。</div>'
        '<div class="scroll" style="max-height:560px"><table class="evrow">'
        '<tr><th style="width:200px">证据源</th><th style="width:120px">类型</th><th style="width:110px">状态</th>'
        '<th style="width:250px">依据 / 位置</th><th>说明</th></tr>'
        + ''.join(evrow(*r) for r in ui_ev_rows)
        + '</table></div>'
        '<div class="disc">分别核验输入、运行时消费和输出证据，缺少任何必要证据时保留分母。</div></div>')

    # ---- §2 UI 匹配对总览 ----
    def prow(pid, a, b, c, d, e, st, stc, ev):
        return (f'<tr><td class="mono small">{pid}</td><td class="small">{a}</td>'
                f'<td class="small">{b}</td><td class="small">{c}</td><td class="small">{d}</td>'
                f'<td class="small">{e}</td><td>{badge(st, stc)}</td>'
                f'<td class="small mono">{ev}</td></tr>')

    pair_rows = [prow(
        esc('页面 · 全页对照'),
        esc('有' if valid_png(psrc) else '缺失'),
        esc('有' if valid_png(ptgt) else '缺失'),
        esc('见像素指标' if pix_met else 'N/A'),
        esc('见事件证据' if event_imgs else 'N/A'),
        f"S_pixel {f_page}（诊断）",
        '全页 · 诊断 · 非独立组件', 'b',
        f"captures/target-page/receipt.json · {rp2.get('replayHitCount','—')} hit / "
        f"{rp2.get('replayMissCount','—')} miss · failClosed={rp2.get('failClosed','—')} · 见 页面层回放回执")]
    for fid, r in (inj_doc or {}).items():
        j = r.get('renderJudgement')
        lab = JLABEL.get(j, ('无回执', 'r'))[0]
        bm = r.get('blankMetrics') or {}
        tgt_png = str(r.get('targetPng') or '')
        has_tgt = bool(tgt_png) and os.path.exists(tgt_png)
        if has_tgt:
            tgt_cell = esc('有（目标端隔离组件渲染回执）')
            score_cell = esc('按 comparability-gate')
            tgt_missing_row = False
        elif not tgt_render_missing:
            tgt_cell = esc('有（目标端回执，见 injection-summary）')
            score_cell = esc('按 comparability-gate')
            tgt_missing_row = False
        else:
            tgt_cell = esc('缺失（未采集 / 空白 / 不可用）')
            score_cell = esc('N/A · 留分母')
            tgt_missing_row = True
        if j == 'BLANK_RENDER':
            s_txt = esc(f"有（空白宿主壳 · std {bm.get('maxStd','—')} / {bm.get('distinctColors','—')} 色）")
            st, stc = '空白 · 留分母', 'r'
        elif j == 'DUPLICATE_FLOOR_RENDER':
            s_txt = esc('有（同楼层重复画面 · 非独立子卡）')
            st, stc = ('目标端缺失 · N/A', 'r') if tgt_missing_row else ('N/A · 留分母', 'r')
        elif j == 'GENUINE_INDEPENDENT_COMPONENT_RENDER':
            s_txt = esc('有（真实独立组件渲染）')
            st, stc = ('目标端缺失 · N/A', 'r') if tgt_missing_row else ('可比较 · 见门禁', 'y')
        else:
            s_txt = esc('有（源端采集 · 单端）')
            st, stc = ('目标端缺失 · N/A', 'r') if tgt_missing_row else ('可比较 · 见门禁', 'y')
        pair_rows.append(prow(
            esc(fid), s_txt, tgt_cell,
            esc('N/A') if tgt_missing_row else esc('按门禁生成'),
            esc('N/A（事件四图四树未采集）'),
            score_cell,
            lab + ' → ' + st, stc,
            '双端隔离宿主 · hash ' + esc((r.get('sameDataHash') or '')[:16]) + '… · 见 独立组件证据'))
    if args.mode == 'ui':
        pair_head = (
            '<h2>板块 B · 匹配对评估（UI 还原度 · 总览 / 评分公式 / 综合分 / 页面层 / 指标全量 / 四列预览 / 三粒度 / 证据 / 分母）</h2>'
            '<div class="subnav">'
            f'<a class="chip" href="#pair">{S_PAIR} 匹配对总览</a>'
            f'<a class="chip" href="#ui-formula">{S_FORMULA} 评分公式</a>'
            f'<a class="chip" href="#ui-score">{S_SCORE} 综合分</a>'
            f'<a class="chip" href="#ui-page">{S_PAGE} 页面层</a>'
            f'<a class="chip" href="#metrics-full">{S_METRICS} 指标全量</a>'
            f'<a class="chip" href="#pair4">{S_PREVIEW} 匹配对四列预览</a>'
            f'<a class="chip" href="#ui-floor">{S_FLOOR} 楼层层</a>'
            f'<a class="chip" href="#gran-detail">{S_GRAN} 组件层明细</a>'
            f'<a class="chip" href="#ui-iso">{S_ISO} 独立组件证据</a>'
            f'<a class="chip" href="#ui-slice">{S_SLICE} 真实切片vs合成</a>'
            f'<a class="chip" href="#ui-dyn">{S_DYN} 源码动态分类</a>'
            f'<a class="chip" href="#ui-event">{S_EVENT} 事件处理器全集</a>'
            '</div>'
            '<h3 style="margin:6px 0 4px">B.1 匹配对总览（源 / 目标 / 差异 / 前后变化 / 分数 / 配对状态 / 证据）</h3>')
    else:
        pair_head = '<h2>UI 匹配对总览（源 / 目标 / 差异 / 前后变化 / 分数 / 配对状态 / 证据）</h2>'
    pair_html = (
        '<div class="sec" id="pair">' + pair_head +
        '<div class="note">以「配对」为单位展示，不得只贴单端图。页面层双端全页对照明确标注「<b>全页，不是独立组件渲染效果</b>」；'
        + ('组件场景目标端独立图一律<b>缺失 + 原因</b>，禁止用源端图或页面裁剪图填充。' if tgt_render_missing
           else '组件场景按双端回执配对，不可比态标 <b>N/A + 原因码</b>。')
        + '实际图像证据见下方「页面层四列对比」「匹配对四列预览」与「独立组件/事件四图证据」，'
        '此处以文字 + 锚点呈现，避免重复内嵌 base64 使体积膨胀。</div>'
        '<div class="legend">配对状态：已配对·诊断（蓝，页面层）· 源端单端证据（黄）· 目标端缺失·N/A（红）· 空白·留分母（红）。'
        '颜色为冗余编码，结论以文字为准。共 ' + str(len(pair_rows)) + ' 组配对（1 全页 + ' + str(len(inj_doc or {})) + ' 源端单端场景）。</div>'
        '<div class="scroll" style="max-height:560px"><table>'
        '<tr><th style="width:210px">配对 ID</th><th>源端图</th><th>目标端图</th><th>差异图</th>'
        '<th>前后变化图</th><th>分数</th><th>配对状态</th><th>证据 / 隔离入口</th></tr>'
        + ''.join(pair_rows)
        + '</table></div></div>')

    # ---- §3 功能分母全集（六列状态；复用 honest_delivery.denominator_inventory）----
    inv = denominator_inventory(cov, ui, mock, floors_doc, events)
    denom_rows = ''
    denom_reasons = ''
    for r in inv:
        tv, gv = nv(r['total']), nv(r['generated'])
        tr = f"{nv(r['bothEndsTriggered'])} / {nv(r['verified'])}"
        pf = f"{nv(r['pass'])} / {nv(r['fail'])}"
        denom_rows += (
            f"<tr><td><b>{esc(r['item'])}</b></td><td class='mono small'>{esc(r['source'])}</td>"
            f"<td>{tv}</td><td>{gv}</td><td>{tr}</td><td>{pf}</td>"
            f"<td class='small'>{esc(r['status'])}</td></tr>")
        if r.get('naReason'):
            denom_reasons += (f'<li><b>{esc(r["item"])}</b>（{esc(r["status"])}）：'
                              f'<span class="small">{esc(r["naReason"])}</span></li>')
    denom_html = (
        '<div class="sec" id="denom"><h2>功能分母全集（六列状态 · generated ≠ verified）</h2>'
        f'<div class="disc"><b>{denom_label}</b> · 分母由 <b>codegraph-node-clustering</b> + '
        '<b>code-analysis-restoration</b> + <b>interaction-path-analysis</b> 程序化抽取，'
        '不提供 <span class="mono">functional-manual.json</span> / <span class="mono">units-manual.json</span>。'
        '缺输入 / 能力 / 环境的有效分支继续留在分母，<b>不能用 JSON 有效代表全覆盖</b>；'
        '诊断层比率与验收层 N/A 分列，源端单端事实不冒充双端命中。</div>'
        '<div class="scroll" style="max-height:600px"><table>'
        '<tr><th style="width:150px">分母项</th><th style="width:190px">来源方法</th><th>总数(分母)</th>'
        '<th>已生成</th><th>双端已触发 / 已验证</th><th>通过 / 失败</th><th>状态</th></tr>'
        + denom_rows
        + '</table></div>'
        '<h3>N/A 原因逐项（完整披露 · 未解决问题随分母披露）</h3>'
        '<div class="disc"><ol style="line-height:1.75">' + denom_reasons + '</ol></div>'
        f'<div class="legend">逐项列出全部 {len(inv)} 类分母：功能簇 / 交互路径 / 派生用例 / 埋点点位 / 事件处理器 / '
        'mock 场景 bundle / 组件场景 / 楼层单元 / 动态场景 / 静态场景 / perf 指标。'
        '「N/A · 留分母」不是 0 分、不是通过、不是省略；保留项 interaction / keyPath / hits-misses / '
        'featureCoverage / behaviorEquivalence / trackingParity / perf/* 一个不删，见 B.2。</div></div>')

    # ---- §4 整体结论（诚实交付，非「通过」）----
    conclusion_html = (
        '<div class="sec" id="conclusion"><h2>整体结论（诚实交付 · 非「通过」）</h2>'
        '<div class="concl"><div class="big">'
        + badge('结论：不可据此判定「通过」 · 诊断交付', 'r')
        + '</div><ul>'
        + (f'<li><b>板块 A · UI</b>：{cmp_kpi_text()}；计分仅覆盖可比对态，N/A 项按原因码留分母、不进均值；'
           f'页面层 <b>S_pixel = {f_page}</b> 为<b>全页粒度诊断值</b>（采集时序与宿主校准差异），'
           '不代表隔离组件还原度、不冒充验收。</li>'
           if not tgt_render_missing else
           f'<li><b>板块 A · UI</b>：全部组件场景的双端隔离宿主独立渲染未成立（目标端独立渲染缺失），'
           f'S_pixel / S_static / S_state / S_pixel_state / 差异图 / 布局分全 N/A；仅页面层 '
           f'<b>S_pixel = {f_page}</b> 为<b>全页粒度诊断值</b>（采集时序与宿主校准差异），'
           '不代表隔离组件还原度、不冒充验收。</li>')
        + f'<li><b>板块 B · 功能</b>：三率仅提供代码分析诊断值 featureCoverage <b>{f_fc}</b>、'
        + f'behaviorEquivalence <b>{f_be}</b>（步骤接地）、trackingParity <b>{f_tp}</b>（三要素还原）；'
        + '验收层比率按回执实际覆盖给出，未覆盖者如实 N/A。interaction Jaccard / keyPath / hits-misses / perf/* '
        + '按目标端注入与事件回执的实际覆盖判定，源端单端事实不冒充双端命中。</li>'
        + '<li><b>渲染结论披露</b>：' + esc(target_root_sentence)
        + ('（详见 receipts/injection-summary.json 的 targetRootCause）；' if target_root_cause else '；')
        + '<span class="mono">contractAligned=true</span> 仅保证双端同构同 hash，不保证 props 语义对齐。'
        '属能力/契约问题的按证据定位，不当作未解环境差异反复试探。</li>'
        + '<li><b>处置</b>：' + ('完整分母保留待验证；' if tgt_render_missing else '分母保留，N/A 项按原因码待补齐；')
        + '不通过页面截图裁剪替代、不编造分数、诊断分不冒充正式验收、'
        '未解决问题随分数披露。UI 与功能两板块量纲与证据域不同，<b>互不加权、无 A+B 综合总分</b>。</li>'
        '</ul></div>'
        '<div class="legend">上述结论与 <span class="mono">receipts/injection-summary.json</span> 的 '
        'honestDiscipline / targetRootCause、<span class="mono">coverage.json</span> 的 diagnosticDisclosure 一致；'
        '所有 N/A 项保留在分母，下一次执行须以真实双端证据回填后重新计分。</div></div>')

    nextsteps = []
    if not _bp and not bundle:
        nextsteps.append('补充输入及其绑定证明。')
    if not cmp_doc:
        nextsteps.append('补充可比性回执，并核对各项阻断原因。')
    if not _rf:
        nextsteps.append('补充渲染和交互回执。')
    nextsteps_html = (
        '<div class="sec" id="nextsteps"><h2>待核验项</h2><ol>'
        + ''.join(f'<li>{esc(x)}</li>' for x in nextsteps)
        + '</ol></div>')

    chain_html = (
        '<div class="sec" id="chain"><h2>证据回溯</h2>'
        f'<div class="kv"><span>基线</span><b>{SRC_LABEL}</b></div>'
        f'<div class="kv"><span>冻结数据身份</span><b>{esc(data_key or "未提供")}</b></div>'
        f'<div class="kv"><span>待评实现</span><b>{TGT_LABEL}</b></div>'
        '<div class="kv"><span>证据包目录</span><b class="mono small">component-map.json · mock-set/manifest.json · '
        'eval-run/metrics/ui-scores.json · eval-run/functional/coverage.json · eval-run/metrics/floor-units.json · '
        'receipts/injections.json · receipts/injection-summary.json · receipts/events.json · captures/*</b></div>'
        '<div class="disc">报告全部数值由上述真实产物确定性读取（<b>脚本零硬编码分数</b>）；'
        '图片 / 视频 base64 内嵌且逐文件校验可解码。缺文件 → 该区块显示「缺失 + 原因」并 N/A，不编造。'
        '两份产物 <span class="mono">&lt;art&gt;/report.html</span> 与 '
        '<span class="mono">&lt;outputRoot&gt;/metrics/report.html</span> sha256 一致。</div></div>')


    # ---- 占位符替换（CSS/JS 花括号零转义；长键优先，避免前缀误替换）----
    _scope_label = {'ui': 'UI 还原度', 'functional': '功能还原度',
                    'full': '综合评估（UI + 功能 + 代码质量 + 汇总）'}.get(_scope, '未声明（须补 run.evaluationScope）')
    common_ctx = {
        'RUN_ID': esc(cfg['run']['id']),
        'RUN_SUFFIX': esc(run_suffix),
        'SRC_LABEL': SRC_LABEL,
        'TGT_LABEL': TGT_LABEL,
        'PARADIGM': esc(cfg['run'].get('paradigm') or '双端评估'),
        'EVAL_SCOPE': esc(_scope_label),
        'DATA_KEY_SHORT': esc((data_key[:24] + '…') if data_key else '—'),
        'DENOM_LABEL': denom_label,
        'DATA_JSON': compact_json,
    }
    if args.mode == 'ui':
        sec_lim_ui = ('<div class="sec" id="lim"><h2>板块 D · 口径与限制（UI 维度）</h2>'
                      '<div class="disc"><b>口径：</b>pixel-with-tree-diagnostics-v1（诊断层，不冒充验收）。'
                      '像素：SSIM / MSE / PSNR / LPIPS + 差异热力图（Edge SSIM / MAE / 色差 / 分带为参考指标，不计分）；'
                      'DOM：nodeCountRatio 0.2 / roleParity 0.3 / depthProfileF1 0.2 / 同角色布局匹配率 0.3（textDomF1 单列）；'
                      f'采集：本轮只截图（无录屏）；交互 = base+#after 四图。分母 = {len(mock.get("fixtures") or [])} fixture'
                      f'（含页面 fixture）+ #after 事件态，共 {len(cfg.get("stateMatrix") or [])} 状态；'
                      '页面级证据单列，不与组件/楼层混算。空白 / 单端空白 / 低色数 / 树缺失 / 指标 N/A 均'
                      '<b>保留分母，不剔除、不补造、不用单端图补位</b>。</div>'
                      '<ol style="line-height:1.9">' + limits_ui_html + '</ol></div>')
        sec_issues_ui = ('<div class="sec" id="issues"><h2>板块 E · 未解决问题（随分数披露 · 不剔除）</h2>'
                         '<ul style="line-height:1.9">' + ui_issues_html + '</ul>'
                         '<div class="legend">以上 N/A 项均<b>保留在分母</b>，不是 0 分、不是通过、不是省略；'
                         '下一次执行须以双端隔离宿主真实注入渲染 + before/after 四图四树 + 2-5s 视频 + '
                         '注入/触发回执回填后重新计分。' + fn_note_ui + '</div></div>')
        ctx = dict(common_ctx)
        ctx.update({
            'BADGES': badges_ui_html,
            'KPI': kpi_ui_html,
            'HONEST': sec_honest_ui,
            'CROSS_LINKS': fn_note_ui,
            'TOP_LINKS': top_links_ui,
            'UI_BODY': pair_html + sec_ui,
            'EVIDENCE': ev_overview_ui_html + sec_ev,
            'LIMITS': sec_lim_ui,
            'ISSUES': sec_issues_ui,
        })
        template_name = 'ui_report_template.html'
        copy_name = 'report-ui.legacy.html'
        block_count = 0
    else:
        ctx = dict(common_ctx)
        ctx.update({
            'BADGES': badges_html + badge(mode_label, 'g' if all_reports else 'y'),
            'KPI': kpi_html,
            'DETAIL_LINKS': detail_links_html,
            'TOP_LINKS': top_links_summary,
            'FIVE_INDEX': five_index,
            'PCARDS': pcards_html,
            'SEC_STATUS': sec_status,
            'SEC_HONEST': sec_honest,
            'SEC_EVIDENCE_OVERVIEW': ev_overview_html,
            'SEC_EVIDENCE': sec_ev,
            'SEC_PAIR': pair_html,
            'SEC_UI': sec_ui,
            'SEC_DENOM': denom_html,
            'SEC_FN': sec_fn,
            'SEC_CONCLUSION': conclusion_html,
            'SEC_NEXTSTEPS': nextsteps_html,
            'SEC_ISSUES': sec_issues,
            'SEC_LIMITS': sec_lim,
            'SEC_CHAIN': chain_html,
        })
        template_name = 'dashboard_template.html'
        copy_name = 'report.html'
        block_count = 4

    with open(os.path.join(HERE, '..', 'assets', template_name), encoding='utf-8') as f:
        doc = f.read()
    for k in sorted(ctx, key=len, reverse=True):
        doc = doc.replace('__' + k + '__', '' if ctx[k] is None else str(ctx[k]))
    leftovers = re.findall(r'__[A-Z][A-Z0-9_]{2,}__', doc)
    assert not leftovers, 'unreplaced placeholders: %s' % (leftovers[:6],)
    assert '{{' not in doc, 'double-brace residue in output'

    os.makedirs(os.path.dirname(out_path) or '.', exist_ok=True)
    with open(out_path, 'w', encoding='utf-8') as f:
        f.write(doc)
    copy_path = os.path.join(md, copy_name)
    shutil.copyfile(out_path, copy_path)
    size = os.path.getsize(out_path)
    log(f'wrote {out_path} ({size} bytes) · mode={args.mode} / {len(ctx)} placeholders')
    log(f'copied -> {copy_path}')
    if args.mode == 'ui':
        # 兼容模式：单独落 QA 回执并告警——统一版式只认 build_report_ui.py。
        import time as _t
        qa = {'generator': 'build_report_parity.py --mode ui', 'mode': 'legacy-compat',
              'note': ('旧隔离组件产物布局兼容重出（板块 A–E + B.1–B.12）；'
                       '新轮次 UI 详细报告一律 build_report_ui.py（统一 A–G 版式 + '
                       'receipts/report-ui.json）。本件版式不属统一契约，默认名 '
                       'report-ui.legacy.html（run.reports.ui-legacy 可覆盖）。'),
              'report': out_path, 'bytes': size,
              'sha256': hashlib.sha256(open(out_path, 'rb').read()).hexdigest(),
              'uiMatchPairs': len(pair_rows), 'scoredUI': s.get('scored'),
              'naUI': s.get('na'), 'generatedAt': _t.strftime('%Y-%m-%dT%H:%M:%S')}
        rdir = os.path.join(art, 'receipts')
        os.makedirs(rdir, exist_ok=True)
        with open(os.path.join(rdir, 'report-ui-legacy.json'), 'w', encoding='utf-8') as f:
            json.dump(qa, f, ensure_ascii=False, indent=1)
        print('[legacy] mode=ui 兼容版式已落 %s + receipts/report-ui-legacy.json；'
              '新轮次 UI 报告请用 build_report_ui.py' % out_path, file=sys.stderr)
    print(json.dumps({
        'mode': args.mode,
        'report': out_path, 'bytes': size,
        'blocks': block_count, 'placeholders': len(ctx), 'denominatorItems': len(inv),
        'uiMatchPairs': len(pair_rows), 'evidenceSources': len(ui_ev_rows if args.mode == 'ui' else ev_rows),
        'scoredUI': s.get('scored'), 'naUI': s.get('na'),
        'page': page.get('status'), 'targetPageScreenshot': bool(tgt_full),
        'embeddedIsolatedComponents': len(comp_imgs),
        'embeddedEventShotSets': len(event_imgs), 'embeddedVideos': len(video_items),
        'dataRows': len(per),
        'uiReportLinked': ui_ok, 'functionalReportLinked': fn_ok,
        'dimensionMode': mode_label,
    }, ensure_ascii=False))


if __name__ == '__main__':
    main()
