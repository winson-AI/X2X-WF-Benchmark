#!/usr/bin/env python3
"""x2x-eval · 评估意图路由（UI / 功能 / 代码质量 / 综合）。

把用户的评估意图**准确映射**到唯一的评估范围（scope），并据此启动正确的评估内容：

  · `ui`         只评 UI 还原度（视觉/结构/布局/像素/交互后状态）
  · `functional` 只评功能还原度（功能点/用例/埋点/行为等价）
  · `code-quality` 只评代码质量与性能（独立诊断维度，单报告）
  · `full`       综合评估（UI + 功能 + 代码质量 + 汇总，四份报告默认齐出，
                 各维度独立、互不加权）

为什么需要它：
  「UI 还原度」「功能还原度」「代码质量」「综合评估」是四种不同的作业，分母、前置、脚本与报告都不同。
  把综合评估误跑成 UI-only，会漏掉功能分母；把 UI-only 误跑成综合，会用功能分冒充 UI 还原度。
  本脚本把意图判定、范围声明、阶段计划与产物核验收敛为可机检的契约（R1–R9），
  避免靠临场理解决定「评什么」。

用法：
  # 1) 只分类意图（不落盘），用于开工前确认范围
  python3 eval_intent_router.py --intent "UI 还原度和功能还原度都要，做综合评估"

  # 2) 计划阶段：校验 run.evaluationScope 与意图一致，产出计划/可执行 round 配置
  python3 eval_intent_router.py --config eval-config.json --phase plan \
      --out receipts/eval-intent-plan.json --emit-round eval-round.json

  # 3) 从已有证据套用模板并自动核验
  python3 eval_intent_router.py --config eval-config.json --phase report

  # 4) 核验阶段：按范围检查必需产物与维度隔离
  python3 eval_intent_router.py --config eval-config.json --phase verify \
      --out receipts/eval-intent-verify.json

  python3 eval_intent_router.py --self-test

退出码：0=PASS / 2=BLOCKED / 1=运行错误。
契约见 references/eval-intent-routing.md。
"""
import argparse
import hashlib
import json
import os
import re
import sys

import external_inputs as inputs
import report_templates as html

HERE = os.path.dirname(os.path.abspath(__file__))
SCOPES = ('ui', 'functional', 'full', 'code-quality')
SCOPE_LABEL = {'ui': 'UI 还原度', 'functional': '功能还原度',
               'full': '综合评估（UI + 功能 + 代码质量 + 汇总）',
               'code-quality': '代码质量与性能（独立维度）'}

QUESTION = '请选择评估范围：UI 还原度、功能还原度、代码质量与性能，还是综合评估（含三个维度）？'

# 关键词（compact：去空白后匹配，避免「UI 还原」被空格切断）
UI_KW = ['ui', '界面', '视觉', '像素', '截图', '布局', '样式', '页面还原', '视觉还原']
FN_KW = ['功能', '功能点', '用例', '埋点', '行为等价', 'feature', 'functional', '功能覆盖']
CQ_KW = ['代码质量', '代码健康', '技术债', '可维护性', '复杂度', '重复代码', '死代码',
         '依赖环', '代码坏味', 'codequality', 'code quality', 'maintainability', 'techdebt', '性能', '内存占用', '启动耗时', 'code-quality', 'performance']
FULL_KW = ['综合', '全面', '整体', '完整评估', '都要', '两者', '两个维度', '全维度',
           'ui+功能', 'ui和功能', '功能和ui', '功能+ui', 'both', 'full']
GENERIC_KW = ['还原度', 'parity', '迁移评估', '验收评估', '迁移效果']
ONLY_KW = ['只', '仅', '单独', '只要', '只评', '只看']
NEGATIONS = ('不要', '不评', '不评估', '不用', '无需', '跳过', '不测', '不看', '排除')


def _compact(text):
    return re.sub(r'\s+', '', str(text or '').lower())


def classify(text):
    """确定性意图分类。返回 {scope, label, matched, assumed, ambiguous, question}。"""
    # 路径和项目标识不代表评估维度，保留自然语言中的独立 UI 等词。
    raw = re.sub(r'(?<![a-z0-9])(?:[a-z]:)?[/\\][^\s，。、；\u4e00-\u9fff]+',
                 ' ', str(text or '').lower())
    # 先识别完整英文词，再合并空白，避免项目名或 build 等词中的 ui 误触发。
    raw = re.sub(r'\b(ui|functional|code-quality)-only\b', r'只评\1', raw)
    keywords = UI_KW + FN_KW + CQ_KW + FULL_KW + GENERIC_KW
    words = {k for k in keywords if k.isascii()} | {'tech', 'debt', 'code', 'quality'}
    c = _compact(re.sub(r'[a-z0-9_]+(?:-[a-z0-9_]+)*',
                        lambda m: m[0] if m[0] in words else ' ', raw))
    if not c:
        return {'scope': None, 'ambiguous': True,
                'question': QUESTION}
    ui = any(k in c for k in UI_KW)
    fn = any(k in c for k in FN_KW)
    cq = any(k in c for k in CQ_KW)
    # A combined UI score or an overall UI assessment can still concern just one dimension.
    scope_text = re.sub(r'(?:纳入|计入|并入)整体评估|综合评分(?:机制)?', '', c) if ui and not fn and not cq else c
    full = any(k in scope_text for k in FULL_KW)
    generic = any(k in c for k in GENERIC_KW)

    def excluded(keywords):
        return any(prefix + word in c for prefix in NEGATIONS for word in keywords)

    neg_fn, neg_ui, neg_cq = map(excluded, (FN_KW, UI_KW, CQ_KW))
    # 否定式生效的维度（「只评代码质量，不看界面」里的 UI 不算数）
    ui_eff, fn_eff, cq_eff = ui and not neg_ui, fn and not neg_fn, cq and not neg_cq
    only = any(k in c for k in ONLY_KW)
    matched = {'ui': ui, 'functional': fn, 'codeQuality': cq, 'negCq': neg_cq, 'full': full,
               'generic': generic, 'negFn': neg_fn, 'negUi': neg_ui, 'only': only}

    active = [key for key, enabled in [('ui', ui_eff), ('functional', fn_eff),
                                       ('code-quality', cq_eff)] if enabled]
    if ((neg_fn or neg_ui or neg_cq) and (full or len(active) != 1)) or (only and len(active) == 2):
        return {'scope': None, 'ambiguous': True, 'matched': matched, 'question': QUESTION}
    if only and len(active) == 1:
        scope, assumed = active[0], False
    elif full or len(active) > 1:
        scope, assumed = 'full', False
    elif active:
        scope, assumed = active[0], False
    elif generic:
        scope, assumed = 'full', True
    else:
        return {'scope': None, 'ambiguous': True, 'matched': matched, 'question': QUESTION}
    return {'scope': scope, 'label': SCOPE_LABEL[scope], 'matched': matched,
            'assumed': assumed, 'ambiguous': False, 'dims': {'ui': ui, 'functional': fn,
                                                             'codeQuality': cq},
            'question': QUESTION if assumed else None,
            'note': ('综合评估仅为建议，等待用户明确范围。' if assumed else None)}


def reports_for(scope, cfg=None):
    """该范围要产出/互链的报告集合（有序）。`run.reports` 只覆写文件名，不改变集合。

    综合评估默认出四份：UI + 功能 + 代码质量 + 汇总，两两互链（R5 按同一集合校验
    互链完整性）；代码质量不再以声明 codeQuality 段为前提。单独评估各出单一明细报告。"""
    if scope == 'ui':
        return ['ui']
    if scope == 'functional':
        return ['functional']
    if scope == 'code-quality':
        return ['codeQuality']
    return ['ui', 'functional', 'codeQuality', 'summary']


def _script(name):
    return os.path.join(HERE, name)


def stages_for(scope, cfg_path, out_root):
    """按范围生成 round_runner 兼容的阶段计划（argv 数组，不经 shell）。"""
    cfg_abs = os.path.abspath(cfg_path)
    out_abs = os.path.abspath(out_root)
    art = os.path.dirname(out_abs)
    try:
        with open(cfg_abs, encoding='utf-8') as stream:
            config = json.load(stream)
    except (OSError, ValueError):
        config = {}
    run = config.get('run') or {}
    ends = config.get('ends') or {}
    dest = html.paths(dict(run, outputRoot=out_abs))
    rid = str(run.get('id') or 'eval')

    def st(name, cmd, outputs, required=True, note=None):
        d = {'name': name, 'cmd': cmd, 'required': required, 'outputs': outputs}
        if note:
            d['note'] = note
        return d

    ui_stages = [
        st('s0-ui-analysis',
           ['python3', _script('ui_analysis_gate.py'), '--config', cfg_abs,
            '--out', os.path.join(out_abs, 'receipts', 'ui-analysis-gate.json')],
           ['receipts/ui-analysis-gate.json']),
        st('p1-target-source',
           ['python3', _script('target_source_gate.py'), '--config', cfg_abs,
            '--out', os.path.join(out_abs, 'receipts', 'target-source-gate.json')],
           ['receipts/target-source-gate.json']),
        st('live-capture-smoke',
           ['python3', _script('live_capture_batch.py'), '--config', cfg_abs,
            '--end', 'source', '--smoke'],
           ['receipts/live-capture-smoke.json'], required=False),
        st('live-capture-anchor-probe',
           ['python3', _script('live_capture_anchor_probe.py'), '--config', cfg_abs],
           ['receipts/anchor-selection.json'], required=False),
        st('live-capture-start-origin',
           ['python3', _script('live_capture_start_origin.py'), '--config', cfg_abs,
            '--measure'],
           ['receipts/start-origin-calibration.json'], required=False),
        st('p0-start-alignment',
           ['python3', _script('start_alignment_gate.py'), '--config', cfg_abs,
            '--out', os.path.join(out_abs, 'receipts', 'start-alignment-gate.json')],
           ['receipts/start-alignment-gate.json']),
        st('fixture-typecheck',
           ['python3', _script('fixture_typecheck.py'), '--config', cfg_abs],
           ['receipts/fixture-typecheck.json'], required=False),
        st('live-capture-preflight',
           ['python3', _script('live_capture_preflight.py'), '--config', cfg_abs, '--end', 'both'],
           ['receipts/preflight.json', 'receipts/preflight-contact-sheet.png'], required=False),
        st('live-capture-batch',
           ['python3', _script('live_capture_batch.py'), '--config', cfg_abs,
            '--end', 'source'],
           ['ends/source/capture-manifest.json'], required=False),
        st('live-capture-batch-target',
           ['python3', _script('live_capture_batch.py'), '--config', cfg_abs,
            '--end', 'target'],
           ['ends/target/capture-manifest.json'], required=False),
        st('comparability',
           ['python3', _script('comparability_gate.py'), '--config', cfg_abs,
            '--out', os.path.join(out_abs, 'receipts', 'comparability-gate.json')],
           ['receipts/comparability-gate.json']),
        st('same-data-manifest',
           ['python3', _script('same_data_manifest.py'), '--config', cfg_abs],
           ['receipts/same-data-manifest.json'],
           note='页面回放通道三方一致（冻结包↔源内嵌↔目标适配器）：与 binding-proof（fixture '
                '通道）互补；无页面态留空通过；未声明输入 SKIPPED 披露不臆造'),
        st('binding-proof',
           ['python3', _script('binding_proof.py'), '--config', cfg_abs],
           ['mock-set/binding-proof.json']),
        st('render-fidelity',
           ['python3', _script('render_fidelity.py'), '--config', cfg_abs],
           ['receipts/render-fidelity.json']),
        st('honest-delivery',
           ['python3', _script('honest_delivery.py'), '--config', cfg_abs, '--apply'],
           ['receipts/injection-summary.json']),
        st('noise-floor',
           ['python3', _script('noise_floor.py'), '--config', cfg_abs],
           ['metrics/noise-floor.json'], required=False),
        st('ui-scores', ['python3', _script('ui_scores.py'), '--config', cfg_abs],
           ['metrics/ui-scores.json']),
        st('category-metrics',
           ['python3', _script('metrics_perceptual.py'), '--config', cfg_abs],
           ['metrics/perceptual.json'],
           note='四组分类指标（category-metrics-v2：既有产物全文嵌入 + 候选指标计算）；'
                'structural/behavioral 随后（behavioral 的录屏输入按需 --video-a/b 传参）'),
        st('category-metrics-structural',
           ['python3', _script('metrics_structural.py'), '--config', cfg_abs],
           ['metrics/structural.json'], required=False),
        st('category-metrics-behavioral',
           ['python3', _script('metrics_behavioral.py'), '--config', cfg_abs],
           ['metrics/behavioral.json'], required=False),
        st('capture-qa',
           ['python3', _script('live_capture_qa.py'), '--config', cfg_abs, '--all'],
           ['receipts/capture-audit.json', 'receipts/pixel-determinism-check.json',
            'receipts/retake-plan.json'], required=False),
        st('report-ui',
           ['python3', _script('build_report_ui.py'), '--config', cfg_abs, '--out', dest['ui']],
           [dest['ui'], 'receipts/report-ui.json']),
        st('claim-gate',
           ['python3', _script('eval_claim_gate.py'), '--config', cfg_abs,
            '--report', dest['ui'],
            '--receipt', 'receipts/render-fidelity.json',
            '--out', 'receipts/eval-claim-gate.json'],
           ['receipts/eval-claim-gate.json'], required=False),
    ]
    fn_stages = [
        st('static-alignment',
           ['python3', _script('static_alignment_round.py'),
            '--round', rid, '--out', os.path.join(out_abs, 'static-alignment'),
            '--source', str((ends.get('source') or {}).get('project') or ''),
            '--target', str((ends.get('target') or {}).get('project') or '')],
           ['static-alignment/']),
        st('functional-eval',
           ['python3', _script('functional_migration_eval.py'), '--config', cfg_abs,
            '--report-name', dest['functional']],
           [dest['functional'], 'functional/migration-eval.json']),
        st('category-metrics-functional',
           ['python3', _script('metrics_functional.py'), '--config', cfg_abs],
           ['metrics/functional.json'], required=False,
           note='功能/业务类分类指标（apiContract/navGraph/trackingOrder + 三率全文嵌入）'),
    ]
    summary_stage = st('report-summary',
                       ['python3', _script('build_report_parity.py'), '--config', cfg_abs,
                        '--mode', 'summary', '--out', dest['summary']],
                       [dest['summary']])
    cq_stages = []
    for end in ('source', 'target'):
        project = (ends.get(end) or {}).get('project')
        if not project:
            continue  # 仅离线报告时直接读取该端已有指标回执
        path = os.path.join(os.path.dirname(cfg_abs), project)
        receipt = os.path.join(art, 'receipts', 'code-quality-%s.json' % end)
        cq_stages.append(st('code-quality-metrics-' + end,
                            ['python3', _script('code_quality_metrics.py'), '--config', cfg_abs,
                             '--paths', path, '--out', receipt, '--no-npx'], [receipt]))
    cq_stages += [
        st('perf-baseline',
           ['python3', _script('perf_baseline.py'), '--config', cfg_abs,
            '--out', os.path.join(out_abs, 'perf', 'baseline.json')],
           ['perf/baseline.json'], required=False,
           note='设备侧性能；会 force-stop 宿主，设备空闲时再跑'),
        st('report-code-quality',
           ['python3', _script('build_report_code_quality.py'), '--config', cfg_abs,
            '--out', dest['codeQuality']],
           [dest['codeQuality'], 'receipts/report-code-quality.json']),
    ]
    if scope == 'ui':
        return ui_stages
    if scope == 'functional':
        return fn_stages
    if scope == 'code-quality':
        return cq_stages
    # full 默认含代码质量维度：汇总最后生成（读取明细报告存在性做相对链接）
    return ui_stages + fn_stages + cq_stages + [summary_stage]


def required_artifacts(scope, cfg=None):
    """按范围列出必需产物（相对 art / outputRoot 的候选路径）。

    综合评估默认含代码质量四件套（双端指标回执 + 报告 + 报告回执）：
    full = 四份报告，任一维度产物缺失即阻断，不以「未声明该维度」豁免。"""
    ui = ['metrics/ui-scores.json', 'report-ui.html', 'receipts/report-ui.json',
          'receipts/render-fidelity.json', 'mock-set/binding-proof.json',
          'receipts/injection-summary.json', 'receipts/comparability-gate.json',
          'receipts/same-data-manifest.json']
    fn = ['functional/migration-eval.json', 'report-functional.html']
    cq = ['receipts/code-quality-source.json', 'receipts/code-quality-target.json',
          'report-code-quality.html', 'receipts/report-code-quality.json']
    if scope == 'ui':
        return ui
    if scope == 'functional':
        return fn
    if scope == 'code-quality':
        return cq
    return ui + fn + cq + ['report.html']


def _exists_any(cands):
    for p in cands:
        if p and os.path.exists(p):
            return p
    return None


def check(cfg, cfg_path, phase='verify'):
    """R1–R9 机检。返回 (verdict, checks, plan)。"""
    run = cfg.get('run') or {}
    scope = run.get('evaluationScope')
    intent = run.get('intent')
    out_root = run.get('outputRoot') or ''
    art = os.path.dirname(os.path.abspath(out_root)) if out_root else ''
    checks = []

    def add(cid, ok, detail, severity='error'):
        checks.append({'id': cid, 'ok': bool(ok), 'severity': severity, 'detail': detail})

    # R1 范围声明
    add('R1', scope in SCOPES,
        'run.evaluationScope=%r（合法值 ui/functional/full/code-quality）' % scope)
    if scope not in SCOPES:
        return 'BLOCKED', checks, None

    # R2 明确的结构化范围可独立使用。原话含糊时，仅接受用户选定的具体范围。
    confirmed = run.get('confirmedScope')
    cls = classify(intent) if intent is not None else {}
    unclear = cls.get('ambiguous') or cls.get('assumed')
    if unclear:
        ok = confirmed == scope
    else:
        ok = (not cls or cls['scope'] == scope) and confirmed in (None, scope)
    add('R2', ok, '意图分类=%s / 声明范围=%s / 用户确认=%s%s' %
        (cls.get('scope'), scope, confirmed, '；' + QUESTION if not ok else ''))
    if not ok:
        return 'BLOCKED', checks, None
    try:
        if not isinstance(out_root, str) or not out_root.strip():
            raise ValueError('缺少 run.outputRoot')
        templates = html.template_plan(run, reports_for(scope))
    except ValueError as exc:
        add('R1', False, str(exc))
        return 'BLOCKED', checks, None

    # R9 先检查交付物，缺失时不解析采集 Hook、不生成可执行计划。
    try:
        matches = inputs.target_files(cfg, cfg_path)
    except inputs.InputError as exc:
        add('R9', False, str(exc))
        return 'BLOCKED', checks, None
    if matches:
        add('R9', True, '目标交付物已核对: ' + ', '.join(matches.values()))
    else:
        add('R9', True, '未声明 ends.target.requiredFiles，未核验模块交付物', 'warn')

    plan = {'scope': scope, 'label': SCOPE_LABEL[scope],
            'reports': reports_for(scope, cfg), 'templates': templates,
            'stages': stages_for(scope, cfg_path, out_root or '.'),
            'requiredArtifacts': required_artifacts(scope, cfg)}

    for key, spec in templates.items():
        default = html.REPORTS[key][2]
        if (run.get('reports') or {}).get(key):
            plan['requiredArtifacts'][plan['requiredArtifacts'].index(default)] = spec['path']

    import capture_hook
    if scope in ('ui', 'full') and capture_hook.active(cfg):
        try:
            jobs = capture_hook.plan(cfg, cfg_path, resolve_tools=phase == 'plan')
            outputs = capture_hook.artifacts(jobs)
            stages = [s for s in plan['stages'] if not s['name'].startswith('live-capture-')]
            index = next(i for i, s in enumerate(stages) if s['name'] == 'comparability')
            stages.insert(index, dict(name='capture-hook', required=True,
                                      outputs=[os.path.abspath(os.path.join(out_root, p)) for p in outputs],
                                      cmd=['python3', _script('eval_driver.py'), '--config',
                                           os.path.abspath(cfg_path)]))
            if any('video' in r['channels'] for job in jobs for r in job['requests']):
                before = next(i for i, s in enumerate(stages) if s['name'] == 'ui-scores')
                stages.insert(before, dict(name='video-metrics', required=True,
                                           outputs=[os.path.join(out_root, 'metrics', 'video-metrics.json')],
                                           cmd=['python3', _script('video_metrics.py'), '--config',
                                                os.path.abspath(cfg_path)]))
                plan['requiredArtifacts'].append('metrics/video-metrics.json')
            plan['stages'] = stages
            for stage in stages:
                if stage['name'] == 'comparability':
                    stage['cmd'][-1] = os.path.join(art, 'receipts', 'comparability-gate.json')
            plan['requiredArtifacts'].extend(outputs)
            if phase == 'verify':
                capture_hook.verify(jobs, out_root)
                if 'metrics/video-metrics.json' in plan['requiredArtifacts']:
                    import video_metrics
                    video_metrics.recorded_rows(cfg, cfg_path)
            add('R8', True, '采集 Hook 与所需产物已核对')
        except (ValueError, TypeError, KeyError, OSError) as exc:
            add('R8', False, str(exc))

    if scope in ('ui', 'full'):
        import video_scoring
        try:
            plan['videoScoringVersion'] = video_scoring.version(cfg)
            if plan['videoScoringVersion'] == video_scoring.V2 and capture_hook.active(cfg):
                regions = (cfg.get('normalization') or {}).get('gestureTitleRegions') or {}
                for state in cfg.get('stateMatrix') or []:
                    if (state.get('behaviorClass') in video_scoring.PAGERS
                            and len(state.get('interactions') or []) > 1
                            and not regions.get(state['state'])):
                        add('R8', False, f"{state['state']} 未配置 gestureTitleRegions，"
                            "多步分页将保留录屏但无法计分", 'warn')
        except ValueError as exc:
            add('R8', False, str(exc))
    if cfg.get('offlineVideo') and scope in ('ui', 'full'):
        path = os.path.abspath(cfg_path)
        before = next(i for i,s in enumerate(plan['stages']) if s['name']=='ui-scores')
        plan['stages'].insert(before, dict(name='video-metrics',required=True,
            outputs=[os.path.join(out_root,'metrics/video-metrics.json')],
            cmd=['python3',_script('video_metrics.py'),'--config',path]))
        plan['requiredArtifacts'].append('metrics/video-metrics.json')
        if phase == 'verify':
            import video_metrics
            try:
                video_metrics.offline_rows(cfg, cfg_path)
                add('R8',True,'双端录屏已验证并绑定页面')
            except (KeyError,ValueError,OSError,TypeError) as exc:
                add('R8',False,str(exc))
    if matches:
        plan['stages'].insert(0, dict(
            name='target-delivery', required=True, outputs=[],
            cmd=['python3', _script('preflight.py'), '--config', os.path.abspath(cfg_path),
                 '--inputs-only', '--stage', 'offline', '--json']))

    # R7 计划可执行性：声明功能维度的范围，本配置必须给出功能轨道输入。
    # round_runner 时 functional-eval 阶段无输入可用，直到实跑才暴露（且汇总读不到功能数据）。
    if scope in ('functional', 'full'):
        fn_cfg = (cfg.get('functional') or {}).get('migrationEval') or {}
        has_inputs = all(fn_cfg.get(k) for k in ('fp', 'tc', 'trk'))
        has_pointer = bool(run.get('functionalConfig'))
        if has_inputs or has_pointer:
            add('R7', True, '已配置功能轨道输入路径')
            trk = fn_cfg.get('trk')
            if phase == 'plan' and isinstance(trk, str) and os.path.isfile(trk) and os.path.getsize(trk) == 0:
                mc = fn_cfg.get('measurement') or {}
                reason = mc.get('emptyTrackingReason')
                declared = (mc.get('mode') == 'diagnostic' and type(mc.get('expectedTrk')) is int
                            and mc['expectedTrk'] == 0 and isinstance(reason, str) and reason.strip())
                if not declared:
                    add('R7', False, 'TRK 文件为空，功能报告将阻断。核实抽取范围；已确认零点位时可单独配置零埋点诊断。', 'warn')
        else:
            add('R7', phase != 'plan',
                '功能轨道配置缺失：本配置无 functional.migrationEval.fp/tc/trk，执行本计划时 '
                'functional-eval 阶段无输入（汇总也读不到功能数据）。多配置轨道请在 '
                'run.functionalConfig 指明功能配置，或把 functional.migrationEval 并入本配置。',
                'error' if phase == 'plan' else 'warn')

    if phase == 'plan':
        add('R3', True, '计划阶段：产物核验推迟到 verify', 'warn')
        add('R4', True, '计划阶段：维度隔离推迟到 verify', 'warn')
        add('R5', True, '计划阶段：汇总链接推迟到 verify', 'warn')
        add('R6', bool(plan['stages']), '阶段计划 %d 个' % len(plan['stages']))
        verdict = 'PASS' if all(c['ok'] or c['severity'] == 'warn' for c in checks) else 'BLOCKED'
        return verdict, checks, plan

    # R3 必需产物
    missing = []
    for rel in plan['requiredArtifacts']:
        cands = [os.path.join(out_root, rel), os.path.join(art, rel)]
        if not _exists_any(cands):
            missing.append(rel)
    add('R3', not missing, '必需产物缺失 %d 项%s'
        % (len(missing), ('：' + '、'.join(missing)) if missing else ''))

    # R4 维度隔离：范围外维度产物不得作为本轮交付（除非显式豁免）
    allow_extra = bool(run.get('allowExtraDimensions'))
    extra = []
    selected = {s['path'] for s in templates.values()}
    for key, path in html.paths(run).items():
        if key not in plan['reports']:
            for candidate in (path, os.path.join(art, html.REPORTS[key][2]),
                              os.path.join(out_root, html.REPORTS[key][2])):
                if os.path.isfile(candidate) and candidate not in selected:
                    extra.append(candidate)
                    break
    for key, rel in [('ui', 'metrics/ui-scores.json'), ('functional', 'functional/migration-eval.json')]:
        if key not in plan['reports'] and _exists_any([os.path.join(out_root, rel), os.path.join(art, rel)]):
            extra.append(rel)
    if extra and not allow_extra:
        add('R4', False, '范围外维度产物存在（须显式 run.allowExtraDimensions 豁免或移除）：%s'
            % '、'.join(extra))
    else:
        add('R4', True, '维度隔离成立%s' % ('（已显式豁免范围外产物）' if extra else ''))

    # R5 核验模板结构和链接解析后的真实路径，避免只看文件名造成误判。
    problems = html.verify(plan, run)
    add('R5', not problems, '；'.join(problems) if problems else '模板结构与报告互链符合范围')

    # R6 阶段计划与范围一致
    names = [s['name'] for s in plan['stages']]
    expect_ui = {'s0-ui-analysis', 'ui-scores', 'report-ui'}
    expect_fn = {'functional-eval'}
    ok = True
    if scope in ('ui', 'full') and not expect_ui.issubset(set(names)):
        ok = False
    if scope in ('functional', 'full') and not expect_fn.issubset(set(names)):
        ok = False
    if scope == 'full' and 'report-summary' not in names:
        ok = False
    if scope == 'full' and 'report-code-quality' not in names:
        ok = False
    if scope == 'ui' and 'functional-eval' in names:
        ok = False
    if scope == 'functional' and 'report-ui' in names:
        ok = False
    add('R6', ok, '阶段计划与范围一致（%d 阶段）' % len(names))

    verdict = 'PASS' if all(c['ok'] or c['severity'] == 'warn' for c in checks) else 'BLOCKED'
    return verdict, checks, plan


def _write(path, doc):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or '.', exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(doc, f, ensure_ascii=False, indent=2)


def _selftest():
    failures = []
    cases = [
        ('只评 UI 还原度', 'ui'),
        ('UI 还原度评估', 'ui'),
        ('看一下界面像素和布局', 'ui'),
        ('UI 还原度，建立静态与动态综合评分机制', 'ui'),
        ('UI还原度，将录屏和交互指标纳入整体评估', 'ui'),
        ('只评功能还原度', 'functional'),
        ('功能点、用例和埋点覆盖', 'functional'),
        ('UI 还原度和功能还原度都要，做综合评估', 'full'),
        ('综合评估迁移效果', 'full'),
        ('UI 和功能两个维度全面评估', 'full'),
        ('不要功能，只看界面', 'ui'),
        ('不评 UI，只评功能', 'functional'),
        ('评估一下还原度', 'full'),
        ('看看代码质量和技术债', 'code-quality'),
        ('代码复杂度、重复代码与死代码', 'code-quality'),
        ('只评代码质量，不看界面', 'code-quality'),
        ('UI 还原度和代码质量都要', 'full'),
        ('UI 和功能都要，不要代码质量', None),
    ]
    for text, want in cases:
        got = classify(text).get('scope')
        if got != want:
            failures.append('分类 %r 期望 %s 实际 %s' % (text, want, got))
    if classify('').get('scope') is not None:
        failures.append('空意图应判 ambiguous')
    if classify('今天天气如何').get('scope') is not None:
        failures.append('无关文本应判 ambiguous')

    import tempfile
    tmp = tempfile.mkdtemp(prefix='intent-router-')
    art = os.path.join(tmp, 'art')
    out = os.path.join(art, 'out')
    os.makedirs(out, exist_ok=True)
    cfg_path = os.path.join(tmp, 'cfg.json')

    def write_cfg(scope, intent=None, extra=None, with_functional=True):
        run = {'id': 'synthetic', 'outputRoot': out, 'evaluationScope': scope}
        if intent:
            run['intent'] = intent
        if extra:
            run.update(extra)
        doc = {'run': run}
        if with_functional:
            doc['functional'] = {'migrationEval': {
                'fp': 'fp.jsonl', 'tc': 'tc.jsonl', 'trk': 'trk.jsonl'}}
        json.dump(doc, open(cfg_path, 'w'))
        return json.load(open(cfg_path))

    def touch(rel):
        p = os.path.join(out, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, 'w').write('x')

    # plan：缺范围 → BLOCKED
    v, _, _ = check(write_cfg(None), cfg_path, 'plan')
    if v != 'BLOCKED':
        failures.append('缺 evaluationScope 未 BLOCKED')
    # plan：意图与范围冲突 → BLOCKED
    v, _, _ = check(write_cfg('ui', '综合评估 UI 和功能'), cfg_path, 'plan')
    if v != 'BLOCKED':
        failures.append('意图/范围冲突未 BLOCKED')
    # plan：一致 → PASS，且阶段正确
    v, cs, plan = check(write_cfg('full', 'UI 和功能综合评估'), cfg_path, 'plan')
    if v != 'PASS':
        failures.append('一致 plan 未 PASS：%s' % [c for c in cs if not c['ok']])
    if plan and 'report-summary' not in [s['name'] for s in plan['stages']]:
        failures.append('full 计划缺 summary 阶段')
    if plan and plan.get('reports') != ['ui', 'functional', 'codeQuality', 'summary']:
        failures.append('full 默认报告集合应为四份：%s' % (plan or {}).get('reports'))
    if plan and 'report-code-quality' not in [s['name'] for s in plan['stages']]:
        failures.append('full 计划缺代码质量报告阶段')
    v, _, plan = check(write_cfg('ui'), cfg_path, 'plan')
    if plan and 'functional-eval' in [s['name'] for s in plan['stages']]:
        failures.append('ui 计划混入功能阶段')
    # plan：声明 full 但配置无功能轨道输入 → BLOCKED（计划不可执行，避免实跑才暴露）
    v, cs, _ = check(write_cfg('full', with_functional=False), cfg_path, 'plan')
    if v != 'BLOCKED':
        failures.append('full 缺功能轨道配置 plan 未 BLOCKED：%s' % [c for c in cs if not c['ok']])
    # run.functionalConfig 指明外部功能配置 → 可执行
    v, _, _ = check(write_cfg('full', with_functional=False,
                              extra={'functionalConfig': 'functional/eval-config.json'}),
                    cfg_path, 'plan')
    if v != 'PASS':
        failures.append('run.functionalConfig 指明后 plan 未 PASS')

    # verify：full 缺产物 → BLOCKED
    v, _, _ = check(write_cfg('full'), cfg_path, 'verify')
    if v != 'BLOCKED':
        failures.append('full 缺产物未 BLOCKED')
    # verify：补齐产物 → PASS（四报告两两互链，代码质量默认纳入）
    for rel in ('metrics/ui-scores.json', 'receipts/report-ui.json',
                'receipts/render-fidelity.json', 'mock-set/binding-proof.json',
                'receipts/injection-summary.json', 'receipts/comparability-gate.json',
                'receipts/same-data-manifest.json',
                'functional/migration-eval.json',
                'receipts/code-quality-source.json', 'receipts/code-quality-target.json',
                'receipts/report-code-quality.json'):
        touch(rel)

    def fixture(key, body):
        template = (html.ASSETS / html.REPORTS[key][0]).read_text(encoding='utf-8')
        return html.SLOT.sub('', template.replace('__TOP_LINKS__', body))

    def write_reports(ui_links=('report-functional.html', 'report-code-quality.html', 'report.html'),
                      fn_links=('report-ui.html', 'report-code-quality.html', 'report.html'),
                      sum_links=('report-ui.html', 'report-functional.html', 'report-code-quality.html'),
                      cq_links=('report-ui.html', 'report-functional.html', 'report.html')):
        def body(links):
            return ('<div class="xlinks">其他报告</div>'
                    + ''.join('<a href="%s">x</a>' % x for x in links))
        open(os.path.join(out, 'report-ui.html'), 'w').write(fixture('ui', body(ui_links)))
        open(os.path.join(out, 'report-functional.html'), 'w').write(fixture('functional', body(fn_links)))
        open(os.path.join(out, 'report.html'), 'w').write(fixture('summary', body(sum_links)))
        open(os.path.join(out, 'report-code-quality.html'), 'w').write(fixture('codeQuality', body(cq_links)))

    write_reports()
    v, cs, _ = check(write_cfg('full'), cfg_path, 'verify')
    if v != 'PASS':
        failures.append('full 补齐后未 PASS：%s' % [c for c in cs if not c['ok']])
    # verify：full 缺代码质量报告（默认四份，不以未声明豁免）→ BLOCKED
    os.remove(os.path.join(out, 'report-code-quality.html'))
    v, _, _ = check(write_cfg('full'), cfg_path, 'verify')
    if v != 'BLOCKED':
        failures.append('full 缺代码质量报告未 BLOCKED')
    write_reports()
    # verify：缺功能轨道配置只告警，不回溯否定已产出轮次
    v, cs, _ = check(write_cfg('full', with_functional=False), cfg_path, 'verify')
    if v != 'PASS':
        failures.append('full 缺功能轨道配置 verify 未 PASS（应为 warn）：%s'
                        % [c for c in cs if not c['ok']])
    # verify：汇总缺链接 → BLOCKED
    write_reports(sum_links=('report-ui.html',))
    v, _, _ = check(write_cfg('full'), cfg_path, 'verify')
    if v != 'BLOCKED':
        failures.append('汇总缺功能链接未 BLOCKED')
    write_reports(ui_links=('report-functional.html',))
    v, _, _ = check(write_cfg('full'), cfg_path, 'verify')
    if v != 'BLOCKED':
        failures.append('UI 报告缺汇总互链未 BLOCKED')
    write_reports(fn_links=('report.html',))
    v, _, _ = check(write_cfg('full'), cfg_path, 'verify')
    if v != 'BLOCKED':
        failures.append('功能报告缺 UI 互链未 BLOCKED')
    write_reports()
    # verify：ui 范围但存在功能产物 → BLOCKED（维度隔离）
    v, _, _ = check(write_cfg('ui'), cfg_path, 'verify')
    if v != 'BLOCKED':
        failures.append('ui 范围混入功能产物未 BLOCKED')
    # 显式豁免后 → PASS（单独评估口径：明细报告须整块隐藏跨入口）
    open(os.path.join(out, 'report-ui.html'), 'w').write(fixture('ui', ''))
    v, cs, _ = check(write_cfg('ui', extra={'allowExtraDimensions': True}), cfg_path, 'verify')
    if v != 'PASS':
        failures.append('显式豁免后未 PASS：%s' % [c for c in cs if not c['ok']])

    # verify：单独评估（ui）——明细报告无跨入口 → PASS；含跨入口 → BLOCKED
    tmp2 = tempfile.mkdtemp(prefix='intent-router-ui-')
    out2 = os.path.join(tmp2, 'art', 'out')
    cfg2 = os.path.join(tmp2, 'cfg.json')
    for rel in ('metrics/ui-scores.json', 'receipts/report-ui.json',
                'receipts/render-fidelity.json', 'mock-set/binding-proof.json',
                'receipts/injection-summary.json', 'receipts/comparability-gate.json',
                'receipts/same-data-manifest.json'):
        p = os.path.join(out2, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, 'w').write('x')
    json.dump({'run': {'id': 'synthetic', 'outputRoot': out2,
                       'evaluationScope': 'ui'}}, open(cfg2, 'w'))
    open(os.path.join(out2, 'report-ui.html'), 'w').write(fixture('ui', ''))
    v, cs, _ = check(json.load(open(cfg2)), cfg2, 'verify')
    if v != 'PASS':
        failures.append('ui 单独评估（无跨入口）未 PASS：%s'
                        % [c for c in cs if not c['ok']])
    open(os.path.join(out2, 'report-ui.html'), 'w').write(
        '<div class="xlinks"><a href="report.html">x</a></div>')
    v, _, _ = check(json.load(open(cfg2)), cfg2, 'verify')
    if v != 'BLOCKED':
        failures.append('ui 单独评估含跨入口未 BLOCKED')

    # ── code-quality 独立维度 ─────────────────────────────────────────────
    # plan：阶段与产物集合只含代码质量链
    v, _, plan = check(write_cfg('code-quality'), cfg_path, 'plan')
    if v != 'PASS' or plan.get('reports') != ['codeQuality']:
        failures.append('code-quality plan 未只出代码质量报告：%s' % (plan or {}).get('reports'))
    if plan and 'report-code-quality' not in [x['name'] for x in plan['stages']]:
        failures.append('code-quality 计划缺报告阶段')
    if plan and any(x['name'].startswith('live-capture') for x in plan['stages']):
        failures.append('code-quality 计划混入实拍阶段')
    # verify：产物缺失 → BLOCKED
    tmp3 = tempfile.mkdtemp(prefix='intent-router-cq-')
    out3 = os.path.join(tmp3, 'art', 'out')
    cfg3 = os.path.join(tmp3, 'cfg.json')
    json.dump({'run': {'id': 'synthetic', 'outputRoot': out3,
                       'evaluationScope': 'code-quality'}}, open(cfg3, 'w'))
    v, _, _ = check(json.load(open(cfg3)), cfg3, 'verify')
    if v != 'BLOCKED':
        failures.append('code-quality 缺产物未 BLOCKED')
    for rel in ('receipts/code-quality-source.json', 'receipts/code-quality-target.json',
                'receipts/report-code-quality.json'):
        q = os.path.join(out3, rel)
        os.makedirs(os.path.dirname(q), exist_ok=True)
        open(q, 'w').write('x')
    open(os.path.join(out3, 'report-code-quality.html'), 'w').write(fixture('codeQuality', ''))
    v, cs, _ = check(json.load(open(cfg3)), cfg3, 'verify')
    if v != 'PASS':
        failures.append('code-quality 补齐后未 PASS：%s' % [x for x in cs if not x['ok']])
    open(os.path.join(out3, 'report-code-quality.html'), 'w').write(
        '<div class="xlinks"><a href="report-ui.html">x</a></div>')
    v, _, _ = check(json.load(open(cfg3)), cfg3, 'verify')
    if v != 'BLOCKED':
        failures.append('code-quality 单报告含跨入口未 BLOCKED')
    # full 显式声明 codeQuality（覆写文件名场景）→ 四报告互链；缺链 BLOCKED，齐链 PASS，
    # 且不误判维度隔离（默认集合已含代码质量，声明只覆写文件名）
    out4 = os.path.join(tempfile.mkdtemp(prefix='intent-router-full4-'), 'out')
    cfg4 = os.path.join(out4, 'cfg.json')
    os.makedirs(os.path.join(out4, 'receipts'), exist_ok=True)
    names = ('report-ui.html', 'report-functional.html', 'report.html', 'report-code-quality.html')
    for n in names:
        others = [x for x in names if x != n]
        key = next(k for k, spec in html.REPORTS.items() if spec[2] == n)
        open(os.path.join(out4, n), 'w').write(fixture(
            key, '<div class="xlinks">其他报告</div>' + ''.join('<a href="%s">x</a>' % o for o in others)))
    for rel in ('metrics/ui-scores.json', 'receipts/report-ui.json',
                'receipts/render-fidelity.json', 'mock-set/binding-proof.json',
                'receipts/injection-summary.json', 'receipts/comparability-gate.json',
                'receipts/same-data-manifest.json', 'functional/migration-eval.json',
                'receipts/code-quality-source.json', 'receipts/code-quality-target.json',
                'receipts/report-code-quality.json'):
        q = os.path.join(out4, rel)
        os.makedirs(os.path.dirname(q), exist_ok=True)
        open(q, 'w').write('x')
    cfg4_doc = {'run': {'id': 'synthetic', 'outputRoot': out4, 'evaluationScope': 'full',
                        'reports': {'codeQuality': 'out/report-code-quality.html'}},
                'codeQuality': {'paths': [out4]},
                'functional': {'migrationEval': {'fp': 'a', 'tc': 'b', 'trk': 'c'}}}
    json.dump(cfg4_doc, open(cfg4, 'w'))
    v, cs, plan = check(cfg4_doc, cfg4, 'verify')
    if v != 'PASS':
        failures.append('full+codeQuality 齐链未 PASS：%s' % [x for x in cs if not x['ok']])
    if 'codeQuality' not in (plan or {}).get('reports', []):
        failures.append('full+codeQuality 报告集合未含代码质量')
    open(os.path.join(out4, 'report-code-quality.html'), 'w').write(
        '<div class="xlinks"><a href="report-ui.html">x</a></div>')
    v, _, _ = check(cfg4_doc, cfg4, 'verify')
    if v != 'BLOCKED':
        failures.append('代码质量报告缺互链未 BLOCKED')

    if failures:
        print('SELF-TEST FAILED')
        for f in failures:
            print(' -', f)
        return 1
    print('SELF-TEST PASS（意图分类 16 例 + 空/无关 ambiguous + 范围/意图/产物/维度隔离/'
          '报告互链完整性（含 code-quality 单报告与 full 默认四报告）/'
          '单报告隐藏跨入口/计划可执行性/阶段计划多类破坏被拦）')
    return 0


def _config_digest(cfg):
    return hashlib.sha256(json.dumps(cfg, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode()).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--intent', help='用户原始意图文本（只分类，不落盘）')
    ap.add_argument('--config')
    ap.add_argument('--phase', choices=['plan', 'report', 'verify'], default='verify')
    ap.add_argument('--out', default=None)
    ap.add_argument('--emit-round', default=None, help='额外写出 round_runner 兼容的 round 配置')
    ap.add_argument('--self-test', action='store_true')
    args = ap.parse_args()

    if args.self_test:
        return _selftest()

    if args.intent is not None and not args.config:
        result = classify(args.intent)
        result['needsConfirmation'] = bool(result.get('ambiguous') or result.get('assumed'))
        result['reports'] = [] if result['needsConfirmation'] else [
            html.REPORTS[key][2] for key in reports_for(result['scope'])]
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if not args.config:
        print('需要 --config 或 --intent 或 --self-test', file=sys.stderr)
        return 1
    cfg = json.load(open(args.config, encoding='utf-8'))
    if args.intent is not None:
        cfg.setdefault('run', {})['intent'] = args.intent

    run = cfg.setdefault('run', {})
    phase = 'plan' if args.phase == 'report' else args.phase
    verdict, checks, plan = check(cfg, args.config, phase)
    artifact_dir = (os.path.dirname(os.path.abspath(run['outputRoot'])) if isinstance(run.get('outputRoot'), str) and run['outputRoot']
                    else os.path.dirname(os.path.abspath(args.config)))
    receipt = os.path.join(artifact_dir, 'receipts', 'eval-intent-report.json')
    generated = {}
    if args.phase == 'verify' and plan and os.path.isfile(receipt):
        problems = html.verify_generation(plan, receipt, _config_digest(cfg))
        if problems:
            verdict = 'BLOCKED'
            checks.append(dict(id='R5', ok=False, severity='error', detail='；'.join(problems)))
    if args.phase == 'report' and verdict == 'PASS':
        generated = html.render(plan)
        failures = [f"{key} · {r['error']}" for key, r in generated.items()
                    if r['status'] != 'GENERATED']
        if failures:
            verdict = 'BLOCKED'
            checks.append(dict(id='R5', ok=False, severity='error', detail='；'.join(failures)))
        else:
            verdict, checks, plan = check(cfg, args.config, 'verify')
    doc = {'contract': 'eval-intent-routing.md', 'phase': args.phase,
           'verdict': verdict, 'checks': checks, 'plan': plan,
           'semantics': 'BLOCKED = 意图/范围/产物不一致，不得宣称对应维度已评估；'
                        'PASS 只证明路由与产物齐备，不证明还原度达标。'}
    doc['configSha256'] = _config_digest(cfg)
    out = args.out or os.path.join(
        artifact_dir,
        'receipts', 'eval-intent-%s.json' % args.phase)
    if args.phase == 'report':
        doc['generated'] = generated
        _write(os.path.join(artifact_dir, 'receipts', 'eval-intent-verify.json'),
               dict(doc, phase='verify'))
    _write(out, doc)

    if args.emit_round and plan and verdict == 'PASS':
        run = cfg.get('run') or {}
        round_cfg = {
            'roundId': str(run.get('id') or 'eval'),
            'description': 'eval-intent-router 生成 · scope=%s' % plan['scope'],
            'configDir': os.path.dirname(os.path.abspath(args.config)),
            'stages': plan['stages'],
        }
        _write(args.emit_round, round_cfg)

    print(json.dumps({'verdict': verdict, 'scope': cfg['run'].get('evaluationScope'),
                      'failed': [c['id'] for c in checks if not c['ok'] and c['severity'] == 'error'],
                      'reports': [r['path'] for r in generated.values() if r['status'] == 'GENERATED'],
                      'warnings': [c['detail'] for c in checks if not c['ok'] and c['severity'] == 'warn'],
                      'issues': [c['detail'] for c in checks if not c['ok'] and c['severity'] == 'error'],
                      'out': out}, ensure_ascii=False))
    return 0 if verdict == 'PASS' else 2


if __name__ == '__main__':
    sys.exit(main())
