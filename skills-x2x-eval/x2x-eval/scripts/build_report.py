#!/usr/bin/env python3
"""自包含 HTML 报告生成器（report spec：methodology §6）。

用法：build_report.py --config eval-config.json [--out <path>]

三大评分卡 + 豁免清单 + 噪声底对照列；截图/录屏 base64 内嵌；三粒度（component/floor/page）配对对比：
每个数值可回溯到证据包（截图/summary 回执）。
"""
import argparse
import base64
import html
import json
import os

import aggregation_policy as AP
import eval_lib as L
import metric_contract as MC

BADGE = {'pass': '<span class="b pass">达标</span>',
         'near': '<span class="b near">接近</span>',
         'fail': '<span class="b fail">未达标</span>',
         'na': '<span class="b na">N/A</span>'}


def esc(s):
    return html.escape(str(s))


def badge_for(value, threshold, higher=True, gray=None, margin=0.02, key=None):
    if value is None:
        return BADGE['na']
    if not isinstance(threshold, (int, float)):
        return ''   # 非数值阈值（如"参考"行）不判定
    op = MC.operator_for(key) if key else ('>=' if higher else '<')
    if key:
        MC.checked_value(key, value)
        MC.validate_bound(key, op, threshold)
    passed = MC.passes(value, op, threshold)
    result = BADGE['pass' if passed else 'fail']
    if gray and min(gray) <= value < max(gray):
        return result + '<span class="b gray">中间档·复核</span>'
    if not passed and MC.higher(op) and value >= threshold - margin:
        return result + BADGE['near']
    return result


_B64_CACHE = {}


# ---------------- region 裁剪（真像素裁剪，产物小；PIL 缺失回退 CSS 揭示式）
try:
    import io
    from PIL import Image
    _HAS_PIL = True
except ImportError:
    _HAS_PIL = False

_CROP_CACHE = {}


def crop_b64(path, region, max_w=460):
    """按归一化 region=[x,y,w,h] 裁剪截图并降采样，返回 data URI（缓存按 path+region）。"""
    if not path or not os.path.exists(path) or not region or len(region) != 4:
        return ''
    key = (path, tuple(float(v) for v in region), max_w)
    if key in _CROP_CACHE:
        return _CROP_CACHE[key]
    out = ''
    if _HAS_PIL:
        try:
            im = Image.open(path).convert('RGB')
            W, H = im.size
            x, y, rw, rh = (float(v) for v in region)
            box = (max(0, round(x * W)), max(0, round(y * H)),
                   min(W, round((x + rw) * W)), min(H, round((y + rh) * H)))
            if box[2] > box[0] and box[3] > box[1]:
                im = im.crop(box)
                if im.width > max_w:
                    im = im.resize((max_w, round(im.height * max_w / im.width)))
                buf = io.BytesIO()
                im.save(buf, 'PNG', optimize=True)
                out = 'data:image/png;base64,' + base64.b64encode(
                    buf.getvalue()).decode()
        except Exception:
            out = ''
    _CROP_CACHE[key] = out
    return out


def crop_html(path, region, full_b64='', max_w=460):
    """裁剪展示：优先 PIL 真裁剪；缺失时回退 CSS 揭示式（复用整幅 b64，体积大）。"""
    b64 = crop_b64(path, region, max_w=max_w)
    if b64:
        return f'<img class="cropimg" src="{b64}" alt="region crop"/>'
    if not full_b64:
        full_b64 = b64img(path)
    if not full_b64 or not region or len(region) != 4:
        return ''
    try:
        x, y, rw, rh = (float(v) for v in region)
    except (TypeError, ValueError):
        return ''
    if rw <= 0 or rh <= 0 or rw > 1 or rh > 1:
        return ''
    ar = (1080 * rw) / (2400 * rh)
    return (f'<div class="crop" style="aspect-ratio:{ar:.6f}">'
            f'<img src="{full_b64}" style="width:{100 / rw:.4f}%;height:{100 / rh:.4f}%;'
            f'left:-{x / rw * 100:.4f}%;top:-{y / rh * 100:.4f}%"/></div>')


def b64img(path):
    if not os.path.exists(path):
        return ''
    if path not in _B64_CACHE:
        with open(path, 'rb') as stream:
            _B64_CACHE[path] = 'data:image/png;base64,' + base64.b64encode(stream.read()).decode()
    return _B64_CACHE[path]


def b64video(path):
    if not os.path.exists(path):
        return ''
    if path not in _B64_CACHE:
        with open(path, 'rb') as stream:
            _B64_CACHE[path] = 'data:video/mp4;base64,' + base64.b64encode(stream.read()).decode()
    return _B64_CACHE[path]


def b64img_any(path):
    """通用图片 data URI（按扩展名定 mime；缓存复用）。"""
    if not os.path.exists(path):
        return ''
    if path not in _B64_CACHE:
        mime = 'image/jpeg' if path.lower().endswith(('.jpg', '.jpeg')) else 'image/png'
        _B64_CACHE[path] = f'data:{mime};base64,' + \
            base64.b64encode(open(path, 'rb').read()).decode()
    return _B64_CACHE[path]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    ap.add_argument('--out', default=None)
    args = ap.parse_args()
    cfg = L.load_config(args.config)
    dirs = L.out_dirs(cfg)
    thr = MC.thresholds(cfg)
    gray = cfg.get('grayBand', {})
    with open(f'{dirs["metrics"]}/metrics.json', encoding='utf-8') as stream:
        m = L.load_evidence(stream.read())
    s = m['summary']

    # 可选输入
    def load_opt(path):
        if os.path.exists(path):
            with open(path, encoding='utf-8') as stream:
                return json.load(stream)
        return None
    adj = load_opt(f'{dirs["metrics"]}/metrics-adjusted.json')
    agg = load_opt(f'{dirs["metrics"]}/dimension-agg.json')
    for data in (m, adj, agg):
        AP.verify(cfg, data)
    nf = load_opt(f'{dirs["metrics"]}/noise-floor.json')
    cov = load_opt(f'{dirs["functional"]}/coverage.json')
    inv = load_opt(f'{dirs["functional"]}/inventory.json')
    perf = load_opt(f'{dirs["perf"]}/baseline.json')
    vid = load_opt(f'{dirs["metrics"]}/video-metrics.json')
    dom = load_opt(f'{dirs["metrics"]}/dom-metrics.json')
    units = load_opt(f'{dirs["metrics"]}/units-metrics.json')
    pc = load_opt(f'{dirs["metrics"]}/pair-compare.json')
    vpv = load_opt(f'{dirs["metrics"]}/video-previews.json')

    out_path = args.out or f'{dirs["metrics"]}/report.html'
    run_id = esc(cfg['run'].get('id', 'eval'))

    # ---------------- 卡片行
    def card(key, label, mean, threshold, higher=True, hint='', thr_display=None):
        nf_s = ''
        if nf and nf.get('calibrated') and (nf.get('floor') or {}).get(key):
            nf_s = f'<td class="nf">噪声底p95 {nf["floor"][key]["p95"]}</td>'
        else:
            nf_s = '<td class="nf">未标定</td>'
        val = f'{mean:.3f}' if isinstance(mean, (int, float)) else 'N/A'
        # 阈值展示与判定解耦：数值 threshold 交给 badge_for 产出达标/未达标；
        # 方向性 >/< 由 thr_display（原始字符）承载，esc 只转义一次，避免 &amp;gt; 双转义。
        thr_disp = thr_display if thr_display is not None else (
            MC.operator_for(key) + str(threshold) if isinstance(threshold, (int, float)) else threshold)
        coverage = s.get('keyPathCoverage') if key == 'keyPathPass' else s.get(key)
        badge = badge_for(mean, threshold, higher, gray.get(key), key=key)
        if AP.insufficient(coverage):
            badge = '<span class="b na">证据不足</span>'
            if key == 'keyPathPass':
                val = 'N/A'
        return (f'<tr><td>{label}</td><td class="v">{val}</td>'
                f'<td>{esc(thr_disp)}</td><td>{badge}</td>'
                f'{nf_s}<td class="hint">{esc(hint)}</td></tr>')

    rows_ui = ''.join([
        card('ssim', 'SSIM', s['ssim']['mean'], thr.get('ssim', 0.95), True,
             '局部亮度/对比度/结构相似性',
             thr_display='>' + str(thr.get('ssim', 0.95))),
        card('lpips', 'LPIPS(alex)', (s.get('lpips') or {}).get('mean'),
             thr.get('lpips', 0.05), False, '深度特征感知距离',
             thr_display='<' + str(thr.get('lpips', 0.05))),
        card('textCharF1', '文本一致率', s['textCharF1']['mean'], thr.get('text', 0.99),
             True, '字符 bigram 多重集 F1'),
        card('dom', 'DOM 一致率', s['dom']['mean'], thr.get('dom', 0.99), True,
             'OCR 元素匹配 F1（同法测量）'),
        card('layout', '布局一致率（严格）', s['layout']['mean'], thr.get('layout', 0.98),
             True, '中心距≤40px ∧ 宽比窗口；附偏移画像'),
        card('layoutAligned', '布局（对齐后）', s['layoutAligned']['mean'], '参考',
             True, '去全局中位偏移——归因口径'),
        card('style', '样式一致率', s['style']['mean'], thr.get('style', 0.98), True,
             '字形紧采样色差 + 字高比'),
        card('interaction', '交互一致率', s['interaction']['mean'],
             thr.get('interaction', 0.97), True, '结果一致性 ∧ 命中集 Jaccard'),
        card('keyPathPass', '关键路径', 1.0 if s['keyPathPass'] else 0.0,
             thr.get('keyPath', 1.0), True, '每状态 boot ∧ 基础命中≥4，两端全过'),
    ])

    comp = s['composite']['mean']
    comp = 'N/A' if comp is None else comp
    comp_adj = (adj or {}).get('summary', {}).get('composite', {}).get('mean')
    comp_adj = 'N/A' if comp_adj is None else comp_adj

    # 分母口径标签：无人工输入时显式标注「无人工输入·程序分析分母」；
    fn_cfg = cfg.get('functional', {})
    manual_slots = [
        fn_cfg.get('checklist'), fn_cfg.get('cases'), fn_cfg.get('inventory'),
        fn_cfg.get('intents'), (fn_cfg.get('tracking') or {}).get('manifest'),
        (fn_cfg.get('routeManifest') or {}).get('source'),
        (fn_cfg.get('routeManifest') or {}).get('target'),
    ]
    den_label = ('无人工输入·程序分析分母' if not any(manual_slots)
                 else '人工输入 + 程序分析分母')

    # 功能还原度卡
    rows_fn = ''
    labels = {'migrationCompleteness': ('迁移清单完整度', '迁没迁：分母=源端实际总数'),
              'featureCoverage': ('功能覆盖率', '能不能用：已实现且可达'),
              'behaviorEquivalence': ('行为等价率', '用起来一致吗：分母=完成用例数'),
              'trackingParity': ('埋点一致率', '行为等价的一类')}
    if cov:
        for k, (label, hint) in labels.items():
            v = cov.get(k, {})
            ratio = v.get('ratio')
            val = f'{ratio:.3f}' if isinstance(ratio, (int, float)) else 'N/A'
            denom = v.get('denominator')
            src_note = v.get('source') or ''
            na_note = v.get('na') or ''
            rows_fn += (f'<tr><td>{label}</td><td class="v">{val}</td><td>—</td>'
                        f'<td>{BADGE["na"] if not isinstance(ratio, (int, float)) else ""}</td>'
                        '<td class="nf">'
                        + (f'<span class="na-tag">N/A 原因：{esc(na_note)}</span><br/>'
                           if na_note else '')
                        + f'{esc(v.get("note", ""))}'
                        + (f'<br/>分母 {denom}' if denom else '')
                        + (f'<br/><span style="color:#5f6785">{esc(src_note)}</span>'
                           if src_note else '') +
                        f'</td><td class="hint">{esc(hint)}</td></tr>')
    else:
        rows_fn = '<tr><td colspan="6">functional 输入未提供——功能还原度未评估</td></tr>'

    # 功能资产库存统计（程序分析分母来源披露）
    rows_inv = ''
    if inv:
        cat_names = {'routes': '页面/路由', 'network': '网络接口',
                     'events': '事件处理器', 'tracking': '埋点调用'}
        for cat, c in (inv.get('categories') or {}).items():
            rows_inv += (f'<tr><td>{esc(cat_names.get(cat, cat))}</td>'
                         f'<td class="v">{c.get("denominator")}</td>'
                         f'<td class="v">{c.get("implementedInTarget")}</td>'
                         f'<td class="v">{len(c.get("missing") or [])}</td>'
                         f'<td class="nf">provider={esc(inv.get("provider", "static"))}'
                         '（代码级存在≠可达，可达性由回执证明'
                         f'{"；含调用链 grounding" if inv.get("callChains") else ""}）</td>'
                         '<td class="hint">missing 逐项见 functional/inventory.json</td></tr>')
    else:
        rows_inv = '<tr><td colspan="6">inventory 未生成（functional_inventory.py）</td></tr>'

    # 视频帧一致性卡
    rows_vid = ''
    if vid:
        vs = vid.get('summary', {})
        na_v = (vs.get('naNotes') or [])
        for k, label, hint in (
                ('keyframeSsimMean', '关键帧 SSIM 均值', '时序最近邻配对逐对灰度 SSIM'),
                ('keyframeSsimMin', '关键帧 SSIM 最小', '最差帧对（短板定位）'),
                ('durationRatio', '时长比', 'min/max（时序规模等价）'),
                ('sceneChangeParity', '场景变化一致度', '分页和导航按变化步骤交并比，其余按场景切换次数比'),
                ('settledSsimMean', '步骤末帧 SSIM', '逐步对齐的末帧均值'),
                ('stepAgreement', '步骤一致率', '一致步数除以计划步数'),
                ('videoComposite', '视频综合', vs.get('formula', '历史录屏指标'))):
            v = (vs.get(k) or {}).get('mean')
            val = f'{v:.3f}' if isinstance(v, (int, float)) else 'N/A'
            rows_vid += (f'<tr><td>{label}</td><td class="v">{val}</td>'
                        f'<td>{BADGE["na"] if not isinstance(v, (int, float)) else ""}</td>'
                        f'<td class="nf">录屏通道</td>'
                        f'<td class="hint">{esc(hint)}</td></tr>')
        if na_v:
            rows_vid += (f'<tr><td colspan="5" class="nf">{esc(na_v[0])}'
                         f'（共 {len(na_v)} 态）——补采后重跑 video_metrics.py</td></tr>')
    else:
        rows_vid = '<tr><td colspan="5">video-metrics.json 未生成</td></tr>'

    # DOM 结构一致性卡
    rows_dom = ''
    if dom:
        ds = dom.get('summary', {})
        for k, label, hint in (
                ('nodeCountRatio', '节点数比', 'min/max（规模等价）'),
                ('roleParity', '组件类型/数量一致', '逐角色计数相似度均值'),
                ('depthProfileF1', '层级分布 F1', '深度直方图多重集 F1'),
                ('boundsIoUMean', '同角色布局匹配率', 'IoU ≥ 0.3 的同角色配对数 / 源节点数'),
                ('matchedIoUMean', '已配对节点平均 IoU', '仅统计成功配对的节点'),
                ('textDomF1', '树文本 F1', '双端树文本能力对齐时才计入'),
                ('domComposite', 'DOM 结构综合', '数量、角色、深度与同角色布局匹配率加权')):
            v = (ds.get(k) or {}).get('mean')
            val = f'{v:.3f}' if isinstance(v, (int, float)) else 'N/A'
            rows_dom += (f'<tr><td>{label}</td><td class="v">{val}</td>'
                         f'<td>{BADGE["na"] if not isinstance(v, (int, float)) else ""}</td>'
                         f'<td class="nf">统一 schema 树通道（dom_adapter 归一）</td>'
                         f'<td class="hint">{esc(hint)}</td></tr>')
        na_d = (ds.get('naNotes') or [])
        if na_d:
            rows_dom += (f'<tr><td colspan="5" class="nf">{esc(na_d[0])}'
                         f'（共 {len(na_d)} 态）——B 端需采 runtime 树并经 dom_adapter 归一'
                         '</td></tr>')
    else:
        rows_dom = '<tr><td colspan="5">dom-metrics.json 未生成</td></tr>'

    # 粒度拆分卡（component / floor / page）
    rows_units = ''
    if units:
        bl = units.get('byLevel', {})
        level_names = {'component': '组件/卡片（最小粒度）', 'floor': '楼层/大组件',
                       'page': '完整页面'}
        for lv, name in level_names.items():
            d = bl.get(lv, {})
            cm = d.get('compositeMean')
            val = f'{cm:.3f}' if isinstance(cm, (int, float)) else 'N/A'
            rows_units += (f'<tr><td>{name}</td><td class="v">{val}</td>'
                           f'<td class="v">{d.get("measured", 0)}/{d.get("denominator", 0)}</td>'
                           f'<td class="nf">抽取∪人工（REGION_UNRESOLVED 计入分母）</td>'
                           '<td class="hint">component=源工程抽取；floor=回放状态绑定；'
                           'page=状态矩阵聚合</td></tr>')
        for r in units.get('perUnit', []):
            if r.get('level') != 'floor' and r.get('level') != 'page':
                continue
            cm = r.get('composite')
            val = f'{cm:.3f}' if isinstance(cm, (int, float)) else \
                (r.get('na') or 'N/A')
            rows_units += (f'<tr><td>└ {esc(r["unitId"])}</td>'
                           f'<td class="v">{esc(val)}</td>'
                           f'<td class="v">{"✓" if "composite" in r or "ssim" in r else "—"}</td>'
                           '<td class="nf">' + (
                               f'region={r["region"]}' if r.get('region') else '') +
                           f' anchor={esc(r.get("anchor") or "")}</td>'
                           '<td class="hint">' + ' '.join(
                               f'{k}={esc(v)}' for k, v in r.items()
                               if isinstance(v, (int, float)) and k in
                               ('ssim', 'textCharF1', 'dom', 'layout', 'style')) +
                           '</td></tr>')
    else:
        rows_units = '<tr><td colspan="5">units-metrics.json 未生成（discover_units.py → units_metrics.py）</td></tr>'

    # ---------------- 三粒度配对对比（pair compare：源端预览 → 冻结数据 → 目标端预览 → 对比评估）
    units_json = load_opt(f'{dirs["root"]}/units.json')
    u_state = {u.get('unitId'): u.get('state')
               for u in (units_json or {}).get('units', [])}
    # 与 compute_metrics.py 同口径：L.load_summary 兼容 list rows 与 dict-by-state
    # 两种形状（C.merge_summary/receipts_summary 产 list，部分手工装配产 dict）；
    # 直接迭代 dict 会拿到字符串键 → 'str' has no attribute 'get'。
    src_sum = L.load_summary(f'{dirs["source"]}/summary.json')
    tgt_sum = L.load_summary(f'{dirs["target"]}/summary.json')
    default_state = m['perState'][0]['state'] if m.get('perState') else None

    def frozen_evidence_html(st):
        """冻结数据环节证据：同源冻结包两端回执（A 回放 hits / B 加载 dataKey·verified）。"""
        if not (st and st in src_sum and st in tgt_sum):
            return '<div class="fz">冻结数据证据缺失（source/target summary.json 未找到）</div>'
        sa, sb = src_sum[st], tgt_sum[st]
        ta = sa['boot'] if isinstance(sa.get('boot'), dict) else {}
        tb = sb['boot'] if isinstance(sb.get('boot'), dict) else {}
        if isinstance(tb.get('summary'), dict):
            tb = tb['summary']
        misses = sa.get('misses')
        miss_count = len(misses) if isinstance(misses, list) else misses if type(misses) is int else '—'
        return (f'<div class="fz"><b>冻结数据</b>（同源冻结回放，两端同 dataKey）：<br/>'
                f'源端冻结回放回执 hits {sa.get("hits")}/{ta.get("records", "—")} · '
                f'misses {miss_count} · runId={esc(ta.get("runId", "—"))}<br/>'
                f'B 端加载冻结包 dataKey=<code>{esc(tb.get("dataKey", "—"))}</code> · '
                f'verified={esc(tb.get("verified"))} · records={esc(tb.get("records", "—"))} · '
                f'channel={esc(tb.get("channel", "—"))}</div>')

    def metric_chips(r):
        return ' '.join(
            f'<span class="chip">{k}={esc(round(v, 4) if isinstance(v, float) else v)}</span>'
            for k, v in r.items()
            if isinstance(v, (int, float)) and k in
            ('ssim', 'textCharF1', 'dom', 'layout', 'style', 'composite'))

    def composition_html(fl_id):
        """组合数据：冻结响应抽取的楼层内容文本（回放数据驱动渲染的证据）。"""
        if not pc:
            return ''
        comp = (pc.get('floors') or {}).get(fl_id, {}).get('composition')
        if not comp:
            return ''
        texts = '、'.join(esc(t) for t in (comp.get('texts') or [])[:12])
        return (f'<div class="fz"><b>组合数据（回放数据抽取）</b> '
                f'functionId={esc(comp.get("functionId"))} · '
                f'requestId=<code>{esc((comp.get("requestId") or "")[:16])}…</code>：<br/>{texts}</div>')

    pair_cards = []
    if units:
        pc_floors = (pc or {}).get('floors') or {}
        pc_comps = (pc or {}).get('components') or []
        for lv, lv_name in (('page', '完整页面（page · 全屏整幅）'),
                            ('floor', '楼层/大组件（floor · 边缘对齐裁剪）'),
                            ('component', '组件/卡片（component · 代码层卡片抽取）')):
            rows_l = [r for r in units.get('perUnit', []) if r.get('level') == lv]
            if not rows_l:
                continue
            pair_cards.append(f'<h3 class="pc-lv">{lv_name} · {len(rows_l)} 单元</h3>')
            if lv == 'component' and pc_comps:
                # 代码层卡片抽取（pair-compare.json）：三方证据链（源码字段×响应值×dom 文本）
                with_region = sorted((c for c in pc_comps if c.get('region')),
                                     key=lambda c: (c['region'][1], c['region'][0]))
                na_comps = [c for c in pc_comps if not c.get('region')]
                for c in with_region:
                    st = u_state.get(c['unitId']) or default_state
                    ppa = L.shot_path(dirs['source'], st) if st else ''
                    ppb = L.shot_path(dirs['target'], st) if st else ''
                    body = (
                        '<div class="pgrid">'
                        '<div class="pcol"><h4>① 源端预览（源 · 代码锚定 region）</h4>'
                        f'{crop_html(ppa, c["region"], max_w=420)}</div>'
                        '<div class="pcol"><h4>③ 目标端预览（目标 · 同 region）</h4>'
                        f'{crop_html(ppb, c["region"], max_w=420)}</div></div>'
                        f'{frozen_evidence_html(st)}'
                        f'<div class="fz"><b>证据链</b>：源码 '
                        + '、'.join(esc(f) for f in (c.get('sourceFiles') or [])[:3])
                        + '<br/>命中文本：' + '、'.join(esc(t) for t in (c.get('matchedTexts') or [])[:8])
                        + '<br/>数据绑定：' + (esc('、'.join(c.get('dataBinding') or [])) or '（源码硬编码文本）')
                        + (f' · 命中字段 {esc("、".join(c.get("matchedKeys") or []))}'
                           if c.get('matchedKeys') else '') + '</div>'
                        '<div class="chips">④ 对比评估（预览层参考，不入 units 计分口径）：'
                        + (f'<span class="chip">previewSsim={c["previewSsim"]}</span>'
                           if isinstance(c.get('previewSsim'), (int, float)) else '')
                        + '<span class="chip">计分口径仍 N/A（STATE_UNBOUND）</span></div>')
                    pair_cards.append(
                        f'<div class="state pcard"><h3>{esc(c["unitId"])}'
                        f'<span class="chip">region={esc(c["region"])}</span></h3>{body}</div>')
                # 未定界组件聚合（原因逐项）
                na_groups = {}
                for c in na_comps:
                    na_groups.setdefault(c.get('reason') or '未标注', []).append(c['unitId'])
                grp = ''.join(
                    f'<div class="fz na-line">N/A 原因：{esc(reason)}（{len(ids)} 单元）——'
                    f'示例：{esc("、".join(ids[:6]))}{"…" if len(ids) > 6 else ""}</div>'
                    for reason, ids in na_groups.items())
                csum = (pc.get('componentSummary') or {})
                pair_cards.append(
                    f'<div class="state pcard"><h3>component 未定界单元 · 聚合'
                    f'（{csum.get("withRegion", len(with_region))}/{csum.get("total", len(pc_comps))} '
                    f'已由代码锚定出 region）</h3>{grp}'
                    '<div class="chips">抽取单元 region 由三方证据链（源码字段引用×冻结响应值×dom 文本命中）'
                    '定界；未命中即如实 N/A（弹层组件/非首屏态/无文本锚），不虚构区域</div></div>')
                continue
            if lv == 'component':
                # 无 pair-compare.json 时：聚合卡（units 计分口径的 N/A 原因）
                na_gloss = {
                    'STATE_UNBOUND': 'STATE_UNBOUND——单元未绑定回放状态，无截图态可裁',
                    'ANCHOR_NOT_FOUND_IN_SOURCE': 'ANCHOR_NOT_FOUND_IN_SOURCE——OCR 锚文本未在源截图命中，region 不可解析',
                    'NO_STATE_EVIDENCE': 'NO_STATE_EVIDENCE——无状态证据',
                }
                na_groups = {}
                for r in rows_l:
                    na_groups.setdefault(r.get('na') or '未标注', []).append(r['unitId'])
                grp = ''.join(
                    f'<div class="fz na-line">N/A 原因：{esc(na_gloss.get(reason, reason))}'
                    f'（{len(ids)} 单元）——示例：{esc("、".join(ids[:8]))}'
                    f'{"…" if len(ids) > 8 else ""}</div>'
                    for reason, ids in na_groups.items())
                st = default_state
                pair_cards.append(
                    f'<div class="state pcard"><h3>{esc(lv_name)} · 聚合（无逐单元截图对）</h3>'
                    f'{grp}{frozen_evidence_html(st)}'
                    '<div class="chips">④ 对比评估：0 个单元可测——见上方 N/A 原因分组'
                    '（抽取单元无 region/anchor 输入，人工盲区未提供对齐表，纯程序抽取不虚构区域），'
                    '分母全部计入 N/A 并给原因</div></div>')
                continue
            for r in rows_l:
                st = r.get('state') or u_state.get(r.get('unitId')) or default_state
                ppa = L.shot_path(dirs['source'], st) if st else ''
                ppb = L.shot_path(dirs['target'], st) if st else ''
                region = r.get('region')
                pcf = pc_floors.get(r.get('unitId')) or {}
                if lv == 'floor' and pcf.get('alignedRegion'):
                    # 边缘对齐 region（像素安静带吸附）
                    region = pcf['alignedRegion']
                if lv == 'page' and not region:
                    region = [0.0, 0.0, 1.0, 1.0]
                na_r = r.get('na')
                region_note = ''
                if lv == 'floor' and pcf.get('declaredRegion'):
                    region_note = (f'<div class="fz"><b>region 口径</b>：声明 '
                                   f'{esc(pcf["declaredRegion"])} → 边缘对齐 {esc(pcf["alignedRegion"])}'
                                   f'<br/>{esc(pcf.get("alignedFrom") or "")}</div>')
                if region and ppa and ppb and not na_r:
                    body = (
                        '<div class="pgrid">'
                        + ('<div class="pcol"><h4>① 源端预览（源 · 全屏整幅）</h4>'
                           f'{crop_html(ppa, region, max_w=560)}</div>'
                           '<div class="pcol"><h4>③ 目标端预览（目标 · 全屏整幅）</h4>'
                           f'{crop_html(ppb, region, max_w=560)}</div></div>'
                           if lv == 'page' else
                           '<div class="pcol"><h4>① 源端预览（源 · 边缘对齐 region 裁剪）</h4>'
                           f'{crop_html(ppa, region)}</div>'
                           '<div class="pcol"><h4>③ 目标端预览（目标 · 同 region 裁剪）</h4>'
                           f'{crop_html(ppb, region)}</div></div>')
                        + region_note + composition_html(r.get('unitId'))
                        + f'{frozen_evidence_html(st)}'
                        + f'<div class="chips">④ 对比评估：{metric_chips(r)}</div>')
                else:
                    reason = na_r or 'REGION_UNRESOLVED（需 region 或 anchor；不虚构区域）'
                    body = (f'<div class="fz na-line">N/A 原因：{esc(reason)}</div>'
                            + region_note + composition_html(r.get('unitId'))
                            + f'{frozen_evidence_html(st)}'
                            + '<div class="chips">④ 对比评估：无指标（区域未解析，不虚构区域裁剪）</div>')
                pair_cards.append(
                    f'<div class="state pcard"><h3>{esc(r["unitId"])}'
                    f'<span class="chip">region={esc(region)}</span></h3>{body}</div>')
    pair_html = ''.join(pair_cards) or \
        '<p class="nf">units-metrics.json 未生成（discover_units.py → units_metrics.py）</p>'

    # ---------------- 双端录屏内嵌（poster 首帧 + filmstrip 抽帧带 + 可播放视频双源）
    vid_html = ''
    for r in m.get('perState', []):
        st = r['state']
        va = b64video(f'{dirs["source"]}/{st}.mp4')
        vb = b64video(f'{dirs["target"]}/{st}.mp4')
        if not (va and vb):
            continue
        vpv_st = (vpv or {}).get('states', {}).get(st) or {}
        cols = []
        for side, tag, label, vsrc, mp4rel in (
                ('source', 'a', '源端 录屏（滚动回放态）', va,
                 f'../source/{st}.mp4'),
                ('target', 'b', '目标端 录屏（同手势滚动 · 冻结数据加载）', vb,
                 f'../target/{st}.mp4')):
            pv = vpv_st.get(tag) or {}
            poster = b64img_any(f'{dirs["metrics"]}/{pv.get("poster")}') if pv.get('poster') else ''
            strip = b64img_any(f'{dirs["metrics"]}/{pv.get("filmstrip")}') if pv.get('filmstrip') else ''
            poster_attr = f' poster="{poster}"' if poster else ''
            strip_html = (f'<img class="filmstrip" src="{strip}" alt="{st} {tag} filmstrip"/>'
                          if strip else '')
            cols.append(
                f'<div class="pcol"><h4>{label}</h4>'
                f'<video controls muted loop playsinline preload="metadata"{poster_attr}>'
                f'<source src="{vsrc}"/><source src="{mp4rel}"/></video>'
                f'{strip_html}'
                f'<p class="nf">可播放（内嵌 base64 主源 + 相对路径 {esc(mp4rel)} 回退源）；'
                f'文件另存于 {esc(mp4rel)} 供直接分析</p></div>')
        vid_html += f'<div class="pgrid vids">{"".join(cols)}</div>'

    # ---------------- N/A 原因汇总（逐项给原因，不留裸 N/A）
    na_rows = ''
    if units:
        for lv, name in (('component', '粒度拆分 · 组件/卡片'),
                         ('floor', '粒度拆分 · 楼层'), ('page', '粒度拆分 · 页面')):
            blv = (units.get('byLevel') or {}).get(lv) or {}
            if blv and blv.get('measured', 0) < blv.get('denominator', 0):
                na_gloss = {
                    'STATE_UNBOUND': 'STATE_UNBOUND——单元未绑定回放状态，无截图态可裁',
                    'ANCHOR_NOT_FOUND_IN_SOURCE': 'ANCHOR_NOT_FOUND_IN_SOURCE——OCR 锚文本未在源截图命中，region 不可解析',
                    'NO_STATE_EVIDENCE': 'NO_STATE_EVIDENCE——无状态证据',
                }
                nas = [r.get('na') for r in units.get('perUnit', [])
                       if r.get('level') == lv and r.get('na')]
                reason = na_gloss.get(nas[0], nas[0]) if nas else 'region/状态未解析'
                na_rows += (f'<tr><td>{name}</td>'
                            f'<td class="v">{blv.get("measured", 0)}/{blv.get("denominator", 0)} 未测</td>'
                            f'<td class="nf">{esc(reason)}</td></tr>')
    if cov:
        for k, v in cov.items():
            if isinstance(v, dict) and v.get('na'):
                na_rows += (f'<tr><td>功能还原度 · {esc(k)}</td><td class="v">N/A</td>'
                            f'<td class="nf">{esc(v["na"])}</td></tr>')
    for src_name, notes in (
            ('视频帧一致性', ((vid or {}).get('summary') or {}).get('naNotes') or []),
            ('DOM 结构一致性', ((dom or {}).get('summary') or {}).get('naNotes') or []),
            ('UI 一致性', s.get('naNotes') or [])):
        if notes:
            na_rows += (f'<tr><td>{src_name}</td><td class="v">{len(notes)} 态</td>'
                        f'<td class="nf">{esc("；".join(str(n) for n in notes[:3]))}</td></tr>')
    if not na_rows:
        na_rows = '<tr><td colspan="3">无 N/A（各维度均出数）</td></tr>'

    # 性能卡
    rows_pf = ''
    if perf:
        for end in ('source', 'target'):
            d = perf.get(end, {})
            cs = (d.get('coldStart') or {})
            mem = (d.get('memory') or {})
            rows_pf += (f'<tr><td>{esc(end)}</td>'
                        f'<td class="v">{cs.get("totalTimeMean", "N/A")}</td>'
                        f'<td class="v">{mem.get("pssTotalKb", "N/A")}</td>'
                        f'<td class="v">{(d.get("cpu") or {}).get("cpuPercent", "N/A")}</td>'
                        f'<td class="nf">{esc(perf.get("baselineNote", "双端对照口径"))}</td>'
                        f'<td class="hint">冷启 TotalTime 均值 / PSS / CPU%</td></tr>')
    else:
        rows_pf = '<tr><td colspan="6">perf 未采集</td></tr>'

    # 维度聚合表
    rows_dim = ''
    if agg:
        for dim, a in agg['dimensions'].items():
            rows_dim += (f'<tr><td>{esc(dim)}</td>'
                         f'<td>{a.get("ssim", "")}</td><td>{a.get("textCharF1", "")}</td>'
                         f'<td>{a.get("dom", "")}</td><td>{a.get("layout", "")}</td>'
                         f'<td>{esc(AP.vote_label(a, "ssim"))}</td><td>{esc(AP.vote_label(a, "dom"))}</td>'
                         f'<td><b>{a.get("composite", "")}</b></td></tr>')

    # 逐状态
    state_cards = []
    for r in m['perState']:
        st = r['state']
        pa = b64img(L.shot_path(dirs['source'], st))
        pb = b64img(L.shot_path(dirs['target'], st))
        prof = r.get('offsetProfile') or {}
        profile = ''
        if prof:
            depth = prof.get('depthCorrelation')
            profile = (f'偏移中位 dx={r["offsetMedian"]["dx"]} dy={r["offsetMedian"]["dy"]} · '
                       f'纵向缩放斜率 {r.get("vScaleSlope")} (残差 {r.get("vScaleResidual")}) · '
                       f'符号构成 +{prof.get("posFrac")}/−{prof.get("negFrac")} · '
                       f'深度相关 {depth if depth is not None else "N/A"}（反向偏移相消假象自检）')
        chips = ' '.join(
            f'<span class="chip">{k}={esc(round(v, 4) if isinstance(v, float) else v)}</span>'
            for k, v in r.items() if isinstance(v, (int, float, bool))
            and k in ('ssim', 'lpips', 'mse', 'psnr', 'textCharF1', 'dom', 'layout',
                      'layoutAligned', 'style', 'interaction', 'composite',
                      'vScaleSlope', 'centerDistMean'))
        na = f'<div class="na-tag">{esc(r["na"])}</div>' if 'na' in r else ''
        state_cards.append(f'''<div class="state"><h3>{esc(st)} {na}</h3>
<div class="split">
 <div class="split-stage" style="--x:50%">
  <img class="split-b" src="{pb}" alt="{esc(st)} target"/>
  <img class="split-t" src="{pa}" alt="{esc(st)} source"/>
  <div class="split-bar" role="slider" aria-label="左右分界" tabindex="0"
       aria-valuemin="0" aria-valuemax="100" aria-valuenow="50"><div class="split-grip">⣿</div></div>
  <span class="split-tag split-tag-t">◀ 源端</span>
  <span class="split-tag split-tag-b">目标端 ▶</span>
 </div>
</div>
<div class="chips">{chips}</div><div class="profile">{profile}</div></div>''')

    # 豁免清单
    exempt_rows = ''
    if adj:
        for rule in adj.get('rules', []):
            exempt_rows += (f'<tr><td>{esc(rule["scope"])}</td><td>{esc(rule["match"])}</td>'
                            f'<td>{esc(rule["reason"])}</td>'
                            f'<td>{esc(rule["confirmed_by"])}</td></tr>')
        exempt = (f'<p>豁免元素 {adj.get("exemptedElements")} 个；'
                  f'综合分 {comp} → {comp_adj}</p>')
    else:
        exempt_rows = '<tr><td colspan="4">未启用白名单</td></tr>'
        exempt = ''

    # 口径声明
    dc = cfg['dataContract']
    method_rows = ''.join(
        f'<b>{esc(k)}</b><span>{esc(v)}</span>' for k, v in {
            '数据契约': f'同源冻结回放，requestId=sha256(canonical(parameters)) 两端同构；fail-closed={dc.get("failClosed")}',
            '统一路由参数': json.dumps(dc.get('routeParams', {}), ensure_ascii=False),
            '视口口径': json.dumps(dc.get('viewport', {}), ensure_ascii=False) + '（评估参数在此声明）',
            '已知屏障': '、'.join(dc.get('knownBarrierMisses', [])) or '无',
            '噪声底': '已标定' if (nf or {}).get('calibrated') else '未标定（使用验收阈值，报告中披露）',
            '综合分公式': AP.formula(AP.policy(cfg)['weightsComposite']),
            'N/A 政策': '截图缺失/空白态（OCR 元素<3）→ 像素/DOM/布局/文本 N/A，交互仍计；N/A>20% 的维度判定证据不足',
            '截图对比口径': '逐状态为上下层揭示式对比：上层=源端整幅覆盖（左侧揭示），下层=目标端 垫底（右侧揭示），纵向黄色分界条（｜）可左右拖动/方向键——同纵向像素行内左右对照，双图同冻结数据渲染，差异需结合采集与绑定证据归因',
        }.items())

    doc = f'''<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8">
<title>双端 UI 还原度评估报告</title><style>
body{{font-family:-apple-system,"PingFang SC",sans-serif;margin:0;background:#0f1117;color:#e6e8ef}}
header{{padding:28px 40px;background:linear-gradient(135deg,#1c2333,#28304a)}}
h1{{margin:0;font-size:22px}} h2{{font-size:17px;margin:32px 0 12px;color:#9fb3ff}}
section{{padding:0 40px 12px}}
table{{width:100%;border-collapse:collapse;margin:8px 0 20px;font-size:13px}}
td,th{{padding:7px 10px;border-bottom:1px solid #262b3a;text-align:left}}
th{{color:#8892b0;font-weight:500}} td.v{{font-family:ui-monospace,monospace;color:#7ee3b0;font-weight:600}}
.b{{padding:2px 8px;border-radius:10px;font-size:11px}} .pass{{background:#1d4030;color:#57d9a3}}
.near{{background:#3d3618;color:#ffd166}} .fail{{background:#40202a;color:#ff7b8f}}
.gray{{background:#28304a;color:#9fb3ff}} .na{{background:#262b3a;color:#8892b0}}
.nf{{color:#8892b0;font-size:12px}} .hint{{color:#5f6785;font-size:12px}}
.chip{{display:inline-block;margin:2px;padding:2px 8px;background:#1a2033;border-radius:9px;font-size:11px;font-family:ui-monospace,monospace}}
.state{{margin:16px 0;padding:14px;background:#151a28;border-radius:10px}}
.pgrid{{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin:10px 0}}
.pcol h4{{margin:4px 0 8px;font-size:12px;color:#9fb3ff;font-weight:500}}
.crop{{position:relative;overflow:hidden;border-radius:6px;background:#000;border:1px solid #262b3a;max-height:580px}}
.crop img{{position:absolute;object-fit:fill}}
.cropimg{{width:100%;max-height:580px;display:block;border-radius:6px;background:#000;border:1px solid #262b3a;object-fit:contain}}
.fz{{color:#8892b0;font-size:12px;margin-top:10px;padding:8px 12px;background:#12162a;border-radius:6px;line-height:1.7}}
.fz code{{font-family:ui-monospace,monospace;font-size:11px;color:#7ee3b0;word-break:break-all}}
.na-line{{border-left:3px solid #ff7b8f}}
.pcard .chip{{margin-left:10px}}
.vids video{{width:100%;max-height:540px;border-radius:6px;background:#000;border:1px solid #262b3a}}
.filmstrip{{width:100%;display:block;margin-top:8px;border-radius:6px;border:1px solid #262b3a;background:#000}}
.pc-lv{{margin:26px 0 10px;font-size:14px;color:#9fb3ff}}
.split{{position:relative;margin:10px 0 6px}}
.split-stage{{position:relative;width:100%;aspect-ratio:1080/2400;overflow:hidden;border-radius:6px;background:#000}}
.split-b{{position:absolute;inset:0;width:100%;height:100%;object-fit:fill}}
.split-t{{position:absolute;inset:0;width:100%;height:100%;object-fit:fill;
clip-path:inset(0 calc(100% - var(--x,50%)) 0 0)}}
.split-bar{{position:absolute;top:0;bottom:0;left:var(--x,50%);width:8px;margin-left:-4px;background:#ffd54a;
box-shadow:0 0 0 1px #b89600,0 2px 10px rgba(0,0,0,.5);cursor:ew-resize;touch-action:none;z-index:3}}
.split-bar:focus{{outline:2px solid #fff}}
.split-grip{{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%) rotate(90deg);font-size:13px;color:#5a4400;letter-spacing:-1px}}
.split-tag{{position:absolute;z-index:2;background:rgba(10,12,20,.72);color:#e6e8ef;padding:2px 10px;border-radius:10px;font-size:11px}}
.split-tag-t{{top:8px;left:8px}} .split-tag-b{{top:8px;right:8px}}
.profile{{color:#8892b0;font-size:12px;margin-top:6px}}
.na-tag{{display:inline;background:#40202a;color:#ff7b8f;padding:2px 8px;border-radius:10px;font-size:11px}}
.kv{{display:grid;grid-template-columns:140px 1fr;gap:4px 12px;font-size:13px}}
.kv b{{color:#9fb3ff}} .footer{{padding:24px 40px;color:#5f6785;font-size:12px}}
</style></head><body>
<header><h1>双端 UI 还原度评估报告</h1>
<p class="nf">run.id <b>{run_id}</b> · 范式：页面 × 状态矩阵（五通道）</p>
<p style="color:#8892b0">综合分（用户口径）<b style="color:#7ee3b0">{comp}</b>
{"（白名单豁免后 " + str(comp_adj) + "）" if adj else ""}</p>
<p class="nf" style="margin-top:6px">诊断评分（真实输入计算，不冒充正式验收）· {den_label} ·
未解决问题随分数披露：未测分母、N/A 原因与已知限制逐项见「N/A 原因汇总」「逐状态证据」与「口径与限制」①–⑪。</p></header>
<section><h2>UI 一致性</h2><table><tr><th>指标</th><th>均值</th><th>阈值</th><th>判定</th><th>噪声底</th><th>口径</th></tr>{rows_ui}</table></section>
<section><h2>短视频帧一致性（时序通道 · 双端录屏内嵌可播放）</h2><table><tr><th>指标</th><th>均值</th><th>判定</th><th>通道</th><th>口径</th></tr>{rows_vid}</table>
{vid_html}
<p class="nf">录屏口径：双端同手势滚动中录制——静止画面下 screenrecord 容器仅存差异帧（退化至 ~2 帧），
故时序行为（加载进度/滚动动画/骨架过渡）以滚动序列取证；双端视频同冻结数据渲染，差异即引擎时序差。
每端配 poster 首帧（黑盒可辨识）与 filmstrip 抽帧带（静态逐帧分析）；视频双源：内嵌 base64 主源 +
相对路径回退源，mp4 文件另存于 source/ target/ 供外部工具直接分析。</p></section>
<section><h2>DOM 结构一致性（树通道 · schema 对齐层）</h2><table><tr><th>指标</th><th>均值</th><th>判定</th><th>通道</th><th>口径</th></tr>{rows_dom}</table></section>
<section><h2>评估粒度拆分（component / floor / page）</h2><table><tr><th>粒度</th><th>综合</th><th>已测/分母</th><th>口径</th><th>说明</th></tr>{rows_units}</table></section>
<section><h2>三粒度配对对比（pair compare）</h2>
<p class="nf">每单元四环节：① 源端预览 → ② 冻结数据（同源冻结包，两端同 dataKey 回执 + 组合数据抽取）→
③ 目标端预览 → ④ 对比评估（该粒度指标）。裁剪口径：page=全屏整幅；floor=边缘对齐
（像素行能量安静带吸附）；component=代码层卡片抽取（源码字段引用×冻结响应值×dom 文本命中三方证据链），
预览层参考不入 units 计分口径；region 为归一化 [x,y,w,h]；未定界单元如实 N/A 给原因，不虚构区域。</p>
{pair_html}</section>
<section><h2>N/A 原因汇总（不留裸 N/A）</h2>
<table><tr><th>维度</th><th>影响面</th><th>原因</th></tr>{na_rows}</table></section>
<section><h2>功能还原度</h2><table><tr><th>项</th><th>值</th><th>阈值</th><th>判定</th><th>口径</th><th>语义</th></tr>{rows_fn}</table>
<table><tr><th>功能资产类别</th><th>源端分母</th><th>目标实现</th><th>缺口</th><th>来源</th><th>备注</th></tr>{rows_inv}</table></section>
<section><h2>迁码性能</h2><table><tr><th>端</th><th>冷启(ms)</th><th>PSS(KB)</th><th>CPU%</th><th>基线</th><th>口径</th></tr>{rows_pf}</table></section>
<section><h2>维度聚合（均值定位短板 · 投票判定整体）</h2>
<table><tr><th>维度</th><th>SSIM</th><th>文本</th><th>DOM</th><th>布局</th><th>投票SSIM</th><th>投票DOM</th><th>综合</th></tr>{rows_dim}</table></section>
<section><h2>白名单豁免</h2>{exempt}
<table><tr><th>scope</th><th>match</th><th>理由</th><th>确认</th></tr>{exempt_rows}</table></section>
<section><h2>逐状态证据</h2>{''.join(state_cards)}</section>
<section><h2>口径与限制</h2><div class="kv">{method_rows}</div>
{'<p style="color:#8892b0">' + esc(cfg['run'].get('notes') or '') + '</p>' if cfg['run'].get('notes') else ''}
{'<p style="color:#ff7b8f">N/A 记录：' + esc('；'.join(s.get('naNotes', []))) + '</p>' if s.get('naNotes') else ''}</section>
<div class="footer">产物索引：metrics/pixel-metrics.json · metrics/metrics.json · metrics/dimension-agg.json ·
metrics/video-metrics.json · metrics/dom-metrics.json · metrics/units-metrics.json ·
metrics/noise-floor.json · metrics/metrics-adjusted.json ·
functional/coverage.json · functional/inventory.json · perf/baseline.json ·
units.json（粒度单元） · source/ target/（截图+回执 summary+DOM 冻结）<br>
环境预检：scripts/preflight.py --config eval-config.json（依赖缺失对应各层 N/A 披露）<br>
报告生成：x2x-eval · {esc(os.path.basename(out_path))} · 单文件自包含</div>
<script>
(function () {{
  function bind(el) {{
    var stage = el.querySelector('.split-stage');
    var bar = el.querySelector('.split-bar');
    if (!stage || !bar) return;
    function set(pct) {{
      pct = Math.max(0, Math.min(100, pct));
      stage.style.setProperty('--x', pct + '%');
      bar.setAttribute('aria-valuenow', Math.round(pct));
    }}
    function fromX(x) {{
      var r = stage.getBoundingClientRect();
      set(((x - r.left) / r.width) * 100);
    }}
    var drag = false;
    bar.addEventListener('pointerdown', function (e) {{ drag = true; bar.setPointerCapture(e.pointerId); e.preventDefault(); }});
    bar.addEventListener('pointermove', function (e) {{ if (drag) fromX(e.clientX); }});
    bar.addEventListener('pointerup', function (e) {{ drag = false; try {{ bar.releasePointerCapture(e.pointerId); }} catch (err) {{}} }});
    bar.addEventListener('keydown', function (e) {{
      var cur = parseFloat(bar.getAttribute('aria-valuenow') || '50');
      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {{
        set(cur + (e.key === 'ArrowRight' ? 3 : -3)); e.preventDefault();
      }} else if (e.key === 'Home') {{ set(100); e.preventDefault();
      }} else if (e.key === 'End') {{ set(0); e.preventDefault(); }}
    }});
  }}
  document.querySelectorAll('.split').forEach(bind);
}})();
</script>
</body></html>'''

    with open(out_path, 'w') as f:
        f.write(doc)
    print(f'written {out_path} ({os.path.getsize(out_path) // 1024} KB)')


if __name__ == '__main__':
    main()
