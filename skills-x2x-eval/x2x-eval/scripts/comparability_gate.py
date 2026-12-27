#!/usr/bin/env python3
"""x2x-eval · 可计分性门禁（comparability gate）。

回答一个问题：**这一对双端截图能不能被当作「迁移差异」的评分证据？**

不能的情形（一律 N/A，留分母，不进均值）：
  · 任一端截图缺失 / 不可读；
  · 任一端空白（非空白判据不成立）；
  · 默认双端色数不足。pageChecks 指定的页面改用双端可见结构与文字核验；
  · 任一端缺运行时绑定回执（FIXTURE_BOUND / 消费回执）；
  · 双端截图尺寸不一致；
  · 任一端未获稳定干净渲染（requireStableRender：manifest stable=False，wait_stable 超时，
    画面为宿主启动闪屏/空白/闪屏滑出过渡帧——非空白判据会放过闪屏，须以采集稳定回执拦截）；
  · after 态的数据身份对账不一致（afterInputSha256 != 期望值）；
  · 动画未同步（ANIMATION_UNSYNCED：轮播/自动播放单元两端停在不同帧，像素差异不是迁移差异）；
  · 任一端被外来窗口覆盖（*_FOREIGN_WINDOW：布局树只有系统 UI / 桌面 / 其他应用节点、没有被测
    应用节点——正向证据；空白页面不触发。声明 foreignWindowPolicy.appPackages 启用）。

主体裁剪与阈值（A1/A2，normalization.cropTo=subject-bbox 默认）：
  std / 色数在「各端自身主体框」上计算（主体框 = 内容带内与背景色不同像素的外接矩形）；色数阈值按裁剪面积缩放
  （minColors · areaRatio^colorsExp，下限 colorsFloor）再乘单元类型系数（component 0.6 /
  floor 0.8 / card·page 1.0）。逐状态裁剪框与生效阈值写入行（row.crop / row.thresholds）。
  cropTo=none 恢复整图旧口径。

判据只描述「可比较」，不描述「像不像」。COMPARABLE 不证明 UI 已还原；
N/A 也不是 0 分，必须保留在分母并逐条给出人读原因。

配置（eval-config.json）：
{
  "comparabilityGate": {
    "enabled": true,
    "minColors": 3000,
    "minStd": 8,
    "requireFixtureBound": true,
    "requireSizeEqual": true,
    "requireAfterIdentity": true,
    "roots": {"source": "ends/source", "target": "ends/target"},
    "states": [
      {"state": "card-x-default", "fixtureId": "card-x", "kind": "static"},
      {"state": "card-x-default#after", "fixtureId": "card-x", "kind": "after",
       "evidence": {"source": {"fixtureBound": true, "afterInputSha256": "<sha>"},
                    "target": {"fixtureBound": true, "afterInputSha256": "<sha>"}},
       "expectedAfterSha256": "<sha>"}
    ]
  }
}

未显式给 states 时，可给 captureManifests 自动派生 static 态：
  "captureManifests": {"source": "ends/source/capture-manifest.json",
                       "target": "ends/target/capture-manifest.json"}
（manifest 只提供 fixtureBound / 尺寸等旁证；像素统计始终由本脚本重算，不信任声明值）

并且自动派生 `#after` 交互态（deriveAfter 默认 true，不再需要每轮手写 states）：
  "interactionManifests": {"source": "ends/interaction/capture-manifest-source.json",
                           "target": "ends/interaction/capture-manifest-target.json"},
  "afterDir": "mock-set/after"      // 每 fixture afterInputSha256 作为期望身份
（缺省按 captureManifests 同轮目录推断 interactionManifests；after 态 png 取
 roots/<end>/<fid>#after.png；fixtureBound 复用静态 manifest 行旁证；
 双端回执 afterInputSha256 与 afterDir 期望不一致/缺失 → AFTER_IDENTITY_MISMATCH 留分母）

用法：
  python3 comparability_gate.py --config eval-config.json \
      --out receipts/comparability-gate.json
  python3 comparability_gate.py --config eval-config.json --list-na
  python3 comparability_gate.py --self-test

退出码：0=PASS（门禁可运行且有状态） / 2=BLOCKED（配置/状态缺失） / 1=运行错误。
"""
import argparse
import json
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    from honest_delivery import NONBLANK_STD_THRESHOLD, nonblank_metrics
except Exception:  # pragma: no cover
    nonblank_metrics = None

REASON_LABEL = {
    'SOURCE_MISSING': '源端截图缺失/不可读',
    'TARGET_MISSING': '目标端截图缺失/不可读',
    'SOURCE_BLANK': '源端空白',
    'TARGET_BLANK': '目标端空白',
    'SOURCE_WRONG_STATE': '源端页面特征不匹配',
    'TARGET_WRONG_STATE': '目标端页面特征不匹配',
    'SOURCE_UNVERIFIED': '源端缺少可信页面证据',
    'TARGET_UNVERIFIED': '目标端缺少可信页面证据',
    'SOURCE_NO_STRUCTURE': '源端页面缺少可见内容结构',
    'TARGET_NO_STRUCTURE': '目标端页面缺少可见内容结构',
    'SOURCE_LOW_INFO': '源端低信息量（色数不足）',
    'TARGET_LOW_INFO': '目标端低信息量（色数不足）',
    'SOURCE_BINDING_MISSING': '源端缺绑定回执',
    'TARGET_BINDING_MISSING': '目标端缺绑定回执',
    'SIZE_MISMATCH': '双端截图尺寸不一致',
    'CAPTURE_SPACE_MISMATCH': '双端截图坐标空间不一致（如一端全屏、一端已去系统栏预裁剪）',
    'REMOTE_CONTROLLED_BUCKET': '远端受控态/外部动态依赖态（已前置分桶，留分母不混入确定性像素均值）',
    'AFTER_IDENTITY_MISMATCH': 'after 数据身份对账不一致',
    'ANIMATION_UNSYNCED': '动画未同步（轮播/自动播放两端停在不同帧）',
    'SOURCE_UNSTABLE': '源端未获稳定干净渲染（wait_stable 超时：宿主闪屏/空白/过渡帧，非组件独立渲染）',
    'TARGET_UNSTABLE': '目标端未获稳定干净渲染（wait_stable 超时：宿主闪屏/空白/过渡帧，非组件独立渲染）',
    'BOTH_BLANK_CONSISTENT': '双端同为稳定空态且注入干净——按空态政策（mock-matrix §4）计「一致」，'
                             '无像素可判信息，留分母不计 0 分',
    'SOURCE_FOREIGN_WINDOW': '源端截图被外来窗口覆盖（布局树只有系统 UI / 桌面 / 其他应用节点，'
                             '没有被测应用节点——正向证据判定，空白不会触发）',
    'TARGET_FOREIGN_WINDOW': '目标端截图被外来窗口覆盖（布局树只有系统 UI / 桌面 / 其他应用节点，'
                             '没有被测应用节点——正向证据判定，空白不会触发）',
}
ANIM_TAG = 'swiper-autoplay'


def _anim_synced(entry, row_s, row_t, cfg):
    """动画单元是否已同步：双端清单 animSync 同为 frozen，或同为 frame-index:<同一序号>。"""
    a, b = (row_s or {}).get('animSync'), (row_t or {}).get('animSync')
    if a and a == b and (a == 'frozen' or a.startswith('frame-index:')):
        return True
    return False


def _anim_tagged(entry, row_s, row_t, cfg):
    anim = cfg.get('animationSync') or {}
    fid = entry.get('fixtureId')
    if fid in (anim.get('fixtures') or []) or entry.get('kind') in (anim.get('kinds') or []):
        return True
    for src in (entry, row_s, row_t):
        if ANIM_TAG in ((src or {}).get('phenotypes') or []):
            return True
    return False



def _load(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def _stat(path):
    if not nonblank_metrics:
        return {'nonBlank': False, 'error': 'honest_delivery unavailable'}
    if not path or not os.path.exists(path):
        return None
    return nonblank_metrics(path)


def _image_path(entry, end, roots, state):
    png = (entry.get(end) or {}).get('png') if isinstance(entry.get(end), dict) else None
    return png or entry.get('%sPng' % end) or os.path.join(roots.get(end, 'ends/' + end), state + '.png')


def _side(entry, end, roots, state, manifest_rows, crop=None, cfg=None):
    ev = ((entry.get('evidence') or {}).get(end) or {})
    png = _image_path(entry, end, roots, state)
    st = _stat(png)
    row = manifest_rows.get(end, {}).get(state) or manifest_rows.get(end, {}).get(entry.get('fixtureId')) or {}
    bound = ev.get('fixtureBound')
    if bound is None:
        bound = row.get('fixtureBound')
    out = {
        'png': png,
        'fullStd': (st or {}).get('maxStd'),
        'fullColors': (st or {}).get('distinctColors'),
        'size': ([st.get('width'), st.get('height')] if st and st.get('width') else None),
        'nonBlank': bool((st or {}).get('nonBlank')),
        'readable': bool(st and not st.get('error')),
        'fixtureBound': bound,
        'fixtureMiss': row.get('fixtureMiss'),
        'afterInputSha256': ev.get('afterInputSha256'),
        'afterIdentity': ev.get('afterIdentity'),
    }
    import eval_lib as _EL_CS
    cs = ev.get('captureSpace') if ev.get('captureSpace') is not None else row.get('captureSpace')
    if cs is None:
        try:
            cs = _EL_CS.read_capture_space(os.path.dirname(os.path.abspath(png)),
                                          os.path.splitext(os.path.basename(png))[0], row)
        except (ValueError, OSError):
            # subject_crop_box already recorded the invalid geometry.
            cs = None
    if cs is not None:
        out['captureSpace'] = cs
    # A1/A2：std / colors 在「该端自身主体框」上计算（两端位置不同时并集框大部分是背景，
    # 拿并集框判空白会把「位置不一致」误标成空白；评分区域由 eval_lib.score_candidates 决定：
    # 默认各端自身主体框对齐交集，见 crop.scoreAlign）。整图回退时沿用
    # honest_delivery 的 nonBlank 与整图统计。
    if out['readable'] and crop and crop.get('mode') in ('subject-bbox', 'own-boxes-min'):
        import eval_lib as L
        own = (crop.get('ends') or {}).get(end, {}).get('box')
        cs = L.crop_stats(png, own)
        with __import__('PIL.Image', fromlist=['Image']).open(png) as _im:
            own_ratio = round((own['w'] * own['h']) / float(_im.size[0] * _im.size[1]), 5) if own else crop['areaRatio']
        out.update({'std': cs['std'], 'colors': cs['colors'], 'ownBox': own, 'ownAreaRatio': own_ratio,
                    'nonBlank': not L.is_crop_blank(cs, cfg or {})})
    else:
        out.update({'std': out['fullStd'], 'colors': out['fullColors']})
        # [content-origin-v1 落实] 整图回退也剔除状态栏带：std/colors/blank 判定不得混入 OS chrome
        # 像素（状态栏图标/时间常亮，属系统非项目代码）。带取 subject_crop_box 的本端实测
        # bands（树优先、无树像素回退），来源随行披露；无带（bandless）保持整图如实披露。
        band = (crop or {}).get('contentBand') or ((crop or {}).get('bands') or {}).get(end)
        if band:
            import eval_lib as _EL
            try:
                from PIL import Image as _PIL
                with _PIL.open(png) as _im:
                    _W = _im.size[0]
                cs = _EL.crop_stats(png, {'x': 0, 'y': int(band[0]), 'w': _W,
                                          'h': int(band[1]) - int(band[0])})
                out.update({'std': cs['std'], 'colors': cs['colors'],
                            'nonBlank': not _EL.is_crop_blank(cs, cfg or {}),
                            'statusBarExcluded': {'band': [int(band[0]), int(band[1])],
                                                  'from': 'subject_crop_box.contentBand'}})
            except Exception:
                pass
    return out


def gate(cfg):
    """纯函数：返回 receipt dict（不写文件）。"""
    cfg = cfg or {}
    if 'handoffSnapshot' in cfg:
        from handoff_evidence import verify_snapshot
        verify_snapshot(cfg)
    min_colors = int(cfg.get('minColors', 3000))
    min_std = float(cfg.get('minStd', 8))
    need_bound = bool(cfg.get('requireFixtureBound', True))
    need_size = bool(cfg.get('requireSizeEqual', True))
    need_after = bool(cfg.get('requireAfterIdentity', True))
    need_stable = bool(cfg.get('requireStableRender', True))
    # [content-gate v2 / 空态语义] 门内策略开关：
    #  · contentGatePolicy（liveCapture，缺省 evidence-chain-v2）：stable=False 且唯一超时原因为
    #    low-content、ready/绑定/非空白在位 → 判「就绪证据链覆盖」，深色行超时为披露项不判 UNSTABLE
    #    （与采集侧 wait_stable 的 content-gate v2 同语义；'legacy-dark-row' 复现旧口径）。
    #  · emptyStatePolicy（capturePhenotyping，缺省关闭）：blank-vs-content=真实分歧 → 可比对；
    #    blank-vs-blank（注入干净）= 一致，留分母记 BOTH_BLANK_CONSISTENT。声明 fallbackStates
    #    （兜底 / 空态夹具 id 列表）后，只有这些状态的双端空白计一致（兜底特赦：不计分、单独披露）。
    content_gate_v2 = ((cfg.get('liveCapture') or {}).get('contentGatePolicy') or 'evidence-chain-v2') \
        != 'legacy-dark-row'
    empty_policy = ((cfg.get('capturePhenotyping') or {}).get('emptyStatePolicy') or {})
    empty_enabled = bool(empty_policy.get('enabled'))
    fallback_ids_list = list(empty_policy.get('fallbackStates') or []) \
        if isinstance(empty_policy.get('fallbackStates'), (list, tuple)) else None
    # 兜底声明须有夹具文档证据（「空白并不就是兜底」）：声明 id 逐个对照 mock-set 夹具的
    # dataState / provenance；没有兜底 / 空态标记、dataState=normal、或文档缺失的声明一律拒绝
    # （按未声明处理，进入 thresholds.emptyStatePolicy.rejectedFallbackStates 留痕）。
    fallback_ok, fallback_rejected = None, []
    if fallback_ids_list:
        fallback_ok = {}
        mock_set = (cfg.get('dataContract') or {}).get('mockSet')
        for item in fallback_ids_list:
            fid_decl = item.get('id') if isinstance(item, dict) else item
            fp = os.path.join(str(mock_set or ''), 'fixtures', '%s.json' % fid_decl) \
                if mock_set else None
            try:
                fx = _load(fp) if fp and os.path.isfile(fp) else None
            except ValueError:
                fx = None
            if not isinstance(fx, dict):
                fallback_rejected.append({'id': fid_decl, 'reason': 'FIXTURE_DOC_MISSING'})
                continue
            ds = fx.get('dataState')
            if ds is not None:
                if str(ds).lower() in ('fallback', 'empty'):
                    fallback_ok[fid_decl] = 'dataState=%s' % ds
                else:
                    fallback_rejected.append({'id': fid_decl, 'reason': 'DATA_STATE_NOT_FALLBACK(%s)' % ds})
                continue
            # 先剔除否定表述（「非兜底」「not fallback」不构成证据），再做子串匹配
            prov = str(fx.get('provenance') or '').lower().replace('非兜底', '').replace('not fallback', '')
            hit = next((m for m in ('兜底', 'fallback', '空分支', '空态', 'empty-state', 'empty_state')
                        if m in prov), None)
            if hit:
                fallback_ok[fid_decl] = 'provenance含%s' % hit
            else:
                fallback_rejected.append({'id': fid_decl, 'reason': 'NO_FALLBACK_MARKER_IN_PROVENANCE'})
    roots = cfg.get('roots') or {'source': 'ends/source', 'target': 'ends/target'}

    manifest_rows = {}
    for end, path in (cfg.get('captureManifests') or {}).items():
        try:
            doc = _load(path)
            manifest_rows[end] = {r.get('fixtureId'): r for r in doc.get('rows', [])}
        except Exception:
            manifest_rows[end] = {}

    states = cfg.get('states')
    static_ids = []
    if not states:
        # 从 manifest 自动派生 static 态
        ids = []
        for end in ('source', 'target'):
            for fid in manifest_rows.get(end, {}):
                if fid and fid not in ids:
                    ids.append(fid)
        static_ids = ids
        states = []
        for fid in ids:
            _row = (manifest_rows.get('source', {}).get(fid)
                    or manifest_rows.get('target', {}).get(fid) or {})
            # 页面态走冻结回放（无 fixture 绑定回执），kind 须为 page 以免误加绑定门槛
            _kind = 'page' if _row.get('unit') == 'page' else 'static'
            states.append({'state': fid, 'fixtureId': fid, 'kind': _kind,
                           'unit': _row.get('unit', 'component')})
        # 自动派生 #after 交互态（身份以 mock-set/after 期望 + 双端回执对账）
        if cfg.get('deriveAfter', True):
            inter = cfg.get('interactionManifests') or {}
            if not inter:
                for end, mp in (cfg.get('captureManifests') or {}).items():
                    guess = os.path.join(os.path.dirname(os.path.dirname(mp)),
                                         'interaction', 'capture-manifest-%s.json' % end)
                    if os.path.exists(guess):
                        inter[end] = guess
            irows = {}
            for end, path in inter.items():
                try:
                    doc = _load(path)
                    irows[end] = {r.get('fixtureId'): r for r in doc.get('rows', [])}
                except Exception:
                    irows[end] = {}
            expected_map = {}
            after_dir = cfg.get('afterDir')
            if after_dir and os.path.isdir(after_dir):
                for fn in sorted(os.listdir(after_dir)):
                    if fn.endswith('.json'):
                        try:
                            d = _load(os.path.join(after_dir, fn))
                            fid = d.get('id') or fn[:-5]
                            fid = fid.replace('#after', '')
                            if d.get('afterInputSha256'):
                                expected_map[fid] = d['afterInputSha256']
                        except Exception:
                            pass
            known = {s['state'] for s in states}
            for fid in sorted(set(irows.get('source', {})) | set(irows.get('target', {}))):
                st = fid + '#after'
                if st in known:
                    continue
                entry = {'state': st, 'fixtureId': fid, 'kind': 'after', 'evidence': {}}
                for end in ('source', 'target'):
                    r = (irows.get(end) or {}).get(fid) or {}
                    ev = {}
                    got = (r.get('afterInputSha256s') or [None])[0]
                    if got:
                        ev['afterInputSha256'] = got
                    entry['evidence'][end] = ev
                if expected_map.get(fid):
                    entry['expectedAfterSha256'] = expected_map[fid]
                if static_ids and fid not in static_ids:
                    # 交互态所属静态态缺席分母时仍计入（分母不缩），并注明旁证来源
                    entry['note'] = 'static-row-missing'
                states.append(entry)

    if not states:
        return {
            'contract': 'comparability-gate.md',
            'verdict': 'BLOCKED',
            'reason': '未声明 comparabilityGate.states，且 captureManifests 无可派生状态',
            'rows': [], 'summary': {'total': 0, 'comparable': 0, 'na': 0},
        }

    import eval_lib as L
    crop_enabled = L.crop_cfg(cfg)['cropTo'] != 'none'
    page_checks = cfg.get('pageChecks', {})
    bound_pages = bool((cfg.get('handoffSnapshot') or {}).get('pageChecksSha256'))
    page_kinds = ('page', 'after') if bound_pages else ('page',)
    page_ids = {s.get('state') or s.get('fixtureId') for s in states
                if s.get('kind') in page_kinds and s.get('unit', 'page') == 'page'}
    if (not isinstance(page_checks, dict) or set(page_checks) - page_ids
            or not bound_pages and any(k.endswith('#after') for k in page_checks)):
        raise ValueError('pageChecks must reference declared base pages')
    rows = []
    counts = {}
    n_gate_recovered = n_lowinfo_disclosed = n_consistent_blank = n_fallback = 0
    for entry in states:
        state = entry.get('state') or entry.get('fixtureId')
        kind = entry.get('kind') or 'static'
        fid = entry.get('fixtureId')
        row_s = manifest_rows.get('source', {}).get(state) or manifest_rows.get('source', {}).get(fid) or {}
        row_t = manifest_rows.get('target', {}).get(state) or manifest_rows.get('target', {}).get(fid) or {}
        # unit 先于 crop 解析（page 粒度走全屏口径：subject_crop_box 显式接 unit）
        unit = L.unit_of(row_s or row_t, entry, cfg)
        geometry_error = None
        try:
            crop = L.subject_crop_box(cfg, state, roots, unit=unit,
                                      manifest_rows={'source': row_s, 'target': row_t},
                                      images={e: _image_path(entry, e, roots, state)
                                              for e in ('source', 'target')})
        except (ValueError, OSError) as exc:
            geometry_error = str(exc)
            crop = {'box': None, 'mode': 'full-frame', 'reason': geometry_error,
                    'ends': {}, 'areaRatio': 1.0}
        src = _side(entry, 'source', roots, state, manifest_rows, crop, cfg)
        tgt = _side(entry, 'target', roots, state, manifest_rows, crop, cfg)
        eff_colors = {e: L.effective_min_colors(
            cfg, unit, {'box': s_.get('ownBox'), 'areaRatio': s_.get('ownAreaRatio', crop['areaRatio'])}
            if s_.get('ownBox') else None, min_colors)
            for e, s_ in (('source', src), ('target', tgt))}
        reasons = []
        disclosures = {}
        blank_ends = []
        lowinfo_ends = []

        # Opt-in only. Verify both identities even on rich pages, never infer
        # readiness from a high color count or from one side alone.
        checked = state in page_checks
        if checked and (unit != 'page' or kind not in page_kinds):
            raise ValueError(f'{state}: pageChecks requires a base page')
        if checked:
            import page_evidence
            for end, side in (('SOURCE', src), ('TARGET', tgt)):
                if not side['readable']:
                    continue
                result = page_evidence.check(side['png'], state, end.lower(), page_checks[state], bound=bound_pages)
                side['pageCheck'] = result
                if result['status'] != 'VERIFIED':
                    reasons.append(end + '_' + result['status'])
            if all(side.get('pageCheck', {}).get('status') == 'VERIFIED' for side in (src, tgt)):
                recovered = (not src['nonBlank'] or not tgt['nonBlank']
                             or (src['colors'] < eff_colors['source'] and tgt['colors'] < eff_colors['target']))
                disclosures['pageStatus'] = 'LOW_INFO_VERIFIED' if recovered else 'VERIFIED'
                for side in (src, tgt):
                    side['colorRuleNonBlank'] = side['nonBlank']
                    side['nonBlank'] = side['std'] > NONBLANK_STD_THRESHOLD

        for end, s in (('SOURCE', src), ('TARGET', tgt)):
            if not s['readable']:
                reasons.append(end + '_MISSING')
                continue
            if not s['nonBlank'] or (s['std'] is not None and s['std'] < min_std):
                blank_ends.append(end)
                reasons.append(end + '_BLANK')
            elif not checked and s['colors'] is not None and s['colors'] < eff_colors[end.lower()]:
                lowinfo_ends.append(end)

        # [LOW_INFO 双端语义] 单端低信息 = 渲染差异（色数是像素层该计量的差异，不构成「不可比」），
        # 仅逐行披露；双端同低（两帧都缺乏可判信息）才保留 N/A。
        if len(lowinfo_ends) == 2:
            reasons.extend(e + '_LOW_INFO' for e in lowinfo_ends)
        elif lowinfo_ends:
            disclosures['lowInfoEnds'] = lowinfo_ends

        # [空态语义] blank-vs-content（单端空白、双端注入干净）= 真实分歧 → 可比对（像素层自然判
        # FAIL）；blank-vs-blank（双端同空、注入干净）= 按空态政策计「一致」，留分母记
        # BOTH_BLANK_CONSISTENT（不进可比对均值，不冒充一致通过）。注入不干净的空白维持 BLANK
        # N/A（采集故障，非空态语义）。开关：capturePhenotyping.emptyStatePolicy.enabled。
        # [兜底特赦] capturePhenotyping.emptyStatePolicy.fallbackStates 声明的兜底 / 空态：双端同为空白
        # 且注入干净 → 计「一致」，不计分、不进均值，单独披露（disclosures.fallbackState）。声明了
        # fallbackStates 之后，未声明的双端空白不再计一致（维持 BLANK N/A，采集故障不能冒充空态）；
        # 未声明该键时沿用上一段口径。采集阶段按内容带判定的空白（manifest nonBlank=False）一并
        # 计入——整图对比度会被状态栏抬高，「白页加状态栏」在像素判据下不是空白。
        fallback_ids = empty_policy.get('fallbackStates')
        manifest_blank = [end for end, row in (('SOURCE', row_s), ('TARGET', row_t))
                          if row.get('nonBlank') is False]
        if empty_enabled and not checked and (blank_ends or manifest_blank):
            blank_all = blank_ends + [e for e in manifest_blank if e not in blank_ends]
            clean_injection = (src.get('fixtureBound') is True and tgt.get('fixtureBound') is True
                               and src.get('fixtureMiss') is not True and tgt.get('fixtureMiss') is not True)
            if clean_injection:
                for e in blank_ends:
                    reasons.remove(e + '_BLANK')
                is_fallback = (fallback_ids is None) or (fid in (fallback_ok or {}))
                if len(blank_all) == 2 and is_fallback:
                    reasons.append('BOTH_BLANK_CONSISTENT')
                    disclosures['blankSemantics'] = 'blank-vs-blank-consistent'
                    if fallback_ids is not None:
                        disclosures['fallbackState'] = True
                elif len(blank_all) == 2:
                    reasons.extend(e + '_BLANK' for e in blank_all)
                    disclosures['blankSemantics'] = 'blank-vs-blank-undeclared'
                else:
                    disclosures['blankSemantics'] = 'blank-vs-content'
            else:
                reasons.extend(e + '_BLANK' for e in blank_all if e + '_BLANK' not in reasons)
                disclosures['blankSemantics'] = 'blank-vs-content-injection-dirty'

        if need_bound and kind != 'page':
            if src['fixtureBound'] is not True:
                reasons.append('SOURCE_BINDING_MISSING')
            if tgt['fixtureBound'] is not True:
                reasons.append('TARGET_BINDING_MISSING')

        # 稳定干净渲染回执：manifest 记录了 stable 时以其为准（stable=False=wait_stable 超时，
        # 画面为宿主闪屏/空白/过渡帧）。非空白判据会放过闪屏（std/色数达标），须在此拦截，
        # 禁止把闪屏帧当组件独立渲染计分。manifest 未记录 stable 的旧形态不强制（回退像素判据）。
        # [content-gate v2] 就绪证据链（ready∧绑定）覆盖「画面已静止」的超时——超时原因码不构成
        # 「未稳定/不可比」证据，是否可比由像素与空态语义决定：
        #  · 空白族（duplicate-frame/subject-blank/blank-or-tiny ∧ manifest 非空白=False）：
        #    画面静止且为空——空态语义（blank-vs-blank=一致 / blank-vs-content=真实分歧）另行
        #    判定，空白帧与其它空白帧同签名不构成「未渲染」证据 → 判已稳定；
        #  · duplicate-frame ∧ 非空白：两端真实渲染（ready/绑定/非空白在位）下为数据巧合
        #    （两个 fixture 渲染出同画面）而非宿主兜底——判已稳定并披露重复组（样本冗余
        #    可见，不隐藏；是否双计由聚合层与报告读法判断）。
        # splash-like（高饱和启动页）、still-changing（画面未静止）、ready-missing 与证据链缺失
        # 不属任何覆盖分支，保持 UNSTABLE。
        if need_stable:
            recovered_ends = []
            for end, row in (('SOURCE', row_s), ('TARGET', row_t)):
                if 'stable' in row and row.get('stable') is not True:
                    reason_code = row.get('unstableReason')
                    chain = (row.get('ready') is True and row.get('fixtureBound') is True)
                    if (content_gate_v2 and chain and reason_code == 'low-content'
                            and row.get('nonBlank') is True):
                        recovered_ends.append(end)
                    elif (content_gate_v2 and chain
                          and reason_code in ('duplicate-frame', 'subject-blank', 'blank-or-tiny')
                          and row.get('nonBlank') is not True):
                        recovered_ends.append(end)
                    elif (content_gate_v2 and chain and reason_code == 'duplicate-frame'
                          and row.get('nonBlank') is True):
                        recovered_ends.append(end)
                        if row.get('duplicateFrameOf'):
                            disclosures.setdefault('duplicateGroup', {})[end] = row['duplicateFrameOf']
                    else:
                        reasons.append(end + '_UNSTABLE')
            if recovered_ends:
                disclosures['contentGateRecovery'] = recovered_ends

        # [外来窗口覆盖] 正向证据判定：布局树里完全没有被测应用包名的节点、却出现其他窗口
        # （系统 UI / 桌面 / 其他应用）的节点 → 该端截图是在被覆盖时拍的，N/A。
        # 空白页面照样会 dump 出应用自身节点，不构成「被覆盖」证据（不能空白就算）；
        # 应用节点与外来节点同时出现（如最近任务浮层）只披露 foreignWindows，不改判。
        # 开关：comparabilityGate.foreignWindowPolicy.appPackages（声明被测应用包名即启用，
        # 可按端覆写 appPackagesByEnd）。
        app_pkgs_cfg = (cfg.get('foreignWindowPolicy') or {}).get('appPackagesByEnd')             or (cfg.get('foreignWindowPolicy') or {}).get('appPackages')
        if app_pkgs_cfg:
            for end, s_ in (('SOURCE', src), ('TARGET', tgt)):
                pks = app_pkgs_cfg[end.lower()] if isinstance(app_pkgs_cfg, dict) else app_pkgs_cfg
                xml = os.path.join(roots.get(end.lower(), 'ends/' + end.lower()), state + '.xml')
                if not os.path.isfile(xml):
                    continue
                try:
                    pkg_counts = {}
                    for m in re.finditer(r'package="([^"]+)"', open(xml, encoding='utf-8', errors='replace').read()):
                        pkg_counts[m.group(1)] = pkg_counts.get(m.group(1), 0) + 1
                except OSError:
                    continue
                app_nodes = sum(n for p_, n in pkg_counts.items() if p_ in pks)
                foreign = {p_: n for p_, n in pkg_counts.items() if p_ not in pks}
                if not foreign:
                    continue
                if app_nodes == 0:
                    reasons.append(end + '_FOREIGN_WINDOW')
                disclosures.setdefault('foreignWindows', {})[end] = sorted(foreign)

        if need_size and src['size'] and tgt['size'] and src['size'] != tgt['size']:
            reasons.append('SIZE_MISMATCH')

        ms, mt = L.capture_mode(src.get('captureSpace')), L.capture_mode(tgt.get('captureSpace'))
        if geometry_error or (ms and mt and ms != mt):
            reasons.append('CAPTURE_SPACE_MISMATCH')
            disclosures['captureSpace'] = {
                'source': src.get('captureSpace'), 'target': tgt.get('captureSpace'),
                'sourceMode': ms, 'targetMode': mt, 'mismatch': True,
                **({'detail': geometry_error} if geometry_error else {}),
            }
        elif crop.get('preCropped'):
            disclosures['captureSpace'] = {
                'source': src.get('captureSpace'), 'target': tgt.get('captureSpace'),
                'preCropped': True,
            }

        bucket = entry.get('stateBucket') or row_s.get('stateBucket') or row_t.get('stateBucket')
        if bucket in ('remote-controlled', 'dynamic-external'):
            b_reason = entry.get('bucketReason') or row_s.get('bucketReason') or row_t.get('bucketReason')
            disclosures['stateBucket'] = {'bucket': bucket, **({'reason': b_reason} if b_reason else {})}
            if src.get('fixtureBound') is not True or tgt.get('fixtureBound') is not True:
                reasons.append('REMOTE_CONTROLLED_BUCKET')

        if kind == 'after' and need_after:
            expected = entry.get('expectedAfterSha256')
            if expected:
                for end, s in (('SOURCE', src), ('TARGET', tgt)):
                    got = s.get('afterInputSha256')
                    if got != expected:
                        reasons.append('AFTER_IDENTITY_MISMATCH')
                        break
            else:
                if src.get('afterIdentity') is False or tgt.get('afterIdentity') is False:
                    reasons.append('AFTER_IDENTITY_MISMATCH')

        # A3：动画单元两端未同步（未冻结、未停同一帧）→ 像素差异不是迁移差异，N/A 留分母
        anim_tagged = _anim_tagged(entry, row_s, row_t, cfg)
        anim_synced = _anim_synced(entry, row_s, row_t, cfg)
        if anim_tagged and not anim_synced and 'MISSING' not in ' '.join(reasons):
            reasons.append('ANIMATION_UNSYNCED')

        reasons = sorted(set(reasons), key=lambda x: list(REASON_LABEL).index(x))
        verdict = 'COMPARABLE' if not reasons else 'N/A'
        if reasons:
            disclosures.pop('pageStatus', None)
        for r in reasons:
            counts[r] = counts.get(r, 0) + 1
        if disclosures.get('lowInfoEnds'):
            n_lowinfo_disclosed += 1
        if disclosures.get('contentGateRecovery'):
            n_gate_recovered += 1
        if 'BOTH_BLANK_CONSISTENT' in reasons:
            n_consistent_blank += 1
            if disclosures.get('fallbackState'):
                n_fallback += 1
        rows.append({
            'state': state, 'fixtureId': entry.get('fixtureId'), 'kind': kind,
            'verdict': verdict,
            'reasons': [{'code': r, 'label': REASON_LABEL.get(r, r)} for r in reasons],
            'disclosures': disclosures,
            'source': src, 'target': tgt,
            'unit': unit,
            'crop': {'mode': crop.get('mode'), 'box': crop.get('box'), 'boxes': crop.get('boxes'),
                     'reason': crop.get('reason'), 'areaRatio': crop.get('areaRatio'),
                     'ends': crop.get('ends'),
                     **({'preCropped': True} if crop.get('preCropped') else {})},
            'thresholds': {'minColors': eff_colors, 'minStd': min_std,
                           'basis': 'per-end-own-subject-box'
                           if crop.get('mode') in ('subject-bbox', 'own-boxes-min') else 'full-frame'},
            'animation': {'tagged': anim_tagged, 'synced': anim_synced,
                          'animSync': {'source': row_s.get('animSync'), 'target': row_t.get('animSync')}},
        })

    comparable = sum(1 for r in rows if r['verdict'] == 'COMPARABLE')
    na = len(rows) - comparable
    return {
        'contract': 'comparability-gate.md',
        'verdict': 'PASS' if rows else 'BLOCKED',
        'thresholds': {'minColors': min_colors, 'minStd': min_std,
                       'requireFixtureBound': need_bound,
                       'requireStableRender': need_stable,
                       'requireSizeEqual': need_size,
                       'requireAfterIdentity': need_after,
                       'crop': L.crop_cfg(cfg) if crop_enabled else {'cropTo': 'none'},
                       'contentGatePolicy': 'evidence-chain-v2' if content_gate_v2 else 'legacy-dark-row',
                       'emptyStatePolicy': {'enabled': empty_enabled,
                                            'scoring': empty_policy.get('scoring') or
                                                       'blank-vs-blank=consistent; blank-vs-content=real divergence',
                                             'fallbackStates': fallback_ids_list,
                                             'rejectedFallbackStates': fallback_rejected}},
        'cropDisclosure': ('std/色数在各端自身主体框上计算（row.<end>.ownBox）；色数阈值按裁剪面积缩放并乘'
                          '单元系数（逐状态见 row.thresholds）。像素评分的比较区域另由 '
                          'normalization.crop.scoreAlign 决定（own=各端自身主体框对齐交集，默认）。'
                          'cropTo=none 为整图旧口径')
        if crop_enabled else 'cropTo=none：整图口径（旧）',
        'rows': rows,
        'na': [r['state'] for r in rows if r['verdict'] != 'COMPARABLE'],
        'scored': [r['state'] for r in rows if r['verdict'] == 'COMPARABLE'],
        'summary': {
            'total': len(rows),
            'comparable': comparable,
            'na': na,
            'comparableShare': round(comparable / len(rows), 4) if rows else None,
            'byReason': dict(sorted(counts.items(), key=lambda kv: -kv[1])),
            'contentGateRecovered': n_gate_recovered,
            'lowInfoDisclosed': n_lowinfo_disclosed,
            'lowInfoVerified': sum(r['disclosures'].get('pageStatus') == 'LOW_INFO_VERIFIED' for r in rows),
            'consistentBlank': n_consistent_blank,
            'fallbackConsistent': n_fallback,
            'foreignWindow': sum(1 for r in rows if (r.get('disclosures') or {}).get('foreignWindows')),
        },
        'semantics': 'COMPARABLE = 可作为迁移差异的评分证据；N/A = 留分母、不评分、不进均值；'
                     'COMPARABLE 不证明 UI 已还原，只证明这一对可比较。'
                     'pageChecks 仅以双端可见内容和状态特征替代页面色数条件，低色彩恢复记 LOW_INFO_VERIFIED。'
                     'content-gate v2：low-content 超时在就绪证据链（ready∧绑定∧非空白）在位时不判 '
                     'UNSTABLE（row.disclosures.contentGateRecovery）；LOW_INFO 仅双端同低才 N/A，'
                     '单端低为披露；空态政策开启时 blank-vs-content 可比对（真实分歧），'
                     'blank-vs-blank 记 BOTH_BLANK_CONSISTENT 留分母；声明 fallbackStates 后，'
                     '兜底 / 空态的双端空白才计一致（summary.fallbackConsistent），其余双端空白维持 BLANK N/A；'
                     '声明 foreignWindowPolicy.appPackages 后，布局树无被测应用节点而有外来窗口节点的一端'
                     '记 *_FOREIGN_WINDOW（正向证据，空白不触发）。',
    }


def _write(path, doc):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or '.', exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)


# ---------------- self-test ----------------
def _png(path, mode, size=(120, 240)):
    from PIL import Image
    w, h = size
    n = w * h * 3
    if mode == 'blank':
        data = bytes([200]) * n
    elif mode == 'low':
        data = bytes(((b // 25) * 25) for b in os.urandom(n))
    else:
        data = os.urandom(n)
    Image.frombytes('RGB', (w, h), data).save(path)
    return path


def _selftest():
    from PIL import Image  # noqa: F401
    failures = []
    tmp = tempfile.mkdtemp(prefix='cmp-gate-')
    paths = {
        'rich_s': _png(os.path.join(tmp, 's.png'), 'rich'),
        'rich_t': _png(os.path.join(tmp, 't.png'), 'rich', (120, 241)),
        'rich_t2': _png(os.path.join(tmp, 't2.png'), 'rich'),
        'blank': _png(os.path.join(tmp, 'blank.png'), 'blank'),
        'low': _png(os.path.join(tmp, 'low.png'), 'low'),
        'small': _png(os.path.join(tmp, 'small.png'), 'rich', (60, 100)),
    }
    # 尺寸对齐：rich_t 高度差 1 用于尺寸不一致用例；默认用 rich_t2 与 s 同尺寸
    base = {
        'minColors': 3000, 'minStd': 12,
        'requireFixtureBound': True, 'requireSizeEqual': True, 'requireAfterIdentity': True,
        'roots': {'source': tmp, 'target': tmp},
        'states': [
            {'state': 's', 'fixtureId': 's', 'kind': 'static',
             'source': {'png': paths['rich_s']}, 'target': {'png': paths['rich_t2']},
             'evidence': {'source': {'fixtureBound': True}, 'target': {'fixtureBound': True}}},
            {'state': 'blank-t', 'fixtureId': 'blank-t', 'kind': 'static',
             'source': {'png': paths['rich_s']}, 'target': {'png': paths['blank']},
             'evidence': {'source': {'fixtureBound': True}, 'target': {'fixtureBound': True}}},
            {'state': 'low', 'fixtureId': 'low', 'kind': 'static',
             'source': {'png': paths['low']}, 'target': {'png': paths['low']},
             'evidence': {'source': {'fixtureBound': True}, 'target': {'fixtureBound': True}}},
            {'state': 'missing', 'fixtureId': 'missing', 'kind': 'static',
             'source': {'png': paths['rich_s']}, 'target': {'png': os.path.join(tmp, 'nope.png')},
             'evidence': {'source': {'fixtureBound': True}, 'target': {'fixtureBound': True}}},
            {'state': 'size', 'fixtureId': 'size', 'kind': 'static',
             'source': {'png': paths['rich_s']}, 'target': {'png': paths['rich_t']},
             'evidence': {'source': {'fixtureBound': True}, 'target': {'fixtureBound': True}}},
            {'state': 'unbound', 'fixtureId': 'unbound', 'kind': 'static',
             'source': {'png': paths['rich_s']}, 'target': {'png': paths['rich_t2']},
             'evidence': {'source': {'fixtureBound': True}, 'target': {'fixtureBound': False}}},
            {'state': 'id', 'fixtureId': 'id', 'kind': 'after',
             'source': {'png': paths['rich_s']}, 'target': {'png': paths['rich_t2']},
             'evidence': {'source': {'fixtureBound': True, 'afterInputSha256': 'a'},
                          'target': {'fixtureBound': True, 'afterInputSha256': 'b'}},
             'expectedAfterSha256': 'a'},
            {'state': 'page', 'fixtureId': 'page', 'kind': 'page', 'unit': 'page',
             'source': {'png': paths['rich_s']}, 'target': {'png': paths['rich_t2']}},
        ],
    }
    doc = gate(base)
    by = {r['state']: r for r in doc['rows']}
    # page 态（unit=page）走全屏口径：crop mode = page-full-frame（不裁内容带/主体框）
    if (by.get('page') or {}).get('crop', {}).get('mode') != 'page-full-frame':
        failures.append('page 态 crop 应为 page-full-frame（全屏不裁剪）：%s'
                        % (by.get('page') or {}).get('crop'))
    by = {r['state']: r for r in doc['rows']}
    expect = {
        's': ('COMPARABLE', []),
        'blank-t': ('N/A', {'TARGET_BLANK'}),
        'low': ('N/A', {'SOURCE_LOW_INFO', 'TARGET_LOW_INFO'}),
        'missing': ('N/A', {'TARGET_MISSING'}),
        'size': ('N/A', {'SIZE_MISMATCH'}),
        'unbound': ('N/A', {'TARGET_BINDING_MISSING'}),
        'id': ('N/A', {'AFTER_IDENTITY_MISMATCH'}),
        'page': ('COMPARABLE', []),
    }
    for state, (verdict, reasons) in expect.items():
        got = by.get(state) or {}
        codes = {r['code'] for r in got.get('reasons', [])}
        if got.get('verdict') != verdict:
            failures.append('%s 期望 %s 实际 %s' % (state, verdict, got.get('verdict')))
        missing = set(reasons) - codes
        if missing:
            failures.append('%s 缺原因 %s（实际 %s）' % (state, missing, codes))
    if doc['summary']['comparable'] != 2 or doc['summary']['na'] != 6:
        failures.append('汇总计数不符：%r' % doc['summary'])
    # ---- A1/A2：稀疏小部件（留白画布 + 小块内容）整图色数不足，主体裁剪后应可计分 ----
    t3 = tempfile.mkdtemp(prefix='cmp-crop-')
    im = Image.new('RGB', (120, 240), (245, 245, 245))
    blk = Image.frombytes('RGB', (40, 40), os.urandom(40 * 40 * 3))
    im.paste(blk, (40, 100))
    sp = os.path.join(t3, 'sparse.png')
    im.save(sp)
    open(os.path.join(t3, 'sparse.xml'), 'w').write(
        '<hierarchy><node bounds="[0,0][120,240]" class="android.widget.FrameLayout">'
        '<node bounds="[40,100][80,140]" class="android.view.View"/></hierarchy>')
    full = nonblank_metrics(sp)
    assert full['distinctColors'] < 3000, full
    sparse_cfg = dict(base)
    sparse_cfg['roots'] = {'source': t3, 'target': t3}
    sparse_cfg['states'] = [{'state': 'sparse', 'fixtureId': 'sparse', 'kind': 'static', 'unit': 'component',
                             'evidence': {'source': {'fixtureBound': True},
                                          'target': {'fixtureBound': True}}}]
    sr = gate(sparse_cfg)['rows'][0]
    if sr['verdict'] != 'COMPARABLE' or sr['crop']['mode'] != 'subject-bbox':
        failures.append('稀疏部件裁剪后应 COMPARABLE：%s / %s' % (sr['verdict'], sr['reasons']))
    mc = sr['thresholds']['minColors']
    if not (mc['source'] < 3000 and sr['source']['colors'] >= mc['source']
            and sr['target']['colors'] >= mc['target']):
        failures.append('面积缩放阈值未生效：%r' % sr['thresholds'])
    old = dict(sparse_cfg, normalization={'cropTo': 'none'})
    so = gate(old)['rows'][0]
    if so['verdict'] != 'N/A' or so['crop']['mode'] != 'full-frame':
        failures.append('cropTo=none 应回到整图旧口径（LOW_INFO）：%s' % so['verdict'])

    # ---- 像素评分比较区域（eval_lib.score_candidates）：own 对齐 / 不相交取最差 / 交集过小 NA ----
    import eval_lib
    import numpy as np
    t4 = tempfile.mkdtemp(prefix='cmp-score-')
    dirs4 = {'source': os.path.join(t4, 's'), 'target': os.path.join(t4, 't')}
    xml4 = ('<hierarchy><node bounds="[0,0][120,240]" class="android.widget.FrameLayout">'
            '<node bounds="[40,100][80,140]" class="android.view.View"/></hierarchy>')

    def _shot(end, state, blk, pos, w=40, h=40):
        os.makedirs(dirs4[end], exist_ok=True)
        imx = Image.new('RGB', (120, 240), (245, 245, 245))
        imx.paste(Image.frombytes('RGB', (w, h), blk), pos)
        imx.save(os.path.join(dirs4[end], state + '.png'))
        open(os.path.join(dirs4[end], state + '.xml'), 'w').write(xml4)

    blk = bytes(os.urandom(40 * 40 * 3))
    scfg = dict(sparse_cfg, roots=dirs4)
    _shot('source', 'shift', blk, (40, 100)); _shot('target', 'shift', blk, (42, 101))   # 同一部件平移 (2,1)
    c4 = eval_lib.subject_crop_box(scfg, 'shift', dirs4)
    rgs = eval_lib.score_candidates(np.zeros((240, 120, 3)), np.zeros((240, 120, 3)), c4, scfg)
    if not (c4['mode'] == 'subject-bbox' and c4['subjectDelta']['dx'] == 2 and c4['subjectDelta']['dy'] == 1
            and len(rgs) == 1 and rgs[0]['meta']['mode'] == 'own-boxes'):
        failures.append('own 口径：平移部件应为 1 个 own-boxes 候选：%s' % c4)
    from pixel_metrics import ssim as _ssim
    fa = np.asarray(Image.open(os.path.join(dirs4['source'], 'shift.png')), dtype=float)
    fb = np.asarray(Image.open(os.path.join(dirs4['target'], 'shift.png')), dtype=float)
    own_ssim = _ssim(rgs[0]['a'], rgs[0]['b'])
    rgs_u = eval_lib.score_candidates(fa, fb, c4, dict(scfg, normalization={'crop': {'scoreAlign': 'union'}}))
    union_ssim = min(_ssim(r['a'], r['b']) for r in rgs_u)
    if not (own_ssim > 0.999 and union_ssim < own_ssim - 0.2):
        failures.append('own 口径应消除平移惩罚：own=%.3f union=%.3f' % (own_ssim, union_ssim))
    _shot('target', 'shift', blk, (5, 10))                                                # 渲染在不同位置
    c4d = eval_lib.subject_crop_box(scfg, 'shift', dirs4)
    rgd = eval_lib.score_candidates(fa, np.asarray(Image.open(os.path.join(dirs4['target'], 'shift.png')), dtype=float),
                                    c4d, scfg)
    if not (c4d['mode'] == 'own-boxes-min' and len(rgd) == 2
            and min(_ssim(r['a'], r['b']) for r in rgd) < 0.5):
        failures.append('两端主体框不相交时应逐位置取最差（own-boxes-min）：%s' % c4d['mode'])
    _shot('target', 'shift', bytes(os.urandom(6 * 40 * 3)), (40, 100), w=6)               # 尺寸悬殊但相交
    c4s = eval_lib.subject_crop_box(scfg, 'shift', dirs4)
    rgs2 = eval_lib.score_candidates(fa, np.asarray(Image.open(os.path.join(dirs4['target'], 'shift.png')), dtype=float),
                                     c4s, dict(scfg, normalization={'crop': {'minCompareSide': 40}}))
    if not (len(rgs2) == 1 and rgs2[0]['a'] is None and rgs2[0]['meta'].get('tooSmall')):
        failures.append('主体框交集过小应返回 tooSmall 候选（NA）')

    # ---- page 全屏口径（pageCrop=full-screen 默认）：page 态不裁剪、内容带不生效 ----
    if eval_lib.state_unit(scfg, 'page-x', dirs4) != 'page':
        failures.append('page- 前缀状态应解析为 page 单元')
    pfc = eval_lib.subject_crop_box(scfg, 'page-x', dirs4, unit='page')
    if not (pfc.get('mode') == 'page-full-frame' and pfc.get('pageFullFrame') is True
            and pfc.get('contentBand') is None):
        failures.append('page 态应为 page-full-frame 全屏口径：%r' % {k: pfc.get(k) for k in
                        ('mode', 'pageFullFrame', 'contentBand')})
    rgp = eval_lib.score_candidates(np.zeros((240, 120, 3)), np.zeros((240, 120, 3)), pfc, scfg)
    if not (len(rgp) == 1 and rgp[0]['meta']['mode'] == 'page-full-frame'
            and tuple(rgp[0]['a'].shape[:2]) == (240, 120)):
        failures.append('page 全屏应为单个整图候选（不裁内容带，含状态栏带）：%r'
                        % (rgp[0]['meta'] if rgp else None))
    # 非页面状态不受 page 口径影响（仍是 subject-bbox / own）
    c4n = eval_lib.subject_crop_box(scfg, 'shift', dirs4)
    if c4n.get('mode') == 'page-full-frame':
        failures.append('非 page 态不应走 page-full-frame')
    # pageCrop=content-band 旧口径：page 回到裁剪管线（缺 png/树 → full-frame 回退）
    legacy = dict(scfg, normalization={'crop': {'pageCrop': 'content-band'}})
    pfl = eval_lib.subject_crop_box(legacy, 'page-x', dirs4, unit='page')
    if pfl.get('mode') == 'page-full-frame':
        failures.append('pageCrop=content-band 应回旧裁剪口径：%s' % pfl.get('mode'))

    # ---- A3：动画单元未同步 → ANIMATION_UNSYNCED；双端 frozen → COMPARABLE ----
    man = os.path.join(t3, 'manifest.json')
    json.dump({'rows': [{'fixtureId': 'anim', 'fixtureBound': True, 'animSync': 'n/a'}]}, open(man, 'w'))
    acfg = dict(base)
    acfg['captureManifests'] = {'source': man, 'target': man}
    acfg['animationSync'] = {'fixtures': ['anim']}
    acfg['states'] = [{'state': 'anim', 'fixtureId': 'anim', 'kind': 'static',
                       'source': {'png': paths['rich_s']}, 'target': {'png': paths['rich_t2']},
                       'evidence': {'source': {'fixtureBound': True}, 'target': {'fixtureBound': True}}}]
    ar = gate(acfg)['rows'][0]
    if ar['verdict'] != 'N/A' or 'ANIMATION_UNSYNCED' not in {x['code'] for x in ar['reasons']}:
        failures.append('动画未同步未拦截：%s' % ar['reasons'])
    json.dump({'rows': [{'fixtureId': 'anim', 'fixtureBound': True, 'animSync': 'frozen'}]}, open(man, 'w'))
    ar2 = gate(acfg)['rows'][0]
    if ar2['verdict'] != 'COMPARABLE':
        failures.append('动画已冻结仍被拦截：%s' % ar2['reasons'])

    # ---- 稳定干净渲染回执：stable=False（闪屏/过渡帧，像素非空白）→ UNSTABLE N/A；stable=True → COMPARABLE ----
    sman = os.path.join(t3, 'stable-manifest.json')
    json.dump({'rows': [
        {'fixtureId': 'splash', 'fixtureBound': True, 'stable': False},
        {'fixtureId': 'clean', 'fixtureBound': True, 'stable': True}]}, open(sman, 'w'))
    scfg2 = dict(base)
    scfg2['captureManifests'] = {'source': sman, 'target': sman}
    scfg2['states'] = [
        {'state': 'splash', 'fixtureId': 'splash', 'kind': 'static',
         'source': {'png': paths['rich_s']}, 'target': {'png': paths['rich_t2']},
         'evidence': {'source': {'fixtureBound': True}, 'target': {'fixtureBound': True}}},
        {'state': 'clean', 'fixtureId': 'clean', 'kind': 'static',
         'source': {'png': paths['rich_s']}, 'target': {'png': paths['rich_t2']},
         'evidence': {'source': {'fixtureBound': True}, 'target': {'fixtureBound': True}}}]
    srows = {r['state']: r for r in gate(scfg2)['rows']}
    if srows['splash']['verdict'] != 'N/A' or not {'SOURCE_UNSTABLE', 'TARGET_UNSTABLE'} <= {
            x['code'] for x in srows['splash']['reasons']}:
        failures.append('stable=False 闪屏帧（像素非空白）未被拦截：%s' % srows['splash']['reasons'])
    if srows['clean']['verdict'] != 'COMPARABLE':
        failures.append('stable=True 干净渲染被误拦：%s' % srows['clean']['reasons'])
    # manifest 未记录 stable（旧形态）→ 不强制，回退像素判据仍 COMPARABLE
    json.dump({'rows': [{'fixtureId': 'clean', 'fixtureBound': True}]}, open(sman, 'w'))
    scfg3 = dict(scfg2, states=[scfg2['states'][1]])
    if gate(scfg3)['rows'][0]['verdict'] != 'COMPARABLE':
        failures.append('未记录 stable 的旧形态应回退像素判据（COMPARABLE）')

    # ---- [content-gate v2] low-content 超时 + 就绪证据链（ready/绑定/非空白）→ 不判 UNSTABLE ----
    lcman = os.path.join(t3, 'low-content-manifest.json')
    json.dump({'rows': [{'fixtureId': 'lc', 'fixtureBound': True, 'stable': False,
                         'unstableReason': 'low-content', 'ready': True, 'nonBlank': True}]},
              open(lcman, 'w'))
    lccfg = dict(base)
    lccfg['captureManifests'] = {'source': lcman, 'target': lcman}
    lccfg['states'] = [{'state': 'lc', 'fixtureId': 'lc', 'kind': 'static',
                        'source': {'png': paths['rich_s']}, 'target': {'png': paths['rich_t2']},
                        'evidence': {'source': {'fixtureBound': True}, 'target': {'fixtureBound': True}}}]
    lcr = gate(lccfg)['rows'][0]
    if lcr['verdict'] != 'COMPARABLE' or sorted(lcr['disclosures'].get('contentGateRecovery', [])) != ['SOURCE', 'TARGET']:
        failures.append('low-content+就绪证据链应判 COMPARABLE 并披露恢复：%s/%s'
                        % (lcr['verdict'], lcr.get('disclosures')))
    # legacy 策略复现旧口径：同清单仍判 UNSTABLE
    lccfg_legacy = dict(lccfg, liveCapture={'contentGatePolicy': 'legacy-dark-row'})
    if gate(lccfg_legacy)['rows'][0]['verdict'] != 'N/A':
        failures.append('legacy-dark-row 策略应保持 UNSTABLE 旧口径')
    # 证据链不全（ready=False）→ 不恢复
    json.dump({'rows': [{'fixtureId': 'lc', 'fixtureBound': True, 'stable': False,
                         'unstableReason': 'low-content', 'ready': False, 'nonBlank': True}]},
              open(lcman, 'w'))
    if gate(lccfg)['rows'][0]['verdict'] != 'N/A':
        failures.append('ready=False 的 low-content 不在证据链覆盖内，应保持 N/A')
    # splash-like（高饱和启动页）→ 不在任何覆盖分支
    json.dump({'rows': [{'fixtureId': 'lc', 'fixtureBound': True, 'stable': False,
                         'unstableReason': 'splash-like', 'ready': True, 'nonBlank': True}]},
              open(lcman, 'w'))
    if gate(lccfg)['rows'][0]['verdict'] != 'N/A':
        failures.append('splash-like 超时应保持 UNSTABLE（启动页拦截不放宽）')

    # ---- [duplicate-frame v2] 空白族（画面静止且空）→ 恢复稳定，空态语义决定 verdict ----
    dfman = os.path.join(t3, 'dup-blank-manifest.json')
    json.dump({'rows': [{'fixtureId': 'dfb', 'fixtureBound': True, 'stable': False,
                         'unstableReason': 'subject-blank', 'ready': True, 'nonBlank': False}]},
              open(dfman, 'w'))
    dfcfg = dict(base, capturePhenotyping={'emptyStatePolicy': {'enabled': True}})
    dfcfg['captureManifests'] = {'source': dfman, 'target': dfman}
    dfcfg['states'] = [{'state': 'dfb', 'fixtureId': 'dfb', 'kind': 'static',
                        'source': {'png': paths['blank']}, 'target': {'png': paths['blank']},
                        'evidence': {'source': {'fixtureBound': True}, 'target': {'fixtureBound': True}}}]
    dfrows = {r['state']: r for r in gate(dfcfg)['rows']}
    if dfrows['dfb']['verdict'] != 'N/A' or \
            {x['code'] for x in dfrows['dfb']['reasons']} != {'BOTH_BLANK_CONSISTENT'}:
        failures.append('空白族超时应恢复稳定并按空态语义计一致：%s' % dfrows['dfb']['reasons'])
    # 空态政策关闭时：空白族恢复稳定但 blank 仍 N/A（旧口径）
    dfcfg2 = dict(base)
    dfcfg2['captureManifests'] = {'source': dfman, 'target': dfman}
    dfcfg2['states'] = dfcfg['states']
    dfr2 = gate(dfcfg2)['rows'][0]
    if dfr2['verdict'] != 'N/A' or 'SOURCE_BLANK' not in {x['code'] for x in dfr2['reasons']}:
        failures.append('空态政策未声明时空白族维持 BLANK N/A：%s' % dfr2['reasons'])
    # 非空白 duplicate-frame（数据巧合：真实渲染同画面）→ 恢复稳定并披露重复组
    dfman2 = os.path.join(t3, 'dup-rich-manifest.json')
    json.dump({'rows': [{'fixtureId': 'dfr', 'fixtureBound': True, 'stable': False,
                         'unstableReason': 'duplicate-frame', 'ready': True, 'nonBlank': True,
                         'duplicateFrameOf': ['other']}]}, open(dfman2, 'w'))
    dfcfg3 = dict(base)
    dfcfg3['captureManifests'] = {'source': dfman2, 'target': dfman2}
    dfcfg3['states'] = [{'state': 'dfr', 'fixtureId': 'dfr', 'kind': 'static',
                         'source': {'png': paths['rich_s']}, 'target': {'png': paths['rich_t2']},
                         'evidence': {'source': {'fixtureBound': True}, 'target': {'fixtureBound': True}}}]
    dfr3 = gate(dfcfg3)['rows'][0]
    if dfr3['verdict'] != 'COMPARABLE' or 'other' not in (dfr3.get('disclosures')
                                                          .get('duplicateGroup', {}).get('SOURCE', [])):
        failures.append('非空白 duplicate-frame 应恢复稳定并披露重复组：%s/%s'
                        % (dfr3['verdict'], dfr3.get('disclosures')))
    # 绑定缺失（chain 断）→ 不恢复
    json.dump({'rows': [{'fixtureId': 'dfr', 'fixtureBound': False, 'stable': False,
                         'unstableReason': 'duplicate-frame', 'ready': True, 'nonBlank': True,
                         'duplicateFrameOf': ['other']}]}, open(dfman2, 'w'))
    if gate(dfcfg3)['rows'][0]['verdict'] != 'N/A':
        failures.append('duplicate-frame 证据链断裂（bound=False）应保持 N/A')


    # ---- [LOW_INFO 双端语义] 单端低信息=渲染差异（披露不否决）；双端同低才 N/A ----
    sipng = _png(os.path.join(tmp, 'si_t.png'), 'rich')
    sicfg = dict(base)
    sicfg['states'] = [{'state': 'si', 'fixtureId': 'si', 'kind': 'static',
                        'source': {'png': paths['low']}, 'target': {'png': sipng},
                        'evidence': {'source': {'fixtureBound': True}, 'target': {'fixtureBound': True}}}]
    sir = gate(sicfg)['rows'][0]
    if sir['verdict'] != 'COMPARABLE' or sir['disclosures'].get('lowInfoEnds') != ['SOURCE']:
        failures.append('单端 LOW_INFO 应 COMPARABLE 并披露：%s/%s' % (sir['verdict'], sir.get('disclosures')))

    # ---- [空态语义] blank-vs-content=真实分歧（可比对）；blank-vs-blank=一致（留分母） ----
    epcfg = dict(base, capturePhenotyping={'emptyStatePolicy': {'enabled': True}})
    epcfg['states'] = [
        {'state': 'bvc', 'fixtureId': 'bvc', 'kind': 'static',
         'source': {'png': paths['rich_s']}, 'target': {'png': paths['blank']},
         'evidence': {'source': {'fixtureBound': True}, 'target': {'fixtureBound': True}}},
        {'state': 'bbb', 'fixtureId': 'bbb', 'kind': 'static',
         'source': {'png': paths['blank']}, 'target': {'png': paths['blank']},
         'evidence': {'source': {'fixtureBound': True}, 'target': {'fixtureBound': True}}},
        {'state': 'dirty', 'fixtureId': 'dirty', 'kind': 'static',
         'source': {'png': paths['rich_s']}, 'target': {'png': paths['blank']},
         'evidence': {'source': {'fixtureBound': True}, 'target': {'fixtureBound': False}}}]
    eprows = {r['state']: r for r in gate(epcfg)['rows']}
    if eprows['bvc']['verdict'] != 'COMPARABLE' or \
            eprows['bvc']['disclosures'].get('blankSemantics') != 'blank-vs-content':
        failures.append('blank-vs-content（注入干净）应 COMPARABLE 真实分歧：%s/%s'
                        % (eprows['bvc']['verdict'], eprows['bvc'].get('disclosures')))
    if eprows['bbb']['verdict'] != 'N/A' or \
            {x['code'] for x in eprows['bbb']['reasons']} != {'BOTH_BLANK_CONSISTENT'}:
        failures.append('双端空态应记 BOTH_BLANK_CONSISTENT 留分母：%s' % eprows['bbb']['reasons'])
    if 'TARGET_BLANK' not in {x['code'] for x in eprows['dirty']['reasons']}:
        failures.append('注入不干净的空白应维持 BLANK N/A：%s' % eprows['dirty']['reasons'])
    eps = gate(epcfg)['summary']
    if eps.get('consistentBlank') != 1 or eps.get('lowInfoDisclosed') != 0:
        failures.append('空态/低信息披露计数不符：%r' % eps)
    # 空态政策未开启（缺省）→ 维持旧口径（blank N/A）
    if gate(dict(base, states=[epcfg['states'][0]]))['rows'][0]['verdict'] != 'N/A':
        failures.append('空态政策未声明时 blank 维持旧口径 N/A')
    # ---- [兜底特赦] 声明 fallbackStates：仅声明的兜底 / 空态双端空白计一致；采集清单判定的空白计入 ----
    fbman = os.path.join(t3, 'fallback-manifest.json')
    json.dump({'rows': [{'fixtureId': 'mb', 'fixtureBound': True, 'stable': True, 'nonBlank': False}]},
              open(fbman, 'w'))
    ms = os.path.join(t3, 'ms')
    os.makedirs(os.path.join(ms, 'fixtures'), exist_ok=True)
    for fid, prov in (('fb', 'synthetic:卡片兜底分支（未匹配 contentType）'),
                      ('mb', 'synthetic:楼层空分支（空对象 {}）'),
                      ('rb', 'synthetic:store-driven（dto 正常，非兜底）'),
                      ('ns', 'frozen:正常数据')):
        json.dump({'id': fid, 'provenance': prov},
                  open(os.path.join(ms, 'fixtures', '%s.json' % fid), 'w'))
    json.dump({'id': 'ds-n', 'dataState': 'normal'},
              open(os.path.join(ms, 'fixtures', 'ds-n.json'), 'w'))
    fbcfg = dict(base, capturePhenotyping={'emptyStatePolicy': {
        'enabled': True, 'fallbackStates': ['fb', 'mb', 'rb', 'ns', 'ds-n']}})
    fbcfg['dataContract'] = {'mockSet': ms}
    fbcfg['captureManifests'] = {'source': fbman, 'target': fbman}
    fbcfg['states'] = [
        epcfg['states'][1],                                                   # bbb：双端空白，未声明
        {'state': 'fb', 'fixtureId': 'fb', 'kind': 'static',
         'source': {'png': paths['blank']}, 'target': {'png': paths['blank']},
         'evidence': {'source': {'fixtureBound': True}, 'target': {'fixtureBound': True}}},
        {'state': 'mb', 'fixtureId': 'mb', 'kind': 'static',                  # 像素不空白、采集判定空白
         'source': {'png': paths['rich_s']}, 'target': {'png': paths['rich_t2']},
         'evidence': {'source': {'fixtureBound': True}, 'target': {'fixtureBound': True}}}]
    fbdoc = gate(fbcfg)
    fbrows = {r['state']: r for r in fbdoc['rows']}
    for st in ('fb', 'mb'):
        if fbrows[st]['verdict'] != 'N/A' or fbrows[st]['reasons'] != [
                {'code': 'BOTH_BLANK_CONSISTENT', 'label': REASON_LABEL['BOTH_BLANK_CONSISTENT']}] \
                or fbrows[st]['disclosures'].get('fallbackState') is not True:
            failures.append('声明的兜底状态双端空白应计一致并披露：%s' % fbrows[st])
    if {x['code'] for x in fbrows['bbb']['reasons']} != {'SOURCE_BLANK', 'TARGET_BLANK'} or \
            fbrows['bbb']['disclosures'].get('blankSemantics') != 'blank-vs-blank-undeclared':
        failures.append('声明兜底清单后，未声明的双端空白不应计一致：%s' % fbrows['bbb']['reasons'])
    # 无证据的兜底声明被拒绝：rb（provenance 无兜底标记）、ns（无标记）、ds-n（dataState=normal）
    fbthr = fbdoc['thresholds']['emptyStatePolicy']
    if {x['id'] for x in fbthr['rejectedFallbackStates']} != {'rb', 'ns', 'ds-n'}:
        failures.append('兜底声明证据核验不符：%r' % fbthr['rejectedFallbackStates'])
    if fbthr.get('fallbackStates') != ['fb', 'mb', 'rb', 'ns', 'ds-n'] \
            or sorted(fbthr.get('rejectedFallbackStates') and [x['id'] for x in fbthr['rejectedFallbackStates']]) != ['ds-n', 'ns', 'rb']:
        failures.append('兜底声明回执不完整：%r' % fbthr)
    if fbdoc['summary'].get('fallbackConsistent') != 2 or fbdoc['summary'].get('consistentBlank') != 2 \
            or fbdoc['na'] != ['bbb', 'fb', 'mb'] or fbdoc['scored'] != []:
        failures.append('兜底特赦计数不符：一致项不进可比对均值：%r' % fbdoc['summary'])

    # ---- [外来窗口覆盖] 应用节点缺席 + 外来窗口节点在 → N/A；混合只披露；未声明包名不判 ----
    t5 = tempfile.mkdtemp(prefix='cmp-fw-')
    os.makedirs(os.path.join(t5, 's'), exist_ok=True)
    os.makedirs(os.path.join(t5, 't'), exist_ok=True)
    app_xml = ('<hierarchy><node package="com.example.app" class="android.view.View" '
               'bounds="[0,0][120,240]" text=""/></hierarchy>')
    # covered：源端树只有 systemui 节点；mixed：目标端树里应用 + 桌面节点并存
    open(os.path.join(t5, 's', 'covered.xml'), 'w').write(
        '<hierarchy><node package="com.android.systemui" class="android.view.View" '
        'bounds="[0,0][120,240]" text=""/></hierarchy>')
    open(os.path.join(t5, 't', 'covered.xml'), 'w').write(app_xml)
    open(os.path.join(t5, 's', 'mixed.xml'), 'w').write(app_xml)
    open(os.path.join(t5, 't', 'mixed.xml'), 'w').write(
        '<hierarchy><node package="com.example.app" class="android.view.View" '
        'bounds="[0,0][120,240]" text=""/><node package="com.google.android.apps.nexuslauncher" '
        'class="android.view.View" bounds="[0,0][40,40]" text=""/></hierarchy>')
    fwcfg = dict(base)
    fwcfg['roots'] = {'source': os.path.join(t5, 's'), 'target': os.path.join(t5, 't')}
    fwcfg['foreignWindowPolicy'] = {'appPackages': ['com.example.app']}
    fwcfg['states'] = [
        {'state': 'covered', 'fixtureId': 'covered', 'kind': 'static',
         'source': {'png': paths['rich_s']}, 'target': {'png': paths['rich_t']},
         'evidence': {'source': {'fixtureBound': True}, 'target': {'fixtureBound': True}}},
        {'state': 'mixed', 'fixtureId': 'mixed', 'kind': 'static',
         'source': {'png': paths['rich_s']}, 'target': {'png': paths['rich_t2']},
         'evidence': {'source': {'fixtureBound': True}, 'target': {'fixtureBound': True}}}]
    fwr = {r['state']: r for r in gate(fwcfg)['rows']}
    if 'SOURCE_FOREIGN_WINDOW' not in {x['code'] for x in fwr['covered']['reasons']} \
            or fwr['covered']['disclosures'].get('foreignWindows') != {'SOURCE': ['com.android.systemui']}:
        failures.append('被外来窗口覆盖的一端应记 *_FOREIGN_WINDOW：%s/%s'
                        % (fwr['covered']['reasons'], fwr['covered'].get('disclosures')))
    if fwr['mixed']['verdict'] != 'COMPARABLE' \
            or 'foreignWindows' not in fwr['mixed']['disclosures']:
        failures.append('混合树只披露不改判：%s/%s' % (fwr['mixed']['verdict'], fwr['mixed'].get('disclosures')))
    fw2 = dict(base)
    fw2['roots'] = fwcfg['roots']
    fw2['states'] = [fwcfg['states'][0]]
    if 'SOURCE_FOREIGN_WINDOW' in {x['code'] for x in gate(fw2)['rows'][0]['reasons']}:
        failures.append('未声明 appPackages 时不应判外来窗口覆盖')


    # ---- 页面态自动派生 kind=page（走冻结回放，无绑定回执）→ 不因 BINDING_MISSING 误判 N/A ----
    pman = os.path.join(t3, 'page-manifest.json')
    json.dump({'rows': [{'fixtureId': 'pg', 'unit': 'page', 'stable': True}]}, open(pman, 'w'))
    pcfg = dict(base)
    pcfg.pop('states', None)
    pcfg['captureManifests'] = {'source': pman, 'target': pman}
    pcfg['roots'] = {'source': tmp, 'target': tmp}
    pcfg['deriveAfter'] = False
    _png(os.path.join(tmp, 'pg.png'), 'rich')
    prow = gate(pcfg)['rows'][0]
    if prow['kind'] != 'page' or prow['verdict'] != 'COMPARABLE':
        failures.append('页面态应自动派生 kind=page 且 COMPARABLE（无绑定门槛）：%s/%s'
                        % (prow['kind'], prow['reasons']))

    # 边界：minColors 下调后 low 应变 COMPARABLE
    relaxed = dict(base)
    relaxed['minColors'] = 1000
    if {r['state']: r['verdict'] for r in gate(relaxed)['rows']}['low'] != 'COMPARABLE':
        failures.append('minColors 边界未生效')
    # BLOCKED：无状态
    if gate({'states': []})['verdict'] != 'BLOCKED':
        failures.append('空状态未 BLOCKED')

    # ---- 自动派生 #after 态（interaction manifest + mock-set/after 身份对账） ----
    t2 = tempfile.mkdtemp(prefix='cmp-after-')
    for end in ('source', 'target'):
        d = os.path.join(t2, 'ends', end)
        os.makedirs(d, exist_ok=True)
        _png(os.path.join(d, 'fx1.png'), 'rich')
        _png(os.path.join(d, 'fx1#after.png'), 'rich')
        json.dump({'rows': [{'fixtureId': 'fx1', 'fixtureBound': True}]},
                  open(os.path.join(d, 'capture-manifest.json'), 'w'))
        idir = os.path.join(t2, 'ends', 'interaction')
        os.makedirs(idir, exist_ok=True)
        json.dump({'rows': [{'fixtureId': 'fx1', 'fourImages': True,
                             'afterInputSha256s': ['a' * 64]}]},
                  open(os.path.join(idir, 'capture-manifest-%s.json' % end), 'w'))
    adir = os.path.join(t2, 'mock-set', 'after')
    os.makedirs(adir, exist_ok=True)
    acfg = {'roots': {'source': os.path.join(t2, 'ends', 'source'),
                      'target': os.path.join(t2, 'ends', 'target')},
            'minColors': 3000, 'minStd': 12,
            'captureManifests': {e: os.path.join(t2, 'ends', e, 'capture-manifest.json')
                                 for e in ('source', 'target')},
            'afterDir': adir}
    json.dump({'id': 'fx1#after', 'afterInputSha256': 'a' * 64},
              open(os.path.join(adir, 'fx1.json'), 'w'))
    doc2 = gate(acfg)
    by2 = {r['state']: r for r in doc2['rows']}
    if 'fx1#after' not in by2:
        failures.append('#after 未自动派生：%s' % list(by2))
    elif by2['fx1#after']['verdict'] != 'COMPARABLE':
        failures.append('#after 身份一致应 COMPARABLE，实际 %s' % by2['fx1#after']['reasons'])
    # 篡改期望身份 → AFTER_IDENTITY_MISMATCH
    json.dump({'id': 'fx1#after', 'afterInputSha256': 'b' * 64},
              open(os.path.join(adir, 'fx1.json'), 'w'))
    doc3 = gate(acfg)
    by3 = {r['state']: r for r in doc3['rows']}
    codes3 = {x['code'] for x in (by3.get('fx1#after') or {}).get('reasons', [])}
    if 'AFTER_IDENTITY_MISMATCH' not in codes3:
        failures.append('#after 身份漂移未拦截：%s' % codes3)

    if failures:
        print('SELF-TEST FAILED')
        for f in failures:
            print(' -', f)
        return 1
    # ---- 整图回退分支：bands 存在时 std/colors 判定用带内区域（状态栏不混入） ----
    try:
        _crop_ff = {'mode': 'full-frame', 'reason': 'subject-blank-one-end',
                    'ends': {}, 'areaRatio': 1.0,
                    'bands': {'source': [60, 240], 'target': [60, 240]}}
        _e = {'state': 'bandx', 'fixtureId': 'bandx', 'kind': 'static'}
        _cfg_ff = {'minStd': 12, 'blankMinStd': 8, 'blankMinColors': 1000,
                   'crop': {'cropTo': 'subject-bbox'}}
        _side_s = _side(_e, 'source', {'source': tmp, 'target': tmp}, 's', {},
                        _crop_ff, _cfg_ff)
        _ok_band = ((_side_s.get('statusBarExcluded') or {}).get('band') == [60, 240]
                    and _side_s.get('std') is not None
                    and _side_s.get('std') != _side_s.get('fullStd'))
        if not _ok_band:
            failures.append('整图回退未按内容带裁剪：%r' % {k: _side_s.get(k) for k in
                                                           ('std', 'fullStd', 'statusBarExcluded')})
    except Exception as _e:
        failures.append('整图回退内容带裁剪用例异常：%s' % _e)

    # ---- 裁剪顺序：先以双端共同内容带（同一区间）剔状态栏，再按主体框四边定界 ----
    try:
        import eval_lib as _EL2
        import live_capture_lib as LC
        _img = np.asarray(Image.open(paths['rich_s']).convert('RGB'), dtype=float)
        _bands = {'source': [20, 240], 'target': [60, 240]}      # 两端内容带不一致
        _cb = _EL2.bands_intersection(_bands)
        _c = {'mode': 'subject-bbox', 'ends': {'source': {'box': {'x': 0, 'y': 20, 'w': 120, 'h': 220}},
                                               'target': {'box': {'x': 0, 'y': 60, 'w': 120, 'h': 180}}},
              'bands': _bands, 'contentBand': _cb, 'areaRatio': 1.0}
        _cands = _EL2.score_candidates(_img, _img, _c, {'normalization': {'crop': {'scoreAlign': 'own'}}})
        _bx = _cands[0]['meta']['boxes']
        # 两端比较区间的纵向范围都落在共同内容带内（同一区间剔除状态栏）
        _lo = min(b['y'] for b in _bx)
        _hi = max(b['y'] + b['h'] for b in _bx)
        if not (_cb == [60, 240] and _lo >= 60 and _hi <= 240 and len(_cands) == 1):
            failures.append('own 口径未按双端共同内容带剔状态栏：%r' % (_bx,))
        if _EL2.band_mismatch(_bands) is not True or _EL2.band_mismatch(
                {'source': [60, 240], 'target': [60, 240]}) is not False:
            failures.append('bandMismatch 披露不符')
        _sb = LC.subject_box(paths['rich_s'], None, None, LC.DEFAULTS, band=_cb)
        if _sb.get('band') != [60, 240] or (_sb.get('box') or {}).get('y', 0) < 60:
            failures.append('subject_box 未落在共同内容带内：%r %r' % (_sb.get('band'), _sb.get('box')))
    except Exception as _e:
        failures.append('裁剪顺序用例异常：%s' % _e)

    print('SELF-TEST PASS（干净态可计分 + 8 类不可比/缺证 N/A + 阈值边界 + 主体裁剪/面积阈值 + '
          '动画未同步拦截 + 稳定干净渲染回执拦截闪屏 + 空状态 BLOCKED + #after 自动派生/身份对账）')
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config')
    ap.add_argument('--out', default='receipts/comparability-gate.json')
    ap.add_argument('--list-na', action='store_true')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()

    if args.self_test:
        return _selftest()

    cfg = {}
    if args.config:
        full = _load(args.config)
        if full.get('handoffProtocol') or 'handoffSnapshot' in (full.get('comparabilityGate') or {}):
            from handoff_evidence import verify_config
            verify_config(full)
        cfg = dict(full.get('comparabilityGate') or {})
        import capture_hook
        if capture_hook.active(full):
            root = os.path.abspath(full['run']['outputRoot'])
            cfg['roots'] = {end: os.path.join(root, end) for end in ('source', 'target')}
            entries = {s['state']: s for s in cfg.get('states') or []}
            for item in full['stateMatrix']:
                state = item['state']
                unit = item.get('unit', 'component')
                entries.setdefault(state, dict(state=state, unit=unit, fixtureId=item.get('fixtureId', state),
                                               kind='page' if unit == 'page' else 'static'))
                if item.get('interactions'):
                    entries.setdefault(state + '#after', dict(state=state + '#after', kind='after',
                                                              unit=unit, fixtureId=item.get('fixtureId', state)))
            cfg['states'] = list(entries.values())
        # [content-gate v2 / 空态语义] 策略开关在兄弟键（liveCapture.contentGatePolicy、
        # capturePhenotyping.emptyStatePolicy）：与本门禁共用同一开关位置（采集侧
        # wait_stable 与门内判定同口径），随 config 透传进纯函数 gate()。
        cfg.setdefault('liveCapture', full.get('liveCapture') or {})
        cfg.setdefault('capturePhenotyping', full.get('capturePhenotyping') or {})
        # dataContract.mockSet（夹具文档）随 config 透传：兜底声明的证据核验要读 mock-set 夹具
        cfg.setdefault('dataContract', full.get('dataContract') or {})
        base = os.path.dirname(os.path.abspath(args.config))
        roots = cfg.get('roots') or {}
        cfg['roots'] = {k: (v if os.path.isabs(v) else os.path.join(base, v))
                        for k, v in roots.items()} or cfg.get('roots')
        _dc = cfg.get('dataContract') or {}
        if _dc.get('mockSet') and not os.path.isabs(_dc['mockSet']):
            _dc['mockSet'] = os.path.join(base, _dc['mockSet'])
        mans = cfg.get('captureManifests') or {}
        cfg['captureManifests'] = {k: (v if os.path.isabs(v) else os.path.join(base, v))
                                   for k, v in mans.items()}
        imans = cfg.get('interactionManifests') or {}
        cfg['interactionManifests'] = {k: (v if os.path.isabs(v) else os.path.join(base, v))
                                       for k, v in imans.items()} or None
        if cfg.get('afterDir') and not os.path.isabs(cfg['afterDir']):
            cfg['afterDir'] = os.path.join(base, cfg['afterDir'])
    else:
        print('需要 --config 或 --self-test', file=sys.stderr)
        return 1

    if not cfg.get('enabled', True):
        doc = {'contract': 'comparability-gate.md', 'verdict': 'WAIVED',
               'reason': 'comparabilityGate.enabled=false（可审计豁免）'}
        _write(args.out, doc)
        print(json.dumps(doc, ensure_ascii=False))
        return 0

    doc = gate(cfg)
    _write(args.out, doc)
    out = {'verdict': doc['verdict'], 'summary': doc.get('summary')}
    if args.list_na:
        out['na'] = doc.get('na')
    print(json.dumps(out, ensure_ascii=False))
    return 0 if doc['verdict'] == 'PASS' else 2


if __name__ == '__main__':
    sys.exit(main())
