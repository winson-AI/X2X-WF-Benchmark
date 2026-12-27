#!/usr/bin/env python3
"""x2x-eval · 渲染保真回执（render-fidelity）机械化生产者。

三项内容（全部由磁盘真实产物计算，零人工数值）：

1. **G12 dualEndCorrectRender**（双端均正确 render）：
   非页面 fixture；双端 nonBlank（maxStd>12 ∨ distinctColors≥300，既有 G12 判据）
   ∧ 双端 distinctColors≥3000。逐 fixture 读 `ends/{source,target}/<fid>.png`
   真实像素统计（复用 honest_delivery.nonblank_metrics 权威实现）。
   口径由 eval-config `renderFidelity.g12` 指定，缺省跟随 normalization.cropTo：
   - `subject-crop`（cropTo=subject-bbox，当前默认）：与 comparability_gate 同一判据——
     std/色数在**各端自身主体框**上算（eval_lib.crop_stats / is_crop_blank /
     effective_min_colors），双端非空白 ∧ std ≥ minStd ∧ 色数 ≥ 随面积缩放的阈值。
     隔离小部件不再因留白稀释被误判「未正确渲染」；报告 A.1 的「双端正确 render」与
     「可比对」因此是同一口径的两个读数。若 receipts/comparability-gate.json 在场，回执
     gateCrossCheck 记录两者是否一致（不一致列出差异 fixture，不静默）。
   - `full-frame`（cropTo=none，既有口径）：双端 nonBlank（maxStd>12 ∨ distinctColors≥300）
     ∧ 双端 distinctColors≥3000。
   --check 复核既有回执时：配置未显式给 g12 且回执无 g12Rule 字段 → 按既有整图口径复算
   （与旧回执逐位对齐）；回执声明了口径则口径与集合都须一致。

2. **G13 interactionValidationSamples**（合格交互样本）：
   `#after` fixture；双端四图（`ends/interaction/<fid>/{source,target}-{before,after}_{a,b}.png`
   ×8）+ 双树（`ends/{source,target}/<fid>.dom.json` 与 `<fid>#after.dom.json` ×4）
   + 双端事件回执（`source.log` 与 `target.log` 均含 EVAL_INTERACTION）
   + FIXTURE_BOUND（`target.log`，回放侧绑定回执）齐备，
   **∧ 源端交互可观测变化**（interaction-effect-v1：Δpixel/ΔDOM/Δdata 任一非平凡，
   按当前截图、树及阈值复核交互清单行的 `interactionEffect`，缺时内联复算
   并披露；双端 Δ 处置矩阵出 EFFECT_PARITY / MISSING_INTERACTION_EFFECT /
   EXTRA_INTERACTION_EFFECT / INVALID_NO_OBSERVABLE_CHANGE，纯埋点交互声明
   tracking-only + 事件回执佐证豁免）。--check 复核无 effect 块的既有回执时回退旧口径
   （结构齐备即合格）保持逐位对齐。

3. **contractInteraction**（事件通道）：
   `eventTriggered` = `ends/interaction/` 全目录 `EVAL_INTERACTION` 出现次数；
   `producedMp4` = 0（只截图口径，无录屏时如实为 0）。

用法：
  python3 render_fidelity.py --config <eval-config.json>                 # 写 receipts/render-fidelity.json
  python3 render_fidelity.py --config <...> --out <path.json>            # 指定输出
  python3 render_fidelity.py --config <...> --check                      # 与既有回执比对（数值+集合），不一致退出码 2

缺文件按「不齐备」处理并留分母，不编造、不以部分文件冒充齐备。
"""
import argparse
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from honest_delivery import nonblank_metrics  # noqa: E402  非空白判据权威实现
import eval_lib as EL  # noqa: E402  主体裁剪 / 面积缩放阈值


def _load(path, default=None):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {} if default is None else default


def _log_has(path, marker):
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            return marker in f.read()
    except Exception:
        return False


def _old_rule_nonblank(m):
    """既有 G12 nonBlank 判据：maxStd>12 ∨ distinctColors≥300（与回执同款）。"""
    return (m.get('maxStd') or 0) > 12 or (m.get('distinctColors') or 0) >= 300


def g12_rule(cfg, existing=None):
    """从配置和已有回执读取渲染判定规则。"""
    want = str((cfg.get('renderFidelity') or {}).get('g12') or '')
    if want:
        return want
    declared = None
    if existing is not None:
        declared = existing.get('g12Rule') or (existing.get('dualEndCorrectRender') or {}).get('g12Rule')
        if not declared:
            return 'full-frame'
    return 'subject-crop' if EL.crop_cfg(cfg)['cropTo'] != 'none' else 'full-frame'


def _end_subject_ok(png, own_box, unit, cfg, min_colors, min_std, band=None):
    """单端「主体有效」：与 comparability_gate 逐端判据同一实现（主体框内 std/色数 + 面积缩放阈值）。
    无主体框（空白/缺树）时回退整图统计——回退时按 band（双端共同内容带）先剔除状态栏。
    返回 (ok, 原因)。"""
    if own_box:
        cs = EL.crop_stats(png, own_box)
        from PIL import Image
        with Image.open(png) as im:
            ratio = round((own_box['w'] * own_box['h']) / float(im.size[0] * im.size[1]), 5)
        nonblank = not EL.is_crop_blank(cs, cfg)
        std, colors = cs['std'], cs['colors']
        eff = EL.effective_min_colors(cfg, unit, {'box': own_box, 'areaRatio': ratio}, min_colors)
    else:
        m = nonblank_metrics(png, band=band)
        nonblank = bool(m.get('nonBlank'))
        std, colors = m.get('maxStd'), m.get('distinctColors')
        eff = float(min_colors)
    if not nonblank:
        return False, 'BLANK'
    if std is not None and std < min_std:
        return False, 'LOW_STD'
    if colors is not None and colors < eff:
        return False, 'LOW_INFO'
    return True, None


def compute(cfg_path, existing=None):
    cfg = _load(cfg_path)
    run = cfg.get('run') or {}
    out_root = str(run.get('outputRoot') or '')
    art = os.path.dirname(out_root) if out_root else ''
    ms_dir = str((cfg.get('dataContract') or {}).get('mockSet') or '')
    mock = _load(os.path.join(ms_dir, 'manifest.json'))
    ends = (cfg.get('liveCapture') or {}).get('endsDir') or out_root or os.path.join(art, 'ends')

    # ---- G12：双端均正确 render（非页面 fixture）----
    fixtures = [f for f in (mock.get('fixtures') or [])
                if isinstance(f, dict) and f.get('id') and f.get('unit') != 'page']
    correct, rejected = [], {}
    rule = g12_rule(cfg, existing)
    g12_crop = rule == 'subject-crop'
    gate_cfg = cfg.get('comparabilityGate') or {}
    min_colors = int(gate_cfg.get('minColors', 3000))
    min_std = float(gate_cfg.get('minStd', 8))
    need_stable = bool(gate_cfg.get('requireStableRender', True))
    # [content-gate v2] 与 comparability_gate 同口径：low-content 超时在就绪证据链
    # （ready∧绑定∧非空白）在位时视为已稳定（gateCrossCheck 一致性）。
    content_gate_v2 = ((cfg.get('liveCapture') or {}).get('contentGatePolicy') or 'evidence-chain-v2') \
        != 'legacy-dark-row'
    man_rows = {}
    for e in ('source', 'target'):
        mp = os.path.join(ends, e, 'capture-manifest.json')
        man_rows[e] = {r.get('fixtureId'): r for r in (_load(mp, {}) or {}).get('rows', [])}

    def _stable_ok(fid):
        # 稳定干净渲染回执（与 comparability_gate 同口径）：manifest 记录 stable 时以其为准，
        # stable=False=宿主闪屏/空白/过渡帧，非组件独立渲染，不得计入「正确 render」。
        # [content-gate v2 同口径] 就绪证据链（ready∧绑定）覆盖「画面已静止」的超时：
        # low-content∧非空白（深色行假阳性）、空白族（duplicate-frame/subject-blank/
        # blank-or-tiny ∧ 非空白=False，空态语义另行判定）、非空白 duplicate-frame
        # （真实渲染的数据巧合，披露重复组）。splash-like / still-changing / ready-missing
        # 与证据链缺失保持不稳定。
        if not need_stable:
            return True, []
        bad = []
        for e in ('source', 'target'):
            row = man_rows[e].get(fid) or {}
            if 'stable' in row and row.get('stable') is not True:
                code = row.get('unstableReason')
                chain = row.get('ready') is True and row.get('fixtureBound') is True
                recovered = False
                if content_gate_v2 and chain:
                    if code == 'low-content' and row.get('nonBlank') is True:
                        recovered = True
                    elif code in ('duplicate-frame', 'subject-blank', 'blank-or-tiny'):
                        recovered = True      # 空白族由空态语义判定；非空白为数据巧合（披露）
                if not recovered:
                    bad.append(e)
        return (not bad), bad

    for f in fixtures:
        fid = f['id']
        pa, pb = os.path.join(ends, 'source', fid + '.png'), os.path.join(ends, 'target', fid + '.png')
        if g12_crop:
            crop = EL.subject_crop_box(cfg, fid, {'source': os.path.join(ends, 'source'),
                                                  'target': os.path.join(ends, 'target')})
            unit = EL.unit_of(None, None, cfg) if not f.get('unit') else f['unit']
            oka, ra = _end_subject_ok(pa, (crop.get('ends') or {}).get('source', {}).get('box'), unit, cfg,
                                      min_colors, min_std,
                                      band=crop.get('contentBand'))
            okb, rb = _end_subject_ok(pb, (crop.get('ends') or {}).get('target', {}).get('box'), unit, cfg,
                                      min_colors, min_std, band=crop.get('contentBand'))
            ok = oka and okb
            if not ok:
                rejected[fid] = {e: r for e, r in (('source', ra), ('target', rb)) if r}
        else:
            _cb = EL.pair_content_band(pa, pb)   # 先以双端同一区间剔除状态栏，再做整图判定
            sa, sb = nonblank_metrics(pa, band=_cb), nonblank_metrics(pb, band=_cb)
            ok = (_old_rule_nonblank(sa) and _old_rule_nonblank(sb)
                  and (sa.get('distinctColors') or 0) >= 3000
                  and (sb.get('distinctColors') or 0) >= 3000)
            if not ok:
                rejected[fid] = 'full-frame-rule'
        if ok:
            sok, sbad = _stable_ok(fid)
            if not sok:
                ok = False
                rejected[fid] = {e: 'unstable-render（宿主闪屏/空白/过渡帧，非组件独立渲染）' for e in sbad}
        if ok:
            correct.append(fid)

    # 与可计分门禁回执对账（同一口径应得到同一集合；门禁另有绑定/尺寸/动画等原因，差异逐条列出）
    xcheck = {'receipt': None}
    gate_path = os.path.join(art, 'receipts', 'comparability-gate.json')
    grows = (_load(gate_path) or {}).get('rows') or []
    import page_evidence
    page_evidence.verify_inputs(cfg, {r.get('state'): r for r in grows},
                                {e: os.path.join(out_root, e) for e in ('source', 'target')})
    if g12_crop and os.path.exists(gate_path):
        # 门禁的「渲染判据」= 无 BLANK / LOW_INFO 原因（绑定/尺寸/动画等与渲染无关的 N/A 不计入）
        g_ok = {r.get('state') for r in grows if r.get('kind', 'static') == 'static'
                and not {x.get('code') for x in (r.get('reasons') or [])} & {'SOURCE_BLANK', 'TARGET_BLANK',
                                                                            'SOURCE_LOW_INFO', 'TARGET_LOW_INFO',
                                                                            'SOURCE_UNSTABLE', 'TARGET_UNSTABLE'}}
        fids = {f['id'] for f in fixtures}
        xcheck = {'receipt': os.path.relpath(gate_path, art),
                  'gateRenderOk': len(g_ok & fids),
                  'differ': {'gateOnly': sorted((g_ok & fids) - set(correct)),
                             'g12Only': sorted(set(correct) - g_ok)}}
        xcheck['consistent'] = not xcheck['differ']['gateOnly'] and not xcheck['differ']['g12Only']

    # ---- G13：合格交互样本（结构齐备 ∧ 源端可观测变化 / tracking-only 豁免）----
    # [interaction-effect-v1] 交互有效性判据：交互前后必须有可观测变化（Δpixel / ΔDOM / Δdata
    # 任一非平凡，eval_lib.interaction_effect 三通道），否则样本无效（「点了但什么都没发生」
    # = 空确认，不得冒充交互验证）。处置矩阵（源端Δ × 目标端Δ）：
    #   (有, 有) → EFFECT_PARITY（走 eventUi 对比）  (有, 无) → MISSING_INTERACTION_EFFECT（行为缺失）
    #   (无, 有) → EXTRA_INTERACTION_EFFECT（目标多做/意外变化）  (无, 无) → 无效样本留分母：
    #     根因四分类（纯埋点未声明 / mock 不触发变化 / 点击无处理区域 / 上下文错位转页面级重测）
    # 纯埋点/纯数据交互可声明 tracking-only 豁免（mock-set 夹具文档 interactionEffect 字段或
    # renderFidelity.g13.trackingOnly 配置；声明须有双端事件回执佐证，无佐证拒绝并留痕——
    # 与兜底特赦同款「空白不等于兜底」纪律）。
    # --check 兼容既有回执：既有回执无 effect 块 = 旧口径（结构齐备即合格）→ 复算时不加
    # 变化要求（与旧回执逐位对齐）；新回执带 effect 块则按本口径。
    afters = [a.get('id') for a in (mock.get('after') or [])
              if isinstance(a, dict) and a.get('id')]
    # 而 mock-set/after/*.json 实际在位。兜底：从 after 目录扫描派生 id 列表（fixtures_sync 同款
    # 规范路径，非猜测），receipt 记 afterSource 并响亮告警——不静默、不冒充 manifest 契约完整。
    after_scan_note = None
    if not afters:
        _after_dir = os.path.join(ms_dir, 'after')
        if os.path.isdir(_after_dir):
            _scan = sorted(f[:-5] for f in os.listdir(_after_dir) if f.endswith('.json'))
            if _scan:
                afters = _scan
                after_scan_note = ('manifest.after 缺失，已从 mock-set/after/ 目录扫描派生 %d 个 '
                                   'after id（规范路径兜底）；manifest 应声明 after 列表（契约见 '
                                   'build_report_ui/render_fidelity self-test 形态）' % len(_scan))
                print('[render-fidelity][WARN] %s' % after_scan_note, file=sys.stderr)
    effect_required = existing is None or 'effect' in (existing.get('interactionValidationSamples') or {})
    inter_rows = {}
    for e in ('source', 'target'):
        manifest = _load(os.path.join(ends, 'interaction', 'capture-manifest-%s.json' % e), {}) or {}
        inter_rows[e] = {}
        # A per-capture runId may differ for legitimate partial recaptures. The enclosing
        # evaluation run and endpoint are authoritative when declared.
        run_id = run.get('id')
        if manifest.get('end', e) != e or manifest.get('run', run_id) != run_id:
            continue
        for row in manifest.get('rows', []):
            key = row.get('fixtureId')
            if key in inter_rows[e] or row.get('end', e) != e:
                inter_rows[e][key] = None
            else:
                inter_rows[e][key] = row
    cfg_track = [str(x) for x in
                 (((cfg.get('renderFidelity') or {}).get('g13') or {}).get('trackingOnly') or [])]
    # [interaction-behavior-taxonomy-v1] 声明式无变化豁免伞口径：tracking-only 及预期无变化行为类
    # （idempotent-refresh/feedback-only/consumed-noop/round-trip）均须双端事件回执佐证。
    DECLARED_NO_CHANGE = {'tracking-only', 'idempotent-refresh', 'feedback-only',
                          'consumed-noop', 'round-trip'}
    declared_track, rejected_track = {}, []
    for fid in afters:
        fx = _load(os.path.join(ms_dir, 'fixtures', fid + '.json'))
        src, cls = None, None
        fx_ie = str((fx or {}).get('interactionEffect') or '').lower()
        if fx_ie in DECLARED_NO_CHANGE:
            src, cls = 'fixture-doc(interactionEffect=%s)' % fx_ie, fx_ie
        elif fid in cfg_track:
            src, cls = 'config-renderFidelity.g13.trackingOnly', 'tracking-only'
        if src:
            declared_track[fid] = {'src': src, 'class': cls}
    qualified, effect, effect_counts = [], {}, {}
    for fid in afters:
        d = os.path.join(ends, 'interaction', fid)
        four = all(os.path.exists(os.path.join(d, f'{e}-{p}_{v}.png'))
                   for e in ('source', 'target')
                   for p in ('before', 'after') for v in ('a', 'b'))
        trees = all(os.path.exists(os.path.join(ends, e, fid + s + '.dom.json'))
                    for e in ('source', 'target') for s in ('', '#after'))
        evt = all(_log_has(os.path.join(d, e + '.log'), 'EVAL_INTERACTION')
                  for e in ('source', 'target'))
        bound = _log_has(os.path.join(d, 'target.log'), 'FIXTURE_BOUND')
        sok, _sbad = _stable_ok(fid)
        structural = four and trees and evt and bound and sok
        eff, src_ch, tgt_ch = {}, None, None
        if effect_required:
            for e in ('source', 'target'):
                receipt = inter_rows[e].get(fid) or {}
                cached = receipt.get('interactionEffect')
                data = EL.interaction_receipt_data(receipt)
                # A capture can precede noise calibration. Re-evaluate the actual artifacts.
                ie = EL.interaction_effect(
                    os.path.join(ends, e, fid + '.png'), os.path.join(ends, e, fid + '#after.png'),
                    os.path.join(ends, e, fid + '.dom.json'),
                    os.path.join(ends, e, fid + '#after.dom.json'), data, cfg)
                if cached is None:
                    ie['basis'] = (ie.get('basis') or 'fixed-threshold') + '+inline-recompute'
                eff[e] = ie
            src_ch, tgt_ch = eff['source'].get('changed'), eff['target'].get('changed')
        tracking_ok = fid in declared_track and evt
        if fid in declared_track and not evt:
            rejected_track.append({'id': fid, 'reason': 'NO_EVENT_RECEIPT（声明 tracking-only 须有双端事件回执佐证）'})
        if not structural:
            verdict, reasons = 'INCOMPLETE_EVIDENCE', ['四图/双树/事件回执/绑定/稳定 不齐备']
        elif not effect_required:
            verdict, reasons = 'EFFECT_NOT_EVALUATED', ['既有回执旧口径（无 effect 块）：结构齐备即合格']
        elif src_ch and tgt_ch:
            verdict, reasons = 'EFFECT_PARITY', []
        elif src_ch and not tgt_ch:
            verdict, reasons = 'MISSING_INTERACTION_EFFECT', ['源端交互后有可观测变化、目标端无 → 行为缺失（迁移缺陷，非 N/A）']
        elif (not src_ch) and tgt_ch:
            verdict, reasons = 'EXTRA_INTERACTION_EFFECT', ['目标端交互后出现源端没有的变化 → 多余/意外行为，差异披露']
        elif tracking_ok:
            _dc = declared_track[fid]['class']
            verdict, reasons = 'TRACKING_ONLY', [
                '声明式无变化交互（behaviorClass=%s，已声明 + 事件回执佐证）：验证触发/参数链路，不计 UI 变化分' % _dc]
        else:
            verdict, reasons = 'INVALID_NO_OBSERVABLE_CHANGE', [
                '双端交互前后均无可观测变化 → 无效样本留分母；根因分类：纯埋点未声明（补 tracking-only 声明）'
                '/mock 数据不触发变化（换数据重采）/点击无处理区域（换交互目标）/上下文错位（转页面级重测）']
        effect[fid] = {'verdict': verdict, 'reasons': reasons,
                       **({'source': eff['source'], 'target': eff['target']} if eff else {}),
                       **({'trackingOnly': declared_track[fid]['src'],
                           'declaredClass': declared_track[fid]['class']} if tracking_ok else {})}
        effect_counts[verdict] = effect_counts.get(verdict, 0) + 1
        if structural and (not effect_required or src_ch or tracking_ok):
            qualified.append(fid)

    # ---- 事件通道：EVAL_INTERACTION 计数 + 交互录屏产物计数 ----
    triggered = 0
    inter_dir = os.path.join(ends, 'interaction')
    produced_mp4 = 0
    for root, _, files in os.walk(inter_dir):
        for fn in files:
            fp = os.path.join(root, fn)
            if fn.endswith('.mp4'):
                try:
                    if os.path.getsize(fp) > 2048:
                        produced_mp4 += 1
                except OSError:
                    pass
                continue
            try:
                with open(fp, encoding='utf-8', errors='replace') as f:
                    triggered += f.read().count('EVAL_INTERACTION')
            except Exception:
                pass

    return {
        'run': str(run.get('id') or 'eval'),
        'generatedAt': datetime.datetime.now().strftime('%Y-%m-%dT%H:%M:%S'),
        'pageDiagnostics': page_evidence.diagnostics(grows),
        'dualEndCorrectRender': {
            'count': len(correct),
            'total': len(fixtures),
            'rule': ('双端各自主体框内非空白 ∧ std>=%s ∧ colors>=max(150, %s·面积比^0.5)×单元系数'
                     ' ∧ 双端稳定干净渲染回执（stable=True，排除宿主闪屏/空白/过渡帧）'
                     '（与 comparability_gate 逐端判据同一实现；主体空白/缺树回退整图统计）'
                     % (min_std, min_colors) if g12_crop else
                     '双端 nonBlank（std>12 或 去重色数>=300）∧ 双端 colors>=3000 ∧ 双端 stable=True'),
            'g12Rule': 'subject-crop' if g12_crop else 'full-frame',
            'correctFixtures': correct,
            'rejected': rejected,
            **({'gateCrossCheck': xcheck} if g12_crop else {}),
        },
        'interactionValidationSamples': {
            'count': len(qualified),
            'total': len(afters),
            **({'afterSource': after_scan_note} if after_scan_note else {}),
            'rule': ('双端四图 + 双端树（before+after）+ 双端事件回执 + 双端 FIXTURE_BOUND 齐备'
                     ' ∧ 基态双端稳定干净渲染（stable=True，排除宿主闪屏/过渡帧上的无效交互）'
                     ' ∧ **源端交互可观测变化**（interaction-effect-v1：Δpixel/ΔDOM/Δdata 任一'
                     ' 非平凡，阈值口径随行披露；纯埋点/纯数据交互须声明 tracking-only 且有'
                     ' 双端事件回执佐证才豁免——无变化的空确认不构成交互验证）'
                     '（G13：状态变化类 pull-down-refresh before↔after 换数据）'),
            'qualifiedFixtures': qualified,
            'effect': effect,
            'effectCounts': effect_counts,
            'effectBasis': ('interaction-effect-v1（源端Δ×目标端Δ 处置矩阵：EFFECT_PARITY / '
                            'MISSING_INTERACTION_EFFECT / EXTRA_INTERACTION_EFFECT / TRACKING_ONLY / '
                            'INVALID_NO_OBSERVABLE_CHANGE 留分母根因四分类）'),
            **({'rejectedTrackingOnly': rejected_track} if rejected_track else {}),
        },
        'contractInteraction': {
            'eventTriggered': triggered,
            'producedMp4': produced_mp4,
            'note': ('事件通道 = EVAL_INTERACTION（pull-down-refresh / tap 回执）；'
                     'producedMp4 = ends/interaction 下 >2KB 的交互录屏数（interaction.record 开启时>0，'
                     '未开启如实为 0）'),
        },
    }, art


def check(doc, existing):
    """与既有回执比对：数值与集合一致 → True（既有回执无 effect 块时按旧口径复算后再比对）。"""
    if not existing:
        return False
    g12, g13 = doc['dualEndCorrectRender'], doc['interactionValidationSamples']
    e12, e13 = existing.get('dualEndCorrectRender') or {}, existing.get('interactionValidationSamples') or {}
    ci, eci = doc['contractInteraction'], existing.get('contractInteraction') or {}
    return (g12.get('count') == e12.get('count') and g12.get('total') == e12.get('total')
            and g12.get('g12Rule') == (e12.get('g12Rule') or 'full-frame')   # 既有回执无 g12Rule = 整图
            and set(g12.get('correctFixtures') or []) == set(e12.get('correctFixtures') or [])
            and g13.get('count') == e13.get('count') and g13.get('total') == e13.get('total')
            and set(g13.get('qualifiedFixtures') or []) == set(e13.get('qualifiedFixtures') or [])
            and ('effect' not in e13 or g13.get('effect') == e13['effect'])
            and ci.get('eventTriggered') == eci.get('eventTriggered'))


# ---------------- self-test（合成轮：无设备） ----------------
def _selftest():
    """合成证据全链路自测：G12 结构齐备 / G13 交互有效性五态（EFFECT_PARITY /
    MISSING / EXTRA / TRACKING_ONLY / INVALID）+ 声明拒绝 + 内联复算 + 旧口径回退。"""
    import tempfile, shutil
    from PIL import Image
    import numpy as np
    tmp = tempfile.mkdtemp(prefix='render-fidelity-st-')
    art = os.path.join(tmp, 'round')
    try:
        ends = os.path.join(art, 'ends')
        ms = os.path.join(art, 'mock-set')
        for d in ('source', 'target', 'metrics', 'interaction',
                  os.path.join('mock-set', 'fixtures')):
            os.makedirs(os.path.join(ends, d) if not d.startswith('mock') else os.path.join(art, d),
                        exist_ok=True)
        # 三个 after fixture：ok=双端有变化 / miss=仅源端变化 / invalid=双端无变化（未声明）
        after_ids = ['fx-ok', 'fx-miss', 'fx-invalid', 'fx-track', 'fx-idem']
        man = {'fixtures': [{'id': f, 'unit': 'card', 'kind': 'card'} for f in after_ids],
               'after': [{'id': f, 'afterInputSha256': 'a' * 64} for f in after_ids]}
        json.dump(man, open(os.path.join(ms, 'manifest.json'), 'w'))
        # fx-track：夹具文档声明 tracking-only
        json.dump({'id': 'fx-track', 'interactionEffect': 'tracking-only'},
                  open(os.path.join(ms, 'fixtures', 'fx-track.json'), 'w'))
        # fx-idem：声明 idempotent-refresh（幂等刷新，预期 no-change，须事件回执佐证）
        json.dump({'id': 'fx-idem', 'interactionEffect': 'idempotent-refresh'},
                  open(os.path.join(ms, 'fixtures', 'fx-idem.json'), 'w'))

        def _png(path, seed, size=(160, 320)):
            rng = np.random.default_rng(seed)
            Image.fromarray(rng.integers(0, 255, (size[1], size[0], 3), dtype='uint8')).save(path)

        def _dom(path, n):
            json.dump({'nodes': [{'i': i, 'type': 'text'} for i in range(n)]},
                      open(path, 'w'))

        inter_rows = {'source': [], 'target': []}
        # Δdata 通道按 fixture×端 构造：fx-ok 双端有新身份；fx-miss 仅源端；
        # fx-invalid / fx-track 双端无（纯客户端交互，无数据身份变化）
        data_ch = {('fx-ok', 'source'): True, ('fx-ok', 'target'): True,
                   ('fx-miss', 'source'): True, ('fx-miss', 'target'): False,
                   ('fx-invalid', 'source'): False, ('fx-invalid', 'target'): False,
                   ('fx-track', 'source'): False, ('fx-track', 'target'): False,
                   ('fx-idem', 'source'): False, ('fx-idem', 'target'): False}
        for fid in after_ids:
            d = os.path.join(ends, 'interaction', fid)
            os.makedirs(d, exist_ok=True)
            for e in ('source', 'target'):
                base = os.path.join(ends, e)
                src_same = (fid in ('fx-invalid', 'fx-track', 'fx-idem')) or (e == 'target' and fid == 'fx-miss')
                _png(os.path.join(base, fid + '.png'), 1)
                _png(os.path.join(base, fid + '#after.png'), 1 if src_same else 2)  # 同图=无变化
                for p in ('before', 'after'):
                    for v in ('a', 'b'):
                        _png(os.path.join(d, f'{e}-{p}_{v}.png'), 1 if p == 'before' else 2)
                _dom(os.path.join(base, fid + '.dom.json'), 10)
                _dom(os.path.join(base, fid + '#after.dom.json'), 10 if src_same else 12)
                log = 'EVAL_INTERACTION eventTriggered inputSha256:%s' % ('b' * 64)
                open(os.path.join(d, e + '.log'), 'w').write(
                    log + ('\nFIXTURE_BOUND' if e == 'target' else ''))
                _dc = data_ch.get((fid, e))
                inter_rows[e].append({'fixtureId': fid, 'interactionEffect': EL.interaction_effect(
                    os.path.join(base, fid + '.png'), os.path.join(base, fid + '#after.png'),
                    os.path.join(base, fid + '.dom.json'), os.path.join(base, fid + '#after.dom.json'),
                    _dc if _dc is not None else
                    EL.interaction_effect_data_changed(['b' * 64], ['b' * 64, 'c' * 64] if _dc else ['b' * 64]))})
            # 静态 capture-manifest（stable=True，供 G12/G13 稳定回执）
            for e in ('source', 'target'):
                mp = os.path.join(ends, e, 'capture-manifest.json')
                doc0 = json.load(open(mp)) if os.path.exists(mp) else {'rows': []}
                doc0['rows'].append({'fixtureId': fid, 'stable': True, 'nonBlank': True,
                                     'fixtureBound': True})
                json.dump(doc0, open(mp, 'w'))
        for e in ('source', 'target'):
            json.dump({'rows': inter_rows[e]},
                      open(os.path.join(ends, 'interaction', 'capture-manifest-%s.json' % e), 'w'))
        cfg = {'run': {'id': 'st', 'outputRoot': ends},
               'dataContract': {'mockSet': ms}}
        cp = os.path.join(art, 'eval-config.json')
        json.dump(cfg, open(cp, 'w'))
        doc, _art = compute(cp)
        g13 = doc['interactionValidationSamples']
        eff = g13['effect']
        # 断言：fx-ok=EFFECT_PARITY；fx-miss=MISSING_INTERACTION_EFFECT（源端交互真实生效、
        # 暴露目标行为缺失——样本仍计合格，缺陷经 verdict/effectCounts 单独披露）；
        # fx-invalid=INVALID 双端无变化且未声明 → 不合格留分母；fx-track=TRACKING_ONLY 合格
        assert eff['fx-ok']['verdict'] == 'EFFECT_PARITY', eff['fx-ok']
        assert eff['fx-miss']['verdict'] == 'MISSING_INTERACTION_EFFECT', eff['fx-miss']
        assert eff['fx-invalid']['verdict'] == 'INVALID_NO_OBSERVABLE_CHANGE', eff['fx-invalid']
        assert eff['fx-track']['verdict'] == 'TRACKING_ONLY', eff['fx-track']
        assert eff['fx-idem']['verdict'] == 'TRACKING_ONLY', eff['fx-idem']
        assert eff['fx-idem'].get('declaredClass') == 'idempotent-refresh', eff['fx-idem']
        assert set(g13['qualifiedFixtures']) == {'fx-ok', 'fx-miss', 'fx-track', 'fx-idem'}, g13['qualifiedFixtures']
        assert g13['count'] == 4 and g13['total'] == 5, (g13['count'], g13['total'])
        assert g13['effectCounts'] == {'EFFECT_PARITY': 1, 'MISSING_INTERACTION_EFFECT': 1,
                                       'INVALID_NO_OBSERVABLE_CHANGE': 1, 'TRACKING_ONLY': 2}, \
            g13['effectCounts']
        assert eff['fx-ok']['source']['changed'] is True and 'pixel' in eff['fx-ok']['source']['channels']
        assert eff['fx-invalid']['source']['changed'] is False
        # producedMp4：无 mp4 → 0（如实）
        assert doc['contractInteraction']['producedMp4'] == 0
        # 声明拒绝：fx-track 声明在但事件回执被撤 → 豁免拒绝留痕（结构随之不齐备 →
        # INCOMPLETE_EVIDENCE，不再按 tracking-only 计合格）
        for e in ('source', 'target'):
            open(os.path.join(ends, 'interaction', 'fx-track', e + '.log'), 'w').write('nothing')
        doc2, _ = compute(cp)
        assert doc2['interactionValidationSamples']['effect']['fx-track']['verdict'] \
            == 'INCOMPLETE_EVIDENCE'
        assert doc2['interactionValidationSamples']['rejectedTrackingOnly'][0]['id'] == 'fx-track'
        assert 'fx-track' not in doc2['interactionValidationSamples']['qualifiedFixtures']
        # 内联复算路径：删交互清单 → effect 由 ends pngs/dom 复算（basis 带 inline-recompute）
        for e in ('source', 'target'):
            os.remove(os.path.join(ends, 'interaction', 'capture-manifest-%s.json' % e))
        open(os.path.join(ends, 'interaction', 'fx-track', 'source.log'), 'w').write(
            'EVAL_INTERACTION')
        open(os.path.join(ends, 'interaction', 'fx-track', 'target.log'), 'w').write(
            'EVAL_INTERACTION\nFIXTURE_BOUND')
        doc3, _ = compute(cp)
        eff3 = doc3['interactionValidationSamples']['effect']
        assert eff3['fx-ok']['source'].get('basis', '').endswith('inline-recompute'), eff3['fx-ok']['source']
        assert eff3['fx-ok']['verdict'] == 'EFFECT_PARITY'
        assert eff3['fx-track']['verdict'] == 'TRACKING_ONLY'
        # 旧口径回退（--check 既有回执无 effect 块）：结构齐备即合格，与旧回执对齐
        # 旧口径回执（--check 兼容）：无 effect 块，合格集 = 结构齐备全集（旧规则产物）
        legacy = json.loads(json.dumps(doc3))
        g13l = legacy['interactionValidationSamples']
        g13l.pop('effect')
        g13l.pop('effectCounts')
        g13l['qualifiedFixtures'] = ['fx-ok', 'fx-miss', 'fx-invalid', 'fx-track', 'fx-idem']
        g13l['count'] = 5
        os.makedirs(os.path.join(art, 'receipts'), exist_ok=True)
        json.dump(legacy, open(os.path.join(art, 'receipts', 'render-fidelity.json'), 'w'))
        doc4, _ = compute(cp, existing=legacy)
        g134 = doc4['interactionValidationSamples']
        assert g134['effect']['fx-ok']['verdict'] == 'EFFECT_NOT_EVALUATED', g134['effect']['fx-ok']
        assert set(g134['qualifiedFixtures']) == {'fx-ok', 'fx-miss', 'fx-invalid', 'fx-track', 'fx-idem'}
        assert check(doc4, legacy) is True
        # 噪声底建议值生效（mae 建议大于固定阈值 → 采其值并披露 basis）
        json.dump({'calibrated': True, 'suggestedThresholds': {'mae': 999.0}},
                  open(os.path.join(ends, 'metrics', 'noise-floor.json'), 'w'))
        ie = EL.interaction_effect(os.path.join(ends, 'source', 'fx-ok.png'),
                                   os.path.join(ends, 'source', 'fx-ok#after.png'),
                                   noise_floor={'suggestedThresholds': {'mae': 999.0}})
        assert ie['pixel']['maeMin'] == 999.0 and ie['basis'].startswith('noise-floor'), ie
        print('SELF-TEST PASS（G12/G13 交互有效性五态 + 声明拒绝 + 内联复算 + 旧口径回退 + 噪声底阈值）')
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description='渲染保真回执（G12/G13/事件通道）机械化生产者')
    ap.add_argument('--config')
    ap.add_argument('--out', default=None, help='默认 <art>/receipts/render-fidelity.json')
    ap.add_argument('--check', action='store_true',
                    help='不写文件，与既有回执比对（数值+集合），不一致退出码 2')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()

    if args.self_test:
        return _selftest()
    if not args.config:
        ap.error('--config 必填（或使用 --self-test）')

    out_default = os.path.join(os.path.dirname(str((_load(args.config).get('run') or {}).get('outputRoot') or '')),
                               'receipts', 'render-fidelity.json')
    existing = _load(args.out or out_default) if args.check else None
    doc, art = compute(args.config, existing)
    out = args.out or os.path.join(art, 'receipts', 'render-fidelity.json')

    if args.check:
        ok = check(doc, existing)
        g12, g13, ci = doc['dualEndCorrectRender'], doc['interactionValidationSamples'], doc['contractInteraction']
        print(f"G12 {g12['count']}/{g12['total']} · G13 {g13['count']}/{g13['total']} · "
              f"eventTriggered {ci['eventTriggered']} · 与既有回执比对: {'PASS' if ok else 'FAIL'}")
        return 0 if ok else 2

    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, 'w', encoding='utf-8') as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    print(json.dumps({'out': out, 'g12': f"{doc['dualEndCorrectRender']['count']}/{doc['dualEndCorrectRender']['total']}",
                      'g13': f"{doc['interactionValidationSamples']['count']}/{doc['interactionValidationSamples']['total']}",
                      'eventTriggered': doc['contractInteraction']['eventTriggered']},
                     ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
