#!/usr/bin/env python3
"""UI 还原度详细报告统一生成器（#1 · report-ui.html · 实拍轮/诊断轮同格式）。

模板主源唯一：assets/ui_report_template.html（占位符替换 + 数据岛注入；不引入外链；
截图 base64 内嵌；页脚署名替换为本脚本）。与 report-modes.md 的四套模板契约对齐，
取代「每轮手写 work/build_report_*.py」的做法，保证跨轮 UI 报告版式/区块/口径一致。

自动分模式（措辞一律由本轮真实产物派生，禁止写死单轮结论）：
  · live-capture —— 存在 ends/<end>/capture-manifest.json 与像素/DOM 指标
    （pixel_metrics.py / dom_metrics.py / ui_scores.py 产物）：
    逐 fixture 四列对比（①源端 ②目标端 ③差异热力图 ④叠加黄线可拖）+
    像素/DOM 行 + 交互后状态 + 可比性门禁（优先 receipts/comparability-gate.json，
    缺省内联复算并披露）+ 三粒度表 + DATA 岛。
  · static-diagnostic —— 无实拍证据但存在 S0 产物（ui-analysis-summary.json /
    receipts/ui-analysis-gate.json / metrics/code-fidelity.json）：
    同版式呈现映射台账与代码级诊断分；像素/DOM/四列一律「—（未采集·留分母）」，
    blocked 根因来自 receipts/environment-probe.json（如有）。
  · shell —— 两者皆缺：全 N/A 骨架 + 「未运行」披露，仍保证模板 QA 通过。

统一区块（与模板导航锚点一致；A/B/C 区块带子导航 chips，无数据的子块自动隐藏）：
  KPI（三行：① 样本统计 ② 像素+DOM 指标 ③ 粒度分桶 = SSIM / PixelMatch / DOM 三指标
  + 桶内判定分布；eval-config `report.kpi` 可按 id 挑选/排序/覆写）·
  A 诚实交付声明(honest)（A.1 渲染与交互样本 · A.2 分母与证据边界 · A.3 起点校准与诊断分）·
  B 匹配比对(pair)（B.1 总览与判定分布 · B.2 按类型逐 fixture 四列对比〔内嵌类型子导航：
  component→card、floor/floorsub→group、page 独立；**page 态全屏整幅对照
  （pageCrop=full-screen 默认，与像素计分同口径——不裁内容带/主体框）**；交互 fixture
  = ① 录屏前稳定截图（静态四列加标注）+ ② 录屏后稳定截图（#after 四列）两组截图对比，
  **录屏视频不内嵌 B.2**，mp4 留档路径披露〕· B.3 交互后状态〔表格 + **交互录屏视频
  成对内嵌**（report.interactionVideo 预算受控：maxPairs / maxPerVideoMb，超预算以
  file:// 路径披露〕· B.4 低分筛选〔SSIM 阈值输入实时过滤，默认条件 SSIM > 0.85（与验收阈值 thresholds.ssim 解耦）〕）·
  C 评估依据(ev-overview)（C.1 冻结数据与截图采样 · C.2 指标计算〔像素/DOM 分开明细 + 合并
  逐场景总表 + DATA 岛〕· C.3 门禁与回执状态 · C.4 文件指纹）· KPI 区带看板指标口径图例
  （仅解释已配置展示的卡片）与「未解决问题」计数链接 #issues ·
  D 口径与限制(lim) · E 未解决问题(issues)；
  逐 fixture 卡片补充 PixelMatch ratio（OKLab HyAB 差异像素比）与 PASS/WARN/FAIL
  判定徽章（判定规则 P1–P5，methodology §3.11）。模板可直接在浏览器预览：占位符未替换时
  由页内脚本注入骨架区块（导航可用）。

用法：
  python3 build_report_ui.py --config <eval-config.json> [--out <report-ui.html>]
      [--max-cmp 12] [--self-test]
QA：无占位符残留 / 无 {{ / 0 http(s) 外链 / DATA 岛合法 / 内嵌 script node --check 建议项；
    摘要写 receipts/report-ui.json（含 sha256、计数、模式）。
退出码：0=生成且 QA 通过 / 1=运行错误或 QA 失败。
"""
import argparse
import base64
import hashlib
import html as _html
import io
import json
import math
import os
import re
import statistics
import sys
import time
from urllib.parse import quote

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import eval_lib as EL
import aggregation_policy as AP
import pixel_scoring as PS
import video_scoring
import live_capture_lib as L

try:
    import numpy as np
    from PIL import Image
    _HAVE_IMG = True
except Exception:
    _HAVE_IMG = False

TEMPLATE_PATH = os.path.join(HERE, '..', 'assets', 'ui_report_template.html')
PLACEHOLDERS = ('__RUN_ID__', '__RUN_SUFFIX__', '__SRC_LABEL__', '__TGT_LABEL__',
                '__PARADIGM__', '__EVAL_SCOPE__', '__DENOM_LABEL__', '__DATA_KEY_SHORT__',
                '__KPI__', '__KPI_LEGEND__', '__UI_BODY__', '__EVIDENCE__', '__HONEST__',
                '__LIMITS__', '__ISSUES__', '__BADGES__', '__TOP_LINKS__', '__CROSS_LINKS__',
                '__DATA_JSON__')

SCOPE_LABEL = {'ui': 'UI 还原度', 'functional': '功能还原度',
               'full': '综合评估（UI + 功能 + 代码质量 + 汇总）',
               'code-quality': '代码质量与性能（独立维度）'}


def esc(s):
    return _html.escape(str(s if s is not None else ''), quote=True)


def badge(t, cls='n'):
    return f'<span class="badge {cls}">{esc(t)}</span>'


def na(t='—（未采集·留分母）'):
    return f'<span class="na">{esc(t)}</span>'


def fmt(v, nd=None):
    if v is None:
        return '—'
    if isinstance(v, float) and nd is not None:
        return f'{v:.{nd}f}'
    return str(v)


def video_details(rows):
    effects = {'BOTH_CHANGED': '双端变化', 'SOURCE_ONLY': '仅源端变化',
               'TARGET_ONLY': '仅目标端变化', 'NEITHER_CHANGED': '均未变化'}
    out = []
    for row in rows:
        out.append('<h4>%s · 视频综合分 %s</h4>' %
                   (esc(row['state']), esc(fmt(row.get('videoComposite'), 5))))
        if row.get('na'):
            out.append(na('N/A · ' + str(row['na'])))
            if row['na'] in ('SOURCE_PAGE_MISSED', 'NO_SOURCE_TRANSITION', 'INITIAL_TITLE_MISMATCH'):
                out.append('<p>请校准双端起点和操作间隔后复采，保留原片。</p>')
            elif row['na'] in ('TITLE_EVIDENCE_MISSING', 'TITLE_EVIDENCE_INCOMPLETE', 'PAGE_SEQUENCE_UNVERIFIED'):
                out.append('<p>请复核标题区域及逐步 OCR，当前证据不足以核实顺序。</p>')
        check = row.get('stepCheck') or {}
        if check.get('planned'):
            info = ['标题及画面变化' if check['basis'] == 'title-and-change' else '仅画面变化，未核验落点']
            if row.get('stepAgreement') is not None:
                info.append('步骤一致 %d/%d' % (check['matched'], check['planned']))
            for key, label_text in [('sourceMisses','源端未切换'), ('targetMisses','目标端未切换'),
                                    ('mismatches','标题错位'), ('unreadable','标题未识别（0 为起点）')]:
                if check.get(key):
                    info.append(label_text + ' ' + '、'.join(map(str, check[key])))
            out.append('<p>' + esc(' · '.join(info)) + '</p>')
        def pair(key, digits):
            data = row.get(key) or {}
            return ' / '.join(esc(fmt(data.get(e), digits)) for e in ('source', 'target'))
        out.append('<div class="legend">源端 / 目标端 · 时长 %s 秒（比值 %s） · 帧数 %s（比值 %s）'
                   ' · 配对关键帧 %s 对 · SSIM 均值 %s · 场景变化一致度 %s</div>' %
                   (pair('durationSec', 3), esc(fmt(row.get('durationRatio'), 4)),
                    pair('frameCount', 0), esc(fmt(row.get('frameCountRatio'), 4)),
                    esc(fmt(row.get('keyframePairs'))), esc(fmt(row.get('keyframeSsimMean'), 4)),
                    esc(fmt(row.get('sceneChangeParity'), 4))))
        vfr = row.get('vfrLowFpsWarning')
        if isinstance(vfr, dict):
            out.append(
                '<div class="legend"><b>VFR 低等效帧率提示</b>：源端 %s fps / 目标端 %s fps'
                '（阈值 &lt; %s fps）· %s</div>' % (
                    esc(fmt(vfr.get('sourceFps'), 2)),
                    esc(fmt(vfr.get('targetFps'), 2)),
                    esc(fmt(vfr.get('thresholdFps'), 1)),
                    esc(vfr.get('note') or '')))
        g = row.get('gestures')
        if not g:
            continue
        titles = g.get('titles') or {}
        labels = titles.get('labels') or {}
        def label(end, i):
            return esc(labels[end][i] or '—') if labels else '—'
        out.append('<p>共 %d 步 · 源端变化 %d · 目标端变化 %d · 双端均变化 %d · '
                   '步骤末帧 SSIM 均值 %.4f · 运动时长平均绝对差 %.1f ms</p>' %
                   (g['planned'], g['sourceChanged'], g['targetChanged'], g['bothChanged'],
                    g['settledSsimMean'], g['motionDeltaMeanMs']))
        if titles:
            out.append('<p>起始标题 %s / %s · OCR 标题一致 %d 步，双端可读 %d 步，计划 %d 步</p>' %
                       (label('source', 0), label('target', 0), titles['matched'],
                        titles['measured'], g['planned']))
        elif g.get('titleNa'):
            out.append(na(g['titleNa']))
        out.append('<div class="scroll"><table><tr><th>步骤</th><th>起点 ms（源 / 目）</th>'
                   '<th>画面变化</th><th>标题（源 / 目）</th><th>变化面积（源 / 目）</th>'
                   '<th>运动 ms（源 / 目）</th><th>末帧 SSIM</th></tr>')
        for step in g['steps']:
            a, b, i = step['source'], step['target'], step['step']
            text = label('source', i) + ' / ' + label('target', i)
            if titles and titles['steps'][i-1] is False:
                text = '<b>不一致 · ' + text + '</b>'
            out.append('<tr><td>%d · %s</td><td>%d / %d</td><td>%s</td><td>%s</td>'
                       '<td>%.2f%% / %.2f%%</td><td>%d / %d</td><td>%.4f</td></tr>' %
                       (i, esc(step['action']), a['startMs'], b['startMs'], effects[step['effect']],
                        text, 100*a['changeRatio'], 100*b['changeRatio'], a['motionMs'],
                        b['motionMs'], step['settledSsim']))
        out.append('</table></div><div class="legend">以主机发起录屏为时间原点，按 12 fps 采样。'
                   '窗口首尾灰度差至少 24 的像素占比达到 1% 记为变化。运动时长按相邻帧达标次数估算，'
                   '不代表触控延迟。画面变化不能证明到达了正确页面。运动时长单列诊断。</div>')
        if row.get('sceneChangeBasis') == 'per-gesture-page-change-v1':
            out.append('<div class="legend">分页和导航的场景变化一致度为双端同时变化步数除以任一端变化步数。</div>')
    return ''.join(out)


def _mb(nbytes):
    """字节数 → MB 展示（视频/大文件预算披露用）。"""
    try:
        return '%.1f MB' % (float(nbytes) / 1048576.0)
    except (TypeError, ValueError):
        return '—'


def _vid_b64(p):
    """mp4 → data:video/mp4;base64（自包含报告内嵌）；读取失败返回 None。"""
    try:
        with open(p, 'rb') as f:
            data = f.read()
        return 'data:video/mp4;base64,' + base64.b64encode(data).decode()
    except OSError:
        return None


def _vid_link_cell(v):
    """交互录屏 mp4 的 file:// 披露单元格（存在→可点击路径；缺失→N/A）。"""
    if v.get('ok'):
        ap = os.path.abspath(str(v.get('abs')))
        return ('<a class="mono small" href="file://%s" target="_blank" rel="noopener">%s</a>'
                '<div class="cmp4-meta small">%s</div>' % (quote(ap, safe='/'), esc(ap), _mb(v.get('size'))))
    return '<span class="na">mp4 缺失</span>' if not v.get('na') else esc(str(v.get('na')))


def subnav(chips, cls=''):
    """section 内子导航（锚点 chips，模板 .subnav 样式）：[(anchor-id, label), ...]。
    anchor 为空时渲染为灰色不可点 chip（用于「本轮该分类为 0」——分类仍在场，避免被误读为缺桶）。
    cls='sub' 用于节内二级 chips（不 sticky，避免与 section 级子导航重叠）。"""
    parts = []
    for a, t in chips:
        if a:
            parts.append('<a class="chip" href="#%s">%s</a>' % (str(a), esc(str(t))))
        else:
            parts.append('<span class="chip off" title="本轮该分类为 0，无内容可跳转">%s</span>'
                         % esc(str(t)))
    return ('<div class="subnav%s">' % (' ' + cls if cls else '')) + ''.join(parts) + '</div>'


# B.2 类型归并口径（固定四桶，保证比对完整覆盖）：component≈card、floor/floorsub≈group（楼层/
# 组合）、page 独立；其余任何值一律入「未归类」兜底桶——每个静态状态必然落入且仅落入一桶，
# 分组导航与统计按固定分类去重展示（卡片行 unit 字段保留原始值）
UNIT_CANON = {'component': 'card', 'card': 'card',
              'floor': 'group', 'floorsub': 'group', 'floor-sub': 'group', 'group': 'group',
              'page': 'page'}
UNIT_BUCKETS = ('card', 'group', 'page', '未归类')


def canon_unit(u):
    u = str(u or '').strip().lower()
    return UNIT_CANON.get(u, '未归类')


# C.3 门禁与回执说明（含义 / 影响）：报告读者不查文档也能看懂每个回执在管什么、
# 失败/缺省对本轮分数意味着什么（编号体系留在说明内供溯源）
GATE_DESC = {
    'target-source-gate': (
        '源/目标项目源码改动边界机检（G1–G11）：源端产品源码零改动、目标端仅 eval 分支白名单'
        '改动、探针页复用真实组件、同一份数据静态绑定。',
        'BLOCKED 时本轮不具可比性：留分母、不评分、已出的数字只作诊断，不进验收。'),
    'start-alignment-gate': (
        '双端渲染起点对齐校验（SA1–SA9）：alignPad 当轮实测（provenance=measured）、'
        '零硬编码回退、残余偏差 ≤ 阈值。',
        'BLOCKED 时批量采集不得启动——防宿主几何偏差被算成迁移差异。'),
    'comparability-gate': (
        '可计分性门禁：逐状态判定「这一对能否作为迁移差异证据」（空白/低信息量/未绑定/'
        '尺寸不一致/after 身份不一致 → N/A）。',
        'N/A 态不评分、不进均值、保留分母；KPI 均值的分母 = 可比对态。'),
    'render-fidelity': (
        '渲染与交互样本核验回执（G12 双端正确 render / G13 交互验证样本）：'
        '报告宣称的「正确渲染 X/N」「交互样本 Y/N」计数来源。',
        '「有画面」≠「正确 render」；交互验证样本为 0 时不得宣称「交互实采完成」。'),
    'eval-claim-gate': (
        '报告声明·证据门（G12/G13 宣称纪律机检）：约束报告可以宣称什么。',
        'PASS 不证明验收通过；只防「画面冒充正确渲染 / 台账标签冒充验证样本」。'),
    'injection-summary': (
        '目标端 mock 注入回执汇总（诚实重判收口）：注入/消费计数的汇总账。',
        '与 A 区计数双源互证；缺回执时如实按零值披露，不补造。'),
    'live-capture-smoke': (
        '采集通道冒烟回执（L3）：批量采集前双端通道最小闭环验证。',
        '冒烟失败即中止整批，不回退其他启动方式冒充验收。'),
    'ui-analysis-gate': (
        'S0 UI 分析汇总门禁（A1–A9）：组件清单/交互分型/组合模式/跨端映射的齐备性机检。',
        'BLOCKED 即分母与口径未定：不得启动采集与评分。'),
    'environment-probe': (
        '环境探测回执：设备/依赖/通道可用性清点。',
        'blocked 项是本轮 N/A 的根因来源之一（逐条见 §E）。'),
}


# ---------------- 图像工具（四列证据） ----------------
_HEAT_X = np.array([0, 40, 80, 120, 160, 200, 230, 255], dtype=float) if _HAVE_IMG else None
_HEAT_R = np.array([8, 40, 90, 150, 205, 245, 250, 252], dtype=float) if _HAVE_IMG else None
_HEAT_G = np.array([8, 10, 18, 35, 65, 125, 193, 255], dtype=float) if _HAVE_IMG else None
_HEAT_B = np.array([20, 70, 105, 110, 90, 30, 39, 190], dtype=float) if _HAVE_IMG else None
_HEAT_LUT = (np.stack([np.interp(np.arange(256), _HEAT_X, c)
                       for c in (_HEAT_R, _HEAT_G, _HEAT_B)], axis=1).astype(np.uint8)
             if _HAVE_IMG else None)


def _b64(im, q=76):
    buf = io.BytesIO()
    im.convert('RGB').save(buf, 'JPEG', quality=q)
    return 'data:image/jpeg;base64,' + base64.b64encode(buf.getvalue()).decode()


def _open(p):
    if not _HAVE_IMG or not p or not os.path.exists(str(p)):
        return None
    try:
        return Image.open(p)
    except Exception:
        return None


def _fit(im, w):
    im = im.convert('RGB')
    return im.resize((w, max(1, int(im.height * w / im.width))), Image.LANCZOS)


def thumb(path, w=150, q=70):
    im = _open(path)
    return _b64(_fit(im, w), q) if im else None


def _valid_box(b):
    return (isinstance(b, dict) and all(k in b for k in ('x', 'y', 'w', 'h'))
            and b.get('w', 0) > 0 and b.get('h', 0) > 0)


def _subject_canvas(a, b, boxes):
    """按各端自身主体框裁剪 → 同尺度左上角对齐公共画布（白底补边）。
    与 pixel_metrics normalization.cropTo=subject-bbox / scoreAlign=own 计分区一致：
    两端同为设备像素同尺度，左上角对齐，白边=另一端主体外延（非内容缺失）。
    boxes=(srcBox, tgtBox)，各为 full-frame 像素坐标 {x,y,w,h}。"""
    ba, bb = boxes
    ca = a.crop((int(ba['x']), int(ba['y']), int(ba['x'] + ba['w']), int(ba['y'] + ba['h'])))
    cb = b.crop((int(bb['x']), int(bb['y']), int(bb['x'] + bb['w']), int(bb['y'] + bb['h'])))
    cw, ch = max(ca.width, cb.width), max(ca.height, cb.height)
    qa = Image.new('RGB', (cw, ch), (255, 255, 255))
    qa.paste(ca, (0, 0))
    qb = Image.new('RGB', (cw, ch), (255, 255, 255))
    qb.paste(cb, (0, 0))
    return qa, qb


def pair_imgs(pa, pb, w=300, boxes=None):
    a, b = _open(pa), _open(pb)
    if a is None or b is None:
        return None
    if boxes and _valid_box(boxes[0]) and _valid_box(boxes[1]):
        a, b = _subject_canvas(a, b, boxes)
    a, b = _fit(a, w), _fit(b, w)
    h = max(a.height, b.height)

    def pad(im):
        if im.height >= h:
            return im
        q = Image.new('RGB', (w, h), (255, 255, 255))
        q.paste(im, (0, 0))
        return q
    return pad(a), pad(b), w, h


def heat_b64(pa, pb, w=300, ht=None, gain=3, boxes=None):
    a, b = _open(pa), _open(pb)
    if a is None or b is None:
        return None
    if boxes and _valid_box(boxes[0]) and _valid_box(boxes[1]):
        a, b = _subject_canvas(a, b, boxes)
    ga = np.asarray(a.convert('L')).astype(int)
    gb = np.asarray(b.convert('L')).astype(int)
    if ga.shape != gb.shape:
        gb = np.asarray(b.convert('L').resize((ga.shape[1], ga.shape[0]))).astype(int)
    d = np.clip(np.abs(ga - gb) * gain, 0, 255).astype(np.uint8)
    im = Image.fromarray(_HEAT_LUT[d])
    im = im.resize((w, ht or int(im.height * w / im.width)), Image.LANCZOS)
    return _b64(im)


def sha10(p):
    h = L.sha256_file(p)
    return h[:10] + '…' if h else '—'


# ---------------- skill 口径分数（消费正式指标产物；展示层复算仅同源公式） ----------------
def s_pixel_from_row(r, cfg=None):
    """Recompute from original components, including every candidate if available."""
    if not r or r.get('ssim') is None:
        return None
    cfg = cfg or {}
    w = PS.weights(cfg)
    boxes = (r.get('crop') or {}).get('perBox') or []
    if len(boxes) > 1 and any('mse' not in box for box in boxes):
        return None  # the legacy SSIM-only box list cannot identify the minimum composite
    candidates = boxes if len(boxes) > 1 else [r]
    scores = [PS.score(c, cfg.get('normalization', {}), w)['S_pixel'] for c in candidates]
    return min(scores) if None not in scores else None


def event_ui_from_imgs(paths, cfg):
    """目标端四图 → eventUi（ui_scores.event_ui 同式；不可导入时返回 None）。"""
    try:
        import ui_scores as U
        return U.event_ui(*paths, cfg=cfg)
    except Exception:
        return None


# ---------------- 输入装载 ----------------
class Inputs:
    def __init__(self, cfg, config_path):
        self.cfg = cfg
        self.paths = L.RoundPaths(cfg, config_path)
        pt = self.paths
        self.run_id = pt.run_id
        run = cfg.get('run') or {}
        self.scope = str(run.get('evaluationScope') or 'ui').lower()
        self.paradigm = run.get('paradigm') or '双端实拍诊断'
        self.manifest = L.load_json(pt.manifest, {}) or {}
        self.proof = L.load_json(os.path.join(pt.mock_set, 'binding-proof.json'), {}) or {}
        self.cal = L.load_json(pt.calibration, {}) or {}
        self.cal_receipt = self._first_exist(
            pt.receipts, 'start-origin-calibration.json') and L.load_json(
            os.path.join(pt.receipts, 'start-origin-calibration.json')) or {}
        self.gates = {name: (self._first_exist(pt.receipts, name + '.json')
                             and L.load_json(os.path.join(pt.receipts, name + '.json'))) or {}
                      for name in ('target-source-gate', 'start-alignment-gate',
                                   'comparability-gate', 'render-fidelity',
                                   'eval-claim-gate', 'injection-summary',
                                   'live-capture-smoke',
                                   'ui-analysis-gate', 'environment-probe')}
        self.injection_receipts = self._injection_receipts(pt, cfg)
        self.interactivity = (self._first_exist(pt.receipts, 'fixture-interactivity.json')
                              and L.load_json(os.path.join(pt.receipts,
                                                           'fixture-interactivity.json'))
                              or {})
        self.metrics_dir = self._metrics_dir(pt)

        # 分类优先读取契约（category-metrics-v2）：四组分类 JSON 的规范键位优先，
        # 旧单层文件兜底（老轮次/分类脚本未跑的轮次）。键位契约见 metrics_*.py：
        #   perceptual.json#pixelMetrics · structural.json#domMetrics/#ocrMetrics ·
        #   behavioral.json#uiScores/#videoMetrics · functional.json#migrationEval/#coverage
        def _cat_or_legacy(category, key, legacy_name):
            cat = L.load_json(os.path.join(self.metrics_dir, category + '.json'), {})
            if isinstance(cat, dict) and isinstance(cat.get(key), dict) and cat[key]:
                return cat[key]
            return L.load_json(os.path.join(self.metrics_dir, legacy_name), {}) or {}

        self.px = _cat_or_legacy('perceptual', 'pixelMetrics', 'pixel-metrics.json')
        self.dm = _cat_or_legacy('structural', 'domMetrics', 'dom-metrics.json')
        self.ui_scores = _cat_or_legacy('behavioral', 'uiScores', 'ui-scores.json')
        self.code_fid = L.load_json(os.path.join(self.metrics_dir, 'code-fidelity.json'), {}) or {}
        # OCR 结构层（compute_metrics.py → metrics.json）与视频帧层（video_metrics.py）：
        # KPI「像素 + DOM 指标」行的 eventUi / videoComposite / OCR 结构层综合分来源
        self.ocr = _cat_or_legacy('structural', 'ocrMetrics', 'metrics.json')
        self.video = _cat_or_legacy('behavioral', 'videoMetrics', 'video-metrics.json')
        import capture_hook
        self.recorded = {}
        if capture_hook.active(cfg) or cfg.get('offlineVideo'):
            import video_metrics
            recorded = (video_metrics.offline_rows(cfg, config_path) if cfg.get('offlineVideo')
                        else video_metrics.recorded_rows(cfg, config_path))
            self.recorded = recorded
            if recorded:
                self.video = L.load_json(os.path.join(self.metrics_dir, 'video-metrics.json'))
                if self.ui_scores.get('videoStates') != list(recorded.values()):
                    raise ValueError('UI 与录屏指标不一致，请重跑 ui_scores.py 和已启用的分类指标')
        self.analysis_summary = L.load_json(
            os.path.join(pt.mock_set, 'ui-analysis-summary.json'), {}) or {}
        self.caps = {}
        for end in ('source', 'target'):
            mp = os.path.join(pt.end_dir(end), 'capture-manifest.json')
            self.caps[end] = L.load_json(mp) if os.path.exists(mp) else None
        self.iva = {}
        for end in ('source', 'target'):
            ip = os.path.join(pt.interaction_dir(), 'capture-manifest-%s.json' % end)
            self.iva[end] = L.load_json(ip) if os.path.exists(ip) else None
        self.mode = ('live-capture' if (self.caps.get('source') or self.caps.get('target')
                                        or self.px.get('perState'))
                     else ('static-diagnostic'
                           if (self.analysis_summary or self.code_fid
                               or self.gates.get('ui-analysis-gate'))
                           else 'shell'))
        self.end_labels = self._end_labels()

    @staticmethod
    def _first_exist(d, name):
        return os.path.exists(os.path.join(d, name))

    @staticmethod
    def _metrics_dir(pt):
        for cand in (pt.metrics, os.path.join(pt.out_root, 'metrics'),
                     os.path.join(pt.art, 'metrics')):
            if os.path.isdir(cand):
                return cand
        return pt.metrics

    @staticmethod
    def _injection_receipts(pt, cfg):
        """目标端注入回执（页面级/同数据通道，契约见 eval-config.schema.md）：
        liveCapture.injectionReceipt 显式路径 > receipts/target-injection*.json。
        只进证据指纹区，不当作评分证据。"""
        lc = cfg.get('liveCapture') or {}
        cands = []
        if lc.get('injectionReceipt'):
            cands.append(L.abspath(lc['injectionReceipt'], pt))
        try:
            for fn in sorted(os.listdir(pt.receipts)):
                if fn.startswith('target-injection') and fn.endswith('.json'):
                    cands.append(os.path.join(pt.receipts, fn))
        except Exception:
            pass
        seen, out = set(), []
        for c in cands:
            if c and c not in seen and os.path.exists(c):
                seen.add(c)
                out.append(c)
        return out

    def _end_labels(self):
        ends = self.cfg.get('ends') or {}

        def lbl(side, fallback):
            e = ends.get(side) or {}
            proj = os.path.basename(str(e.get('project') or '').rstrip('/')) or side
            bits = [str(e.get('label') or proj)]
            if e.get('engine'):
                bits.append(str(e['engine']))
            dev = (L.end_cfg(self.cfg, side).get('device') or e.get('device')
                   or fallback)
            if dev:
                bits.append(str(dev))
            return ' · '.join(bits)
        return {'source': lbl('source', ''), 'target': lbl('target', '')}

    def _derived_states(self):
        """由 mock-set/manifest.json 的 fixtures + 实拍清单派生的状态（静态态 + 交互 after 态）。
        单一实现委托 eval_lib.derived_states（与像素/DOM/视频层 states_of 同源，不漂移）。"""
        return EL.derived_states(self.cfg, self.paths.config_path)

    def state_list(self):
        """状态分母：cfg.stateMatrix 优先；stateMatrix 未列出的单元（mock-set 清单 / 实拍清单里的
        fixture）按同一规则派生后一并进入分母。

        为什么：stateMatrix 只列页面态的轮次里，已实拍的卡片 / 楼层 / 组件若被排除在分母外，
        「单元分布」「类型组」等看板就会显示 card 0 / group 0 这类与实拍不符的数字，分母也会漏项。
        已在 stateMatrix 里的状态保持配置原样（不覆盖）。"""
        sm = self.cfg.get('stateMatrix')
        out = [dict(s) for s in sm] if sm else []
        seen = {s.get('state') for s in out}
        for st in self._derived_states():
            if st['state'] not in seen:
                seen.add(st['state'])
                out.append(st)
        return out


IN = None  # main 填充


# ---------------- 可比性 ----------------
def comparability(inpt):
    """返回 state → []（可比）/ [原因...]（不可比）。优先门禁回执，其次内联复算。"""
    gate = inpt.gates.get('comparability-gate') or {}
    import page_evidence
    page_evidence.verify_inputs(inpt.cfg, {r.get('state'): r for r in gate.get('rows') or []},
                                {e: inpt.paths.end_dir(e) for e in ('source', 'target')})
    from_receipt = False
    out = {}
    if gate:
        for r in (gate.get('states') or gate.get('rows') or []):
            st = r.get('state') or r.get('id')
            if not st:
                continue
            v = str(r.get('verdict') or r.get('status') or '').upper()
            if v in ('N/A', 'NA', 'BLOCKED', 'NOT_COMPARABLE'):
                labels = []
                for reason in r.get('reasons') or []:
                    if not isinstance(reason, dict):
                        continue
                    code = reason.get('code')
                    label = reason.get('label') or code
                    if code in ('SOURCE_BLANK', 'TARGET_BLANK') and st.endswith('#after'):
                        end, name = ('source', '源端') if code == 'SOURCE_BLANK' else ('target', '目标端')
                        side = r.get(end) or {}
                        if side.get('readable') and side.get('colors'):
                            label = f"{name}截图未通过非空判定（色数 {side['colors']}，标准差 {side.get('std')}）。请对照过程录屏"
                    labels.append(label)
                out[st] = [label for label in labels if label] or [r.get('reason') or r.get('na') or '门禁判 N/A']
            else:
                out[st] = []
        from_receipt = bool(out)
    if from_receipt:
        return out, True
    pt = inpt.paths
    p = L.live_params(inpt.cfg)
    caprow = {e: {r['fixtureId']: r for r in ((inpt.caps.get(e) or {}).get('rows') or [])}
              for e in ('source', 'target')}
    min_colors = p['compareMinColors']

    def png_reasons(nm, path):
        st = L.img_stats(path, p) if os.path.exists(str(path)) else None
        if not st or st.get('size') is None:
            return [f'{nm}截图缺失']
        rs = []
        if not st['nonBlank']:
            rs.append(f'{nm}空白')
        if st['colors'] < min_colors:
            rs.append(f'{nm}低色数({st["colors"]})')
        return rs

    fids = sorted(set(list(caprow['source'].keys()) + list(caprow['target'].keys())))
    for fid in fids:
        cs, ct = caprow['source'].get(fid) or {}, caprow['target'].get(fid) or {}
        reasons = []
        if not cs.get('nonBlank'):
            reasons.append('源端空白/缺失')
        if not ct.get('nonBlank'):
            reasons.append('目标端空白/缺失')
        if not cs.get('fixtureBound'):
            reasons.append('源端 FIXTURE_BOUND 缺失')
        if not ct.get('fixtureBound'):
            reasons.append('目标端 FIXTURE_BOUND 缺失')
        if cs.get('size') and ct.get('size') and cs['size'] != ct['size']:
            reasons.append('截图尺寸不一致')
        if min(cs.get('colors') or 0, ct.get('colors') or 0) < min_colors \
                and cs.get('colors') and ct.get('colors'):
            reasons.append('低色数（内容信息不足）')
        out[fid] = reasons
        aft = reasons + png_reasons('源端after', os.path.join(pt.end_dir('source'),
                                                              fid + '#after.png')) \
            + png_reasons('目标端after', os.path.join(pt.end_dir('target'), fid + '#after.png'))
        out[fid + '#after'] = aft
    for st in inpt.state_list():
        sname = st['state']
        if sname in out:
            continue
        pa = os.path.join(pt.end_dir('source'), sname + '.png')
        pb = os.path.join(pt.end_dir('target'), sname + '.png')
        if os.path.exists(pa) or os.path.exists(pb):
            out[sname] = (png_reasons('源端', pa) + png_reasons('目标端', pb)
                          + ([] if (os.path.exists(pa) and os.path.exists(pb)) else ['单端缺失']))
        else:
            out[sname] = ['未采集']
    return out, False


# ---------------- 四列 ----------------
def cmp4(inpt, pa, pb, w=300, head='', caps=None, note_missing='双端截图缺失（N/A，如实披露）', boxes=None, crop_note=None):
    caps = caps or (f'① 源端 {inpt.end_labels["source"]}', f'② 目标端 {inpt.end_labels["target"]}',
                    '③ 差异热力图（|Δ灰度|×3；黑=一致，亮黄=差异大）',
                    '④ 叠加（源端底层 / 目标端蒙板；按住黄线拖动）')
    cropped = bool(boxes and _valid_box(boxes[0]) and _valid_box(boxes[1]))
    r = pair_imgs(pa, pb, w, boxes=boxes)
    if not r:
        return f'<div class="ic">{esc(head)}<div class="na">{esc(note_missing)}</div></div>'
    a, b, wd, ht = r
    heat = heat_b64(pa, pb, w=wd, ht=ht, boxes=boxes)
    head_html = f'<div class="cmp4-meta">{esc(head)}</div>' if head else ''
    if cropped:
        ba, bb = boxes
        if ba == bb:      # scoreAlign=union / diff-bbox：双端同一坐标的同一比较框
            label = crop_note or '主体裁剪计分区（cropTo=subject-bbox · 双端同一比较区间，与像素分同区）'
            head_html += ('<div class="cmp4-meta small">%s：'
                          '双端同一区间 [x,y,w,h]=[%s,%s,%s,%s]（scoreAlign=%s，已剔除状态栏）</div>'
                          % (esc(label), ba['x'], ba['y'], ba['w'], ba['h'],
                             EL.crop_cfg(inpt.cfg).get('scoreAlign') or 'own'))
        else:
            label = crop_note or '主体裁剪计分区（cropTo=subject-bbox · scoreAlign=own，与像素分同区）'
            head_html += ('<div class="cmp4-meta small">%s：'
                          '源 [%s,%s,%s,%s] / 目标 [%s,%s,%s,%s]；白边=另一端主体外延，非内容缺失</div>'
                          % (esc(label), ba['x'], ba['y'], ba['w'], ba['h'], bb['x'], bb['y'], bb['w'], bb['h']))
    # 裁剪前原图（源/目标全帧）file:// 链接 + 完整路径，备佐证查询（点击打开原始截图）
    apa, apb = os.path.abspath(str(pa)), os.path.abspath(str(pb))
    head_html += ('<div class="cmp4-meta small">原图（裁剪前全帧·佐证）：'
                  '<a class="mono" href="file://%s" target="_blank" rel="noopener">%s</a>'
                  ' · <a class="mono" href="file://%s" target="_blank" rel="noopener">%s</a></div>'
                  % (quote(apa, safe='/'), esc(apa), quote(apb, safe='/'), esc(apb)))
    heat_html = (f'<img src="{heat}" alt="差异热力图">' if heat
                 else '<div class="na">热力图 N/A</div>')
    return f'''
<div class="cmp4-wrap">
  {head_html}
  <div class="cmp4">
    <div class="cmp4-col"><div class="cmp4-cap">{esc(caps[0])}</div><img src="{_b64(a, 72)}" alt="source"></div>
    <div class="cmp4-col"><div class="cmp4-cap">{esc(caps[1])}</div><img src="{_b64(b, 72)}" alt="target"></div>
    <div class="cmp4-col"><div class="cmp4-cap">{esc(caps[2])}</div>{heat_html}</div>
    <div class="cmp4-col"><div class="cmp4-cap">{esc(caps[3])}</div>
      <div class="ov-stage" style="aspect-ratio:{wd} / {ht}" onpointerdown="mdeOv(this,event)">
        <img class="ov-a" src="" alt="source"><img class="ov-b" src="" alt="target" style="clip-path:inset(0 0 0 50%)">
        <div class="ov-line" style="left:50%"></div>
        <span class="ov-chip left">源端</span><span class="ov-chip right">目标端</span>
        <span class="ov-pos">分割 50%</span>
      </div>
    </div>
  </div>
</div>'''


# ---------------- 主渲染 ----------------
def build(cfg_path, out_path=None, max_cmp=0, max_map_rows=0):
    cfg = L.load_json(cfg_path)
    inpt = Inputs(cfg, cfg_path)
    _pm_thr, _refs, _pixel_formula = PS.report_policy(cfg, inpt.px, inpt.ui_scores)
    AP.verify(cfg, inpt.ocr)
    pt = inpt.paths
    states = inpt.state_list()
    pxrow = {r.get('state'): r for r in (inpt.px.get('perState') or [])}
    dmrow = {r.get('state'): r for r in (inpt.dm.get('perState') or [])}
    uisc = {r.get('scenarioId'): r for r in (inpt.ui_scores.get('perScenario') or [])}
    caprow = {e: {r['fixtureId']: r for r in ((inpt.caps.get(e) or {}).get('rows') or [])}
              for e in ('source', 'target')}
    ivarow = {e: {r['fixtureId']: r for r in ((inpt.iva.get(e) or {}).get('rows') or [])}
              for e in ('source', 'target')}
    ivmap = inpt.interactivity.get('byFixture') or {}
    CMP, cmp_from_gate = comparability(inpt)

    def cmp_ok(st):
        return len(CMP.get(st, ['未采集'])) == 0

    def cmp_why(st):
        return CMP.get(st) or ['未采集']

    def sp_of(st):
        r = uisc.get(st)
        if not cmp_ok(st):
            return None
        if r and 'S_pixel' in r:
            return r['S_pixel']
        return s_pixel_from_row(pxrow.get(st), cfg)

    def dom_txt(st):
        r = dmrow.get(st)
        if not cmp_ok(st):
            head = na('DOM N/A（不可比，不评分）')
            if r and r.get('domComposite') is not None:
                head += (' <span class="pill">诊断参考（不参与验收）</span> nodeCountRatio <b>%s</b> · '
                         'roleParity <b>%s</b> · depthF1 <b>%s</b> · 同角色布局匹配率 <b>%s</b> · '
                         'composite <b>%s</b>' % (fmt(r.get('nodeCountRatio'), 4),
                                                  fmt(r.get('roleParity'), 4),
                                                  fmt(r.get('depthProfileF1'), 4),
                                                  fmt(r.get('boundsIoUMean'), 4),
                                                  fmt(r.get('domComposite'), 4)))
            return head
        if not r:
            return na('DOM N/A')
        if r.get('na'):
            return na(f'DOM N/A（{r["na"]}）')
        nc = r.get('nodeCount') or {}
        return ('nodeCountRatio <b>%s</b> · roleParity <b>%s</b> · depthF1 <b>%s</b> · '
                'textDomF1 <b>%s</b> · 同角色布局匹配率 <b>%s</b> · composite <b>%s</b>'
                '（节点 %s/%s）' % tuple(fmt(x, 4) for x in (
                    r.get('nodeCountRatio'), r.get('roleParity'), r.get('depthProfileF1'),
                    r.get('textDomF1'), r.get('boundsIoUMean'), r.get('domComposite'),
                    (nc.get('a') if isinstance(nc, dict) else '—'),
                    (nc.get('b') if isinstance(nc, dict) else '—'))))

    def px_txt(st):
        r = pxrow.get(st)
        if not cmp_ok(st):
            head = na('像素 N/A（不可比：%s）' % '；'.join(cmp_why(st))[:80])
            if r and r.get('ssim') is not None:
                head += (' <span class="pill">诊断参考（不参与验收）</span> SSIM <b>%s</b> · '
                         'MSE <b>%s</b> · PSNR <b>%s</b> · Edge <b>%s</b> · MAE <b>%s</b>' % (
                             fmt(r.get('ssim'), 4), fmt(r.get('mse'), 1), fmt(r.get('psnr'), 2),
                             fmt(r.get('edgeSsim'), 4), fmt(r.get('mae'), 2)))
            return head
        if not r or r.get('ssim') is None:
            return na('像素 N/A（指标缺失）')
        sd = (r.get('crop') or {}).get('subjectDelta')
        sd_txt = ''
        if sd:
            _m = max(abs(sd[k]) for k in ('dx', 'dy', 'dw', 'dh'))
            sd_txt = (' · 主体框 Δ(位置 %+d,%+d · 尺寸 %+d,%+d)%s'
                      % (sd['dx'], sd['dy'], sd['dw'], sd['dh'],
                         (' <span class="pill">不计入分数</span>' if _m > 4 else '')
                         if str(EL.crop_cfg(cfg).get('scoreAlign') or 'own') == 'own'
                         else ' <span class="pill">计入像素分</span>' if _m > 0 else ''))
        if (r.get('crop') or {}).get('mode') == 'own-boxes':
            sd_txt += ' · 像素分在主体框对齐交集上计算'
        if len((r.get('crop') or {}).get('perBox') or []) > 1:
            sd_txt += ' · 多框分别取最低 SSIM 与最低 S_pixel，二者可能来自不同区域'
        pm = r.get('pixelmatch') or {}
        pm_txt = ''
        if pm:
            pm_txt = ' · PixelMatch ratio <b>%s</b>（%s/%s，aa %s）%s' % (
                fmt(pm.get('ratio'), 4), fmt(pm.get('diffPixels')), fmt(pm.get('checkedPixels')),
                fmt(pm.get('aaIgnored')),
                ' · 判定 <b>%s</b>（%s）' % (r.get('verdict'), r.get('verdictRule'))
                if r.get('verdict') else '')
        return ('SSIM <b>%s</b> · MSE <b>%s</b> · PSNR <b>%s</b> · LPIPS <b>%s</b> · '
                'S_pixel <b>%s</b>%s%s' % (fmt(r.get('ssim'), 4), fmt(r.get('mse'), 1),
                                           fmt(r.get('psnr'), 2), fmt(r.get('lpips'), 4),
                                           fmt(sp_of(st), 4), pm_txt, sd_txt))

    fixtures_meta = {f.get('id'): f for f in (inpt.manifest.get('fixtures') or [])}
    stmeta = {s['state']: s for s in states}

    def boxes_for(st):
        """四列缩略图裁剪区 = 像素计分区（row.crop.boxes=[源框,目标框]）。
        page 态：全屏整幅对照（pageCrop=full-screen 默认，与计分同口径——不裁内容带/
        主体框，状态栏等 OS chrome 如实入图；row.crop.mode=page-full-frame 亦为全屏；
        pageCrop=content-band 旧口径保留内容带裁剪）；非页面取自身主体框，
        缺框回退整图（不虚构裁剪）。
        scoreAlign=union 时像素计分区是双端同一坐标的并集框（row.crop.box）：缩略图两端用同一个框。"""
        sm = stmeta.get(st) or {}
        fid = st.replace('#after', '')
        unit = sm.get('unit') or (fixtures_meta.get(fid) or {}).get('unit')
        if unit == 'page' or st.startswith('page-'):
            _mode = ((pxrow.get(st) or {}).get('crop') or {}).get('mode')
            if _mode == 'page-full-frame':
                return None                    # 计分 = 全屏 → 展示 = 全屏（同口径）
            if str(EL.crop_cfg(cfg).get('pageCrop') or 'full-screen') != 'content-band' \
                    and not (pxrow.get(st) or {}).get('crop'):
                return None                    # 新口径默认 & 无旧行级计分证据 → 全屏
            cb = ((pxrow.get(st) or {}).get('crop') or {}).get('contentBand')
            if not cb:
                bs = {e: (caprow[e].get(fid) or {}).get('contentBand')
                      for e in ('source', 'target')}
                cb = EL.bands_intersection(bs)
            if cb:
                size = ((caprow['source'].get(fid) or {}).get('size')
                        or (caprow['target'].get(fid) or {}).get('size')
                        or (cfg.get('capture') or {}).get('viewport'))
                if not size:
                    return None
                wd = int(size.split('x')[0])
                bx = {'x': 0, 'y': int(cb[0]), 'w': wd, 'h': int(cb[1]) - int(cb[0])}
                return (bx, bx)
            return None
        if str(EL.crop_cfg(cfg).get('scoreAlign') or 'own') in ('union', 'diff-bbox'):
            _cb = (pxrow.get(st) or {}).get('crop') or {}
            if _cb.get('mode') in ('subject-bbox', 'diff-bbox') and _valid_box(_cb.get('box')):
                _u = dict(_cb['box'])
                return (_u, _u)
        bx = ((pxrow.get(st) or {}).get('crop') or {}).get('boxes')
        if isinstance(bx, (list, tuple)) and len(bx) == 2 and _valid_box(bx[0]) and _valid_box(bx[1]):
            return (bx[0], bx[1])
        sa = (caprow['source'].get(fid) or {}).get('subjectBox')
        sb = (caprow['target'].get(fid) or {}).get('subjectBox')
        if _valid_box(sa) and _valid_box(sb):
            return (sa, sb)
        return None

    # ---- 统计 ----
    nonpage = [s for s in states if s.get('unit') != 'page' and not s['state'].startswith('page-')]
    statics = [s for s in states if s.get('phase', 'static') == 'static']
    inter_fids = sorted({s['state'].replace('#after', '') for s in states if s.get('interactive')}
                        | {f for f, v in ivmap.items() if v == 'interactive'})
    px_all = [r for r in (inpt.px.get('perState') or []) if r.get('ssim') is not None]
    px_cmp = [r for r in px_all if cmp_ok(r['state'])]
    # KPI 均值口径 = 可比静态态（含页面）；#after 的像素证据归交互层（B.3/S_state），不双计
    px_kpi = [r for r in px_cmp if not str(r['state']).endswith('#after')]
    ssims = [r['ssim'] for r in px_kpi]
    lp = [r['lpips'] for r in px_kpi if r.get('lpips') is not None]
    dmc = [r['domComposite'] for r in (inpt.dm.get('perState') or [])
           if r.get('domComposite') is not None and cmp_ok(r['state'])
           and not str(r['state']).endswith('#after')]
    both_bound = [f for f in caprow['source']
                  if (caprow['source'].get(f) or {}).get('fixtureBound')
                  and (caprow['target'].get(f) or {}).get('fixtureBound')]
    dual_render = [f for f in caprow['source']
                   if (caprow['source'].get(f) or {}).get('nonBlank')
                   and (caprow['target'].get(f) or {}).get('nonBlank')
                   and min(caprow['source'][f].get('colors', 0),
                           caprow['target'][f].get('colors', 0)) >= L.DEFAULTS['compareMinColors']]
    has_visual = [f for f in caprow['source']
                  if (caprow['source'].get(f) or {}).get('nonBlank')
                  and (caprow['target'].get(f) or {}).get('nonBlank')]
    blank_fids = [f for f in caprow['source'] if f not in has_visual]
    lowcolor = [f for f in has_visual if f not in dual_render]
    render_basis = ('capture-manifest 整图实测（双端 nonBlank ∧ colors≥%s）' % L.DEFAULTS['compareMinColors'])
    other_na = []
    # 口径统一：可计分门禁回执在场时，「双端正确 render / 低信息量 / 空白」直接取门禁结论
    # （主体裁剪口径），不再用整图色数另算一套——同一份报告里两处读数必须来自同一判据。
    gate_rows = {r.get('state'): r for r in ((inpt.gates.get('comparability-gate') or {}).get('rows') or [])}
    import page_evidence
    page_diag = page_evidence.diagnostics(gate_rows.values())
    page_checks = (cfg.get('comparabilityGate') or {}).get('pageChecks')
    scored_pages = [r['state'] for r in px_kpi if gate_rows.get(r['state'], {}).get('kind') == 'page']
    if cmp_from_gate and gate_rows:
        _codes = lambda fid: {x.get('code') for x in ((gate_rows.get(fid) or {}).get('reasons') or [])}
        _src = list(caprow['source'])
        blank_fids = [f for f in _src if _codes(f) & {'SOURCE_BLANK', 'TARGET_BLANK'}]
        lowcolor = [f for f in _src if f not in blank_fids and _codes(f) & {'SOURCE_LOW_INFO', 'TARGET_LOW_INFO'}]
        # 「正确 render」= 门禁的渲染判据（非空白 ∧ 信息充分）；门禁另有绑定/尺寸/动画等与渲染无关的 N/A 原因，单列
        has_visual = [f for f in _src if f not in blank_fids]
        dual_render = [f for f in has_visual if f not in lowcolor
                       and (gate_rows.get(f, {}).get('kind') != 'page' or cmp_ok(f))]
        other_na = [f for f in _src if f not in blank_fids and f not in lowcolor
                    and (gate_rows.get(f) or {}).get('verdict') != 'COMPARABLE']
        render_basis = ('comparability-gate 回执，页面按整图与配置的页面特征核验' if page_checks
                        else 'comparability-gate 回执（主体裁剪口径：各端自身主体框内非空白且色数达阈值）')

    def ia_qualified(fid):
        for e in ('source', 'target'):
            r = ivarow[e].get(fid) or {}
            c = caprow[e].get(fid) or {}
            if not (r.get('fourImages') and r.get('treeAfterOk') and r.get('eventTriggeredCount')
                    and c.get('fixtureBound') and c.get('treeOk')):
                return False
        return True

    def ia_identity(fid):
        _after = (fixtures_meta.get(fid) or {}).get('after')
        exp = (_after if isinstance(_after, dict) else {}).get('afterInputSha256')
        af = os.path.join(pt.after, fid + '.json')
        if not exp and os.path.exists(af):
            exp = (L.load_json(af) or {}).get('afterInputSha256')
        if not exp:
            return None
        for e in ('source', 'target'):
            if exp not in ((ivarow[e].get(fid) or {}).get('afterInputSha256s') or []):
                return False
        return True

    _vrows = inpt.video.get('perState') or []
    # Hook recordings live next to screenshots. Show them once in B.3.2,
    # including when the same fixture also appears in the legacy B.3 list.
    _recorded_pairs = {row['state'] for row in _vrows
                       if all(os.path.isfile(os.path.join(pt.end_dir(e), row['state'] + '.mp4'))
                              for e in ('source', 'target'))}

    if cfg.get('offlineVideo'):
        lookup = {v:k for k,v in cfg['offlineVideo']['pageToVideo'].items()}
        _recorded_pairs = {lookup[st] for st in _recorded_pairs}

    def interaction_video_files(fid):
        """交互录屏双端 mp4 路径（GESTURE-RECORD-v1：ends/interaction/<fid>/<end>.mp4）。
        返回 {end: {'abs','rel','size','ok','na'}}；rel 优先取交互清单回执的 video 字段。"""
        out = {}
        for e in ('source', 'target'):
            row = ivarow[e].get(fid) or {}
            p = os.path.join(pt.interaction_dir(), fid, e + '.mp4')
            ok = os.path.exists(p) and os.path.getsize(p) > 2048
            out[e] = {'abs': p,
                      'rel': row.get('video') or 'ends/interaction/%s/%s.mp4' % (fid, e),
                      'size': os.path.getsize(p) if ok else 0,
                      'ok': ok, 'na': row.get('videoNA')}
        return out

    def _interaction_video_note(fid):
        """B.2 交互卡片的录屏留档披露（不内嵌）：双端 mp4 路径 / 录屏失败 / 未开录屏。"""
        if fid in _recorded_pairs:
            return '双端交互录屏与步骤指标见 B.3.2'
        vs = interaction_video_files(fid)
        if vs['source']['ok'] or vs['target']['ok']:
            parts = []
            for e in ('source', 'target'):
                v = vs[e]
                if v['ok']:
                    parts.append('%s端 <span class="mono small">%s（%s）</span>'
                                 % ('源' if e == 'source' else '目标', esc(v['rel']), _mb(v['size'])))
                else:
                    parts.append('%s端 %s' % ('源' if e == 'source' else '目标',
                                             esc(str(v['na'] or 'mp4 缺失'))))
            return ('录屏视频不内嵌 B.2（仅截图对比）· mp4 留档：%s · 内嵌视频见 B.3'
                    % ' · '.join(parts))
        _na = vs['source']['na'] or vs['target']['na']
        if _na:
            return ('录屏视频不内嵌 B.2（仅截图对比）· 录屏缺失：%s（交互证据不因录屏缺失作废）'
                    % esc(str(_na)))
        if cfg.get('offlineVideo'):
            return '此页只有前后截图，过程录屏未采集。'
        return ('录屏视频不内嵌 B.2（仅截图对比）· 本轮未开启交互录屏'
                '（liveCapture.interaction.record），交互证据为四图协议')

    qual = [f for f in inter_fids if ia_qualified(f)]
    ident = [f for f in inter_fids if ia_identity(f) is True]
    S_EVT = {}
    _official_evt = {r.get('scenarioId'): r.get('S_state')
                     for r in (inpt.ui_scores.get('perScenario') or [])
                     if isinstance(r.get('S_state'), (int, float))}
    # 官方评分（ui_scores）有事件值时以官方为准；内联复算仅在该轮完全没有官方事件值时兜底，
    # 避免同一报告里 KPI 与 C.2 出现两套均值（官方 N/A 的事件不被内联值冒充）
    _official_any = bool(_official_evt)
    for fid in inter_fids:
        if not cmp_ok(fid + '#after'):
            continue
        if fid in _official_evt:
            S_EVT[fid] = _official_evt[fid]
        elif not _official_any and fid not in uisc:
            paths4 = [os.path.join(pt.interaction_dir(), fid, 'target-%s.png' % k)
                      for k in ('before_a', 'after_a', 'before_b', 'after_b')]
            if all(os.path.exists(x) for x in paths4):
                v = event_ui_from_imgs(paths4, cfg)
                if v is not None:
                    S_EVT[fid] = round(float(v), 5) if not isinstance(v, dict) else v.get('eventUi')
    scored_n = len(px_cmp)
    na_n = len(states) - len([s for s in states if cmp_ok(s['state'])])

    # ---- KPI（两行 · 可配置：report.kpi 按序列出 id 挑选/排序，支持 {id,label,hint,row} 覆写） ----
    def kc(k, v, h, cls=''):
        return (f'<div class="kpi-c"><div class="k">{esc(k)}</div>'
                f'<div class="v">{v}</div><div class="h">{h}</div></div>')
    gates = inpt.gates
    sag = gates.get('start-alignment-gate') or {}
    tgg = gates.get('target-source-gate') or {}
    rf = gates.get('render-fidelity') or {}
    pmr = [r['pixelmatch']['ratio'] for r in px_kpi if r.get('pixelmatch')]
    vdc = {v: sum(1 for r in px_cmp if r.get('verdict') == v) for v in ('PASS', 'WARN', 'FAIL')}
    # 判定阈值展示与 pixel_metrics 同源（config thresholds.* 覆盖，缺省=技能默认
    # warn 0.005 / fail 0.008 / ssim 0.95）：展示引用配置实际值，不硬编码文案。
    _pm_warn = _pm_thr['pixelmatchWarnRatio']
    _pm_fail = _pm_thr['pixelmatchFailRatio']
    _pm_ssim = _pm_thr['ssim']
    unit_counts = {}
    for s in statics:                             # 与 B.2/对账同源：只计静态状态（#after 嵌于 fixture，不单独计桶）
        _cu = canon_unit(s.get('unit', 'component'))
        unit_counts[_cu] = unit_counts.get(_cu, 0) + 1
    for _b in UNIT_BUCKETS:                       # 固定四桶全展示（0 也显示：分类明确、不缺桶）
        unit_counts.setdefault(_b, 0)
    # card 桶 = card + component（固定归并口径）；被并入的 component 数单独记下，在卡片提示里如实说明
    unit_counts['_raw_component'] = sum(1 for s in statics
                                        if str(s.get('unit') or '').strip().lower() == 'component')
    sp_vals = [x for x in (sp_of(r['state']) for r in px_kpi) if x is not None]
    sst_vals = [r.get('S_state') for r in (inpt.ui_scores.get('perScenario') or [])
                if isinstance(r.get('S_state'), (int, float))] \
        or [v for v in S_EVT.values() if v is not None]
    evt_vals = []
    for _r in (inpt.ui_scores.get('perScenario') or []):
        _ev = _r.get('eventUi')
        if isinstance(_ev, (int, float)):
            evt_vals.append(_ev)
        elif isinstance(_ev, list):            # ui_scores 逐事件列表：每项 {event, eventUi, …}
            evt_vals += [e.get('eventUi') for e in _ev
                         if isinstance(e, dict) and isinstance(e.get('eventUi'), (int, float))]
    evt_vals = evt_vals or sst_vals
    _ocr_c = (inpt.ocr.get('summary') or {}).get('composite')
    ocr_mean = _ocr_c.get('mean') if isinstance(_ocr_c, dict) else _ocr_c
    video_summary = inpt.video.get('summary') or {}
    video_version = video_summary.get('scoringVersion', video_scoring.V1)
    video_formula = video_scoring.FORMULAS[video_version] if video_summary else '本轮未生成录屏指标'
    _vid_c = video_summary.get('videoComposite')
    vid_mean = _vid_c.get('mean') if isinstance(_vid_c, dict) else _vid_c
    diag_v = [r['ssim'] for r in px_all if r.get('ssim') is not None]
    ddom_v = [r['domComposite'] for r in (inpt.dm.get('perState') or [])
              if r.get('domComposite') is not None]
    _ug = gates.get('ui-analysis-gate') or {}
    _cfs = (inpt.code_fid.get('summary') or {})

    def mean_v(vals, nd=4):
        return fmt(statistics.mean(vals), nd) if vals else None

    registry = {}

    def reg(idx, row, fn, legend=None):
        """注册 KPI 卡：fn → (label, value, card_hint)；card_hint 只给含义（不含计算公式，
        公式/口径写在 legend，仅进「看板指标口径」图例——两处分工，避免卡片堆公式）。"""
        registry[idx] = (row, fn, legend)

    # —— 样本统计行（场景 / 组件 / 可比对 / 达标判定） ——
    reg('states', 'sample', lambda: ('状态分母', len(states), 'stateMatrix 优先，未列入的清单单元按同一规则派生计入；页面级单列'))
    _frozen_n = sum(1 for f in fixtures_meta.values() if f.get('standard') == 'frozen')
    reg('fixtures', 'sample', lambda: (
        'fixture', len(fixtures_meta),
        'frozen %s / 非冻结 %s（合成/组件不读数据/常量等）' % (_frozen_n, len(fixtures_meta) - _frozen_n)))
    reg('units', 'sample', lambda: (
        '单元分布（类型四桶）',
        '<div class="uv">%s</div>' % ''.join(
            '<span><b>%s</b>%s</span>' % (esc(k), unit_counts[k]) for k in UNIT_BUCKETS),
        '按固定四桶统计静态状态数（0 也列）%s；口径见图例' % (
            '' if not unit_counts['_raw_component'] else
            '；card 桶含 component %d' % unit_counts['_raw_component'])),
        legend='固定四桶：component→card · floor/floorsub→group · page 独立 · 其余入「未归类」兜底；'
               '四桶合计 = 静态状态分母（完整覆盖、不丢状态）；逐类型计数，为 0 也展示。')
    reg('bound', 'sample', lambda: (
        '双端绑定 FIXTURE_BOUND', '%s/%s' % (len(both_bound), len(caprow['source'] or [])),
        'capture-manifest 实测'))
    reg('comparable', 'sample', lambda: (
        '基础页面已计分 / 计划', '%s / %s' % (len(scored_pages), page_diag['total']),
        '低色彩核验通过 %s 项，交互后截图单列' % len(page_diag['lowInfoVerified'])) if page_checks else (
        '可比对（计分）/ 不可比', '%s / %s' % (len(states) - na_n, na_n),
        '来源：%s' % ('comparability-gate 回执' if cmp_from_gate else '报告内联复算（与门禁同规则）')))
    rf12 = (rf.get('dualEndCorrectRender') or {}) if rf else {}
    _dr_official = isinstance(rf12.get('count'), int) and isinstance(rf12.get('total'), int)
    reg('dual_render', 'sample', lambda: (
        '双端正确 render',
        ('%s/%s' % (rf12.get('count'), rf12.get('total')) if _dr_official
         else '%s/%s' % (len(dual_render), len(caprow['source'] or []))),
        ('render-fidelity 回执（G12：主体框内非空白 ∧ 信息量阈值 ∧ 双端稳定干净渲染）' if _dr_official
         else render_basis)
        + ('。页面诊断单列' if page_checks else
           '；已采口径（双端 nonBlank ∧ 整图色数）%s/%s' % (len(dual_render), len(caprow['source'] or [])))))
    rf13k = rf.get('interactionValidationSamples') or {}
    _ia_official = isinstance(rf13k.get('count'), int) and isinstance(rf13k.get('total'), int)
    reg('ia_samples', 'sample', lambda: (
        '合格交互样本',
        ('%s/%s' % (rf13k.get('count'), rf13k.get('total')) if _ia_official
         else '%s/%s' % (len(qual), len(inter_fids))),
        ('render-fidelity 回执（G13：四图+双树+双端事件回执+FIXTURE_BOUND ∧ 基态双端稳定干净渲染'
         ' ∧ 源端交互可观测变化〔interaction-effect-v1：Δpixel/ΔDOM/Δdata 任一；纯埋点声明'
         ' tracking-only + 回执佐证豁免〕）'
         if _ia_official else '四图+双树+事件回执+FIXTURE_BOUND（本地复算·render-fidelity 回执缺，'
         '交互有效性判据未经 G13）')))
    reg('verdict', 'sample', lambda: (
        '判定分布（PASS/WARN/FAIL）', '%s / %s / %s' % (vdc['PASS'], vdc['WARN'], vdc['FAIL']),
        '差异像素比 + 结构相似性联合判定（含交互后判定对）；未判定态 = N/A 留分母'),
        legend=('逐状态判定规则 P1–P5（阈值取自 eval-config thresholds.*，与 pixel_metrics 同源）：'
                'ratio==0→PASS（P1，感知无差异）；ratio≥%s→FAIL（P2）；%s≤ratio<%s 且 SSIM<%s→FAIL'
                '（P3，伴随结构异常）；%s≤ratio<%s 且 SSIM≥%s→WARN（P4）；ratio<%s→PASS（P5，阈值内噪声）。'
                % (fmt(_pm_fail), fmt(_pm_warn), fmt(_pm_fail), fmt(_pm_ssim),
                   fmt(_pm_warn), fmt(_pm_fail), fmt(_pm_ssim),
                   fmt(_pm_warn))))
    reg('start_cal', 'sample', lambda: (
        '起点校准残余', '%s px' % fmt(inpt.cal_receipt.get('residualMaxPx')),
        '阈值 %s px · padRevision %s · provenance=%s' % (
            fmt(inpt.cal_receipt.get('thresholdPx')), fmt(inpt.cal.get('padRevision')),
            esc(inpt.cal_receipt.get('provenance') or '—'))))
    reg('gates', 'sample', lambda: (
        '门禁（SA / G）', '%s / %s' % (sag.get('verdict') or na('未运行'), tgg.get('verdict') or na('未运行')),
        'start_alignment_gate.py · target_source_gate.py'))
    reg('open_issues', 'sample', lambda: (
        '未解决问题', '<a href="#issues">__OPEN_ISSUES_N__ 项</a>',
        '空白/低色数/不合格交互/通道缺失逐项；数量 = E 区条目数，点击直达'))
    reg('mode', 'sample', lambda: ('模式', '空轮（shell）', '无实拍证据、无 S0 产物：全分母 N/A 留证'))
    reg('static_mode', 'sample', lambda: ('模式', '静态诊断轮', 'S0 + 代码级诊断分；无当轮双端实拍'))
    reg('s0_gate', 'sample', lambda: (
        'S0 gate', _ug.get('verdict') or na('未运行'), 'ui_analysis_gate.py A1–A9'))
    reg('src_components', 'sample', lambda: (
        '源组件 / in-scope', '%s / %s' % (
            len((inpt.analysis_summary.get('source') or {}).get('components') or []),
            len((inpt.analysis_summary.get('scope') or {}).get('inScope') or [])),
        'ui-analysis-summary.json'))
    reg('mapping_cov', 'sample', lambda: (
        '映射覆盖率', '%s%%' % (round(100 * len(inpt.analysis_summary.get('mapping') or [])
                              / max(1, len((inpt.analysis_summary.get('scope') or {}).get('inScope') or [])))),
        '每个 in-scope 源组件均有映射'))
    reg('pixel_na', 'sample', lambda: (
        '像素层计分 / N-A', '0 / %s' % len(states) if states else '—',
        '录制→冻结→回放链未建立（根因见 environment-probe / 未解决问题）'))
    # —— 像素 + DOM 指标行（卡片只给含义；计算公式见「看板指标口径」图例） ——
    reg('pixelmatch_ratio', 'metric', lambda: (
        'PixelMatch ratio 均值', mean_v(pmr, 4) or na('未采'),
        '差异像素占比（越小越一致）；判定规则见 B.1'),
        legend='PixelMatch ratio = diffPixels / checkedPixels（OKLab HyAB 色差 threshold ≤%s + '
               'Vysniauskas 2009 抗锯齿邻域探测豁免 aaIgnored）；越小越一致；逐状态判定 P1–P5。'
               % fmt(_pm_thr['pixelmatch']))
    reg('ssim_mean', 'metric', lambda: (
        'SSIM 均值（可比态）', mean_v(ssims) or na('未采'), '结构相似性均值（越高越像）；可比静态态含页面，#after 归交互层不双计'),
        legend='SSIM = gaussian 13×13 σ1.5 全分辨率灰度（pixel_metrics.py 正式口径）；'
               '阈值 >%s。' % fmt(_pm_ssim))
    reg('s_pixel', 'metric', lambda: (
        'S_pixel 均值（可比态）', mean_v(sp_vals) or na('未采'), '像素综合分（越高越还原）'),
        legend=f'S_pixel = {_pixel_formula}'
               '（n* 为 clamp 归一化；LPIPS 不可用时权重重分配并披露 renormalized）。')
    reg('event_ui', 'metric', lambda: (
        'eventUi 均值', mean_v(evt_vals) or na('未采'), '事件前后视觉等价分（逐有效事件）'),
        legend='eventUi = 0.5·afterSsim + 0.25·ΔmagParity + 0.25·ΔmapSsim'
               '（before/after 四图四树；刷新 / 下拉 / scroll）。')
    reg('s_state', 'metric', lambda: (
        'S_state 均值', mean_v(sst_vals) or na('未采'),
        '事件状态层均值；无有效事件 N/A 不默认 1.0'),
        legend='S_state = mean(eventUi over 有效事件)；S_pixel_state = S_pixel × S_state'
               '（乘积；无有效事件 N/A）。')
    reg('dom_composite', 'metric', lambda: (
        'domComposite 均值', mean_v(dmc) or na('未采'), 'DOM 树结构一致性综合（结构诊断）；可比静态态含页面，#after 不双计'),
        legend='domComposite = 0.2·nodeCountRatio + 0.3·roleParity + 0.2·depthProfileF1 + '
               '0.3·同角色布局匹配率（dom_metrics.py 树通道）。')
    reg('video_composite', 'metric', lambda: (
        'videoComposite 均值', fmt(vid_mean, 4) if vid_mean is not None else na('未采'),
        video_version + ' · 详见 B.3.2'),
        legend=video_formula)
    reg('ocr_composite', 'metric', lambda: (
        'OCR 结构层综合分', fmt(ocr_mean, 4) if ocr_mean is not None else na('未采'),
        'OCR 文本/布局/交互综合（越低分说明结构差异越大）'),
        legend='OCR 结构层综合分 = 0.3·ssim + 0.25·dom + 0.25·layout + 0.2·interaction'
               '（compute_metrics.py；双端同一 OCR 引擎同法测量）。')
    reg('lpips_mean', 'metric', lambda: (
        'LPIPS 均值', mean_v(lp) or na('未采'), '深度特征感知距离（越低越像）'),
        legend='LPIPS(alex) 深度特征感知距离；阈值 <0.05；依赖不可用时记 N/A 并披露。')
    reg('diag_mean', 'metric', lambda: (
        '诊断均分（N/A 态，不参与验收）',
        'SSIM %s · DOM %s' % (fmt(statistics.mean(diag_v), 4) if diag_v else '—',
                              fmt(statistics.mean(ddom_v), 4) if ddom_v else '—'),
        '真实输入已算出的诊断值并列披露，不作验收结论'))
    reg('code_level', 'metric', lambda: (
        'codeLevel 均值', fmt(_cfs.get('codeLevelMean') if 'codeLevelMean' in _cfs
                              else (_cfs.get('codeLevel') or {}).get('mean'), 4) or na('未采'),
        '代码级诊断分（诊断轮），不冒充像素验收'))

    # —— 粒度三桶（component/card · floor/group · page）：SSIM + PixelMatch + DOM 分桶均值 + 判定分布 ——
    # 分类与 B.2 固定四桶同源（canon_unit）；均值口径与整体卡一致：可比静态态（含页面），
    # #after 归交互层不双计；未归类桶不计入三桶卡（含在整体均值内，卡片提示如实说明）。
    # 三指标 = 重点关注项（SSIM / PixelMatch ratio / DOM 综合分）+ 桶内 PASS/WARN/FAIL 判定分布。
    _state_bucket = {s['state']: canon_unit(s.get('unit')) for s in states}
    _bucket_ssims = {b: [r['ssim'] for r in px_kpi
                         if _state_bucket.get(r['state']) == b] for b in ('card', 'group', 'page')}
    _bucket_pmrs = {b: [(r.get('pixelmatch') or {}).get('ratio') for r in px_kpi
                        if _state_bucket.get(r['state']) == b
                        and (r.get('pixelmatch') or {}).get('ratio') is not None]
                    for b in ('card', 'group', 'page')}
    _bucket_doms = {b: [r['domComposite'] for r in (inpt.dm.get('perState') or [])
                        if r.get('domComposite') is not None and cmp_ok(r['state'])
                        and not str(r['state']).endswith('#after')
                        and _state_bucket.get(r['state']) == b]
                    for b in ('card', 'group', 'page')}
    _bucket_vdc = {b: {v: sum(1 for r in px_kpi if _state_bucket.get(r['state']) == b
                              and r.get('verdict') == v)
                       for v in ('PASS', 'WARN', 'FAIL')}
                   for b in ('card', 'group', 'page')}
    _bucket_na_n = sum(1 for s in statics if canon_unit(s.get('unit')) == '未归类')

    def _gran_card(bucket, label, comp_note):
        ss, pmr, dd = (_bucket_ssims.get(bucket) or [], _bucket_pmrs.get(bucket) or [],
                       _bucket_doms.get(bucket) or [])
        vd = _bucket_vdc.get(bucket) or {}
        n = len(ss) or len(dd)
        # n = 可比口径（均值分子，与整体卡同规则）；den = 分桶分母（与「单元分布（类型四桶）」
        # 同源 statics 计数）。两口径并示对账：差值 = 该桶 N/A/未判定态（留分母不冒充 0 分）。
        den = unit_counts.get(bucket, 0)
        if n == 0:
            return (label, '未采集', '该桶无可比静态态（分母 %d）· %s' % (den, comp_note))
        vline = 'SSIM %s<em>·</em>PM %s<em>·</em>DOM %s' % (
            mean_v(ss) or '—', mean_v(pmr) or '—', mean_v(dd) or '—')
        vline += ('<div class="vd">PASS %d · WARN %d · FAIL %d</div>'
                  % (vd.get('PASS', 0), vd.get('WARN', 0), vd.get('FAIL', 0)))
        return (label, vline,
                '%s · 可比 %d/%d' % (comp_note, n, den))

    reg('gran_card', 'gran', lambda: _gran_card(
        'card', '组件/卡片', 'component 归并'),
        legend='粒度分桶之一（component → card 归并，与 B.2 固定四桶同源分类器 canon_unit）：'
               '三指标 = 桶内可比静态态 SSIM 均值 / PixelMatch ratio 均值（差异像素占比，越小越一致）'
               '/ domComposite 均值，附桶内 PASS/WARN/FAIL 判定分布（判定规则 P1–P5）；'
               '与整体均值同分母规则（#after 不双计，N/A 不冒充 0 分）。'
               '卡内「可比 n/分母 d」两口径对账：n = 进均值的可比态数，d = 与「单元分布（类型四桶）」'
               '同源的分桶分母（差值 = 该桶 N/A/未判定态，留分母）。')
    reg('gran_group', 'gran', lambda: _gran_card(
        'group', '楼层/组合', 'floor/floorsub 归并'),
        legend='粒度分桶之二（floor/floorsub → group 归并，与 B.2 同源）：'
               '像素 = 桶内可比静态态 SSIM / PixelMatch ratio 均值，DOM = 同口径 domComposite 均值，'
               '附桶内判定分布。')
    reg('gran_page', 'gran', lambda: _gran_card(
        'page', '页面', '全屏口径'),
        legend='粒度分桶之三：page 态（全屏整幅对照，pageCrop=full-screen——不裁剪，'
               '状态栏等 OS chrome 如实入图入分）；'
               '像素 = 桶内可比静态态 SSIM / PixelMatch ratio 均值，DOM = 同口径 domComposite 均值，'
               '附桶内判定分布。'
               + ('' if not _bucket_na_n else
                  '未归类 %d 态不计入三桶卡（含在整体均值内）。' % _bucket_na_n))

    _metric_defaults = ['pixelmatch_ratio', 'ssim_mean', 's_pixel', 'event_ui', 's_state',
                        'dom_composite', 'gran_card', 'gran_group', 'gran_page',
                        'video_composite', 'ocr_composite']
    if cfg.get('offlineVideo') or (cfg.get('moduleUi') and _vrows):
        gs = [row['gestures'] for row in _vrows if row.get('gestures')]
        titles = [g['titles'] for g in gs if g.get('titles')]
        count = sum(g['planned'] for g in gs)
        changed = sum(g['bothChanged'] for g in gs)
        same = sum(t['matched'] for t in titles)
        measured = sum(t['measured'] for t in titles)
        available = (inpt.ui_scores.get('summary') or {}).get('videoScored',0)
        missing = (inpt.ui_scores.get('summary') or {}).get('videoNa',0)
        dynamic_coverage = ((inpt.ui_scores.get('summary') or {}).get('moduleUi') or {}).get('dynamic')
        if dynamic_coverage:
            available = dynamic_coverage['scored']
            missing = dynamic_coverage['total'] - available
        reg('recorded_pages','metric',lambda: ('交互页录屏覆盖',f'{available}/{available+missing}',
            '每页一次计权，见 B.3.2'),legend='有可计分录屏的交互页数 / 声明交互的页面数。')
        reg('changed_steps','metric',lambda: ('双端均变化',f'{changed}/{count}' if count else na('未采'),
            '页面发生变化不保证到达相同页面'),legend='达到画面变化阈值的双端配对步骤 / 有可用时间线的步骤。')
        reg('matching_titles','metric',lambda: ('OCR 步骤标题一致',f'{same}/{measured}' if measured else na('未采'),
            '仅统计配置了标题识别的步骤'),legend='标题一致的步骤 / 两端标题均可读的步骤。起始标题另列。')
        _metric_defaults.extend(['recorded_pages','changed_steps','matching_titles'])
    if inpt.mode == 'live-capture':
        default_ids = ['states', 'fixtures', 'units', 'comparable', 'dual_render',
                       'ia_samples', 'verdict', 'start_cal', 'gates'] + _metric_defaults
        if not px_cmp and px_all:
            default_ids.append('diag_mean')
        default_ids.append('open_issues')
    elif inpt.mode == 'static-diagnostic':
        default_ids = ['static_mode', 's0_gate', 'src_components', 'mapping_cov', 'pixel_na'] \
            + ['code_level'] + _metric_defaults
    else:
        default_ids = ['mode'] + _metric_defaults

    picks = []
    for it in ((cfg.get('report') or {}).get('kpi') or []):
        if isinstance(it, str):
            picks.append({'id': it})
        elif isinstance(it, dict) and it.get('id'):
            picks.append({'id': str(it.get('id')), 'label': it.get('label'),
                          'hint': it.get('hint'), 'row': it.get('row')})
    if not picks:
        picks = [{'id': i} for i in default_ids]

    sample_cards, metric_cards, gran_cards, legend_rows = [], [], [], []

    def gran_c(label, value, hint):
        """粒度分桶紧凑卡：label/值/hint 均小于普通 KPI 卡（CSS .gran-c），避免三桶撑臃总览。"""
        return ('<div class="gran-c"><div class="k">%s</div>'
                '<div class="v">%s</div><div class="h">%s</div></div>'
                % (esc(str(label)), value, esc(str(hint))))

    for pick in picks:
        entry = registry.get(pick['id'])
        if entry is None:
            metric_cards.append(kc('未知 KPI id「%s」' % esc(pick['id']), '—',
                                   'report.kpi 配置了未注册的 id（可用 id 见 report-modes.md）；'
                                   '警告卡不中断生成'))
            continue
        row, fn, legend_txt = entry
        row = pick.get('row') or row
        k, v, h = fn()
        if pick.get('label'):
            k = str(pick['label'])
        if pick.get('hint'):
            h = str(pick['hint'])
        legend_rows.append((pick['id'], k, legend_txt or h))
        if row == 'sample':
            sample_cards.append(kc(k, v, h))
        elif row == 'gran':
            gran_cards.append(gran_c(k, v, h))
        else:
            metric_cards.append(kc(k, v, h))

    def kpi_group(title, note, cards, grid_cls='kpi'):
        if not cards:
            return ''
        return ('<div class="kpi-grp"><div class="kpi-row-label">%s<small>%s</small></div>'
                '<div class="%s">%s</div></div>' % (esc(title), esc(note), grid_cls, ''.join(cards)))

    KPI = (kpi_group('样本统计', '场景 / 组件 / 可比对 / 达标判定', sample_cards)
           + kpi_group('像素 + DOM 指标', '均值口径 · 分母 = 可比静态态（含页面）· #after 归交互层不双计 · N/A 不冒充 0 分',
                       metric_cards)
           + kpi_group('粒度分桶（像素 + DOM）',
                       'component/card · floor/group · page · SSIM / PixelMatch / DOM 三指标 + 判定分布 · 与整体同口径 · 分桶构成见图例',
                       gran_cards, grid_cls='kpi gran'))
    # 看板指标口径图例（与 report.kpi 配置搭配：仅解释当前看板实际展示的卡片，未配置的不展示）
    module = (inpt.ui_scores.get('summary') or {}).get('moduleUi') if cfg.get('moduleUi') else None
    if cfg.get('moduleUi'):
        import module_ui
        expected = module_ui.score(inpt.ui_scores['pageStates'], cfg)
        if (module != expected or module != L.load_json(os.path.join(inpt.metrics_dir, 'module-ui.json'))):
            raise ValueError('模块计分与配置或页面明细不符，请重新计算 UI 指标')
        if any(r.get('video') != inpt.recorded.get(r['state']) for r in inpt.ui_scores['pageStates']):
            raise ValueError('模块页面与录屏绑定不一致')
        static_part, motion_part = module['static'], module['dynamic']
        wt = module['weights']
        def points(x):
            return 'N/A' if x is None else f'{100*x:.2f}'
        status = {'PARTIAL':'部分覆盖，缺少可比页面', 'N/A':'证据不足，不合成',
                  'COMPLETE':'覆盖完整，仍为诊断分'}[module['status']]
        KPI = kpi_group('模块 UI 综合评分', '按 100 分计 · 各维度内页面等权 · 不以未测项补零', [
            kc('模块诊断分', points(module['score']), status),
            kc('静态均分', points(static_part['mean']), f"{static_part['scored']}/{static_part['total']} 页 · 权重 {wt['static']:.0%}"),
            kc('动态均分', points(motion_part['mean']), f"{motion_part['scored']}/{motion_part['total']} 页 · 权重 {wt['dynamic']:.0%}")]) + KPI
        legend_rows.append(('moduleUi', '模块诊断分',
            '可比基础页 S_pixel 均值乘静态权重，加全部交互页 videoComposite 均值乘动态权重。'
            '每页只计一次。动态不完整时综合分为 N/A。运动时长和功能验收单列。'))
    KPI_LEGEND = ''
    if legend_rows:
        KPI_LEGEND = (
            '<details class="kpi-legend"><summary>看板指标口径（%d 项 · 与 report.kpi 配置对应，'
            '仅列出当前看板展示的卡片；KPI 卡片只给含义，计算公式与口径集中在此）</summary>'
            % len(legend_rows)
            + '<div class="scroll"><table><tr><th style="width:200px">指标</th>'
              '<th>计算方式与说明</th></tr>'
            + ''.join('<tr><td><b>%s</b><div class="mono small" style="color:var(--mut)">%s</div></td>'
                      '<td class="small">%s</td></tr>' % (k2, esc(i2), h2)
                      for i2, k2, h2 in legend_rows)
            + '</table></div></details>')

    # ---- 诚实交付（A.1 渲染与交互样本 / A.2 分母与证据边界 / A.3 起点校准与诊断分） ----
    rows_render, rows_denom, rows_cal = [], [], []
    if inpt.mode == 'live-capture':
        rf12 = (rf.get('dualEndCorrectRender') or {}) if rf else {}
        rows_render = [
            ('双端均正确 render',
             ('%s/%s（本轮已采口径 %s/%s）' % (
                 rf12.get('count'), rf12.get('total'),
                 len(dual_render), len(caprow['source'] or []))
              if rf12.get('count') is not None else
              '%s/%s' % (len(dual_render), len(caprow['source'] or []))),
             '口径：%s；X/N 与 render-fidelity.json 回执一致（分母=全 fixture，不随已采缩分母）'
             % render_basis),
            ('双端有画面（低信息量）', str(len(lowcolor)),
             '主体框内色数未达随面积缩放的阈值；留分母不进均值' if cmp_from_gate and gate_rows
             else '至少一端 colors<%s；留分母不进均值' % L.DEFAULTS['compareMinColors']),
            ('空白 / 单端空白', str(len(blank_fids)), '至少一端主体框内为空白；留分母，逐条见 §E'),
            *([(('其他 N/A（绑定/尺寸/动画等）', str(len(other_na)),
                   '非空白、非低信息量，但因绑定/尺寸/动画未同步被判 N/A；逐条见匹配对卡片'))] if other_na else []),
            ('合格交互样本 / after 身份对账', '%s/%s · %s/%s' % (
                len(qual), len(inter_fids), len(ident), len(inter_fids)),
             '四图+双树+事件回执；afterInputSha256 与 mock-set/after 一致'),
            ('渲染与交互核验回执', '%s / %s' % (
                ((rf.get('dualEndCorrectRender') or {}).get('count'),
                 (rf.get('interactionValidationSamples') or {}).get('count'))
                if rf else (na('未运行'), na('未运行'))),
             'render-fidelity.json（G12=双端正确 render 核验 / G13=交互验证样本核验；'
             '缺省由 capture-manifest 实测计数替代并披露）'),
        ]
        rows_denom = [
            ('可比对（计分）/ 不可比（N/A）', '%s / %s' % (len(states) - na_n, na_n),
             '口径来源：%s；不可比对不评分、不进均值' % (
                 'receipts/comparability-gate.json' if cmp_from_gate else '内联复算（同 comparability_gate 规则）')),
            ('静态绑定证明', '%s（allEqual=%s）' % (
                fmt(inpt.proof.get('fixtures')), str(inpt.proof.get('allEqual'))),
             'binding-proof.json：双端内联同一份 fixture（canonical dto 哈希逐条）'),
            ('噪声底 / 双跑复核', fmt((L.load_json(os.path.join(inpt.metrics_dir, 'noise-floor.json'), {}) or {}).get('calibrated')) or '未标定',
             'noise_floor.py；不宣称跨环境 bit-identical'),
        ]
        rows_cal = [
            ('起点校准（P0.5）', '%s（残余 %s px ≤ %s px）' % (
                sag.get('verdict') or '回执在场' if inpt.cal_receipt else '未运行',
                fmt(inpt.cal_receipt.get('residualMaxPx')),
                fmt(inpt.cal_receipt.get('thresholdPx'))),
             'detector=%s · padRevision=%s · provenance=%s · 锚=%s' % (
                 esc(inpt.cal_receipt.get('detector') or '—'),
                 fmt(inpt.cal.get('padRevision')),
                 esc(inpt.cal_receipt.get('provenance') or '—'),
                 esc('、'.join(inpt.cal_receipt.get('anchorsRaw') or [])[:80]))),
        ]
    else:
        env = gates.get('environment-probe') or {}
        blocked = env.get('blocked') or env.get('blockReasons') or []
        rows_render = [
            ('双端均正确 render', '0/%s' % (len(states) or '—'), '本轮未建立实拍链（诊断轮）'),
            ('像素/DOM/视频通道', na('未采集') , 'pixel/dom/video metrics 未生产；分母保留'),
            ('可比对（计分）/ 不可比', '0 / %s' % (len(states) or '—'),
             '实时数据截图或既有截图不得充当 UI 对比证据'),
        ]
        rows_denom = [
            ('实拍链 blocked 根因', ('%s 项' % len(blocked)) if blocked else '未登记',
             esc('；'.join(str(b.get('item') if isinstance(b, dict) else b)
                           for b in blocked[:6]) or '见 receipts/environment-probe.json')[:300]),
            ('S0 分析汇总 gate', (gates.get('ui-analysis-gate') or {}).get('verdict') or na('未运行'),
             'ui_analysis_gate.py A1–A9（分母/分型/映射就绪证明）'),
        ]
        if inpt.code_fid:
            cfs = inpt.code_fid.get('summary') or {}
            rows_cal.append(('代码级诊断分（非像素）', fmt(
                cfs.get('codeLevelMean') if 'codeLevelMean' in cfs
                else (cfs.get('codeLevel') or {}).get('mean'), 4),
                'formulaVersion=%s；structure/style/interaction/data 加权' % esc(
                    inpt.code_fid.get('formulaVersion') or '—')))

    # G12/G13 诚实结论：计数全部取自 render-fidelity.json 回执（eval_claim_gate 逐短语 + 计数机检）
    _concl = ''
    if inpt.mode == 'live-capture' and rf:
        rf12 = rf.get('dualEndCorrectRender') or {}
        rf13 = rf.get('interactionValidationSamples') or {}
        _n_fix = len(caprow['source'] or [])
        _c, _t = rf12.get('count'), rf12.get('total')
        _k, _m = rf13.get('count'), rf13.get('total')
        if all(isinstance(x, int) for x in (_c, _t, _k, _m)):
            _concl = (
                '<div class="disc"><b>诚实结论（渲染与交互样本核验）</b>：双端均有画面（双端 nonBlank）的 fixture 为 %s/%s，'
                '但「有画面」≠「正确 render」——双端均正确 render 仅 %s/%s（口径：%s）。'
                '交互分型取自台账代码级标签（capturePhenotyping），台账代码级标签 ≠ 交互验证样本；'
                '交互验证样本 = %s/%s（口径：%s）；契约 refresh / pull-down / scroll 为硬条件。</div>'
                % (_n_fix - len(blank_fids), _n_fix, _c, _t,
                   esc(rf12.get('rule') or '见 render-fidelity.json'),
                   _k, _m, esc(rf13.get('rule') or '见 render-fidelity.json')))
    if page_checks:
        _concl = ('<div class="disc"><b>基础页面视觉诊断</b> · 已计分 %s/%s，低色彩核验通过 %s 项（%s）。'
                  '两端均需匹配页面特征并有可见内容。交互后截图单列。页面得分不能证明数据同源、'
                  '组件独立渲染或业务流程成功，G12/G13 仅统计非页面样本。</div>'
                  % (len(scored_pages), page_diag['total'], len(page_diag['lowInfoVerified']),
                     esc('、'.join(page_diag['lowInfoVerified']) or '无'))) + _concl

    def honest_table(rs):
        return ('<table><tr><th>项</th><th>数值</th><th>口径 / 说明</th></tr>'
                + ''.join('<tr><td>%s</td><td><b>%s</b></td><td>%s</td></tr>' % (esc(a), b, c)
                          for a, b, c in rs) + '</table>')

    h_groups = [(a, t, rs) for a, t, rs in (
        ('honest-render', 'A.1 渲染与交互样本', rows_render),
        ('honest-denom', 'A.2 分母与证据边界', rows_denom),
        ('honest-cal', 'A.3 起点校准与诊断分', rows_cal)) if rs]
    HONEST = ('<section class="sec" id="honest">'
              '<h2>A · 诚实交付声明<span class="sec-cap">：分母与证据边界 · 公平可验证前置</span></h2>'
              + subnav([(a, t) for a, t, _ in h_groups])
              + '<div class="disc">所有缺失、空白、不可比与受阻项一律<b>保留分母、不剔除、不补造、'
              '不用单端图或既有截图补位</b>；分数为诊断层，不冒充正式验收（维度范围见报告顶部阅读须知）。</div>'
              + _concl
              + ''.join('<h3 id="%s">%s</h3>%s' % (a, esc(t), honest_table(rs))
                        for a, t, rs in h_groups)
              + '</section>')

    # ---- 匹配对（live） / 映射台账（static） ----
    issues = []
    pair_cards = ''
    groups = {}
    # 交互有效性（interaction-effect-v1）：render-fidelity G13 effect 块为权威口径
    # （B.2 交互卡片判定标注 + B.3 表格交互判定列 + E 区缺陷披露共用）
    _rf_eff = ((rf.get('interactionValidationSamples') or {}).get('effect') or {}) if rf else {}
    for s in statics:
        groups.setdefault(canon_unit(s.get('unit', 'component')), []).append(s['state'])
    if inpt.mode == 'live-capture':
        for unit in sorted(groups):
            fids = sorted(groups[unit])
            n_exp = len(fids) if max_cmp <= 0 else min(max_cmp, len(fids))
            g_id = 'pair-g-%s' % re.sub(r'[^0-9a-zA-Z_-]+', '-', unit).strip('-')
            # [用户确认口径·不可比不出卡] 单端/双端不可比（可计分门 N/A）的状态不进 B.2 四列对比，
            # 只在 B.1 对账与 §E 未解决问题披露（分母保留）；B.2 仅呈现可比对（已进入指标计分）。
            _fids_na = [f for f in fids if not cmp_ok(f)]
            _fids_show = [f for f in fids[:n_exp] if cmp_ok(f)]
            pair_cards += (f'<h4 id="{g_id}">unit={esc(unit)}（{len(fids)}'
                           + (f'，可比出卡 {len(_fids_show)}，不可比 {len(_fids_na)} 不出卡（见 B.1/§E 披露）'
                              if _fids_na else '') + '）</h4>')
            for fid in _fids_show:
                pa = os.path.join(pt.end_dir('source'), fid + '.png')
                pb = os.path.join(pt.end_dir('target'), fid + '.png')
                meta = fixtures_meta.get(fid) or {}
                head = ('%s · sha 源 %s / 目标 %s · std %s/%s · colors %s/%s'
                        % (fid, sha10(pa), sha10(pb),
                           fmt((caprow['source'].get(fid) or {}).get('std')),
                           fmt((caprow['target'].get(fid) or {}).get('std')),
                           fmt((caprow['source'].get(fid) or {}).get('colors')),
                           fmt((caprow['target'].get(fid) or {}).get('colors'))))
                if not cmp_ok(fid):
                    head = '不可比（N/A，仅供证据，不评分）：' + '；'.join(cmp_why(fid)) + ' · ' + head
                _g12_ok = set((rf.get('dualEndCorrectRender') or {}).get('correctFixtures') or []) if rf else set()
                _gr = gate_rows.get(fid) or {}
                _gr_codes = {x.get('code') for x in (_gr.get('reasons') or []) if isinstance(x, dict)}
                _is_blank_or_missing = (
                    fid in blank_fids
                    or bool(_gr_codes & {'SOURCE_BLANK', 'TARGET_BLANK', 'SOURCE_MISSING', 'TARGET_MISSING'})
                    or not (os.path.exists(pa) and os.path.exists(pb))
                )
                if fid in _g12_ok if _g12_ok else fid in dual_render:
                    bt, bc = '双端正确渲染', 'g'
                elif fid in has_visual:
                    bt, bc = '双端有画面（未达 G12 判据）', 'y'
                elif _is_blank_or_missing:
                    bt, bc = '单端/双端空白或缺失', 'r'
                elif cmp_ok(fid):
                    bt, bc = ('页面可比（未配 pageChecks）', 'b') if unit == 'page' else ('双端有画面（可比）', 'b')
                else:
                    bt, bc = '不可比（非空白）', 'y'
                if unit == 'page' and page_checks:
                    gr = _gr
                    bt, bc = '页面可比（诊断）', 'b'
                    if gr.get('disclosures', {}).get('pageStatus'):
                        bt = '页面特征已核验' if fid not in page_diag['lowInfoVerified'] else '低色彩页面已核验'
                        for end, label in (('source', '源'), ('target', '目标')):
                            ev_check = gr[end]['pageCheck']
                            head += ' · %s %s %s/%s' % (label, ev_check['channel'], ev_check['matched'], ev_check['required'])
                _vdr = pxrow.get(fid) or {}
                _vd = _vdr.get('verdict')
                vb = (badge('判定 %s（%s）' % (_vd, _vdr.get('verdictRule') or '—'),
                            {'PASS': 'g', 'WARN': 'y', 'FAIL': 'r'}.get(_vd, 'n')) if _vd else '')
                ia_html = ''
                ia_pre_label = ''
                if fid in inter_fids:
                    q, idm = ia_qualified(fid), ia_identity(fid)
                    _var = pxrow.get(fid + '#after') or {}
                    _vd2 = _var.get('verdict')
                    vb2 = (badge('after 判定 %s（%s）' % (_vd2, _var.get('verdictRule') or '—'),
                                 {'PASS': 'g', 'WARN': 'y', 'FAIL': 'r'}.get(_vd2, 'n')) if _vd2 else '')
                    # 录屏场景仅做截图对比：录屏前/录屏后两组稳定截图四列（before 复用主卡
                    # 静态四列并加标注，避免图片重复内嵌）；录屏视频不内嵌 B.2，mp4 留档
                    # 路径披露，内嵌集中在 B.3（预算受控）。
                    ia_pre_label = (
                        '<div class="legend"><b>交互展示 · ① 录屏前稳定截图</b>'
                        '（before，wait_stable 采集；下方静态四列即录屏前画面，'
                        '录屏场景仅做截图对比，录屏视频不内嵌本卡片）</div>')
                    _ef_v = (_rf_eff.get(fid) or {}).get('verdict') \
                        if _rf_eff else None
                    _ef_bad = _ef_v in ('MISSING_INTERACTION_EFFECT', 'EXTRA_INTERACTION_EFFECT',
                                        'INVALID_NO_OBSERVABLE_CHANGE')
                    _ef_txt = (' · 交互判定 <b style="color:%s">%s</b>'
                               % ('#c0392b' if _ef_bad else '#0a7d32', esc(_ef_v))) if _ef_v else ''
                    ia_html = ('<div class="note"><b>交互证据（录屏场景 · 仅截图对比）</b>：合格 %s · '
                               'after 身份 %s · S_state <b>%s</b>%s %s%s<br>%s</div>'
                               % ('✔' if q else '✘（见 §E）',
                                  ('✔' if idm else ('?' if idm is None else '✘')),
                                  fmt(S_EVT.get(fid), 4),
                                  '' if cmp_ok(fid + '#after') else
                                  '（after 态不可比：' + esc('；'.join(cmp_why(fid + '#after')))[:60] + '）',
                                  vb2, _ef_txt,
                                  _interaction_video_note(fid))
                               + '<div class="legend"><b>交互展示 · ② 录屏后稳定截图</b>'
                                 '（after，交互后 wait_stable / afterStable 采集）</div>'
                               + cmp4(inpt, os.path.join(pt.end_dir('source'), fid + '#after.png'),
                                      os.path.join(pt.end_dir('target'), fid + '#after.png'),
                                      300, fid + '#after', boxes=boxes_for(fid + '#after')))
                c4 = cmp4(inpt, pa, pb, 300, head, boxes=boxes_for(fid))
                cs, ct = caprow['source'].get(fid) or {}, caprow['target'].get(fid) or {}
                prov_lbl = esc(str(meta.get('provenance', meta.get('standard', '')))[:120])
                pair_cards += (
                    '<div class="ic" id="fx-%s"><div class="ic-h mono small">%s · unit=%s · kind=%s %s %s %s %s</div>'
                    '<div class="kv"><span>静态态%s</span><b class="small">%s &nbsp;|&nbsp; %s</b></div>'
                    '<div class="legend">来源 %s · 双端执行：源 bound=%s tree=%s std=%s colors=%s ‖ '
                    '目标 bound=%s tree=%s std=%s colors=%s</div>%s%s%s</div>'
                    % (esc(fid), esc(fid),
                       esc((stmeta.get(fid) or {}).get('unit')
                           or (meta or {}).get('unit', '')),
                       esc((stmeta.get(fid) or {}).get('kind')
                           or (meta or {}).get('kind', '')),
                       badge(bt, bc),
                       badge('有交互' if fid in inter_fids else '无交互', 'b'),
                       '' if cmp_ok(fid) else badge('不可比 · N/A', 'r'),
                       vb,
                       '（录屏前）' if fid in inter_fids else '',
                       px_txt(fid), dom_txt(fid), prov_lbl,
                       '✔' if cs.get('fixtureBound') else '✘', '✔' if cs.get('treeOk') else '✘',
                       fmt(cs.get('std')), fmt(cs.get('colors')),
                       '✔' if ct.get('fixtureBound') else '✘', '✔' if ct.get('treeOk') else '✘',
                       fmt(ct.get('std')), fmt(ct.get('colors')),
                       ia_pre_label, c4, ia_html))
            for fid in fids[n_exp:]:
                r = pxrow.get(fid) or {}
                issues_note = '' if cmp_ok(fid) else '（N/A：' + '；'.join(cmp_why(fid))[:40] + '）'
                pair_cards += ('<div class="kv"><span class="mono">%s</span><b class="small">%s · %s%s</b></div>'
                               % (esc(fid), px_txt(fid).replace('<b>', '').replace('</b>', ''),
                                  dom_txt(fid).replace('<b>', '').replace('</b>', ''), issues_note))
        b_chips = [('pair-overview', 'B.1 总览与判定分布'), ('pair-bytype', 'B.2 按类型四列对比'),
                   ('pair-interaction', 'B.3 交互后状态'), ('pair-transient', 'B.3.2 瞬态/视频行为'),
                   ('pair-top', 'B.4 低分 Top')]
        _undet = len(px_cmp) - sum(vdc.values())
        # B.1 判定规则表：阈值与 pixel_metrics 同源（config thresholds.* 实际值渲染，不硬编码）
        _pct = lambda x: ('%g' % (float(x) * 100))
        _rules = ''.join(
            '<tr><td>%d</td><td class="mono small">%s</td><td>%s</td><td>%s</td></tr>' % (pr, rid, cond, res)
            for pr, rid, cond, res in [
                (1, 'P1', 'ratio == 0', 'PASS（感知层面无差异，SSIM 不再一票否决）'),
                (2, 'P2', 'ratio ≥ %s%%' % _pct(_pm_fail), 'FAIL'),
                (3, 'P3', '%s%% ≤ ratio &lt; %s%% 且 SSIM &lt; %s'
                 % (_pct(_pm_warn), _pct(_pm_fail), fmt(_pm_ssim)), 'FAIL（伴随结构异常）'),
                (4, 'P4', '%s%% ≤ ratio &lt; %s%% 且 SSIM ≥ %s'
                 % (_pct(_pm_warn), _pct(_pm_fail), fmt(_pm_ssim)), 'WARN'),
                (5, 'P5', 'ratio &lt; %s%%' % _pct(_pm_warn), 'PASS（阈值内噪声）')])
        _grp_total = sum(len(v) for v in groups.values())
        _grp_txt = ' · '.join('%s %s' % (k, len(groups.get(k) or []))
                              for k in UNIT_BUCKETS)   # 四桶全列（0 也列：分类不缺桶）
        _grp_txt += ('（合计 %s / 静态分母 %s，四桶完整覆盖；#after 态嵌于所属 fixture 卡片、'
                     '不单独计桶%s）'
                     % (_grp_total, len(statics), '，含未归类兜底' if groups.get('未归类') else ''))
        b1 = ('<h3 id="pair-overview">B.1 匹配对总览（组统计 · 判定分布 · 判定规则）</h3>'
              '<div class="legend">统一四列：① 源端实拍（ground truth 基线）② 目标端实拍（转码结果）'
              '③ 差异热力图（|Δ灰度|×3）④ 叠加（源端底层/目标端蒙板，黄线 1–99%% 可拖）。'
              '四列同尺寸同坐标系；单端缺失如实 N/A，不用单端图补位。'
              + (('card/component/floor 四列按双端像素差非全 0 的包围盒（diff-bbox）裁剪——'
                  '两端同一框、同坐标（先剔状态栏；差异区外完全一致的边缘不入指标）；')
                 if str(EL.crop_cfg(cfg).get('scoreAlign') or 'own') == 'diff-bbox' else
                 ('card/component/floor 四列按双端主体框并集裁剪（normalization.cropTo=subject-bbox · '
                  'scoreAlign=union，与像素计分区一致；已剔除状态栏；一端没有内容的区域按实际画面参与比较）；')
                 if str(EL.crop_cfg(cfg).get('scoreAlign') or 'own') == 'union' else
                 ('card/component/floor 四列按各端自身主体框裁剪（normalization.cropTo=subject-bbox · '
                  'scoreAlign=own，与像素计分区一致；隔离宿主大面积留白已裁去，白边=另一端主体外延）；'))
              +
              ('page 全屏整幅对照（pageCrop=full-screen，默认：不裁剪、直接全屏截图/录制整幅，'
               '状态栏等 OS chrome 如实入图入分，展示与像素计分同口径——page 态计分区 = '
               'mode=page-full-frame 整图）。缺主体框的态回退整图，不虚构裁剪。'
               if str(EL.crop_cfg(cfg).get('pageCrop') or 'full-screen') != 'content-band' else
               'page 按内容带整幅对照（content-origin-v1：剔状态栏/导航栏等 OS chrome，'
               '从代码预览第一行起比；带内宿主壳差异仍入诊断）。缺主体框的态回退整图，不虚构裁剪。')
              + ('全部单元展开完整四列。' if max_cmp <= 0 else
                 '每组前 %d 个单元展开完整四列，其余进逐对指标行。' % max_cmp)
              + '</div>'
              '<div class="kv"><span>类型组统计</span><b>%s</b></div>' % _grp_txt
              + '<div class="kv"><span>判定分布（可比态）</span><b>PASS %s · WARN %s · FAIL %s · 未判定 %s</b>'
                '（PixelMatch ratio + SSIM 规则；未判定 = 指标缺失/无 pixelmatch 行，N/A 留分母）</div>'
              % (vdc['PASS'], vdc['WARN'], vdc['FAIL'], _undet)
              + '<div class="scroll"><table><tr><th>优先级</th><th>规则</th><th>条件</th><th>判定</th></tr>'
              + _rules + '</table></div>'
              '<div class="kv"><span>判定阈值来源</span><b class="small">eval-config thresholds.*（与 pixel_metrics 同源）：'
              'warn=%s · fail=%s · ssim=%s；改配置即改判定与展示，不硬编码文案</b></div>'
              % (fmt(_pm_warn), fmt(_pm_fail), fmt(_pm_ssim))
              + '<div class="legend">PixelMatch 判定口径：OKLab HyAB 色差（threshold ≤ %s）+ '
                'Vysniauskas 2009 抗锯齿邻域探测（aaIgnored 披露）；ratio = 差异像素占比'
                '（核心判定项，越小越一致）；优于 MSE/PSNR 之处：感知加权 + 阈值天然吸收边缘 '
                '1~2 灰阶抖动，MSE 会把这类噪声等权放大。阈值可经 thresholds.pixelmatch'
                '{,WarnRatio,FailRatio,ssim} 配置；S_pixel/eventUi 等计算公式与逐状态指标明细见 C.2。</div>'
              % fmt(_pm_thr['pixelmatch']))
        # B.2 内嵌类型子导航（固定四桶全展示；空桶渲染灰色不可点 chip（0），不发假锚点）
        g_chips = subnav([((('pair-g-%s' % re.sub(r'[^0-9a-zA-Z_-]+', '-', u).strip('-'))
                            if groups.get(u) else ''),
                           '%s（%s）' % (u, len(groups.get(u) or [])))
                          for u in UNIT_BUCKETS], cls='sub')
        pair_html = ('<section class="sec" id="pair">'
                     '<h2>B · 匹配比对<span class="sec-cap">：按类型逐 fixture 四列对比 · 判定分布</span></h2>'
                     + subnav(b_chips) + b1
                     + '<h3 id="pair-bytype">B.2 按类型逐 fixture 四列对比</h3>' + g_chips
                     + '<div class="legend">固定分类四桶：component → card · floor/floorsub → group · '
                       'page 独立 · 其余入「未归类」兜底——每个静态状态必然归入且仅归入一桶，'
                       '分组不缺漏（见 B.1 类型组统计的对账）；本轮为 0 的桶以灰色 chip（0）标示，'
                       '分类仍在场、只是无样例，不影响计分口径；卡片行 unit 字段保留原始值。</div>'
                     + pair_cards)
        # pair4 低分筛选器（report.lowScoreFilter：metrics / thresholds / candidates 全部可配置）。
        # 指标注册表 = 逐状态可用的像素/分数/DOM 指标；每个指标声明方向（lt=低于阈值展示，gt=高于阈值展示）
        # 与默认阈值（优先取 cfg.thresholds / normalization，无配置键的用注册表常量；均可用
        # report.lowScoreFilter.thresholds.<id> 覆写）。候选渲染时把注册表里所有可用指标都写成
        # data-<id> 属性，模板 JS 按当前指标实时过滤+重排（见模板 B.4 脚本）。
        _thr = _pm_thr
        _nrm = cfg.get('normalization') or {}
        # B.4 注册表默认：多数指标取 thresholds / normalization 同名键（方向=越差越展示）；
        # SSIM 例外——默认条件 SSIM > 0.85（大于 0.85 展示、按分值降序），与验收阈值
        # thresholds.ssim 解耦。覆写一律走 report.lowScoreFilter.thresholds.<id>
        # （条件方向可经 report.lowScoreFilter.conditions[].op 覆写）。
        _b4_reg = {
            'ssim': ('SSIM', 'gt', lambda r: r.get('ssim'), lambda: 0.85),
            'lpips': ('LPIPS', 'gt', lambda r: r.get('lpips'), lambda: _thr.get('lpips', 0.05)),
            'pixelmatch_ratio': ('PixelMatch ratio', 'gt',
                                 lambda r: (r.get('pixelmatch') or {}).get('ratio'),
                                 lambda: _thr['pixelmatchFailRatio']),
            'psnr': ('PSNR', 'lt', lambda r: r.get('psnr'), lambda: 20.0),
            'mse': ('MSE', 'gt', lambda r: r.get('mse'), lambda: _nrm.get('mseRef', 6500.0)),
            'edge_ssim': ('Edge SSIM', 'lt', lambda r: r.get('edgeSsim'), lambda: 0.95),
            'mae': ('MAE', 'gt', lambda r: r.get('mae'), lambda: 30.0),
            'color_dist': ('色彩距离', 'gt', lambda r: r.get('colorDist'), lambda: 30.0),
            'height_delta_ratio': ('高度差比', 'gt', lambda r: r.get('heightDeltaRatio'), lambda: 0.05),
            's_pixel': ('S_pixel', 'lt', lambda r: sp_of(r['state']), lambda: 0.90),
            'event_ui': ('事件视觉等价 eventUi', 'lt',
                         lambda r: (uisc.get(r['state']) or {}).get('eventUi'),
                         lambda: _thr.get('interaction', 0.97)),
            'dom_composite': ('DOM 综合', 'lt',
                              lambda r: (dmrow.get(r['state']) or {}).get('domComposite'),
                              lambda: _thr.get('dom', 0.99)),
            'node_count_ratio': ('DOM 节点数比', 'lt',
                                 lambda r: (dmrow.get(r['state']) or {}).get('nodeCountRatio'),
                                 lambda: 0.90),
            'role_parity': ('DOM 角色一致率', 'lt',
                            lambda r: (dmrow.get(r['state']) or {}).get('roleParity'), lambda: 0.90),
            'bounds_iou': ('DOM 同角色布局匹配率', 'lt',
                           lambda r: (dmrow.get(r['state']) or {}).get('boundsIoUMean'), lambda: 0.90),
            'depth_f1': ('DOM 深度分布 F1', 'lt',
                         lambda r: (dmrow.get(r['state']) or {}).get('depthProfileF1'), lambda: 0.90),
            'text_dom_f1': ('DOM 文本 F1', 'lt',
                            lambda r: (dmrow.get(r['state']) or {}).get('textDomF1'),
                            lambda: _thr.get('text', 0.99)),
        }
        _b4_cfg = (cfg.get('report') or {}).get('lowScoreFilter') or {}
        _b4_unknown = [m for m in (_b4_cfg.get('metrics') or []) if m not in _b4_reg]
        _b4_all = list(_b4_reg)
        _b4_ids = [m for m in (_b4_cfg.get('metrics') or _b4_all) if m in _b4_reg] or _b4_all
        _b4_thr_cfg = _b4_cfg.get('thresholds') or {}
        _b4_thr_unknown = [k for k in _b4_thr_cfg if k not in _b4_reg]
        _b4_defs = {m: float(_b4_thr_cfg.get(m, _b4_reg[m][3]())) for m in _b4_ids}
        # 组合条件列表：[{metric, op('lt'|'gt'|'大于'|'小于'), threshold?, connector?} 或
        # [metric, op, threshold]]，行间 connector 'and'|'or'（首行忽略）；求值 AND 优先于 OR。
        # 缺省 = 单条件（首个可用指标 + 注册表方向/默认阈值），与旧行为一致。
        _b4_conds = []
        for _c in (_b4_cfg.get('conditions') or []):
            if isinstance(_c, dict):
                _m = str(_c.get('metric') or _b4_ids[0])
                _op = str(_c.get('op') or _b4_reg.get(_m, ('', 'lt'))[1]).lower()
                _cn = str(_c.get('connector') or _c.get('conn') or 'and').lower()
                _tv = _c.get('threshold', _c.get('value'))
            elif isinstance(_c, (list, tuple)) and len(_c) >= 2:
                _m, _op, _tv, _cn = str(_c[0]), str(_c[1]), (_c[2] if len(_c) > 2 else None), 'and'
            else:
                _b4_unknown.append(str(_c))
                continue
            if _m not in _b4_reg:
                _b4_unknown.append(_m)
                continue
            _op = {'gt': 'gt', 'lt': 'lt', '大于': 'gt', '高于': 'gt', '>': 'gt',
                   '小于': 'lt', '低于': 'lt', '<': 'lt'}.get(_op, _b4_reg[_m][1])
            _tv = float(_tv) if isinstance(_tv, (int, float)) else _b4_defs.get(_m, _b4_thr_cfg.get(_m, _b4_reg[_m][3]()))
            if not isinstance(_tv, float):
                _tv = _b4_reg[_m][3]()
            _b4_conds.append({'metric': _m, 'op': _op, 'thr': round(float(_tv), 4),
                              'conn': _cn if _cn in ('and', 'or') else 'and'})
        if not _b4_conds:
            _b4_conds = [{'metric': _b4_ids[0], 'op': _b4_reg[_b4_ids[0]][1],
                          'thr': _b4_defs.get(_b4_ids[0], _b4_reg[_b4_ids[0]][3]()), 'conn': 'and'}]
        _b4_n_cfg = _b4_cfg.get('candidates', 0)          # 0=全部可比状态（缺省）；>0 时截断渲染数
        # 注册表全量下发（行下拉的指标全集）：label / 方向 / 默认阈值（含 thresholds 覆写）
        _b4_registry = [{'id': m, 'label': _b4_reg[m][0], 'dir': _b4_reg[m][1],
                         'dflt': round(float(_b4_defs.get(m, _b4_reg[m][3]())), 4)} for m in _b4_ids]
        _b4_n = int(_b4_n_cfg) if _b4_n_cfg else 0          # 0 / 缺省之外的 falsy → 全部候选
        _m0, _dir0 = _b4_ids[0], _b4_reg[_b4_ids[0]][1]
        _val0 = _b4_reg[_m0][2]
        _cand = [r for r in px_cmp if _val0(r) is not None]
        _sorted = sorted(_cand, key=lambda r: (_val0(r) if _dir0 == 'lt' else -_val0(r)))
        worst = _sorted if _b4_n <= 0 else _sorted[:_b4_n]
        gal = ''
        for r in worst:
            st = r['state']
            fid = st.replace('#after', '')
            _attrs = {}
            for _m in _b4_reg:                              # 全指标落 data-*：切换指标无需重新渲染
                _v = _b4_reg[_m][2](r)
                if _v is not None:
                    _attrs[_m] = _v
            _legacy = {'pixelmatch_ratio': 'pmr', 's_pixel': 'sp'}   # 模板使用的指标别名
            _rev = {v: k for k, v in _legacy.items()}
            _keys = list(_attrs) + list(_rev)
            _da = ' '.join('data-%s="%s"' % (k, fmt(_attrs[_rev.get(k, k)], 4)) for k in _keys)
            _head = ''          # 标题改为卡片外层自渲染（cmp4 会转义，钩子 span 需原样输出）
            # 卡片首行：筛选器当前全部条件指标=真实值（b4-hm 钩子，JS 每次确定后改写）· 状态名。
            # 服务端按初始条件渲染同一口径（无 JS 时兜底）；指标按条件顺序去重。
            _hm_metrics = []
            for _c in _b4_conds:
                if _c['metric'] not in _hm_metrics:
                    _hm_metrics.append(_c['metric'])
            _hm_txt = ' · '.join('%s=%s' % (_b4_reg[_m][0], fmt(_attrs.get(_m), 4))
                                  for _m in _hm_metrics)
            gal += ('<div class="b4-item" %s><div class="cmp4-meta">'
                    '<span class="b4-hm">%s</span> · %s</div>%s</div>'
                    % (_da, _hm_txt, st,
                       cmp4(inpt, os.path.join(pt.end_dir('source'), fid + ('#after.png' if st.endswith('#after') else '.png')),
                            os.path.join(pt.end_dir('target'), fid + ('#after.png' if st.endswith('#after') else '.png')),
                            260, '', boxes=boxes_for(st))))
        _sel = ''
        _unknown_txt = ''
        if _b4_unknown:
            _unknown_txt += ' 未知指标 id 已忽略：%s。' % '、'.join(map(str, _b4_unknown))
        if _b4_thr_unknown:
            _unknown_txt += ' 未知阈值键已忽略：%s。' % '、'.join(map(str, _b4_thr_unknown))
        pair4 = ('<h3 id="pair-top">B.4 低分筛选（四列对比）</h3>'
                 '<div class="tabs"><span class="small mono" id="b4-summary">（组合好条件后点击「确定」应用筛选）</span></div>'
                 '<div class="tabs" id="b4-rows" data-registry=\'%s\' data-conditions=\'%s\'></div>'
                 '<button type="button" class="f" id="b4-add">＋ 添加条件</button> '
                 '<button type="button" class="f" id="b4-apply">确定</button> '
                 '<div class="legend">B.4 指标与阈值均可配置（eval-config `report.lowScoreFilter`）：'
                 '`metrics` 从注册表选取（%s）；`thresholds.&lt;id&gt;` 逐指标覆写默认值'
                 '（默认取 thresholds / normalization 同名键，无配置键的为注册表常量；'
                 '**SSIM 例外：默认条件 = SSIM &gt; 0.85（大于 0.85 展示，按分值降序），与验收阈值 thresholds.ssim 解耦**；'
                 '`candidates` 取候选数（0 = 全部可比态）。组合条件：`conditions` 列表逐行'
                 '[指标 + 大于/小于 + 阈值]，行间用 且/或 连接（求值 **AND 优先于 OR**，'
                 '连续「且」为一组、组间「或」；等价表达式实时显示）；缺指标数据的行按不满足计并披露。'
                 '候选池=全部可比态（同一份数据、同一四列版式全部渲染，展示由过滤条件控制）；'
                 '`candidates`>0 可截断渲染数（0=全部，缺省）。候选按首行指标最差序%s，'
                 '增删条件实时重排过滤；完整逐对见 B.2。%s</div>'
                 % (json.dumps(_b4_registry, ensure_ascii=False).replace("'", '&#39;'),
                    json.dumps(_b4_conds, ensure_ascii=False).replace("'", '&#39;'),
                    ' / '.join(_b4_ids),
                    '取前 %d 个' % _b4_n if _b4_n > 0 else '（全部）',
                    _unknown_txt)
                 + (gal or na('无可比对（本轮全部 N/A 留分母）')))
    else:
        smry = inpt.analysis_summary
        mp = smry.get('mapping') or []
        meth_count = {}
        for m in mp:
            meth_count[m.get('method', '?')] = meth_count.get(m.get('method', '?'), 0) + 1
        mrows = ''.join('<tr><td class="mono small">%s</td><td class="mono small">%s</td>'
                        '<td>%s</td><td>%s</td><td>%s</td></tr>'
                        % (esc(m.get('source')), esc(m.get('target') if m.get('target') is not None else '—'),
                           esc(m.get('method')), '是' if m.get('nonEquivalent') else '',
                           esc((m.get('reason') or '')[:90]))
                        for m in (mp if max_map_rows<=0 else mp[:max_map_rows]))
        cf_rows = ''
        for pr in ((inpt.code_fid.get('perPair') or inpt.code_fid.get('pairs') or [])) if max_map_rows<=0 else ((inpt.code_fid.get('perPair') or inpt.code_fid.get('pairs') or [])[:max_map_rows]):
            cf_rows += ('<tr><td class="mono small">%s</td><td>%s</td><td>%s</td><td>%s</td>'
                        '<td>%s</td><td>%s</td><td><b>%s</b></td><td>%s</td></tr>'
                        % (esc(pr.get('pairId') or pr.get('source')), esc(pr.get('method', '')),
                           fmt(pr.get('structure'), 3), fmt(pr.get('style'), 3),
                           fmt(pr.get('interaction'), 3), fmt(pr.get('data'), 3),
                           fmt(pr.get('codeLevel'), 3), esc(pr.get('status', ''))))
        pair_html = ('<section class="sec" id="pair">'
                     '<h2>B · 匹配比对<span class="sec-cap">：本轮为代码级静态诊断</span></h2>'
                     + subnav([('pair-overview', 'B.1 概述'), ('pair-map', 'B.2 跨端映射台账'),
                               ('pair-code', 'B.3 逐对子分'), ('pair-top', 'B.4 四列预览（N/A）')])
                     + '<h3 id="pair-overview">B.1 概述</h3>'
                     '<div class="disc">本轮未建立「源端录制→冻结→目标同数据回放」实拍链，'
                     '像素/DOM/四列全部 N/A 留分母（根因见 §A/§E）；以下台账与子分为 <b>code-level '
                     '诊断口径</b>，与像素口径不可互比、不冒充验收。</div>'
                     '<h3 id="pair-map">B.2 跨端映射台账（%s 条：%s）</h3>'
                     '<div class="scroll"><table><tr><th>源组件</th><th>目标组件</th><th>方式</th>'
                     '<th>非等价</th><th>reason</th></tr>%s</table></div>'
                     % (len(mp), esc(' · '.join('%s×%d' % kv for kv in sorted(meth_count.items()))), mrows)
                     + ('<h3 id="pair-code">B.3 逐对代码级子分</h3><div class="scroll"><table><tr><th>对</th><th>方式</th>'
                        '<th>structure</th><th>style</th><th>interaction</th><th>data</th>'
                        '<th>codeLevel</th><th>状态</th></tr>' + cf_rows + '</table></div>' if cf_rows else ''))
        pair4 = ('<h3 id="pair-top">B.4 四列预览（未实拍 · N/A 留分母）</h3>'
                 '<div class="cmp4"><div class="cmp4-col"><div class="cmp4-cap">① 源端实拍</div>%s</div>'
                 '<div class="cmp4-col"><div class="cmp4-cap">② 目标端实拍</div>%s</div>'
                 '<div class="cmp4-col"><div class="cmp4-cap">③ 差异热力图</div>%s</div>'
                 '<div class="cmp4-col"><div class="cmp4-cap">④ 叠加/黄线</div>%s</div></div>'
                 % (na(), na(), na(), na()))

    # ---- C.2 指标计算（像素 / DOM · 分开明细 + 合并逐场景）+ DATA 岛 ----
    DATA = []
    for s in states:
        st = s['state']
        fid = st.replace('#after', '')
        sp = sp_of(st)
        sv = S_EVT.get(fid) if (s.get('interactive') and st.endswith('#after')) else None
        ps = round(sp * sv, 5) if (sp is not None and sv is not None) else None
        prov = str(s.get('provenance', ''))
        _pxr = pxrow.get(st) or {}
        _pm = _pxr.get('pixelmatch') or {}
        DATA.append({'id': st, 'comp': fid, 'v': 'after' if st.endswith('#after') else 'default',
                     'prov': 'frozen' if prov.startswith('frozen') else 'synthetic',
                     'dyn': 'static', 'sp': sp, 'st': sv, 'sps': ps,
                     'vd': _pxr.get('verdict'), 'pmr': _pm.get('ratio'),
                     'status': 'SCORED' if (sp is not None and cmp_ok(st)) else 'N/A',
                     'rcpt': ('FIXTURE_BOUND ✔' if (caprow['source'].get(fid) or {}).get('fixtureBound')
                              and (caprow['target'].get(fid) or {}).get('fixtureBound')
                              else '—（无绑定回执）'),
                     'cmp': cmp_ok(st), 'na': '' if cmp_ok(st) else '；'.join(cmp_why(st))})
    page_states = [s for s in states if s.get('unit') == 'page' or s['state'].startswith('page-')]

    metric_html = ''
    if inpt.mode == 'live-capture' and (inpt.px.get('perState') or inpt.dm.get('perState')):
        px_detail = ''
        for r in (inpt.px.get('perState') or []):
            pm = r.get('pixelmatch') or {}
            vd = '%s·%s' % (r.get('verdict'), r.get('verdictRule')) if r.get('verdict') else '—'
            if r.get('lpips') is not None:
                lp_txt = fmt(r['lpips'], 4)
            elif r.get('lpipsNA'):
                lp_txt = 'N/A'
            else:
                lp_txt = '—'
            if pm:
                pm_txt = '%s（%s/%s，aa %s）' % (fmt(pm.get('ratio'), 4), fmt(pm.get('diffPixels')),
                                                 fmt(pm.get('checkedPixels')), fmt(pm.get('aaIgnored')))
            else:
                pm_txt = '—'
            crop_txt = r.get('na') or ((r.get('crop') or {}).get('mode') or '—')
            px_detail += ('<tr><td class="mono small">%s</td><td>%s</td><td>%s</td><td>%s</td>'
                          '<td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>'
                          % (esc(r.get('state')), fmt(r.get('ssim'), 4), fmt(r.get('mse'), 1),
                             fmt(r.get('psnr'), 2), lp_txt, pm_txt, vd, crop_txt))
        if not px_detail:
            px_detail = '<tr><td colspan="8" class="na">pixel-metrics.json 无逐状态行（未采集 · 留分母）</td></tr>'
        dm_detail = ''
        for r in (inpt.dm.get('perState') or []):
            dm_detail += ('<tr><td class="mono small">%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td>'
                          '<td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>'
                          % (esc(r.get('state')), fmt(r.get('nodeCountRatio'), 4),
                             fmt(r.get('roleParity'), 4), fmt(r.get('depthProfileF1'), 4),
                             fmt(r.get('textDomF1'), 4), fmt(r.get('boundsIoUMean'), 4),
                             fmt(r.get('matchedIoUMean'), 4), fmt(r.get('domComposite'), 4), r.get('na') or '—'))
        if not dm_detail:
            dm_detail = '<tr><td colspan="9" class="na">dom-metrics.json 无逐状态行（未采集 · 留分母）</td></tr>'
        metric_html = (
            '<h3 id="ev-metrics">C.2 指标计算（像素 / DOM · 分开明细与合并总表）</h3>'
            f'<div class="formula">S_pixel = {_pixel_formula}'
            f'（nLPIPS=clamp(1−LPIPS/{_refs["thr_lpips"]}) · nPSNR=clamp(PSNR/{_refs["psnrRef"]}) · '
            f'nMSE=clamp(1−MSE/{_refs["mseRef"]})）\n'
            'S_state = mean(eventUi)（目标端四图：0.5·afterSsim+0.25·ΔmagParity+0.25·ΔmapSsim）'
            ' · S_pixel_state = S_pixel × S_state\n'
            'domComposite = 0.2·nCR+0.3·rP+0.2·dF1+0.3·同角色布局匹配率 · ' + esc(video_formula) + '\n'
            '口径 pixel-with-tree-diagnostics-v1（诊断层）；不可比对不进均值、留分母。</div>'
            '<h4>像素逐状态明细（pixel_metrics · 分开口径）</h4>'
            '<div class="scroll"><table><tr><th>状态</th><th>SSIM</th><th>MSE</th><th>PSNR</th>'
            '<th>LPIPS</th><th>PixelMatch ratio（diff/checked，aa）</th><th>判定</th>'
            '<th>裁剪/NA</th></tr>' + px_detail + '</table></div>'
            '<h4>DOM 逐状态明细（dom_metrics · 分开口径）</h4>'
            '<div class="scroll"><table><tr><th>状态</th><th>nodeCountRatio</th><th>roleParity</th>'
            '<th>depthF1</th><th>textDomF1</th><th>同角色布局匹配率</th><th>已配对平均 IoU</th><th>domComposite</th>'
            '<th>NA</th></tr>' + dm_detail + '</table></div>'
            '<h4>合并逐场景总表（三粒度 · 可搜索）</h4>'
            '<div class="tabs"><div class="tab on" data-f="all">全部</div>'
            '<div class="tab" data-f="frozen">frozen</div>'
            '<div class="tab" data-f="synthetic">synthetic</div>'
            '<div class="tab" data-f="SCORED">已计分</div>'
            '<input class="f" id="q" placeholder="搜索 fixture / 单元 / 变体"></div>'
            '<div class="scroll"><table><thead><tr><th>场景</th><th>判定</th><th>来源</th>'
            '<th>动态</th>'
            '<th>注入回执</th><th>消费回执</th><th>布局</th><th>树</th><th>S_pixel</th>'
            '<th>视频层</th><th>S_state</th><th>S_pixel_state</th><th>采集方式</th>'
            '<th>回执</th><th>状态</th></tr></thead><tbody id="pbody"></tbody></table></div>'
            '<div class="legend" id="pinfo"></div>')

    # ---- B.3 交互后状态（表格 + 交互录屏视频内嵌，预算受控） ----
    _vid_pairs, _vid_n_embed = [], 0
    if inpt.mode == 'live-capture':
        # 交互录屏视频（report.interactionVideo 预算）：B.2 仅做录屏前后稳定截图对比（视频
        # 不内嵌 B.2）；有交互比对的录屏视频集中在本节内嵌——enabled（默认开）/ maxPairs
        # （内嵌对数上限，默认 6）/ maxPerVideoMb（单视频上限，默认 8MB）；超预算或超限的
        # 以 file:// 路径披露，录屏缺失/未开启如实披露，不冒充。
        _iv_cfg = (cfg.get('report') or {}).get('interactionVideo') or {}
        _iv_enabled = _iv_cfg.get('enabled', True)
        _iv_max_pairs = int(_iv_cfg.get('maxPairs', 6))
        _iv_max_mb = float(_iv_cfg.get('maxPerVideoMb', 8.0))
        _vid_pairs = [fid for fid in sorted(inter_fids)
                      if fid not in _recorded_pairs and all(interaction_video_files(fid)[e]['ok'] for e in ('source', 'target'))]
        _vid_gal, _vid_link_rows, _vid_n_embed = '', [], 0
        for _i, fid in enumerate(_vid_pairs):
            vs = interaction_video_files(fid)
            _oversize = any(vs[e]['size'] > _iv_max_mb * 1048576.0 for e in ('source', 'target'))
            _over_n = _i >= _iv_max_pairs
            if not _iv_enabled or _oversize or _over_n:
                _why = ([] if _iv_enabled else ['视频内嵌关闭（report.interactionVideo.enabled=false）'])
                _why += (['单视频超 %g MB 上限' % _iv_max_mb] if _oversize else [])
                _why += (['超出内嵌对数预算 %d' % _iv_max_pairs] if _over_n else [])
                _vid_link_rows.append(
                    '<tr><td class="mono small">%s</td><td>%s</td><td>%s</td><td>%s</td></tr>'
                    % (esc(fid),
                       _vid_link_cell(vs['source']), _vid_link_cell(vs['target']),
                       esc('；'.join(_why))))
                continue
            _src_v, _tgt_v = _vid_b64(vs['source']['abs']), _vid_b64(vs['target']['abs'])
            if not (_src_v and _tgt_v):
                _vid_link_rows.append(
                    '<tr><td class="mono small">%s</td><td>%s</td><td>%s</td><td>读取失败</td></tr>'
                    % (esc(fid), _vid_link_cell(vs['source']), _vid_link_cell(vs['target'])))
                continue
            _vid_n_embed += 1
            _vid_gal += (
                '<div class="ic" id="iv-%s"><div class="ic-h mono small">%s · 交互录屏'
                '（双端同手势全程 record；三段协议 = 录屏前稳定截图 → 录屏 → 录屏后稳定截图，'
                '截图对比见 B.2 交互卡片）</div>'
                '<div class="pair">'
                '<div><div class="cmp4-cap">① 源端录屏 · %s</div>'
                '<video controls preload="metadata" src="%s"></video></div>'
                '<div><div class="cmp4-cap">② 目标端录屏 · %s</div>'
                '<video controls preload="metadata" src="%s"></video></div>'
                '</div></div>'
                % (esc(fid), esc(fid), _mb(vs['source']['size']), _src_v,
                   _mb(vs['target']['size']), _tgt_v))
        _vid_html = ''
        if _vid_pairs or (_iv_cfg and not _recorded_pairs):
            _vid_html = (
                '<h4 id="pair-video">B.3.1 交互录屏视频（有交互比对的双端成对 mp4）</h4>'
                '<div class="legend">录屏场景分工：B.2 交互卡片只做<b>录屏前 / 录屏后稳定截图</b>'
                '对比（视频不内嵌 B.2）；录屏视频集中在<b>本节</b>内嵌（预算受控：内嵌对数上限 '
                'maxPairs=%d、单视频上限 maxPerVideoMb=%g MB，可经 eval-config '
                '`report.interactionVideo` 配置；超预算/超限/缺失以 file:// 路径与原因披露，'
                '不冒充、不静默）。录屏证据缺失不作废交互证据（采集侧口径）。</div>'
                % (_iv_max_pairs, _iv_max_mb))
            if _vid_gal:
                _vid_html += _vid_gal
            elif _iv_enabled:
                _vid_html += na('无可内嵌的双端交互录屏（本轮未开启录屏或 mp4 未产出；分母保留）')
            if _vid_link_rows:
                _vid_html += ('<h4>超预算 / 受限的交互录屏（file:// 路径披露）</h4>'
                              '<div class="scroll"><table><tr><th>fixture</th><th>源端 mp4</th>'
                              '<th>目标端 mp4</th><th>原因</th></tr>'
                              + ''.join(_vid_link_rows) + '</table></div>')
        # ---- 交互有效性视图（interaction-effect-v1）：源端Δ×目标端Δ 处置矩阵 ----
        # 权威口径 = render-fidelity 回执 G13 effect 块（_rf_eff，见 pair 区块开头定义）；
        # 回执缺时由交互采集行的 interactionEffect（双端 changed/channels）派生展示口径
        # 并披露「采集行派生」。
        def ia_effect_view(fid):
            e = _rf_eff.get(fid)
            if e:
                def _ch(end):
                    ie = e.get(end) or {}
                    chs = ie.get('channels') or []
                    return ('✔ %s' % '+'.join(chs)) if chs else '✘（无可观测变化）'
                return (_ch('source'), _ch('target'), e.get('verdict'),
                        '；'.join(e.get('reasons') or []))
            s_ie = (ivarow['source'].get(fid) or {}).get('interactionEffect') or {}
            t_ie = (ivarow['target'].get(fid) or {}).get('interactionEffect') or {}
            if not s_ie and not t_ie:
                return '—', '—', None, '未经交互有效性判据（render-fidelity 回执与采集行 interactionEffect 均缺）'

            def _ch2(ie):
                chs = ie.get('channels') or []
                return ('✔ %s' % '+'.join(chs)) if chs else '✘（无可观测变化）'
            if s_ie.get('changed') and t_ie.get('changed'):
                v = 'EFFECT_PARITY'
            elif s_ie.get('changed'):
                v = 'MISSING_INTERACTION_EFFECT'
            elif t_ie.get('changed'):
                v = 'EXTRA_INTERACTION_EFFECT'
            else:
                v = 'INVALID_NO_OBSERVABLE_CHANGE'
            return _ch2(s_ie), _ch2(t_ie), v + '（采集行派生）', ''

        ia_rows = ''
        for fid in sorted(inter_fids):
            q, idm = ia_qualified(fid), ia_identity(fid)
            _vs = interaction_video_files(fid)
            _vid_cell = ('双端 · B.3.2' if fid in _recorded_pairs
                         else '双端 ✔' if (_vs['source']['ok'] and _vs['target']['ok'])
                         else '单端/缺失' if (_vs['source']['ok'] or _vs['target']['ok'])
                         else '未开启' if not (_vs['source']['na'] or _vs['target']['na']) else '录屏失败')
            _se, _te, _vd, _why = ia_effect_view(fid)
            _vd_bad = _vd in ('MISSING_INTERACTION_EFFECT', 'EXTRA_INTERACTION_EFFECT',
                              'INVALID_NO_OBSERVABLE_CHANGE')
            _vd_html = ('<b style="color:%s">%s</b>' % ('#c0392b' if _vd_bad else '#0a7d32', esc(_vd))
                        if _vd else '<span class="na">未经判据</span>')
            if _why:
                _vd_html += '<div class="cmp4-meta small">%s</div>' % esc(_why[:120])
            ia_rows += ('<tr><td class="mono small">%s</td><td>%s</td><td>%s</td>'
                        '<td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td>'
                        '<td>%s</td><td>%s</td></tr>'
                        % (esc(fid), '✔' if q else '✘',
                           '✔' if idm else ('?' if idm is None else '✘'),
                           fmt((pxrow.get(fid + '#after') or {}).get('ssim'), 4),
                           fmt(sp_of(fid + '#after'), 4), fmt(S_EVT.get(fid), 4),
                           _vid_cell, _se, _te, _vd_html))
        # 交互有效性缺陷 / 无效样本 → E 区随分披露（G13 处置矩阵的缺陷侧）
        for fid, e in (sorted(_rf_eff.items()) if _rf_eff else []):
            v = e.get('verdict')
            if v == 'MISSING_INTERACTION_EFFECT':
                issues.append('交互行为缺失：%s —— 源端交互后有可观测变化、目标端无（行为未迁移；'
                              '非 N/A，属迁移缺陷，逐条见 B.3 交互判定列）' % fid)
            elif v == 'EXTRA_INTERACTION_EFFECT':
                issues.append('目标端多余交互行为：%s —— 目标端交互后出现源端没有的变化'
                              '（多余/意外行为，差异披露）' % fid)
            elif v == 'INVALID_NO_OBSERVABLE_CHANGE':
                issues.append('无效交互样本（双端无可观测变化，留分母）：%s —— 根因分类：纯埋点未声明'
                              '（补 tracking-only 声明）/ mock 不触发变化（换数据重采）/ 点击无处理区域'
                              '（换交互目标）/ 上下文错位（转页面级重测）' % fid)
        _eff_counts = ((rf.get('interactionValidationSamples') or {}).get('effectCounts') or {}) if rf else {}
        _eff_note = (' · 交互有效性判定分布：' + ' / '.join(
            '%s %s' % (k, v) for k, v in sorted(_eff_counts.items()))
            + '（G13 interaction-effect-v1：交互前后必须有 UI（像素/DOM/数据）上的变化，'
              '无变化的空确认不构成交互验证；纯埋点交互须声明 tracking-only 且有事件回执佐证）'
        ) if _eff_counts else ''
        IA = ('<h3 id="pair-interaction">B.3 交互后状态（有交互分型）</h3>'
              '<div class="legend">交互样本门槛（G13）：双端四图 + 双树 + 事件回执 + '
              'FIXTURE_BOUND 齐备 ∧ <b>源端交互可观测变化</b>（interaction-effect-v1：Δpixel/ΔDOM/'
              'Δdata 任一非平凡——「点了但什么都没发生」不构成交互验证；纯埋点/纯数据交互须声明 '
              'tracking-only 且有事件回执佐证）；静态卡片带点击不算样本。录屏场景：B.2 交互卡片仅做'
              '录屏前/录屏后稳定截图对比（视频不内嵌 B.2），录屏视频在本节内嵌（预算受控）。%s</div>'
              '<table><tr><th>fixture</th><th>合格</th><th>after 身份</th>'
              '<th>#after SSIM</th><th>#after S_pixel</th><th>S_state</th><th>录屏</th>'
              '<th>源端变化</th><th>目标端变化</th><th>交互判定</th></tr>'
              + ia_rows + '</table>' + _vid_html) if ia_rows else ''
    else:
        IA = ('<h3 id="pair-interaction">B.3 交互后状态</h3>'
              + na('本轮未实拍（交互四图协议待实拍轮执行；分母保留') + '）')

    # ---- B.3.2 瞬态/视频行为（video-channel transient 协议；video_metrics.py 回执） ----
    # 契约：references/video-channel-transient-protocol.md（谁需要录屏/关键帧对齐/
    # N 段重复协议/时序判定/双通道披露）。时序组单独披露不进 videoComposite。
    VB = ''
    _tv_n = 0
    if _vrows:
        def _t_cell(t):
            if not t:
                return '—'
            ap, di, du = t.get('appearFrame'), t.get('disappearFrame'), t.get('durationSec')
            if di is None or du is None:
                return '出现 f%s → <b>无消失</b>（不闭合）' % ap if ap is not None else '—'
            return 'f%s → f%s · <b>%ss</b>' % (ap, di, du)

        def _conv_cell(st):
            out = ''
            for end in ('source', 'target'):
                ap = os.path.join(pt.end_dir(end), st + '.video-anchors.json')
                d = L.load_json(ap, {}) if os.path.exists(ap) else {}
                c = d.get('convergence') or {}
                if c:
                    out += ('%s：%s%s%s<br>' % (
                        '源端' if end == 'source' else '目标端',
                        '✔ 收敛' if c.get('converged') else '✘ 未收敛',
                        ('（%s 段 duration %s-%ss）' % (len(d.get('repeats') or []),
                                                        c.get('durationRange', [0])[0],
                                                        c.get('durationRange', [0, 0])[1])
                         if c.get('durationRange') else ''),
                        '（三段一致不闭合 = 可复现发现）' if c.get('allUnclosed') else ''))
            return out or '—'

        def _static_cell(st):
            g = gate_rows.get(st) or {}
            if g.get('verdict') == 'COMPARABLE':
                return '静态可比（像素证据在 B.2）'
            codes = '；'.join(x.get('code') or '' for x in (g.get('reasons') or [])[:2])
            return '静态 N/A（%s）· 录屏通道补行为证据（双通道分列披露）' % (codes or '门禁回执')

        _vrows_html = ''
        for r in _vrows:
            if not r.get('transient'):
                continue
            t = r['transient']
            _vrows_html += (
                '<tr><td class="mono small">%s</td><td><b>%s</b></td>'
                '<td class="small">%s</td><td class="small">%s</td>'
                '<td>%s</td><td>%s</td><td>%s</td><td class="small">%s</td>'
                '<td class="small">%s</td></tr>'
                % (esc(r.get('state')), esc(t.get('verdict') or '—（无瞬态窗口）'),
                   _t_cell(t.get('source')), _t_cell(t.get('target')),
                   (fmt(t.get('deltaDurationSec'), 2) + 's' if (t.get('deltaDurationSec') is not None) else '—'),
                   (fmt(t.get('anchorDeltaSec'), 3) + 's' if (t.get('anchorDeltaSec') is not None) else '—'),
                   fmt(r.get('keyframeSsimMean'), 4) or '—',
                   '✔ shift=%s 帧' % r.get('anchorShiftFrames') if r.get('anchorAligned') else '✘',
                   _static_cell(r.get('state'))))
        # 瞬态录屏内嵌（report.transientVideo 预算；与 B.3.1 交互录屏同机制独立预算）
        _tv_cfg = ((inpt.cfg.get('report') or {}).get('transientVideo')) or {}
        _tv_enabled = _tv_cfg.get('enabled', True)
        _tv_max_pairs = int(_tv_cfg.get('maxPairs', 4))
        _tv_max_mb = float(_tv_cfg.get('maxPerVideoMb', 8.0))
        _tv_gal, _tv_link_rows = '', []
        _tv_states = [r['state'] for r in _vrows]
        for _i, st in enumerate(_tv_states):
            _fs = {e: {'abs': os.path.join(pt.end_dir(e), st + '.mp4'),
                       'rel': 'ends/%s/%s.mp4' % (e, st)} for e in ('source', 'target')}
            for e in ('source', 'target'):
                _fs[e]['ok'] = os.path.exists(_fs[e]['abs'])
                _fs[e]['size'] = os.path.getsize(_fs[e]['abs']) if _fs[e]['ok'] else 0
            if not all(_fs[e]['ok'] for e in ('source', 'target')):
                continue
            _oversize = any(_fs[e]['size'] > _tv_max_mb * 1048576.0 for e in ('source', 'target'))
            _over_n = _tv_n >= _tv_max_pairs
            if not _tv_enabled or _oversize or _over_n:
                _why = ([] if _tv_enabled else ['视频内嵌关闭（report.transientVideo.enabled=false）'])
                _why += (['单视频超 %g MB 上限' % _tv_max_mb] if _oversize else [])
                _why += (['超出内嵌对数预算 %d' % _tv_max_pairs] if _over_n else [])
                _tv_link_rows.append(
                    '<tr><td class="mono small">%s</td><td>%s</td><td>%s</td><td>%s</td></tr>'
                    % (esc(st), _vid_link_cell(_fs['source']), _vid_link_cell(_fs['target']),
                       esc('；'.join(_why))))
                continue
            _sv, _gv = _vid_b64(_fs['source']['abs']), _vid_b64(_fs['target']['abs'])
            if not (_sv and _gv):
                _tv_link_rows.append(
                    '<tr><td class="mono small">%s</td><td>%s</td><td>%s</td><td>读取失败</td></tr>'
                    % (esc(st), _vid_link_cell(_fs['source']), _vid_link_cell(_fs['target'])))
                continue
            _tv_n += 1
            _buttons = ''.join(
                '<button type="button" data-video-seek="%d,%d">第 %d 步</button>' %
                (step['source']['startMs'], step['target']['startMs'], step['step'])
                for step in _vrows[_i].get('gestures', {}).get('steps', []))
            _tv_gal += (
                '<div class="ic" id="tv-%s"><div class="ic-h mono small">%s · 交互过程录屏</div>'
                '<div class="video-toolbar"><button type="button" data-video-seek="0,0">双端重播</button>'
                '<button type="button" data-video-pause>双端暂停</button>%s</div>'
                '<div class="pair">'
                '<div><div class="cmp4-cap">① 源端录屏 · %s</div>'
                '<video controls muted playsinline preload="metadata" src="%s"></video></div>'
                '<div><div class="cmp4-cap">② 目标端录屏 · %s</div>'
                '<video controls muted playsinline preload="metadata" src="%s"></video></div>'
                '</div></div>'
                % (esc(st), esc(st), _buttons, _mb(_fs['source']['size']), _sv,
                   _mb(_fs['target']['size']), _gv))
        _tv_counts = ((inpt.video.get('summary') or {}).get('transientVerdicts') or {})
        VB = '<h3 id="pair-transient">B.3.2 交互录屏与时序指标</h3>'
        if module:
            VB += ('<table><tr><th>页面</th><th>基础页分</th><th>交互录屏分</th></tr>')
            for item in inpt.ui_scores['pageStates']:
                name = item['state']
                value = (points(motion_part['byPage'].get(name)) if name in cfg['moduleUi']['interactivePages']
                         else '未列为交互样本')
                if name in motion_part['missingReasons']:
                    value += ' · ' + esc(motion_part['missingReasons'][name])
                VB += '<tr><td>%s</td><td>%s</td><td>%s</td></tr>' % (
                    esc(name), points(static_part['byPage'].get(name)), value)
            VB += '</table>'
        VB += '<p>' + esc(video_formula) + '</p>' + video_details(_vrows)
        VB += (
            '<div class="legend">录屏通道与静态截图<b>互补</b>（契约：'
            'references/video-channel-transient-protocol.md）：transient/幂等/round-trip 类'
            '行为与短瞬态只有录屏可证。时序判定矩阵：TRANSIENT_PARITY（双端闭合且时长差在'
            '容差内）/ DURATION_MISMATCH（时长差超容差）/ <b>ONE_SIDED（一端闭合、另一端同窗'
            '无消失 = 瞬态生命周期未迁移，迁移缺陷）</b> / UNCLOSED（双端不闭合，延长窗重采）。'
            '时序组单独披露<b>不进 videoComposite</b>。视频判定不搬静态色数门'
            '（扁平色 UI 的色数上限是静态计量边界，非还原度边界）。%s</div>'
            '<table><tr><th>状态</th><th>瞬态判定</th><th>源端窗口（出现→消失）</th>'
            '<th>目标端窗口</th><th>Δduration</th><th>Δt（锚）</th><th>关键帧SSIM</th>'
            '<th>锚对齐</th><th>静态通道对账</th><th>重复收敛（N 段）</th></tr>'
            + _vrows_html + '</table>' + (
                '<div class="legend small">瞬态判定分布：%s · 其余 %d 态无录屏（VIDEO_FREEZE_MISSING'
                ' 留分母；transient/幂等类须按协议补录屏，稳态类截图+树为主）</div>'
                % (' / '.join('%s %s' % kv for kv in sorted(_tv_counts.items())),
                   max(0, len(states) - len(_vrows))) if _tv_counts else '') if _vrows_html else '')
        VB += _tv_gal
        if _tv_link_rows:
            VB += ('<h4>超预算 / 受限的录屏（file:// 路径披露）</h4>'
                   '<div class="scroll"><table><tr><th>状态</th><th>源端 mp4</th>'
                   '<th>目标端 mp4</th><th>原因</th></tr>'
                   + ''.join(_tv_link_rows) + '</table></div>')

    # B 区单一 section 收口：B.1 总览 → B.2 按类型四列（内嵌类型子导航）→ B.3 交互后状态 → B.3.2 瞬态/视频 → B.4 低分 Top
    UI_BODY = pair_html + IA + VB + pair4 + '</section>'

    # ---- C · 评估依据（C.1 冻结数据与截图采样 / C.2 指标计算 / C.3 门禁与回执状态 / C.4 文件指纹） ----
    _c_chips = [('ev-data', 'C.1 冻结数据与截图采样')]
    if metric_html:
        _c_chips.append(('ev-metrics', 'C.2 指标计算（像素 / DOM）'))
    _c_chips += [('ev-gates', 'C.3 门禁与回执状态'), ('ev-files', 'C.4 文件指纹')]
    ev = ['<section class="sec" id="ev-overview">'
          '<h2>C · 评估依据<span class="sec-cap">：截图采样 · 指标计算 · 状态 · 文件指纹</span></h2>'
          + subnav(_c_chips)]
    bundle_note = '—'
    bundle_seal = str(inpt.manifest.get('bundleSeal') or '')
    if bundle_seal:
        bundle_note = 'seal %s…' % bundle_seal[:16]
    prov_stats = inpt.manifest.get('provenanceStats') or {}
    ev.append('<h3 id="ev-data">C.1 冻结数据与截图采样</h3>')
    ev.append('<div class="kv"><span>冻结数据 / dataKey</span><b>%s（%s）</b></div>'
              % (esc(inpt.cfg.get('dataContract', {}).get('frozenBundlePath', 'mock-set/frozen')),
                 esc(bundle_note)))
    _ps = dict(prov_stats or {})
    if not _ps:                                     # 无分类统计时退化为 frozen/非冻结二分
        _ps = {'frozen': sum(1 for f in fixtures_meta.values() if f.get('standard') == 'frozen'),
               '非冻结': len(fixtures_meta) - sum(1 for f in fixtures_meta.values()
                                                if f.get('standard') == 'frozen')}
    _ps_txt = ' · '.join('%s %s' % (k, fmt(v)) for k, v in _ps.items())
    _ps_sum = sum(v for v in _ps.values() if isinstance(v, (int, float)))
    ev.append('<div class="kv"><span>fixture 来源</span><b>%s（合计 %s/%s）· after %s</b></div>'
              % (_ps_txt, fmt(_ps_sum), fmt(len(fixtures_meta)), fmt(len(inpt.manifest.get('after') or []))))
    ev.append('<div class="kv"><span>静态绑定证明</span><b>fixtures=%s allEqual=%s · 源 %s / 目标 %s</b></div>'
              % (fmt(inpt.proof.get('fixtures')), esc(str(inpt.proof.get('allEqual'))),
                 esc(str(inpt.proof.get('sourceSha256', ''))[:12] or '—'),
                 esc(str(inpt.proof.get('targetSha256', ''))[:12] or '—')))
    # 截图采样数据（capture-manifest 双端实测：std/colors/size/绑定/树）
    if inpt.mode == 'live-capture' and (caprow['source'] or caprow['target']):
        sm_rows = ''
        for fid in sorted(set(list(caprow['source']) + list(caprow['target']))):
            cs = caprow['source'].get(fid) or {}
            ct = caprow['target'].get(fid) or {}
            meta = fixtures_meta.get(fid) or {}
            sm_rows += ('<tr><td class="mono small">%s</td><td>%s</td><td class="mono small">%s</td>'
                        '<td>%s / %s / %s</td><td>%s / %s / %s</td>'
                        '<td>%s · %s</td><td>%s · %s</td></tr>'
                        % (esc(fid),
                           esc((stmeta.get(fid) or meta).get('unit', '')),
                           esc(str(meta.get('provenance', meta.get('standard', '')))[:60]),
                           fmt(cs.get('std')), fmt(cs.get('colors')), fmt(cs.get('size')),
                           fmt(ct.get('std')), fmt(ct.get('colors')), fmt(ct.get('size')),
                           '✔' if cs.get('fixtureBound') else '✘',
                           '✔' if cs.get('treeOk') else '✘',
                           '✔' if ct.get('fixtureBound') else '✘',
                           '✔' if ct.get('treeOk') else '✘'))
        ev.append('<h4>截图采样数据（capture-manifest 双端实测）</h4>'
                  '<div class="scroll"><table><tr><th>fixture</th><th>unit</th><th>来源</th>'
                  '<th>源端 std / colors / size</th><th>目标端 std / colors / size</th>'
                  '<th>源端 bound · tree</th><th>目标端 bound · tree</th></tr>'
                  + sm_rows + '</table></div>')
    # C.2 指标计算（无指标数据时整块隐藏，chips 同步隐藏）
    if metric_html:
        ev.append(metric_html)
    ev.append('<h3 id="ev-gates">C.3 门禁与回执状态（含义与影响）</h3>')
    ev.append('<div class="legend">每条回执管什么、状态如何影响本轮分数：BLOCKED/未生成 ≠ 通过——'
              '对应维度按 N/A 留分母处理（诚实交付口径）。</div>')
    ev.append('<div class="scroll"><table><tr><th>回执</th><th>状态</th>'
              '<th>含义（管什么）</th><th>影响（对分数意味着什么）</th></tr>')
    for name, g in gates.items():
        if not isinstance(g, dict):
            g = {}
        _st = esc(g.get('verdict') or ('在场' if g else '未生成'))
        _meaning, _impact = GATE_DESC.get(name, ('—', '—'))
        ev.append('<tr><td class="mono small">receipts/%s</td><td><b>%s</b></td>'
                  '<td class="small">%s</td><td class="small">%s</td></tr>'
                  % (esc(name), _st, _meaning, _impact))
    ev.append('</table></div>')
    files = [('eval-config.json', cfg_path),
             ('mock-set/manifest.json', pt.manifest),
             ('mock-set/binding-proof.json', os.path.join(pt.mock_set, 'binding-proof.json')),
             ('mock-set/calibration.json', pt.calibration),
             ('receipts/start-origin-calibration.json',
              os.path.join(pt.receipts, 'start-origin-calibration.json')),
             ('receipts/render-fidelity.json',
              os.path.join(pt.receipts, 'render-fidelity.json')),
             ('receipts/comparability-gate.json',
              os.path.join(pt.receipts, 'comparability-gate.json')),
             ('receipts/injection-summary.json',
              os.path.join(pt.receipts, 'injection-summary.json')),
             ('receipts/capture-audit.json',
              os.path.join(pt.receipts, 'capture-audit.json')),
             ('receipts/pixel-determinism-check.json',
              os.path.join(pt.receipts, 'pixel-determinism-check.json')),
             ('ends/dom-adapter-missing.json',
              os.path.join(pt.root, 'dom-adapter-missing.json')),
             ('metrics/pixel-metrics.json', os.path.join(inpt.metrics_dir, 'pixel-metrics.json')),
             ('metrics/dom-metrics.json', os.path.join(inpt.metrics_dir, 'dom-metrics.json')),
             ('metrics/ui-scores.json', os.path.join(inpt.metrics_dir, 'ui-scores.json')),
             ('metrics/code-fidelity.json', os.path.join(inpt.metrics_dir, 'code-fidelity.json')),
             ('mock-set/ui-analysis-summary.json',
              os.path.join(pt.mock_set, 'ui-analysis-summary.json'))]
    files += [('receipts/' + os.path.basename(fp), fp) for fp in inpt.injection_receipts]
    ev.append('<h3 id="ev-files">C.4 文件指纹（本轮真实读取）</h3>'
              '<table><tr><th>产物</th><th>路径</th>'
              '<th>sha256(16)</th></tr>')
    for label, fp in files:
        if os.path.exists(str(fp)):
            ev.append('<tr><td>%s</td><td class="mono small">%s</td><td class="mono small">%s</td></tr>'
                      % (esc(label), esc(fp), esc(L.sha256_file(fp)[:16])))
        else:
            ev.append('<tr><td>%s</td><td colspan="2">%s</td></tr>' % (esc(label), na('不存在')))
    ev.append('</table></section>')
    EVIDENCE = ''.join(ev)

    # ---- D · 口径与限制 ----
    _video_pairs = len(_vid_pairs) + len(_recorded_pairs)
    _capture_label = ('截图与双端录屏（%d 对）' % _video_pairs if _video_pairs else '只截图（无录屏）')
    lim = ['<section class="sec" id="lim">'
           '<h2>D · 口径与限制<span class="sec-cap">：诊断口径 · 分母规则 · 判定规则</span></h2>'
           '<div class="formula">口径：pixel-with-tree-diagnostics-v1（诊断层，不冒充验收）。'
           '像素：SSIM/MSE/PSNR/LPIPS + 差异热力图（Edge SSIM/MAE/色差为参考指标不计分）；'
           'DOM：nodeCountRatio 0.2 / roleParity 0.3 / depthProfileF1 0.2 / 同角色布局匹配率 0.3'
           '（textDomF1 和已匹配节点平均 IoU 单列）。采集方式为' + _capture_label + '。录屏与静态可比性分别判定。</div><ul class="small">']
    lim.append('<li>起点对齐（同起点）：alignPad 唯一规范源 <span class="mono">mock-set/calibration.json'
               '</span>（当轮实测，provenance=measured）；宿主 fail-closed（缺注入即 '
               'ALIGN_PAD_MISS），零硬编码回退；precondition=同冻结数据 + 同容器 + 同 scrollTop'
               ' + 同导航壳（start-alignment.md C1–C10）。</li>')
    for side in ('source', 'target'):
        params = L.live_params(cfg, side)
        lim.append('<li>%s 截图稳定性配置：settle ≥ %ss，灰度 MAE &lt; %s。不可比样本保留分母。</li>'
                   % (esc(inpt.end_labels[side]), fmt(params['settleMinSec']), fmt(params['stableMaeMax'])))
    lim.append('<li>可比性来源：%s；无门禁回执时本报告内联复算同规则并显式披露。</li>'
               % ('comparability-gate 回执' if cmp_from_gate else '未运行可计分门禁'))
    lim.append('<li>SSIM 全分辨率口径与 单表面对比 的降采样视觉分不可互比；'
               'code-level 诊断分与像素分不可互比。</li>')
    _pxs = inpt.px.get('summary') or {}
    _px_modes = {(r.get('crop') or {}).get('mode') for r in px_all}
    if 'own-boxes' in _px_modes:
        _sd = _pxs.get('subjectDelta') or {}
        lim.append('<li>像素分比较区域：各端按自身主体框裁剪、左上角对齐后比较交集（crop.scoreAlign=own）。'
                   '两端部件相差 1–2px 时同一坐标的并集框会把整体平移算成差异，故位置/尺寸差<b>不计入像素分</b>，'
                   '逐状态列在匹配对卡片（主体框 Δ）。本轮主体框位置差超过 %s px 的状态 %s 个、'
                   '尺寸差超过 %s px 的 %s 个%s；两端主体框互不相交（部件渲染在不同位置）的 %s 个状态'
                   '仍按逐位置各比一次取最差。尺寸差本身是布局差异，由主体框 Δ 与 DOM 同角色布局匹配率反映，'
                   '不反映在像素分里。</li>'
                   % (fmt(_sd.get('flagPx')), fmt(len(_sd.get('overPosition') or [])),
                      fmt(_sd.get('flagPx')), fmt(len(_sd.get('overSize') or [])),
                      ('（最大 |Δ| 位置 %s/%s px、尺寸 %s/%s px）' % tuple(
                          fmt((_sd.get('maxAbs') or {}).get(k), 0) for k in ('dx', 'dy', 'dw', 'dh')))
                      if _sd.get('maxAbs') else '',
                      fmt(len(_sd.get('positionMismatch') or []))))
    if (str(EL.crop_cfg(cfg).get('scoreAlign') or 'own') == 'diff-bbox'
            and {'diff-bbox', 'subject-bbox'} & _px_modes):
        _sd = _pxs.get('subjectDelta') or {}
        lim.append('<li>像素分比较区域：双端先剔状态栏裁到同一区间，再按「像素差非全 0」的'
                   '首/末行、首/末列取共同包围盒（crop.scoreAlign=diff-bbox），双端同框同坐标：'
                   '部件的位置差和尺寸差都<b>计入像素分</b>；差异区外完全一致的边缘不参与指标；'
                   '双端逐像素一致回退整图、差异区边长 &lt; 8 px 回退主体并集框（row.crop.reason）。'
                   '本轮主体框位置差超过 %s px 的可比状态 %s 个、'
                   '尺寸差超过 %s px 的 %s 个。</li>'
                   % (fmt(_sd.get('flagPx')),
                      fmt(sum(1 for r in px_all if cmp_ok(r.get('state'))
                              and max(abs((r.get('crop') or {}).get('subjectDelta', {}).get(k, 0))
                                      for k in ('dx', 'dy')) > float(_sd.get('flagPx') or 0))),
                      fmt(_sd.get('flagPx')),
                      fmt(sum(1 for r in px_all if cmp_ok(r.get('state'))
                              and max(abs((r.get('crop') or {}).get('subjectDelta', {}).get(k, 0))
                                      for k in ('dw', 'dh')) > float(_sd.get('flagPx') or 0)))))
    if str(EL.crop_cfg(cfg).get('scoreAlign') or 'own') == 'union' and 'subject-bbox' in _px_modes:
        _sd = _pxs.get('subjectDelta') or {}
        lim.append('<li>像素分比较区域：两端先裁到同一区间剔除状态栏，再按双端主体框的并集框'
                   '（crop.scoreAlign=union）在同一坐标上比较。部件的位置差和尺寸差都<b>计入像素分</b>，'
                   '一端没有内容的区域按实际画面（背景）参与比较；两端部件只相差 1–2 px 时，'
                   '这种口径也会把整体平移算成差异。本轮主体框位置差超过 %s px 的状态 %s 个、'
                   '尺寸差超过 %s px 的 %s 个（均只数可比状态）。</li>'
                   % (fmt(_sd.get('flagPx')),
                      fmt(sum(1 for r in px_all if cmp_ok(r.get('state'))
                              and max(abs(((r.get('crop') or {}).get('subjectDelta') or {}).get(k, 0))
                                      for k in ('dx', 'dy')) > float(_sd.get('flagPx') or 0))),
                      fmt(_sd.get('flagPx')),
                      fmt(sum(1 for r in px_all if cmp_ok(r.get('state'))
                              and max(abs(((r.get('crop') or {}).get('subjectDelta') or {}).get(k, 0))
                                      for k in ('dw', 'dh')) > float(_sd.get('flagPx') or 0)))))
    if _pxs.get('thresholdBasis') or ('own-boxes' in _px_modes):
        _nf = L.load_json(os.path.join(inpt.metrics_dir, 'noise-floor.json'), {}) or {}
        _nf_basis = _nf.get('scoringBasis') if _nf.get('calibrated') else None
        _consistent = bool(_nf_basis) and ('own-boxes' in _px_modes) == ('own-boxes' in _nf_basis)
        _tb = _pxs.get('thresholdBasis') or '验收阈值与噪声底按整图标定；裁剪口径下按阈值判定的通过与否只作参考'
        if _nf.get('calibrated'):
            # 以当前 noise-floor.json 为准（eval_lib.threshold_basis）：指标文件可能早于噪声底标定生成
            lim.append('<li><b>阈值口径</b>：%s</li>' % EL.threshold_basis(inpt.cfg, inpt.metrics_dir))
        else:
            lim.append('<li><b>阈值口径</b>：%s</li>'
                       % (esc(_tb) + '；噪声底未标定，按阈值判定的通过与否仅作参考'))
    lim.append('<li>目标端布局树不暴露文本节点时 textDomF1 为通道口径（能力缺失），'
               '文本一致性由像素通道承担，不冒充内容不一致。</li>')
    if inpt.scope == 'full':
        lim.append('<li>综合评估（UI + 功能 + 代码质量）：功能维度结论见 report-functional.html（明细 #2），'
                   '代码质量与性能见 report-code-quality.html，汇总看板见 report.html'
                   '（入口见右上角「其他报告」）；各维度独立成章、互不加权，'
                   '不用 UI 分替代功能覆盖率。</li>')
    else:
        lim.append('<li>功能维度本轮未评估（UI-only · N/A），不用 UI 分替代功能还原度；'
                   'report-functional.html / report.html 汇总看板未生成（N/A）。</li>')
    for extra in ((cfg.get('liveCapture') or {}).get('reportNotes') or []):
        lim.append('<li>%s</li>' % esc(extra))
    lim.append('</ul></section>')
    LIMITS = ''.join(lim)

    # ---- E · 未解决问题 ----
    if inpt.mode == 'live-capture':
        _rf12e = (inpt.gates.get('render-fidelity') or {}).get('dualEndCorrectRender') or {}
        if isinstance(_rf12e.get('count'), int) and isinstance(_rf12e.get('total'), int):
            issues.append('<b>双端正确 render %s/%s</b>（口径：render-fidelity 回执 G12·主体裁剪）：'
                          '低信息量 %s 条、空白/单端空白 %s 条%s，均留分母不评分（逐条见匹配对卡片）。'
                          % (_rf12e['count'], _rf12e['total'], len(lowcolor), len(blank_fids),
                             ('、其他 N/A %s 条' % len(other_na)) if other_na else ''))
        else:
            issues.append('<b>双端正确 render %s/%s</b>（口径：%s）：低信息量 %s 条、空白/单端空白 %s 条%s，'
                          '均留分母不评分（逐条见匹配对卡片）。'
                          % (len(dual_render), len(caprow['source'] or []), render_basis, len(lowcolor), len(blank_fids),
                             ('、其他 N/A %s 条' % len(other_na)) if other_na else ''))
        if blank_fids:
            issues.append('<b>空白/单端空白</b>：%s。' % '、'.join(blank_fids[:12]))
        unq = [f for f in inter_fids if not ia_qualified(f)]
        if unq:
            issues.append('<b>交互样本不合格 %s/%s</b>（四图/双树/事件回执缺口）：%s。'
                          % (len(unq), len(inter_fids), '、'.join(unq[:12])))
        if not inpt.gates.get('render-fidelity'):
            issues.append('G12/G13 render-fidelity 回执未运行，交互/渲染宣称受限于本表实测计数。')
        if not inpt.gates.get('comparability-gate'):
            issues.append('未运行独立 comparability_gate.py 门禁（本轮为报告内联复算）；'
                          '正式验收轮需先产回执。')
        issues.append('噪声底未标定 / 未做像素双跑复核；不宣称跨环境 bit-identical。')
        _vc = (inpt.video.get('summary') or {}).get('videoComposite') or {}
        _vna, _vsc = _vc.get('na'), _vc.get('n')
        if _vna is None:
            _us = inpt.ui_scores.get('summary') or {}
            _vna, _vsc = _us.get('videoNa'), _us.get('videoScored')
        if isinstance(_vna, int) and _vna > 0 and not _vsc:
            issues.append('%s 态无可计分录屏，请核对视频及时间线，'
                          'videoComposite N/A 留分母；时序行为（加载/滚动/骨架过渡）未验证。' % _vna)
    elif inpt.mode == 'static-diagnostic':
        issues.append('像素/DOM/视频/OCR 通道全部未采集（0 计分，N-A 留分母）：'
                      '下一轮先建「源端录制→冻结→目标 fail-closed 回放」链'
                      '（live_capture_* 前置链），再评分回填。')
        cf = inpt.code_fid.get('summary') or {}
        for it in (cf.get('openIssues') or [])[:12]:
            issues.append('code-fidelity：%s' % esc(str(it))[:160])
        missing = [m.get('source') for m in (inpt.analysis_summary.get('mapping') or [])
                   if m.get('method') == 'missing']
        if missing:
            issues.append('missing 映射（未迁移，留分母）：%s。' % '、'.join(missing[:12]))
    for extra in ((cfg.get('run') or {}).get('openIssues') or []):
        issues.append(esc(str(extra))[:300])
    ISSUES = ('<section class="sec" id="issues">'
              '<h2>E · 未解决问题<span class="sec-cap">：随分数披露 · 保留分母</span></h2>'
              '<div class="disc"><ol>'
              + ''.join('<li>%s</li>' % i for i in issues)
              + '</ol></div><div class="legend">以上 N/A/留分母项不是 0 分、不是通过、不是省略；'
              '下一次执行须以双端隔离宿主真实注入渲染 + before/after 四图 + 注入/触发回执回填后重新计分。'
              '</div></section>')
    # KPI「未解决问题」卡数量回填（issues 列表此时定型；token 泄漏会被占位符残留检查拦截）
    KPI = KPI.replace('__OPEN_ISSUES_N__', str(len(issues)))

    # ---- 头部 ----
    badges = (badge('UI 维度详细报告', 'b')
             + badge('诊断评分 · 不冒充正式验收', 'y')
             + (badge('实拍轮 · ' + _capture_label, 'g') if inpt.mode == 'live-capture'
                else badge('静态诊断轮 · 像素层 N/A 留分母', 'n'))
             + (badge('四列对比 · 差异热力/叠加黄线可拖', 'b') if inpt.mode == 'live-capture' else '')
             + (badge('综合评估 · 功能维度见 #2', 'b') if inpt.scope == 'full'
                else badge('功能维度未评估 · N/A', 'n')))
    denom = ('%d 状态（静态 %d + after %d + 页面 %d）；可比 %d / N-A %d'
             % (len(states), len(statics), len(states) - len(statics) - len(page_states),
                len(page_states), len(states) - na_n, na_n))
    if cfg.get('offlineVideo') and page_checks:
        denom = ('基础页 %d/%d 可计分 · 另列 %d 个操作后截图状态 · 交互页录屏覆盖 %d/%d'
                 % (len(scored_pages), page_diag['total'], sum(s['state'].endswith('#after') for s in states),
                    len(_recorded_pairs),len(inter_fids)))
    data_key = (bundle_seal[:24] + '…') if bundle_seal else '—（本轮无冻结包）'
    if inpt.mode != 'live-capture':
        denom = '状态分母 %d；实拍证据 0 组，全留分母' % len(states)

    # ---- 跨报告入口（右上角 xlinks）与跨维度披露：按意图路由 scope 渲染 ----
    # 单独 UI 评估（scope=ui/缺省）→ 入口隐藏；综合评估（scope=full）→ 按声明目标生成
    # 互链。互链与「先生成明细再生成汇总」无关：满轮四份报告都可能先生成后生成，
    # 因此 full 一律按 `run.reports` 声明（缺省为默认名）出链，文件是否真实存在
    # 由认证门禁 eval_intent_router R5 在 verify 阶段核验：缺失即 BLOCKED，
    # 阻断轮不得作为交付物引用（EVAL-11），不会以「完成」形态带死链交付。
    import report_templates
    out = out_path or report_templates.paths(cfg['run'])['ui']
    out_dir = os.path.dirname(os.path.abspath(str(out)))
    reports_cfg = (cfg.get('run') or {}).get('reports') or {}

    def _ui_cross_target(key, default_name):
        raw = str(reports_cfg.get(key) or default_name)
        return raw if os.path.isabs(raw) else os.path.abspath(os.path.join(pt.art, raw))

    if inpt.scope == 'full':
        entries = []
        # 综合评估默认含代码质量维度：四份报告两两互链，run.reports 只覆写文件名
        targets = [('functional', 'report-functional.html', '→ 功能还原度明细'),
                   ('codeQuality', 'report-code-quality.html', '→ 代码质量与性能明细'),
                   ('summary', 'report.html', '→ 迁移对齐汇总')]
        for key, default_name, label in targets:
            target = _ui_cross_target(key, default_name)
            entries.append('<a href="%s">%s</a>'
                           % (_html.escape(os.path.relpath(target, out_dir)), label))
        TOP_LINKS = ('<div class="xlinks" aria-label="其他报告"><div class="xlt">其他报告</div>'
                     + ''.join(entries) + '</div>')
        fn_target = _ui_cross_target('functional', 'report-functional.html')
        cq_target = _ui_cross_target('codeQuality', 'report-code-quality.html')
        sum_target = _ui_cross_target('summary', 'report.html')
        CROSS = ('综合评估（UI + 功能 + 代码质量）：功能还原度维度独立成报告 <span class="mono">%s</span>，'
                 '代码质量与性能明细见 <span class="mono">%s</span>，'
                 '汇总看板见 <span class="mono">%s</span>。各维度独立成章、互不加权；'
                 '入口见右上角「其他报告」。'
                 % (os.path.relpath(fn_target, out_dir), os.path.relpath(cq_target, out_dir),
                    os.path.relpath(sum_target, out_dir)))
    else:
        TOP_LINKS = ''
        CROSS = '功能实现维度本轮<b>未评估</b>（UI-only · N/A）；不得用 UI 分替代功能覆盖率。'

    ctx = {'RUN_ID': esc(inpt.run_id), 'RUN_SUFFIX': esc(' · ' + inpt.run_id if inpt.run_id else ''),
           'SRC_LABEL': esc(inpt.end_labels['source']), 'TGT_LABEL': esc(inpt.end_labels['target']),
           'PARADIGM': esc(inpt.paradigm), 'EVAL_SCOPE': esc(SCOPE_LABEL.get(inpt.scope, '未声明（须补 run.evaluationScope）')),
           'DENOM_LABEL': esc(denom), 'DATA_KEY_SHORT': esc(data_key),
           'TOP_LINKS': TOP_LINKS, 'BADGES': badges, 'KPI': KPI, 'KPI_LEGEND': KPI_LEGEND,
           'CROSS_LINKS': CROSS,
           'HONEST': HONEST, 'UI_BODY': UI_BODY, 'EVIDENCE': EVIDENCE,
           'LIMITS': LIMITS, 'ISSUES': ISSUES,
           'DATA_JSON': json.dumps(DATA, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')}

    with open(TEMPLATE_PATH, encoding='utf-8') as f:
        doc = f.read()
    missing_ph = [p for p in PLACEHOLDERS if p not in doc]
    if missing_ph:
        raise RuntimeError('模板缺占位符：%s' % missing_ph)
    for k in sorted(ctx, key=len, reverse=True):
        doc = doc.replace('__' + k + '__', str(ctx[k]))
    leftovers = re.findall(r'__[A-Z][A-Z0-9_]{2,}__', doc)
    if leftovers:
        raise RuntimeError('占位符残留：%s' % leftovers[:6])
    if '{{' in doc:
        raise RuntimeError('双花括号残留')
    ext = re.findall(r'(?:src|href)="https?://', doc)
    if ext:
        raise RuntimeError('外链资源引用 %d 处（报告必须自包含）' % len(ext))

    # ---- 截图证据门：live-capture 声明须有可达的截图证据（防配置串用静默降级）----
    # 指标文件存在 ≠ 截图证据可达：capture-manifest/png 按 RoundPaths 从 outputRoot/endsDir
    # 解析；输出根配错时指标照读、四列无图——曾静默产出「live-capture 模式零截图」报告。
    _embedded = doc.count('data:image')
    _embedded_vids = doc.count('data:video/mp4')
    _caps_src = inpt.caps.get('source') is not None
    _caps_tgt = inpt.caps.get('target') is not None
    if inpt.mode != 'live-capture':
        _ev = {'ok': True, 'code': 'NOT_APPLICABLE', 'mode': inpt.mode,
               'embeddedImages': _embedded, 'embeddedVideos': _embedded_vids,
               'cmp4Blocks': doc.count('cmp4-col'),
               'reason': 'static/shell 轮像素层 N/A 留分母为预期，无截图不构成缺陷'}
    elif _embedded > 0:
        _ev = {'ok': True, 'code': 'PASS', 'mode': inpt.mode,
               'embeddedImages': _embedded, 'embeddedVideos': _embedded_vids,
               'cmp4Blocks': doc.count('cmp4-col')}
    elif not (_caps_src or _caps_tgt) and (inpt.px.get('perState') or inpt.dm.get('perState')):
        _ev = {'ok': False, 'code': 'EVIDENCE_UNREACHABLE', 'mode': inpt.mode,
               'embeddedImages': 0, 'embeddedVideos': _embedded_vids,
               'cmp4Blocks': doc.count('cmp4-col'),
               'captureManifests': {'source': _caps_src, 'target': _caps_tgt},
               'reason': ('capture 证据不可达：双端 capture-manifest 缺失而指标存在（指标与截图'
                          '产物不同源）。live 轮 UI 报告须以采集产物所在目录为 outputRoot/endsDir'
                          '（通常 ends/）。四列对比无图，指标行仅作数据回放、不构成视觉证据。')}
    else:
        _ev = {'ok': False, 'code': 'NO_EMBEDDED_IMAGES', 'mode': inpt.mode,
               'embeddedImages': 0, 'embeddedVideos': _embedded_vids,
               'cmp4Blocks': doc.count('cmp4-col'),
               'captureManifests': {'source': _caps_src, 'target': _caps_tgt},
               'reason': ('live-capture 模式但零内嵌截图（capture 清单在而截图文件缺失/全不可比）；'
                          '四列对比无图，指标行仅作数据回放、不构成视觉证据。')}
    if not _ev['ok']:
        _hint = ('capture 清单不可达——输出根与采集产物位置不一致（live/汇总两套配置串用是常见根因，'
                 if _ev['code'] == 'EVIDENCE_UNREACHABLE' else 'capture 清单在而截图缺失；')
        doc = re.sub(r'(<h3 id="pair-top">[^<]{0,80}</h3>)',
                     '\\1<div class="disc" style="margin:8px 0"><b>截图证据缺失（%s）：</b>%s'
                     '四列对比本轮无图可嵌；指标行仅作数据回放，不构成视觉证据。</div>'
                     % (_ev['code'], _hint), doc, count=1)
        print('[report-ui][evidence] %s %s' % (_ev['code'], _ev['reason']), file=sys.stderr)

    # footer 生成脚本名/数据布局以模板为单一来源（模板已写统一生成器），不做补丁替换
    out = os.path.abspath(str(out))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, 'w', encoding='utf-8') as f:
        f.write(doc)
    qa = {'report': str(out), 'bytes': os.path.getsize(out),
          'sha256': hashlib.sha256(open(out, 'rb').read()).hexdigest(),
          'mode': inpt.mode, 'states': len(states),
          'scoredStates': len(states) - na_n, 'naStates': na_n,
          'pageDiagnostics': dict(page_diag, scored=len(scored_pages)),
          'fixtures': len(fixtures_meta), 'interactive': len(inter_fids),
          'iaQualified': len(qual), 'iaIdentity': len(ident),
          'interactionVideoPairs': _video_pairs,
          'interactionVideoEmbedded': _vid_n_embed + _tv_n,
          'videoStatesScored': sum(r.get('videoComposite') is not None for r in _vrows),
          'gestureSteps': sum(r.get('gestures', {}).get('planned', 0) for r in _vrows),
          'gestureBothChanged': sum(r.get('gestures', {}).get('bothChanged', 0) for r in _vrows),
          'embeddedVideos': _embedded_vids,
          'ssimMean': EL.raw_mean(ssims),
          'cmpFromGate': cmp_from_gate, 'placeholdersResidual': 0,
          # 模板身份：证明报告由 skill 内唯一模板生成（版式不漂移；其他轮次手写脚本无此字段）
            'template': 'assets/ui_report_template.html',
            'templateSha256': hashlib.sha256(open(TEMPLATE_PATH, 'rb').read()).hexdigest(),
            'generator': 'build_report_ui.py',
          'generatedAt': time.strftime('%Y-%m-%dT%H:%M:%S')}
    # 结构守卫：块级标签配平（section/div/table/ul 等）。未闭合的容器会把后续区块吞进
    from html.parser import HTMLParser as _HTMLParser

    class _Balance(_HTMLParser):
        VOID = {'br', 'img', 'input', 'meta', 'link', 'hr', 'source', 'area', 'base', 'col',
                'embed', 'track', 'wbr'}

        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.stack, self.repairs = [], []

        def handle_starttag(self, tag, attrs):
            if tag in self.VOID:
                return
            self.stack.append(tag)

        def handle_endtag(self, tag):
            if tag in self.VOID:
                return
            if self.stack and self.stack[-1] == tag:
                self.stack.pop()
                return
            for i in range(len(self.stack) - 1, -1, -1):
                if self.stack[i] == tag:
                    self.repairs.append((tag, list(self.stack[i + 1:])))
                    del self.stack[i:]
                    return

    _bal = _Balance()
    _bal.feed(doc)
    qa['tagBalance'] = {'repairs': _bal.repairs[:8], 'unclosedAtEof': _bal.stack[:8]}
    if _bal.repairs or _bal.stack:
        L.fail('报告 HTML 块级标签不配平（repairs=%s unclosed=%s）：后续区块会被吞进上一层容器'
               % (_bal.repairs[:4], _bal.stack[:4]))
    qa['evidenceGate'] = _ev
    # 粒度三桶聚合（与 KPI 卡同源）：component/card · floor/group · page 的像素+DOM 分桶均值
    qa['granularityBuckets'] = {
        b: {'ssimMean': EL.raw_mean(_bucket_ssims.get(b)),
            'domCompositeMean': EL.raw_mean(_bucket_doms.get(b)),
            'comparableStaticStates': len(_bucket_ssims.get(b) or []),
            'denominatorStaticStates': unit_counts.get(b, 0),
            'unclassifiedStates': (_bucket_na_n if b == 'page' else 0)}
        for b in ('card', 'group', 'page')}
    L.receipt_write(os.path.join(pt.receipts, 'report-ui.json'), qa)
    return qa


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config')
    ap.add_argument('--out')
    ap.add_argument('--max-cmp', type=int, default=0, help='每个 unit 组展开完整四列的上限；0/缺省=全部展开（控制体积时才设正数）')
    ap.add_argument('--max-map-rows', type=int, default=0, help='诊断轮映射台账/逐对子分表行数上限；0/缺省=全量（静态轮分母完整呈现是本脚本职责，勿截断）')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()
    if args.self_test:
        return _selftest()
    if not args.config:
        ap.error('--config 必填（或使用 --self-test）')
    qa = build(args.config, args.out, args.max_cmp, args.max_map_rows)
    print(json.dumps(qa, ensure_ascii=False, indent=1))
    ev = qa.get('evidenceGate') or {}
    # 截图证据不可达=配置级错误（live/汇总两套配置串用等）：fail-closed 退出 2，
    # 报告已写盘留检；NO_EMBEDDED_IMAGES（清单在而截图缺）为轮况披露，不阻断交付。
    if ev and not ev.get('ok') and ev.get('code') == 'EVIDENCE_UNREACHABLE':
        return 2
    return 0


# ---------------- 自测：合成轮（live 与 static 双模式） ----------------
def _selftest():
    import tempfile, shutil
    import numpy as _np
    from PIL import Image as _Image
    tmp = tempfile.mkdtemp(prefix='build-report-ui-selftest-')
    art = os.path.join(tmp, 'round')
    for d in ('mock-set/fixtures', 'mock-set/after', 'ends/source', 'ends/target',
              'ends/interaction/fx-a', 'ends/metrics', 'receipts'):
        os.makedirs(os.path.join(art, d), exist_ok=True)

    def fake_png(path, seed, size=(220, 440), rich=True):
        rng = _np.random.default_rng(seed)
        arr = (rng.random((size[1], size[0], 3)) * (255 if rich else 8)).astype(_np.uint8)
        _Image.fromarray(arr).save(path)

    man = {'fixtures': [{'id': 'fx-a', 'unit': 'card', 'kind': 'card', 'standard': 'frozen',
                         'provenance': 'frozen:rid#path', 'interactive': True,
                         'after': {'afterInputSha256': 'a' * 64}},
                        {'id': 'fx-b', 'unit': 'floor', 'kind': 'floor', 'standard': 'synthetic',
                         'provenance': 'synthetic:file:branch'},
                        {'id': 'fx-p', 'unit': 'page', 'kind': 'page', 'standard': 'frozen',
                         'provenance': 'frozen:rid#page'}],
           'after': [{'id': 'fx-a', 'afterInputSha256': 'a' * 64}],
           'bundleSeal': 'b' * 64, 'provenanceStats': {'frozen': 2, 'synthetic': 1}}
    json.dump(man, open(os.path.join(art, 'mock-set/manifest.json'), 'w'))
    json.dump({'fixtures': 2, 'allEqual': True, 'sourceSha256': 'c' * 64,
               'targetSha256': 'd' * 64}, open(os.path.join(art, 'mock-set/binding-proof.json'), 'w'))
    json.dump({'roundId': 'selftest', 'phase': 'calibrated', 'provenance': 'measured',
               'alignPadDefault': 10, 'padRevision': 1},
              open(os.path.join(art, 'mock-set/calibration.json'), 'w'))
    json.dump({'roundId': 'selftest', 'provenance': 'measured', 'detector': 'dark-ratio-row',
               'thresholdPx': 8, 'residualMaxPx': 0, 'anchorsRaw': ['fx-a', 'fx-b'],
               'rows': [{'fixtureId': 'fx-a', 'deltaAfterCalibration': 0}]},
              open(os.path.join(art, 'receipts/start-origin-calibration.json'), 'w'))
    json.dump({'byFixture': {'fx-a': 'interactive', 'fx-b': 'display'}},
              open(os.path.join(art, 'receipts/fixture-interactivity.json'), 'w'))
    json.dump({'verdict': 'PASS', 'summary': {'passed': 9, 'total': 9}},
              open(os.path.join(art, 'receipts/start-alignment-gate.json'), 'w'))
    json.dump({'verdict': 'PASS', 'checks': [{'ok': True}] * 11},
              open(os.path.join(art, 'receipts/target-source-gate.json'), 'w'))
    for fid in ('fx-a', 'fx-b', 'fx-p'):
        for e in ('source', 'target'):
            fake_png(os.path.join(art, 'ends', e, fid + '.png'), 1)          # 双端同图=可比
            fake_png(os.path.join(art, 'ends', e, fid + '#after.png'), 2)
        if fid == 'fx-a':
            for k, sd in (('before_a', 1), ('after_a', 2), ('before_b', 1), ('after_b', 2)):
                fake_png(os.path.join(art, 'ends/interaction/fx-a/target-%s.png' % k), sd)
            # 交互录屏（GESTURE-RECORD-v1）：双端成对 mp4（>2KB 视为有效产物）
            for e in ('source', 'target'):
                with open(os.path.join(art, 'ends/interaction/fx-a', e + '.mp4'), 'wb') as _f:
                    _f.write(b'\x00\x00\x00\x18ftypisom' + os.urandom(4096))
    cap = lambda e: {'rows': [{'fixtureId': 'fx-a', 'nonBlank': True, 'fixtureBound': True,
                               'treeOk': True, 'std': 40, 'colors': 8000, 'size': '220x440'},
                              {'fixtureId': 'fx-b', 'nonBlank': True, 'fixtureBound': True,
                               'treeOk': True, 'std': 40, 'colors': 8000, 'size': '220x440'},
                              {'fixtureId': 'fx-p', 'unit': 'page', 'nonBlank': True,
                               'fixtureBound': True, 'treeOk': True, 'std': 40, 'colors': 8000,
                               'size': '220x440'}],
                     'nonBlankCount': 3, 'boundCount': 3, 'treeOkCount': 3}
    json.dump({'rows': [r for r in cap('')['rows']]}, open(os.path.join(art, 'ends/source/capture-manifest.json'), 'w'))
    json.dump({'rows': [r for r in cap('')['rows']]}, open(os.path.join(art, 'ends/target/capture-manifest.json'), 'w'))
    # 交互清单行含 interactionEffect（采集侧落账形态：fx-a 双端 before/after 像素有变化）
    _ie_row = lambda e: {'fixtureId': 'fx-a', 'fourImages': True, 'treeAfterOk': True,
                         'eventTriggeredCount': 2, 'afterInputSha256s': ['a' * 64],
                         'video': 'ends/interaction/fx-a/%s.mp4' % e,
                         'interactionEffect': EL.interaction_effect(
                             os.path.join(art, 'ends', e, 'fx-a.png'),
                             os.path.join(art, 'ends', e, 'fx-a#after.png'),
                             os.path.join(art, 'ends', e, 'fx-a.dom.json'),
                             os.path.join(art, 'ends', e, 'fx-a#after.dom.json'),
                             EL.interaction_effect_data_changed(['a' * 64], ['a' * 64]))}
    json.dump({'rows': [_ie_row('source')]},
              open(os.path.join(art, 'ends/interaction/capture-manifest-source.json'), 'w'))
    json.dump({'rows': [_ie_row('target')]},
              open(os.path.join(art, 'ends/interaction/capture-manifest-target.json'), 'w'))
    json.dump({'perState': [{'state': 'fx-a', 'ssim': 0.95, 'mse': 120, 'psnr': 33, 'lpips': 0.02,
                             'pixelmatch': {'diffPixels': 0, 'checkedPixels': 96800, 'ratio': 0.0,
                                            'aaIgnored': 0, 'threshold': 0.1},
                             'verdict': 'PASS', 'verdictRule': 'P1'},
                            {'state': 'fx-b', 'ssim': 0.60, 'mse': 900, 'psnr': 25,
                             'pixelmatch': {'diffPixels': 2904, 'checkedPixels': 96800, 'ratio': 0.03,
                                            'aaIgnored': 12, 'threshold': 0.1},
                             'verdict': 'FAIL', 'verdictRule': 'P2'},
                            {'state': 'fx-a#after', 'ssim': 0.96, 'mse': 150, 'psnr': 32,
                             'pixelmatch': {'diffPixels': 581, 'checkedPixels': 96800, 'ratio': 0.005996,
                                            'aaIgnored': 3, 'threshold': 0.1},
                             'verdict': 'WARN', 'verdictRule': 'P4'},
                            # page 态：全屏计分（mode=page-full-frame，无 contentBand/box）
                            {'state': 'fx-p', 'ssim': 0.93, 'mse': 200, 'psnr': 30, 'lpips': 0.03,
                             'pixelmatch': {'diffPixels': 968, 'checkedPixels': 96800, 'ratio': 0.01,
                                            'aaIgnored': 5, 'threshold': 0.1},
                             'verdict': 'FAIL', 'verdictRule': 'P2',
                             'crop': {'mode': 'page-full-frame', 'box': None, 'boxes': None,
                                      'contentBand': None,
                                      'reason': 'page-full-screen-v1（page 粒度不裁剪）'}}],
               'summary': {'ssimMean': 0.826, 'n': 4, 'na': 0, 'pixelmatchRatioMean': 0.0105,
                           'verdictCounts': {'PASS': 1, 'WARN': 1, 'FAIL': 2}}},
              open(os.path.join(art, 'ends/metrics/pixel-metrics.json'), 'w'))
    json.dump({'perState': [], 'summary': {'composite': {'mean': 0.88, 'n': 2, 'na': 1}}},
              open(os.path.join(art, 'ends/metrics/metrics.json'), 'w'))
    json.dump({'perState': [], 'summary': {'videoComposite': {'mean': 0.91, 'n': 2, 'na': 0}}},
              open(os.path.join(art, 'ends/metrics/video-metrics.json'), 'w'))
    json.dump({'perState': [{'state': 'fx-a', 'nodeCountRatio': 0.98, 'roleParity': 1,
                             'depthProfileF1': 0.9, 'textDomF1': 0.5, 'boundsIoUMean': 0.9,
                             'domComposite': 0.87, 'nodeCount': {'a': 40, 'b': 41}},
                            {'state': 'fx-b', 'na': 'DOM_FREEZE_MISSING'},
                            {'state': 'fx-p', 'nodeCountRatio': 0.97, 'roleParity': 1,
                             'depthProfileF1': 0.92, 'textDomF1': 0.6, 'boundsIoUMean': 0.88,
                             'domComposite': 0.92, 'nodeCount': {'a': 60, 'b': 61}}],
               'summary': {}}, open(os.path.join(art, 'ends/metrics/dom-metrics.json'), 'w'))
    cfg = {'run': {'id': 'selftest', 'evaluationScope': 'ui', 'outputRoot': os.path.join(art, 'ends')},
           'ends': {'source': {'project': '/x/src-proj'}, 'target': {'project': '/x/tgt-proj'}},
           'dataContract': {'mockSet': os.path.join(art, 'mock-set')},
           'stateMatrix': [
               {'state': 'fx-a', 'unit': 'card', 'kind': 'card', 'phase': 'static',
                'interactive': True, 'provenance': 'frozen:rid#p'},
               {'state': 'fx-a#after', 'unit': 'card', 'kind': 'card', 'phase': 'after',
                'interactive': True, 'provenance': 'frozen:rid#p'},
               {'state': 'fx-b', 'unit': 'floor', 'kind': 'floor', 'phase': 'static',
                'interactive': False, 'provenance': 'synthetic:f:b'},
                {'state': 'fx-p', 'unit': 'page', 'kind': 'page', 'phase': 'static',
                 'interactive': False, 'provenance': 'frozen:rid#page'}],
           'liveCapture': {'adb': 'adb', 'ends': {'source': {'device': 'devA'},
                                                  'target': {'device': 'devB'}}}}
    cpath = os.path.join(art, 'eval-config.json')
    json.dump(cfg, open(cpath, 'w'))
    qa = build(cpath, os.path.join(art, 'report-ui.html'))
    assert qa['mode'] == 'live-capture' and qa['states'] == 4, qa
    assert qa['templateSha256'] == hashlib.sha256(open(TEMPLATE_PATH, 'rb').read()).hexdigest(), qa
    assert qa['scoredStates'] == 4, qa  # after 身份/像素行在场且可比
    # 截图证据门：live 轮有图 → PASS
    assert qa['evidenceGate']['ok'] is True and qa['evidenceGate']['code'] == 'PASS', qa
    assert qa['evidenceGate']['embeddedImages'] > 0, qa
    # 交互录屏：fx-a 双端 mp4 在场 → 成对内嵌（预算内），QA 回执计数
    assert qa['interactionVideoPairs'] == 1 and qa['interactionVideoEmbedded'] == 1, qa
    assert qa['embeddedVideos'] >= 2, qa
    body = open(os.path.join(art, 'report-ui.html'), encoding='utf-8').read()
    for need in ('id="honest"', 'id="pair"', 'id="ev-overview"', 'id="lim"', 'id="issues"',
                 '差异热力图', 'data:image/jpeg;base64,',
                 # KPI 两行（卡片只给含义）+ 口径图例（公式集中）+ 未解决问题计数链接（无符号）
                 'kpi-row-label', '样本统计', '像素 + DOM 指标', 'PixelMatch ratio 均值',
                 '判定分布（PASS/WARN/FAIL）', 'videoComposite 均值', 'OCR 结构层综合分',
                 '像素综合分（越高越还原）', '看板指标口径（', '仅列出当前看板展示的卡片',
                 'KPI 卡片只给含义', 'href="#issues">', ' 项</a>',
                 # B 区（B.1–B.4）与子导航 + B.2 固定四桶分类（完整覆盖对账）
                 'B · 匹配比对', 'class="subnav"', 'id="pair-overview"', 'id="pair-bytype"',
                 'id="pair-interaction"', 'id="pair-top"',
                 'id="pair-g-card"', 'id="pair-g-group"', '固定分类四桶：component → card',
                 '四桶完整覆盖', '合计 3 / 静态分母 3', 'class="subnav sub"',
                 'page 1 · 未归类 0', 'class="chip off"', 'page（1）', 'id="pair-g-page"',
                 '判定 PASS（P1）', '判定 FAIL（P2）', '判定 WARN（P4）',
                 'PixelMatch ratio <b>0.0300</b>', '优先级', 'P3',
                 # B.1 判定规则表：配置驱动阈值（缺省=技能新默认 0.5%/0.8%/0.95），不硬编码
                 'ratio ≥ 0.8%', '0.5% ≤ ratio &lt; 0.8% 且 SSIM &lt; 0.95',
                 'ratio &lt; 0.5%', '判定阈值来源',
                 # 粒度分桶行（第二行 + 紧凑卡）：整体行不含三桶，三桶独立成行
                 'kpi-row-label">粒度分桶（像素 + DOM）', 'class="kpi gran"', 'class="gran-c"',
                 # 粒度分桶（三指标 SSIM/PM/DOM + 判定分布）+ page 全屏 + 交互两组四列 + B.3 视频
                 '组件/卡片', 'SSIM 0.9500<em>·</em>PM 0.0000<em>·</em>DOM 0.8700',
                 '<div class="vd">PASS 1 · WARN 0 · FAIL 0</div>', 'component 归并 · 可比 1/1',
                 '楼层/组合', 'SSIM 0.6000<em>·</em>PM 0.0300<em>·</em>DOM —',
                 '<div class="vd">PASS 0 · WARN 0 · FAIL 1</div>', 'floor/floorsub 归并 · 可比 1/1',
                 '页面', 'SSIM 0.9300<em>·</em>PM 0.0100<em>·</em>DOM 0.9200',
                 '<div class="vd">PASS 0 · WARN 0 · FAIL 1</div>', '全屏口径 · 可比 1/1',
                 # page 全屏（pageCrop=full-screen）B.1 口径文案
                 'page 全屏整幅对照（pageCrop=full-screen',
                 # B.2 交互展示：录屏前/录屏后两组稳定截图四列（视频不内嵌 B.2）+ B.3 成对视频
                 '交互展示 · ① 录屏前稳定截图', '交互展示 · ② 录屏后稳定截图',
                 '录屏视频不内嵌 B.2（仅截图对比）', '内嵌视频见 B.3', '静态态（录屏前）',
                 'B.3.1 交互录屏视频（有交互比对的双端成对 mp4）', 'data:video/mp4;base64,',
                 '三段协议 = 录屏前稳定截图 → 录屏 → 录屏后稳定截图',
                 # B.3 交互有效性（interaction-effect-v1）：列 + 采集行派生判定
                 '<th>源端变化</th>', '<th>目标端变化</th>', '<th>交互判定</th>',
                 '源端交互可观测变化', 'EFFECT_PARITY（采集行派生）', '✔ pixel',
                 '双端同手势全程 record', '① 源端录屏', '② 目标端录屏',
                 # B.4 低分筛选器（指标可配置；SSIM 默认条件 = > 0.85，与 thresholds.ssim 解耦）
                 'B.4 低分筛选（四列对比）', 'id="b4-rows"', 'id="b4-apply"', 'id="b4-summary"',
                 'data-ssim="0.6000"', 'data-pmr="0.0300"',
                 '与验收阈值 thresholds.ssim 解耦', '"dflt": 0.85', '"dir": "gt"',
                 'data-conditions=\'[{"metric": "ssim", "op": "gt", "thr": 0.85, "conn": "and"}',
                 'B.4 指标与阈值均可配置', 'data-lpips="', 'data-dom_composite="',
                 # A/C 子区块：标题无 G12/G13 等编号；C.3 门禁含义/影响
                 'A.1 渲染与交互样本', '渲染与交互核验回执',
                 'id="honest-render"', 'id="honest-denom"', 'id="honest-cal"',
                 'id="ev-data"', 'id="ev-metrics"', 'id="ev-gates"', 'id="ev-files"',
                 'C.3 门禁与回执状态（含义与影响）', '含义（管什么）', '影响（对分数意味着什么）',
                 'C.2 指标计算（像素 / DOM', '像素逐状态明细', 'DOM 逐状态明细',
                 '合并逐场景总表', '截图采样数据', 'C.4 文件指纹',
                 'E · 未解决问题', 'D · 口径与限制', 'C · 评估依据'):
        assert need in body, need
    assert 'A.1 渲染与交互样本（G12' not in body          # 标题不带符号/编号
    assert '诚实结论（G12' not in body
    assert ' 项 →' not in body                            # 未解决问题卡不带箭头符号
    assert 'class="index"' not in body                 # 顶部索引网格已删除
    # 版式修复：锚点跳转不被 sticky 子导航盖住；节内二级 chips 不 sticky；多值卡紧凑排版
    assert 'scroll-padding-top:58px' in body
    assert '.subnav.sub{position:static' in body
    assert '单元分布（类型四桶）' in body and 'class="uv"' in body
    # KPI 单元分布与 B.2 同源（只计静态态、不含 #after）：card 1 / group 1 / page 0 / 未归类 0
    assert '<b>card</b>1</span>' in body and '<b>group</b>1</span>' in body
    assert '<b>page</b>1</span>' in body and '<b>未归类</b>0</span>' in body
    # stateMatrix 只列部分状态（如只列页面态）时，清单里已实拍的其余单元不得漏出分母：
    # 否则「单元分布」会显示 card 0 / group 0 这类与实拍不符的数字
    _sub = dict(cfg, stateMatrix=[x for x in cfg['stateMatrix'] if x['state'] == 'fx-a'])
    _sts = {x['state'] for x in Inputs(_sub, cpath).state_list()}
    assert {'fx-a', 'fx-a#after', 'fx-b'} <= _sts, _sts
    assert body.count('阅读须知：') == 1                # 阅读须知去重（模板曾重复两份；A 区仅留指路引用）
    assert not re.findall(r'__[A-Z][A-Z0-9_]{2,}__', body)

    # ---- 截图证据门负案例：指标在、capture 证据不可达（live/汇总两套配置串用类错误）----
    # 四列无图——修正后必须 fail-closed 标记 EVIDENCE_UNREACHABLE 并在报告内披露。
    art_ev = os.path.join(tmp, 'round-ev')
    os.makedirs(os.path.join(art_ev, 'ends/metrics'), exist_ok=True)
    for mf in ('pixel-metrics.json', 'dom-metrics.json', 'metrics.json', 'video-metrics.json'):
        shutil.copy2(os.path.join(art, 'ends/metrics', mf),
                     os.path.join(art_ev, 'ends/metrics', mf))
    shutil.copytree(os.path.join(art, 'mock-set'), os.path.join(art_ev, 'mock-set'))
    os.makedirs(os.path.join(art_ev, 'receipts'), exist_ok=True)
    for rf in ('start-origin-calibration.json', 'fixture-interactivity.json',
               'start-alignment-gate.json', 'target-source-gate.json'):
        shutil.copy2(os.path.join(art, 'receipts', rf), os.path.join(art_ev, 'receipts', rf))
    cfg_ev = dict(cfg, **{'run': dict(cfg['run'], outputRoot=os.path.join(art_ev, 'ends')),
                          'dataContract': {'mockSet': os.path.join(art_ev, 'mock-set')}})
    cpath_ev = os.path.join(art_ev, 'eval-config.json')
    json.dump(cfg_ev, open(cpath_ev, 'w'))
    qa_ev = build(cpath_ev, os.path.join(art_ev, 'report-ui.html'))
    assert qa_ev['mode'] == 'live-capture', qa_ev           # 指标在 → mode 仍 live（数据层事实）
    ev = qa_ev['evidenceGate']
    assert ev['ok'] is False and ev['code'] == 'EVIDENCE_UNREACHABLE', ev
    assert ev['embeddedImages'] == 0 and ev['captureManifests'] == {
        'source': False, 'target': False}, ev
    body_ev = open(os.path.join(art_ev, 'report-ui.html'), encoding='utf-8').read()
    assert '截图证据缺失（EVIDENCE_UNREACHABLE）' in body_ev, '报告内须披露证据不可达'
    assert body_ev.count('data:image') == 0, body_ev[:200]
    assert not re.findall(r'__[A-Z][A-Z0-9_]{2,}__', body_ev)


    # 口径统一：门禁回执在场 → 「双端正确 render / 低信息量 / 空白」取门禁结论；像素行为 own-boxes
    # 口径时披露主体框 Δ 与阈值口径（fx-b 被门禁判低信息量 → 正确 render 1/2、低信息量 1 条）
    json.dump({'verdict': 'PASS', 'rows': [
        {'state': 'fx-a', 'fixtureId': 'fx-a', 'kind': 'static', 'verdict': 'COMPARABLE', 'reasons': []},
        {'state': 'fx-a#after', 'fixtureId': 'fx-a', 'kind': 'after', 'verdict': 'COMPARABLE', 'reasons': []},
        {'state': 'fx-b', 'fixtureId': 'fx-b', 'kind': 'static', 'verdict': 'N/A',
         'reasons': [{'code': 'TARGET_LOW_INFO', 'label': '低信息量'}]}]},
        open(os.path.join(art, 'receipts/comparability-gate.json'), 'w'))
    json.dump({'dualEndCorrectRender': {'count': 1, 'total': 2, 'g12Rule': 'subject-crop',
                                        'correctFixtures': ['fx-a'], 'rule': 'r'},
               'interactionValidationSamples': {
                   'count': 1, 'total': 1, 'rule': 'r', 'qualifiedFixtures': ['fx-a'],
                   'effect': {'fx-a': {'verdict': 'EFFECT_PARITY', 'reasons': [],
                                       'source': {'changed': True, 'channels': ['pixel']},
                                       'target': {'changed': True, 'channels': ['pixel']}}},
                   'effectCounts': {'EFFECT_PARITY': 1}}},
              open(os.path.join(art, 'receipts/render-fidelity.json'), 'w'))
    json.dump({'perState': [{'state': 'fx-a', 'ssim': 0.95, 'mse': 120, 'psnr': 33, 'lpips': 0.02,
                             'pixelmatch': {'diffPixels': 0, 'checkedPixels': 96800, 'ratio': 0.0,
                                            'aaIgnored': 0, 'threshold': 0.1},
                             'verdict': 'PASS', 'verdictRule': 'P1',
                             'crop': {'mode': 'own-boxes', 'subjectDelta': {'dx': 1, 'dy': 12, 'dw': -3, 'dh': 0,
                                                                           'iou': 0.9}}},
                            {'state': 'fx-b', 'ssim': 0.60, 'mse': 900, 'psnr': 25},
                            {'state': 'fx-a#after', 'ssim': 0.96, 'mse': 150, 'psnr': 32,
                             'pixelmatch': {'diffPixels': 581, 'checkedPixels': 96800, 'ratio': 0.005996,
                                            'aaIgnored': 3, 'threshold': 0.1},
                             'verdict': 'WARN', 'verdictRule': 'P4'}],
               'summary': {'ssimMean': 0.826, 'n': 3, 'na': 0, 'subjectDelta': {'flagPx': 8, 'over': [
                   {'state': 'fx-a'}], 'positionMismatch': []}, 'thresholdBasis': '阈值按整图标定'}},
              open(os.path.join(art, 'ends/metrics/pixel-metrics.json'), 'w'))
    qa_b = build(cpath, os.path.join(art, 'report-ui-b.html'))
    assert qa_b['scoredStates'] == 2, qa_b
    body_b = open(os.path.join(art, 'report-ui-b.html'), encoding='utf-8').read()
    for need in ('comparability-gate 回执（主体裁剪口径', '双端有画面（低信息量）', '主体框 Δ(位置 +1,+12 · 尺寸 -3,+0)',
                 '噪声底未标定', '双端正确 render 1/2', '判定分布（可比态）',
                 'PASS 1 · WARN 1 · FAIL 0 · 未判定 0'):
        assert need in body_b, need
    assert 'capture-manifest 整图实测' not in body_b

    # report.kpi 配置：挑选/排序/覆写文案；未知 id 出警告卡不中断
    # + report.lowScoreFilter 配置：B.4 多指标可选
    # + report.interactionVideo 配置：单视频上限压到极小 → B.3 视频改 file:// 路径披露
    cfg['report'] = {'kpi': ['states', 'ssim_mean', {'id': 'verdict', 'label': '自定义判定卡'},
                             'no_such_id'],
                     'lowScoreFilter': {'metrics': ['ssim', 'pixelmatch_ratio', 'lpips', 'bogus_metric'],
                                        'thresholds': {'ssim': 0.9, 'pixelmatch_ratio': 0.01,
                                                       'lpips': 0.2, 'no_such_thr': 1},
                                        'conditions': [{'metric': 'ssim', 'op': '小于', 'threshold': 0.92},
                                                       {'metric': 'lpips', 'op': '大于', 'threshold': 0.15,
                                                        'connector': 'or'},
                                                       ['pixelmatch_ratio', 'gt', 0.008]]},
                     'interactionVideo': {'maxPerVideoMb': 0.0001}}
    json.dump(cfg, open(cpath, 'w'))
    qa_k = build(cpath, os.path.join(art, 'report-ui-k.html'))
    body_k = open(os.path.join(art, 'report-ui-k.html'), encoding='utf-8').read()
    assert qa_k['interactionVideoPairs'] == 1 and qa_k['interactionVideoEmbedded'] == 0, qa_k
    assert qa_k['embeddedVideos'] == 0, qa_k
    assert '自定义判定卡' in body_k and '未知 KPI id「no_such_id」' in body_k, qa_k
    assert 'PixelMatch ratio 均值' not in body_k      # 未挑选的默认卡被移除
    assert 'S_pixel 均值（可比态）' not in body_k
    assert '看板指标口径（3 项' in body_k              # 图例仅解释已配置的 3 个 id（未知 id 不入图例）
    assert '自定义判定卡' in body_k.split('看板指标口径')[1]   # 图例使用覆写后的 label
    assert 'data-registry=' in body_k and '"id": "lpips"' in body_k   # 多指标配置 → 行下拉指标全集
    assert '"label": "PixelMatch ratio"' in body_k and '"label": "LPIPS"' in body_k   # 注册表全集下发
    assert '"dflt": 0.9' in body_k                    # lowScoreFilter.thresholds 覆写生效
    assert 'id="b4-rows"' in body_k and 'id="b4-add"' in body_k and 'id="b4-apply"' in body_k
    assert 'data-conditions=\'[{"metric": "ssim", "op": "lt", "thr": 0.92, "conn": "and"}' in body_k  # 条件序列化（op 归一）
    assert 'AND 优先于 OR' in body_k                                          # 求值口径披露
    assert '"dflt": 0.01' in body_k and '"dflt": 0.2' in body_k    # 逐指标阈值覆写生效
    assert '未知指标 id 已忽略：bogus_metric' in body_k   # 未知指标如实披露，不静默
    assert '未知阈值键已忽略：no_such_thr' in body_k
    assert 'id="b4-summary"' in body_k and '组合好条件后点击' in body_k  # 汇总展示行 + 确定按钮口径
    # interactionVideo 预算受限：超单视频上限 → 不内嵌，file:// 路径披露 + 原因留痕
    assert '超预算 / 受限的交互录屏（file:// 路径披露）' in body_k
    assert '单视频超 0.0001 MB 上限' in body_k
    assert 'data:video/mp4;base64,' not in body_k
    cfg.pop('report')
    json.dump(cfg, open(cpath, 'w'))
    # static 模式：无 ends 证据，仅 S0/code-fidelity
    art2 = os.path.join(tmp, 'static-round')
    for d in ('mock-set', 'receipts', 'metrics', 'ends'):
        os.makedirs(os.path.join(art2, d), exist_ok=True)
    json.dump({'source': {'project': 'sp', 'components': [
                  {'id': 'A', 'kind': 'card', 'interactivity': 'interactive',
                   'evidence': ['src/a.tsx:1']}],
              'patterns': [], 'pages': []},
               'target': {'project': 'tp', 'components': [
                  {'id': 'A2', 'kind': 'card', 'interactivity': 'interactive',
                   'evidence': ['src/a.html:1']}],
              'patterns': [], 'pages': []},
               'mapping': [{'source': 'A', 'target': 'A2', 'method': 'direct',
                            'reason': '同名同职责', 'nonEquivalent': False}],
               'scope': {'inScope': ['A'], 'outOfScope': []}},
              open(os.path.join(art2, 'mock-set/ui-analysis-summary.json'), 'w'))
    json.dump({'verdict': 'PASS'}, open(os.path.join(art2, 'receipts/ui-analysis-gate.json'), 'w'))
    json.dump({'blocked': [{'item': '登录态未建立'}, {'item': 'frozen bundle 未产出'}]},
              open(os.path.join(art2, 'receipts/environment-probe.json'), 'w'))
    json.dump({'formulaVersion': 'code-level-v1',
               'summary': {'codeLevelMean': 0.51, 'denominator': 1},
               'perPair': [{'pairId': 'A', 'method': 'direct', 'structure': 0.6,
                            'style': 0.4, 'interaction': 0.9, 'data': 0.5,
                            'codeLevel': 0.51, 'status': 'SCORED'}]},
              open(os.path.join(art2, 'metrics/code-fidelity.json'), 'w'))
    cfg2 = {'run': {'id': 'static-selftest', 'evaluationScope': 'ui',
                    'outputRoot': os.path.join(art2, 'metrics')},
            'ends': {'source': {'project': '/x/sp'}, 'target': {'project': '/x/tp'}},
            'dataContract': {'mockSet': os.path.join(art2, 'mock-set')}}
    c2 = os.path.join(art2, 'eval-config.json')
    json.dump(cfg2, open(c2, 'w'))
    qa2 = build(c2, os.path.join(art2, 'report-ui.html'))
    assert qa2['mode'] == 'static-diagnostic', qa2
    body2 = open(os.path.join(art2, 'report-ui.html'), encoding='utf-8').read()
    for need in ('静态诊断轮', '未采集·留分母', '跨端映射台账', 'id="pair-map"',
                 'id="pair-code"', 'id="pair-top"', 'B.4 四列预览'):
        assert need in body2, need
    assert not re.findall(r'__[A-Z][A-Z0-9_]{2,}__', body2)

    # shell 模式：空轮仍产出合法报告
    art3 = os.path.join(tmp, 'shell-round')
    os.makedirs(os.path.join(art3, 'ends/metrics'), exist_ok=True)
    cfg3 = {'run': {'id': 'shell', 'evaluationScope': 'ui',
                    'outputRoot': os.path.join(art3, 'ends')},
            'ends': {}, 'dataContract': {'mockSet': os.path.join(art3, 'mock-set')}}
    c3 = os.path.join(art3, 'eval-config.json')
    os.makedirs(os.path.join(art3, 'mock-set'), exist_ok=True)
    json.dump(cfg3, open(c3, 'w'))
    qa3 = build(c3, os.path.join(art3, 'report-ui.html'))
    assert qa3['mode'] == 'shell', qa3

    # 跨报告入口「隐藏/显示」判断（scope 驱动）：
    # full 综合评估 → 徽章不再写「功能维度未评估」，且默认四份报告出互链（与生成顺序无关）；
    # ui 单独评估 → 入口整块隐藏（无 xlinks、无「其他报告」），N/A 徽章保留。
    cfg_full = dict(cfg, **{'run': dict(cfg['run'], evaluationScope='full',
                                       reports={'functional': 'report-functional.html',
                                                'summary': 'report.html'})})
    cpath_full = os.path.join(art, 'eval-config-full.json')
    json.dump(cfg_full, open(cpath_full, 'w'))
    # 目标文件尚未生成（#2/#3 后出）也必须出链：互链按声明生成，缺失由门禁 R5 阻断
    qa_f = build(cpath_full, os.path.join(art, 'report-ui-full.html'))
    body_f = open(os.path.join(art, 'report-ui-full.html'), encoding='utf-8').read()
    assert '综合评估 · 功能维度见 #2' in body_f, qa_f
    assert '功能维度未评估 · N/A' not in body_f, 'full 轮不得再宣称功能维度未评估'
    assert 'class="xlinks"' in body_f and 'href="report-functional.html"' in body_f \
        and 'href="report.html"' in body_f \
        and 'href="report-code-quality.html"' in body_f, body_f[:400]
    assert '（未生成 · N/A）' not in body_f, 'full 轮互链按声明生成，不写 N/A 占位'
    # ui 单独评估 → 整块隐藏
    build(cpath, os.path.join(art, 'report-ui-ui.html'))
    body_u = open(os.path.join(art, 'report-ui-ui.html'), encoding='utf-8').read()
    assert 'class="xlinks"' not in body_u and '其他报告' not in body_u, 'ui 单独评估须隐藏跨报告入口'
    assert '功能维度未评估 · N/A' in body_u

    shutil.rmtree(tmp, ignore_errors=True)
    print('SELF-TEST PASS（live-capture/static-diagnostic/shell 三模式同版式生成 + '
          'full/ui 跨入口与徽章断言）')
    return 0


if __name__ == '__main__':
    sys.exit(main())
