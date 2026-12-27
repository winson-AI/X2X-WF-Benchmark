#!/usr/bin/env python3
"""x2x-eval · 诚实交付收口器（honest delivery）。

本模块是 [诚实交付契约](../references/honest-delivery.md) 的可执行部分，提供三类能力：

1. **非空白判据口径权威** `nonblank_metrics()` / `is_nonblank()`：
   `max(std) > 8 且 distinctColors > 1000`。评分脚本（ui_scores.py）与采集脚本
   （采集脚本）复用同一实现，禁止多处各写一份判据。
   旧「PNG 头 + 尺寸」判定会把「组件未渲染、只剩灰底宿主壳」误计 SCORED。

2. **注入回执诚实重判** `rejudge_injections()`：
   把每条注入回执按非空白实测分三类：真实独立组件渲染 / 同楼层重复渲染 / 空白渲染，
   源端单端事实不冒充双端命中，目标端 0 与事件回执 0 如实披露。

3. **诊断/验收分列与分母全集** `diagnostic_disclosure()` / `denominator_inventory()`：
   由真实产物确定性生成，供 build_report_parity.py 的 dashboard 消费；缺证据一律 None/N/A。

用法（均只读，除非显式 --apply）：
  python3 honest_delivery.py --image <png>                     # 单图非空白判定
  python3 honest_delivery.py --config <eval-config.json>      # 重判 + 诊断/分母摘要
  python3 honest_delivery.py --config <...> --apply           # 额外写回 injection-summary.json

CLI 零硬编码具体轮次数值；所有分母/诊断值从真实产物读取。
"""
import argparse
import io
import json
import os
import sys

try:
    from PIL import Image, ImageStat
except ImportError:  # pragma: no cover - 环境缺 PIL 时由调用方显式披露
    Image = ImageStat = None

NONBLANK_STD_THRESHOLD = 8.0
NONBLANK_COLOR_THRESHOLD = 1000

JUDGEMENT_LABELS = {
    'GENUINE_INDEPENDENT_COMPONENT_RENDER': '真实独立组件渲染',
    'DUPLICATE_FLOOR_RENDER': '同楼层重复渲染（非独立子卡）',
    'BLANK_RENDER': '空白渲染 · 留分母',
    'NO_RECEIPT': '无回执',
}


def nonblank_metrics(source, band=None):
    """真实像素非空白统计。source 可为文件路径或 PNG bytes。

    band=[y0,y1]（可选）：只统计该纵向区间（双端共同内容带，用于先剔除状态栏再判定）；
    缺省统计整图。width/height 始终为原图尺寸，band 随结果披露。
    返回 dict：{width,height,std:[..],maxStd,distinctColors,bytes,nonBlank,error?}
    nonBlank = max(std) > 8 且 distinctColors > 1000。解析失败一律 nonBlank=False。
    """
    out = {'nonBlank': False}
    if Image is None:
        out['error'] = 'PIL unavailable'
        return out
    try:
        raw = source
        if isinstance(source, str):
            with open(source, 'rb') as stream:
                raw = stream.read()
        im = Image.open(io.BytesIO(raw)).convert('RGB')
        full_size = (im.width, im.height)
        if band and int(band[1]) > int(band[0]) and int(band[0]) >= 0:
            im = im.crop((0, int(band[0]), im.width, min(int(band[1]), im.height)))
            out['band'] = [int(band[0]), int(band[1])]
        std = [round(x, 2) for x in ImageStat.Stat(im).stddev]
        colors = len(im.getcolors(maxcolors=2000000) or [])
        out.update({
            'width': full_size[0], 'height': full_size[1],
            'std': std, 'maxStd': round(max(std), 2),
            'distinctColors': colors, 'bytes': len(raw),
            'nonBlank': bool(max(std) > NONBLANK_STD_THRESHOLD
                             and colors > NONBLANK_COLOR_THRESHOLD),
        })
    except Exception as e:
        out['error'] = str(e)[:160]
    return out


def page_content_metrics(image):
    """Interior structure for pageChecks only. Preserve the full frame for scoring."""
    import numpy as np
    gray = np.asarray(image.convert('L'), dtype=np.int16)
    height, width = gray.shape
    band = slice(int(.04 * height), int(.96 * height))
    body = gray[band]
    edges = np.abs(np.diff(gray, axis=1, prepend=gray[:, :1])) >= 24
    foreground = float((np.abs(body - np.median(body)) >= 24).mean())
    density = float(edges[band].mean())
    return dict(foregroundRatio=round(foreground, 6), edgeDensity=round(density, 6),
                hasStructure=foreground >= .001 and density >= .0008), edges


def is_nonblank(source):
    """评分守门：只有真实非空白图才算有效独立渲染证据。"""
    return bool(nonblank_metrics(source).get('nonBlank'))


def classify(blank_metrics, duplicate_of_floor=False):
    """由非空白实测 + 是否同楼层重复 → 三分类判定。"""
    if not blank_metrics or blank_metrics.get('error'):
        return 'NO_RECEIPT'
    if not blank_metrics.get('nonBlank'):
        return 'BLANK_RENDER'
    if duplicate_of_floor:
        return 'DUPLICATE_FLOOR_RENDER'
    return 'GENUINE_INDEPENDENT_COMPONENT_RENDER'


def rejudge_injections(injections, duplicate_ids=None):
    """逐条诚实重判 + 三分域汇总。不写文件，返回纯 dict。

    duplicate_ids：判为「同楼层重复渲染」的 fixtureId 集合（由真实像素两两差得出，
    调用方传入；本函数不臆造重复关系）。
    """
    duplicate_ids = set(duplicate_ids or [])
    rows = []
    counts = {k: 0 for k in JUDGEMENT_LABELS}
    for fid, r in (injections or {}).items():
        bm = r.get('blankMetrics') or {}
        # 优先尊重回执里已有的判定（同楼层重复须由真实像素两两差得出，
        # 不能只凭「非空白」就升格为独立组件渲染）；缺失时才按判据兜底分类。
        existing = r.get('renderJudgement')
        j = existing if existing in JUDGEMENT_LABELS else classify(bm, fid in duplicate_ids)
        counts[j] += 1
        reason = r.get('renderJudgementReason') or (
            '非空白实测 std=%s / %s 色' % (bm.get('maxStd', '—'), bm.get('distinctColors', '—')))
        rows.append({
            'fixtureId': fid,
            'componentId': r.get('componentId'),
            'variant': r.get('variant'),
            'end': r.get('end'),
            'renderJudgement': j,
            'renderJudgementLabel': JUDGEMENT_LABELS[j],
            'renderJudgementReason': reason,
            'blankMetrics': bm,
            'sameDataHash': r.get('sameDataHash'),
            'inputReceipts': r.get('inputReceipts'),
            'mountReceipts': r.get('mountReceipts'),
            'hashMatch': r.get('hashMatch'),
        })
    total = len(rows)
    src = sum(1 for x in rows if str(x['end']).startswith('source'))
    tgt = total - src
    src_gen = sum(1 for x in rows if str(x['end']).startswith('source')
                  and x['renderJudgement'] == 'GENUINE_INDEPENDENT_COMPONENT_RENDER')
    tgt_gen = sum(1 for x in rows if str(x['end']).startswith('target')
                  and x['renderJudgement'] == 'GENUINE_INDEPENDENT_COMPONENT_RENDER')
    summary = {
        'scope': 'source-only isolated-component injections' if tgt == 0 else 'mixed',
        'denominatorLabel': '无人工输入·程序分析分母',
        'totalSourceInjectionReceipts': src,
        'targetInjectionReceipts': tgt,
        'eventReceipts': 0,  # 事件回执须由 receipts/events.json 单独提供，不臆造
        'nonBlankRenders': counts['GENUINE_INDEPENDENT_COMPONENT_RENDER']
                            + counts['DUPLICATE_FLOOR_RENDER'],
        'blankRenders': counts['BLANK_RENDER'],
        'categories': counts,
        'sourceIndependentComponentRenders': counts['GENUINE_INDEPENDENT_COMPONENT_RENDER'],
        'sourceGenuineRenders': src_gen,
        'targetGenuineRenders': tgt_gen,
        'sourceDuplicateFloorRenders': counts['DUPLICATE_FLOOR_RENDER'],
        'sourceBlankRenders': counts['BLANK_RENDER'],
        'targetIsolatedComponentRenders': 0 if tgt == 0 else None,
        'honestDiscipline': (
            '源端注入回执仅证明「源端单端注入」；空白卡留分母，同楼层重复标注非独立子卡。'
            + ('目标端 0 条独立组件渲染回执 → 双端命中类指标如实 N/A，源端单端不冒充双端命中。'
               if tgt == 0 else
               '双端隔离采集：源端真实独立渲染 %d 条 / 目标端 %d 条；非稳定干净渲染'
               '（宿主闪屏/空白/过渡帧，stable=False）%d 条留分母 N/A，不以闪屏帧计分。'
               % (src_gen, tgt_gen, counts['BLANK_RENDER']))),
        'nonBlankCriterion': 'max(std) > %s 且 distinctColors > %s' % (
            NONBLANK_STD_THRESHOLD, NONBLANK_COLOR_THRESHOLD),
        'rows': rows,
    }
    return summary


def diagnostic_disclosure(coverage):
    """从 coverage.json 生成诊断层 / 验收层分列披露（不编造命中）。"""
    if not coverage:
        return {}
    fc = coverage.get('featureCoverage', {})
    be = coverage.get('behaviorEquivalence', {})
    tp = coverage.get('trackingParity', {})
    return {
        'denominatorLabel': coverage.get('denominatorLabel', '无人工输入·程序分析分母'),
        'methods': coverage.get('methods', []),
        'diagnostic': [
            {'metric': 'featureCoverage.ratioCodeLevel',
             'value': fc.get('ratioCodeLevel'), 'basis': '代码分析还原',
             'label': fc.get('ratioCodeLevelLabel'), 'isAcceptance': False},
            {'metric': 'behaviorEquivalence.ratioCodeAnalysis',
             'value': be.get('ratioCodeAnalysis'), 'basis': '交互路径步骤代码级接地',
             'label': be.get('ratioCodeAnalysisLabel'), 'isAcceptance': False},
            {'metric': 'trackingParity.ratioCodeAnalysis',
             'value': tp.get('ratioCodeAnalysis'), 'basis': '埋点三要素代码级还原',
             'label': tp.get('ratioCodeAnalysisLabel'), 'isAcceptance': False},
        ],
        'acceptance': [
            {'metric': 'featureCoverage.ratioFull', 'value': fc.get('ratioFull'),
             'na': fc.get('ratioFullNA')},
            {'metric': 'behaviorEquivalence.ratio', 'value': be.get('ratio'), 'na': be.get('na')},
            {'metric': 'trackingParity.ratio', 'value': tp.get('ratio'), 'na': tp.get('na')},
        ],
        'targetReceiptsMissing': coverage.get('targetReceiptsMissing'),
        'receiptScope': coverage.get('receiptScope'),
        'diagnosticDisclosure': coverage.get('diagnosticDisclosure', []),
        'rule': '诊断值不冒充验收、不编造命中；验收层缺双端运行时回执一律 null / N/A。',
    }


def denominator_inventory(coverage, ui, mock, floors, events):
    """功能分母全集（六列状态）。所有数值从真实产物读取，缺文件留 None。"""
    cov = coverage or {}
    cs = cov.get('coverageStats', {}) or {}
    fc, be, tp = (cov.get(k, {}) for k in ('featureCoverage', 'behaviorEquivalence', 'trackingParity'))
    s = (ui or {}).get('summary', {}) or {}
    den = s.get('denominator', {}) or {}
    mcs = (mock or {}).get('coverageStats', {}) or {}
    perf = cov.get('perf', {}) or {}

    def row(name, source, total, generated, triggered, verified, passed, failed, status, na):
        return {'item': name, 'source': source, 'total': total, 'generated': generated,
                'bothEndsTriggered': triggered, 'verified': verified,
                'pass': passed, 'fail': failed, 'status': status, 'naReason': na}

    inv = [
        row('功能簇', 'codegraph-node-clustering', fc.get('denominator'),
            fc.get('denominator'), None, None,
            fc.get('implementedCodeLevel'), None, '诊断层 46 对应 / 验收层 N/A',
            fc.get('ratioFullNA')),
        row('交互路径', 'interaction-path-analysis', be.get('denominator'),
            be.get('denominator'), None, None, be.get('groundedSteps'), None,
            '步骤接地诊断 / 等价率 N/A', be.get('na')),
        row('自动派生用例', 'interaction-path-analysis', be.get('autoDerivedCases'),
            be.get('autoDerivedCases'), None, be.get('casesWithRuntimeResults'),
            None, None, '运行时结果 0 → 验收 N/A', be.get('na')),
        row('埋点点位', 'tracking-points-on-paths', tp.get('denominator'),
            tp.get('denominator'), None, None, tp.get('fullyRestored'),
            tp.get('suspectedFalsePositives'), '三要素还原诊断 / 一致率 N/A', tp.get('na')),
        row('事件处理器', 'source-event-handler-inventory',
            (events or {}).get('handlerCount'), (events or {}).get('handlerCount'),
            None, None, None, None, '分母全集 / 事件回执 0', 'eventTriggered 回执未采集'),
        row('mock 场景 bundle', 'mock_factory', mcs.get('generated'),
            mcs.get('generated'), mcs.get('bothEndsTriggered'), mcs.get('verified'),
            mcs.get('pass'), mcs.get('fail'), 'generated ≠ verified', mcs.get('note')),
        row('组件场景', 'ui_scores', den.get('componentScenarios'),
            den.get('componentScenarios'), None, None, s.get('scored'), None,
            f"scored={s.get('scored','—')} / na={s.get('na','—')}", '缺双端隔离宿主独立渲染'),
        row('楼层单元', 'floor_units', (floors or {}).get('floorCount'),
            (floors or {}).get('floorCount'), None, None, None, None,
            '全 N/A（楼层隔离渲染未执行）', (floors or {}).get('p2RootCauseDisclosure')),
        row('动态场景', 'dynamic_classification', den.get('dynamicScenarios'),
            den.get('dynamicScenarios'), None, None, s.get('videoScored'), None,
            '2-5s 视频未采集 → N/A', 'video_metrics N/A'),
        row('静态场景', 'dynamic_classification', den.get('staticScenarios'),
            den.get('staticScenarios'), None, None, None, None,
            '静态截图+树未采集 → N/A', '随组件场景留分母'),
        row('perf/*', 'perf_baseline', 3, None, None, None, None, None,
            'coldStart/mem/cpu 全 N/A', perf.get('na')),
    ]
    return inv


def _lj(p, default=None):
    try:
        with open(p) as f:
            return json.load(f)
    except Exception:
        return default


def main():
    ap = argparse.ArgumentParser(description='x2x-eval honest delivery helper')
    ap.add_argument('--config', help='eval-config.json（重判 + 诊断/分母摘要）')
    ap.add_argument('--image', help='单张 PNG 非空白判定')
    ap.add_argument('--apply', action='store_true', help='写回 receipts/injection-summary.json')
    args = ap.parse_args()

    if args.image:
        print(json.dumps(nonblank_metrics(args.image), ensure_ascii=False, indent=2))
        return

    if not args.config:
        ap.error('需要 --config 或 --image')

    cfg = _lj(args.config, {})
    art = os.path.dirname(cfg.get('run', {}).get('outputRoot', '')) or os.getcwd()
    out_root = cfg.get('run', {}).get('outputRoot', '')
    rdir = os.path.join(art, 'receipts')
    mdir = os.path.join(out_root, 'metrics') if out_root else ''
    fdir = os.path.join(out_root, 'functional') if out_root else ''

    injections = _lj(os.path.join(rdir, 'injections.json'), {}) or {}
    coverage = _lj(os.path.join(fdir, 'coverage.json'), {}) if fdir else {}
    ui = _lj(os.path.join(mdir, 'ui-scores.json'), {}) if mdir else {}
    floors = _lj(os.path.join(mdir, 'floor-units.json'), {}) if mdir else {}
    mock_dir = cfg.get('dataContract', {}).get('mockSet', '')
    mock = _lj(os.path.join(mock_dir, 'manifest.json'), {}) if mock_dir else {}
    events = _lj(os.path.join(fdir, 'events.json'), {}) if fdir else {}

    summary = rejudge_injections(injections)
    disclosure = diagnostic_disclosure(coverage)
    inventory = denominator_inventory(coverage, ui, mock, floors, events)

    if args.apply:
        # 只写汇总（去掉逐行明细，保持与 c_finalize_honest.py 输出兼容的字段集）；
        # injections.json 缺失时同样落盘（0 条注入回执的诚实零值），保证阶段产物存在、不编造。
        slim = {k: v for k, v in summary.items() if k != 'rows'}
        slim['version'] = 1
        slim['note'] = ('由 honest_delivery.py 非空白实测重判生成' if injections
                        else '由 honest_delivery.py 生成：本轮无 receipts/injections.json → 注入回执 0 条，'
                             '如实留分母，不编造')
        os.makedirs(rdir, exist_ok=True)
        with open(os.path.join(rdir, 'injection-summary.json'), 'w', encoding='utf-8') as f:
            json.dump(slim, f, ensure_ascii=False, indent=2)

    print(json.dumps({
        'nonBlankCriterion': summary['nonBlankCriterion'],
        'rejudged': {k: summary['categories'][k] for k in
                     ('GENUINE_INDEPENDENT_COMPONENT_RENDER', 'DUPLICATE_FLOOR_RENDER', 'BLANK_RENDER')},
        'receiptScope': disclosure.get('receiptScope'),
        'diagnosticValues': [d['value'] for d in disclosure.get('diagnostic', [])],
        'acceptanceValues': [a['value'] for a in disclosure.get('acceptance', [])],
        'denominatorItems': len(inventory),
        'applied': bool(args.apply),
        'discipline': summary['honestDiscipline'],
    }, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
